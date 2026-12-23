"""Oturum kayıtlarını (transcript.json) içeriği değiştirmeden okunabilir HTML ve Markdown'a dönüştürür."""

from __future__ import annotations

import html as html_lib
import json
import re
from pathlib import Path
from typing import Any

from .session_log import (
    cancellation_details,
    external_chair_notice,
    external_participants_notice,
    sanitize_state_for_export,
    local_agent_secrets,
    question_answers,
    session_status_label,
)
from .storage import atomic_write

CODE_LABELS = {
    "D": "Öneri",
    "Q": "Soru",
    "O": "İtiraz",
    "M": "Konuşma",
    "U": "Kullanıcı İtirazı",
    "N": "Kullanıcı Notu",
    "E": "Ek Tur Görevi",
    "K": "Beklenti Maddesi",
    "I": "Açık Konu",
}

_CODE_RE = re.compile(r"\b([DQOMUNEKI])(\d+)\b")
_ABBREV_ENDINGS = ("ör.", "örn.", "vb.", "vs.", "bkz.", "sn.", "dr.", "prof.", "yak.")


def label_code(code: str) -> str:
    """Örn. 'D10' -> 'Öneri 10 (D10)'."""
    raw = str(code or "").strip()
    match = re.fullmatch(r"([DQOMUNEKI])(\d+)", raw)
    if not match:
        return raw
    prefix, num = match.groups()
    return f"{CODE_LABELS.get(prefix, prefix)} {num} ({prefix}{num})"


def label_inline_codes(text: str) -> str:
    """Düz metindeki yalın takip kodlarını parantezli okunabilir biçime çevirir."""
    if not text:
        return ""

    def _replace(match: re.Match[str]) -> str:
        code = match.group(0)
        start = match.start()
        if start > 0 and text[start - 1] == "(":
            return code
        return label_code(code)

    return _CODE_RE.sub(_replace, text)


def split_sentences(text: str) -> list[str]:
    """Uzun paragrafları tek bir kelimeyi bile değiştirmeden okunabilir cümlelere böler."""
    raw = str(text or "").strip()
    if not raw:
        return []
    parts: list[str] = []
    start = 0
    in_backtick = False
    n = len(raw)
    i = 0
    while i < n:
        ch = raw[i]
        if ch == "`":
            in_backtick = not in_backtick
        elif not in_backtick and ch in ".!?":
            next_i = i + 1
            while next_i < n and raw[next_i] in '»"\'”’)]':
                next_i += 1
            if next_i < n and raw[next_i].isspace():
                look = next_i
                while look < n and raw[look].isspace():
                    look += 1
                if look < n and (raw[look].isupper() or raw[look] in '«"\'“‘`'):
                    chunk = raw[start:next_i].strip()
                    last_word = chunk.rsplit(None, 1)[-1].casefold() if chunk else ""
                    if last_word not in _ABBREV_ENDINGS:
                        parts.append(chunk)
                        start = look
                        i = look
                        continue
        i += 1
    tail = raw[start:].strip()
    if tail:
        parts.append(tail)
    return parts


def format_plan_for_reading(plan_md: str) -> str:
    """Ham plan metnindeki uzun paragrafları içeriği değiştirmeden maddeleştirir."""
    if not str(plan_md or "").strip():
        return "Bu oturumda kayıtlı uygulama planı bulunmuyor."
    out: list[str] = []
    for raw_line in str(plan_md).splitlines():
        line = raw_line.strip()
        if not line:
            out.append("")
            continue
        m_num = re.match(r"^(\d+)\.\s+\*\*(.+?)\*\*\s*(.*)$", line)
        if m_num:
            no, title, body = m_num.groups()
            out.append(f"#### {no}. {title.rstrip('.')}")
            for sentence in split_sentences(body):
                out.append(f"- {sentence}")
            out.append("")
            continue
        m_bul = re.match(r"^-\s+\*\*(.+?)\*\*\s*(.*)$", line)
        if m_bul and len(line) > 220:
            title, body = m_bul.groups()
            out.append(f"- **{title}**")
            for sentence in split_sentences(body):
                out.append(f"  - {sentence}")
            continue
        if len(line) > 260 and not line.startswith(("#", ">", "|")):
            cleaned = line[2:].strip() if line.startswith("- ") else line
            for sentence in split_sentences(cleaned):
                out.append(f"- {sentence}")
            continue
        out.append(raw_line)
    return "\n".join(out).strip()


def _extract_plan_section(summary: str) -> str:
    if not summary:
        return ""
    marker = "## Nihai öneri ve uygulanabilir sonraki adımlar"
    if marker in summary:
        return summary.split(marker, 1)[1].strip()
    return summary.strip()


def _participant_labels(state: dict[str, Any]) -> list[str]:
    result: list[str] = []
    for item in state.get("participants") or []:
        if isinstance(item, dict):
            name = item.get("name") or item.get("role") or ""
            if item.get("kind") in ("external", "cli_agent"):
                bits = [part for part in (item.get("agent"), item.get("model"), item.get("reasoning_effort")) if part]
                label = "CLI ajan" if item.get("kind") == "cli_agent" else "Harici"
                detail = f"{label}: {' · '.join(bits)}" if bits else label
                if name:
                    result.append(f"{name} ({detail})")
            else:
                model = item.get("model") or ""
                if name:
                    result.append(f"{name} ({model})" if model else str(name))
        elif isinstance(item, str) and item.strip():
            result.append(item.strip())
    return result


def build_readable_bundle(state: dict[str, Any]) -> dict[str, Any]:
    """Oturum durum sözlüğünü okunabilir raporun yapısal veri paketine çevirir."""
    state = sanitize_state_for_export(state)
    decisions = state.get("decisions") or []
    assessments = state.get("assessments") or []
    decision_map = {str(d.get("id") or ""): d for d in decisions if isinstance(d, dict) and d.get("id")}
    assessment_map = {a.get("id"): a for a in assessments if isinstance(a, dict) and a.get("id")}

    agreed: list[dict[str, Any]] = []
    disputed: list[dict[str, Any]] = []
    review_required_list: list[dict[str, Any]] = []
    missing_support: list[dict[str, Any]] = []
    evolved: list[dict[str, Any]] = []

    for dec in decisions:
        if not isinstance(dec, dict):
            continue
        did = str(dec.get("id") or "")
        status = str(dec.get("durum") or "AKTİF")
        summary_txt = str(dec.get("ozet") or "").strip()
        round_no = dec.get("tur")
        proposer = str(dec.get("proposer") or "")
        ass = assessment_map.get(did) or {}

        if dec.get("replaced_by"):
            new_id = str(dec["replaced_by"])
            new_dec = decision_map.get(new_id) or {}
            reason = str(new_dec.get("update_reason") or dec.get("replacement_reason") or "").strip()
            evolved.append(
                {
                    "old_id": did,
                    "new_id": new_id,
                    "round": new_dec.get("tur") or round_no,
                    "message_id": str(new_dec.get("message_id") or "").strip(),
                    "reason": reason,
                }
            )
            continue

        if status.upper() in {"İPTAL", "IPTAL"}:
            evolved.append(
                {
                    "old_id": did,
                    "new_id": "İPTAL",
                    "round": round_no,
                    "message_id": str(dec.get("message_id") or "").strip(),
                    "reason": cancellation_details(dec) or str(dec.get("cancellation") or "").strip(),
                }
            )
            continue

        opponents: list[dict[str, Any]] = []
        for opp in ass.get("opponents") or []:
            if isinstance(opp, dict):
                opponents.append(
                    {
                        "speaker": str(opp.get("speaker") or ""),
                        "round": opp.get("round"),
                        "reason": str(opp.get("reason") or "").strip(),
                    }
                )
            elif str(opp).strip():
                opponents.append({"speaker": str(opp).strip(), "round": None, "reason": ""})

        pending_updates = [
            {
                "speaker": str(ch.get("speaker") or ""),
                "text": str(ch.get("text") or "").strip(),
                "round": ch.get("round"),
            }
            for ch in (dec.get("pending_updates") or [])
            if isinstance(ch, dict)
        ]
        user_conflicts = [
            {
                "reference": str(cf.get("reference") or ""),
                "speaker": str(cf.get("speaker") or ""),
                "text": str(cf.get("text") or "").strip(),
                "round": cf.get("round"),
            }
            for cf in (dec.get("user_conflicts") or [])
            if isinstance(cf, dict)
        ]
        is_review_required = bool(ass.get("review_required") or pending_updates or user_conflicts)

        record = {
            "id": did,
            "label": label_code(did),
            "round": round_no,
            "proposer": proposer,
            "summary": summary_txt,
            "supporters": [
                str(s.get("speaker", "")) if isinstance(s, dict) else str(s)
                for s in (ass.get("supporters") or [])
            ],
            "opponents": opponents,
            "missing_support": list(ass.get("missing_final_support") or []),
            "review_required": is_review_required,
            "pending_updates": pending_updates,
            "user_conflicts": user_conflicts,
            "objections": [
                {
                    "id": str(obj.get("id") or ""),
                    "label": label_code(str(obj.get("id") or "")),
                    "speaker": str(obj.get("speaker") or ""),
                    "round": obj.get("round"),
                    "reason": str(obj.get("reason") or "").strip(),
                    "status": str(obj.get("status") or ""),
                }
                for obj in (ass.get("objections") or [])
                if isinstance(obj, dict)
            ],
        }

        if ass.get("consensus") is True:
            agreed.append(record)
        else:
            has_dispute = bool(record["objections"] or record["opponents"])
            if has_dispute:
                disputed.append(record)
            if is_review_required:
                review_required_list.append(record)
            if not has_dispute and not is_review_required:
                missing_support.append(record)

    questions: list[dict[str, Any]] = []
    for q in state.get("questions") or []:
        if not isinstance(q, dict):
            continue
        qid = str(q.get("id") or "")
        answers = question_answers(q)
        questions.append(
            {
                "id": qid,
                "label": label_code(qid),
                "from": str(q.get("from") or "Kullanıcı"),
                "to": str(q.get("to") or "Kurul"),
                "round": q.get("round"),
                "status": "Yanıtlandı" if answers or q.get("status") == "answered" else "Cevapsız",
                "text": str(q.get("text") or "").strip(),
                "answers": [
                    {
                        "speaker": str(a.get("speaker") or ""),
                        "round": a.get("round"),
                        "text": str(a.get("text") or "").strip(),
                    }
                    for a in answers
                ],
            }
        )

    opinion_shifts: list[dict[str, Any]] = []
    for op in state.get("opinions") or []:
        if isinstance(op, dict) and op.get("changed"):
            opinion_shifts.append(
                {
                    "round": op.get("round"),
                    "speaker": str(op.get("speaker") or ""),
                    "topic": str(op.get("topic") or ""),
                    "previous": str(op.get("previous") or "").strip(),
                    "current": str(op.get("stance") or "").strip(),
                    "reason": str(op.get("reason") or "").strip(),
                }
            )

    user_objections = [
        {
            "id": str(u.get("id") or f"U{i}"),
            "label": label_code(str(u.get("id") or f"U{i}")),
            "round": u.get("round"),
            "text": str(u.get("text") or "").strip(),
            "replies": [
                {
                    "speaker": str(r.get("speaker") or ""),
                    "round": r.get("round"),
                    "text": str(r.get("text") or "").strip(),
                }
                for r in (u.get("replies") or [])
                if isinstance(r, dict)
            ],
        }
        for i, u in enumerate(state.get("user_objections") or [], start=1)
        if isinstance(u, dict)
    ]

    api_calls = state.get("api_calls") or []
    api_errors = state.get("api_errors") or []
    known_cost = 0.0
    unknown_cost_calls = 0
    truncated_calls = 0
    for call in api_calls:
        if not isinstance(call, dict):
            continue
        cost = call.get("cost")
        if isinstance(cost, (int, float)):
            known_cost += float(cost)
        else:
            unknown_cost_calls += 1
        if str(call.get("finish_reason") or "").lower() == "length":
            truncated_calls += 1

    raw_warnings = [str(w).strip() for w in (state.get("meta_warnings") or []) if str(w).strip()]
    status_code = str(state.get("status") or "legacy")

    return {
        "topic": str(state.get("project") or "").strip(),
        "date": str(state.get("timestamp") or "")[:16].replace("T", " "),
        "status_label": session_status_label(status_code),
        "participants": _participant_labels(state),
        "summary_model": str(state.get("summary_source") or state.get("summary_model") or "Bilinmiyor"),
        "counts": {
            "agreed": len(agreed),
            "disputed": len(disputed),
            "review_required": len(review_required_list),
            "missing_support": len(missing_support),
            "evolved": len(evolved),
        },
        "plan_md": _extract_plan_section(str(state.get("summary") or "")),
        "agreed": agreed,
        "disputed": disputed,
        "review_required": review_required_list,
        "missing_support": missing_support,
        "evolved": evolved,
        "questions": questions,
        "opinion_shifts": opinion_shifts,
        "user_objections": user_objections,
        "tech": {
            "api_calls": len(api_calls),
            "api_errors": len(api_errors),
            "truncated": truncated_calls,
            "known_cost_usd": round(known_cost, 6),
            "unknown_cost_calls": unknown_cost_calls,
            "meta_warning_count": len(raw_warnings),
            "sample_meta_warnings": raw_warnings[:5],
        },
    }


def build_readable_markdown(state: dict[str, Any]) -> str:
    state = sanitize_state_for_export(state)
    """Oturum durumundan insan gözüne uygun, sadeleştirilmiş Markdown raporu üretir."""
    b = build_readable_bundle(state)
    c = b["counts"]
    t = b["tech"]
    plan_text = format_plan_for_reading(b["plan_md"])

    lines: list[str] = [
        "# Okunabilir Oturum Raporu",
        "",
        "> **Okuma görünümü:** Bu rapor, oturumdaki karar, itiraz, soru ve uygulama planı "
        "kayıtlarını içeriğini değiştirmeden okunabilir düzende sunar. İnsan incelemesi gereklidir.",
        "",
        "## 1. Tek Bakışta Oturum Özeti",
        f"- **Tarih / Durum:** {b['date'] or '—'} · {b['status_label']}",
        f"- **Kurul Üyeleri:** {', '.join(b['participants']) or 'Kayıt yok'}",
        f"- **Özeti Hazırlayan:** {b['summary_model']}",
        (
            f"- **Uzlaşı Durumu:** **{c['agreed']}** uzlaşılan · "
            f"**{c['disputed']}** itirazlı · "
            + (f"**{c['review_required']}** yeniden inceleme bekleyen · " if c["review_required"] else "")
            + f"**{c['missing_support']}** onay kaydı eksik · "
            f"**{c['evolved']}** güncellenen/iptal"
        ),
        (
            f"- **API ve Maliyet:** **{t['api_calls']}** çağrı · "
            f"**{t['api_errors']}** hata · **{t['truncated']}** uzunluk kesintisi · "
            f"Bilinen maliyet: **${t['known_cost_usd']:.4f}**"
        ),
        "",
        "### Oturum Konusu",
        "",
        b["topic"] or "Kayıt yok.",
        "",
        "---",
        "",
        "## 2. Uygulanabilir Plan",
        "",
        plan_text,
        "",
        "---",
        "",
        "## 3. Kararlar ve Görüş Ayrılıkları",
        "",
        "### A) Üzerinde Uzlaşılan Kararlar",
        "",
    ]

    if b["agreed"]:
        for k in b["agreed"]:
            lines.append(f"- **{k['label']}** *(Tur {k['round']}, {k['proposer']})*: {label_inline_codes(k['summary'])}")
    else:
        lines.append("- Doğrulanmış ortak karar yok (**insan incelemesi gerekir**).")

    lines.extend(["", "### B) Görüş Ayrılığı ve Açık İtirazlar", ""])
    if b["disputed"]:
        for k in b["disputed"]:
            lines.append(f"- **{k['label']}** *(Tur {k['round']}, {k['proposer']})*: {label_inline_codes(k['summary'])}")
            for obj in k["objections"]:
                lines.append(
                    f"  - **{obj['label']} ({obj['speaker']}, Tur {obj['round']}):** "
                    f"{label_inline_codes(obj['reason'])}"
                )
            for opp in k["opponents"]:
                tur_txt = f", Tur {opp['round']}" if opp.get("round") else ""
                reason_txt = f": {label_inline_codes(opp['reason'])}" if opp.get("reason") else ""
                lines.append(f"  - **Karşı görüş ({opp['speaker']}{tur_txt})**{reason_txt}")
    else:
        lines.append("- Kayıtlı açık itiraz yok.")

    if b["review_required"]:
        lines.extend(["", "### Yeniden İnceleme Bekleyen Öneriler", ""])
        for k in b["review_required"]:
            lines.append(f"- **{k['label']}** *(Tur {k['round']}, {k['proposer']})*: {label_inline_codes(k['summary'])}")
            for ch in k["pending_updates"]:
                lines.append(f"  - **{ch['speaker']} gerekçesiz değişiklik önerdi:** {label_inline_codes(ch['text'])}")
            for cf in k["user_conflicts"]:
                ref_lbl = label_code(cf["reference"]) if cf["reference"] else "Kullanıcı müdahalesi"
                lines.append(
                    f"  - **{ref_lbl} ile olası çelişki ({cf['speaker']}):** {label_inline_codes(cf['text'])}"
                )
            if not k["pending_updates"] and not k["user_conflicts"]:
                lines.append("  - Yeniden inceleme işareti mevcut; insan kontrolü gereklidir.")

    if b["user_objections"]:
        lines.extend(["", "### Kullanıcı İtirazları", ""])
        for u in b["user_objections"]:
            lines.append(f"- **{u['label']}** *(Tur {u['round']})*: {u['text']}")
            for r in u["replies"]:
                lines.append(f"  - **{r['speaker']} (Tur {r['round']}):** {r['text']}")

    lines.extend(["", "### C) Onay Kaydı Eksik Kalan Öneriler", ""])
    if b["missing_support"]:
        lines.append("| Öneri | Tur | İçerik | Eksik Kalan Destek |")
        lines.append("|---|---|---|---|")
        for k in b["missing_support"]:
            ozet_h = label_inline_codes(k["summary"]).replace("|", "\\|").replace("\n", " ")
            eksik_h = ", ".join(k["missing_support"]) or "—"
            lines.append(f"| **{k['label']}** | Tur {k['round']} | {ozet_h} | {eksik_h} |")
    else:
        lines.append("- Bu bölümde kayıt yok.")

    lines.extend(["", "## 4. Sorular ve Yanıtlar", ""])
    if b["questions"]:
        lines.append("| Soru | Kim Sordu → Muhatap | Durum | Yanıt |")
        lines.append("|---|---|---|---|")
        for s in b["questions"]:
            yanit_txt = " / ".join(f"**{a['speaker']}:** {a['text']}" for a in s["answers"]) or "Henüz yanıt yok"
            soru_h = f"**{s['label']}:** {s['text']}".replace("|", "\\|").replace("\n", " ")
            yanit_h = label_inline_codes(yanit_txt).replace("|", "\\|").replace("\n", " ")
            lines.append(f"| {soru_h} | {s['from']} → {s['to']} | {s['status']} | {yanit_h} |")
    else:
        lines.append("Bu bölümde kayıt yok.")

    lines.extend(["", "## 5. Fikir Değişiklikleri ve Öneri Güncellemeleri", ""])
    if b["evolved"]:
        for g in b["evolved"]:
            new_lbl = label_code(g["new_id"]) if g["new_id"] != "İPTAL" else "İptal edildi"
            meta_bits = []
            if g.get("round"):
                meta_bits.append(f"Tur {g['round']}")
            if g.get("message_id"):
                meta_bits.append(label_code(g["message_id"]))
            meta_txt = f" *({', '.join(meta_bits)})*" if meta_bits else ""
            reason = f" — Gerekçe: {label_inline_codes(g['reason'])}" if g["reason"] else ""
            lines.append(f"- **{label_code(g['old_id'])} → {new_lbl}**{meta_txt}{reason}")
    if b["opinion_shifts"]:
        for f in b["opinion_shifts"]:
            lines.append(
                f"- **Tur {f['round']} · {f['speaker']} ({label_inline_codes(f['topic'])}):** "
                f"*{f['previous']}* → **{f['current']}** *(Gerekçe: {f['reason']})*"
            )
    if not b["evolved"] and not b["opinion_shifts"]:
        lines.append("Bu bölümde kayıt yok.")

    lines.extend(["", "## 6. Teknik Notlar ve Maliyet Özeti", ""])
    lines.append(
        f"- Toplam API çağrısı: **{t['api_calls']}**, hata: **{t['api_errors']}**, "
        f"uzunluk sınırında kesilen yanıt: **{t['truncated']}**."
    )
    lines.append(
        f"- Bilinen toplam maliyet: **${t['known_cost_usd']:.4f}** "
        f"(maliyeti bildirilmeyen çağrı: {t['unknown_cost_calls']})."
    )
    if notice := external_chair_notice(state):
        lines.append(f"- {notice}")
    if p_notice := external_participants_notice(state):
        lines.append(f"- {p_notice}")
    lines.append(f"- META takip uyarısı sayısı: **{t['meta_warning_count']}**.")
    if t["sample_meta_warnings"]:
        lines.append("- Örnek takip uyarıları:")
        for w in t["sample_meta_warnings"]:
            lines.append(f"  - {w}")

    lines.extend(
        [
            "",
            "## 7. Kod Anahtarı (Rapor Terimleri)",
            "| Kod | Türkçe Karşılığı | Açıklama |",
            "|---|---|---|",
            "| `D#` | **Öneri / Karar** | Kurul üyelerinin kayda geçirdiği karar maddesi |",
            "| `Q#` | **Soru** | Üyeler arası veya kullanıcı sorusu |",
            "| `O#` | **Resmi İtiraz** | Bir öneriye konulan gerekçeli itiraz |",
            "| `M#` | **Konuşma Kaydı** | Müzakere konuşma sırası |",
            "| `U#` | **Kullanıcı İtirazı** | Kullanıcının oturum içi itirazı |",
            "| `N#` | **Kullanıcı Notu** | Kullanıcının ek yönlendirmesi |",
            "| `E#` | **Ek Tur Görevi** | Ek açılan turun odak talimatı |",
            "| `K#` | **Beklenti Maddesi** | Konu metnindeki numaralı beklenti |",
            "| `I#` | **Açık Konu** | Açıklığa kavuşturulması gereken nokta |",
            "",
        ]
    )
    return "\n".join(lines)


def _inline_md_to_html(text: str) -> str:
    escaped = html_lib.escape(text)
    escaped = re.sub(r"`([^`]+)`", r"<code>\1</code>", escaped)
    escaped = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", escaped)
    escaped = re.sub(r"\*(.+?)\*", r"<em>\1</em>", escaped)
    return escaped


def _plan_md_to_html(plan_md: str) -> str:
    parts: list[str] = []
    in_ul = False

    def close_ul():
        nonlocal in_ul
        if in_ul:
            parts.append("</ul>")
            in_ul = False

    for raw in plan_md.splitlines():
        line = raw.strip()
        if not line:
            close_ul()
            continue
        if line.startswith("#### "):
            close_ul()
            parts.append(f"<h4>{_inline_md_to_html(line[5:])}</h4>")
        elif line.startswith("### "):
            close_ul()
            parts.append(f"<h3>{_inline_md_to_html(line[4:])}</h3>")
        elif line.startswith("## "):
            close_ul()
            parts.append(f"<h3>{_inline_md_to_html(line[3:])}</h3>")
        elif line.startswith("> "):
            close_ul()
            parts.append(f'<div class="callout">{_inline_md_to_html(line[2:])}</div>')
        elif line.startswith("- "):
            if not in_ul:
                parts.append("<ul>")
                in_ul = True
            parts.append(f"<li>{_inline_md_to_html(line[2:])}</li>")
        else:
            close_ul()
            parts.append(f"<p>{_inline_md_to_html(line)}</p>")
    close_ul()
    return "\n".join(parts)


def build_readable_html(state: dict[str, Any]) -> str:
    state = sanitize_state_for_export(state)
    """Tarayıcıda açılabilen ve PDF olarak yazdırılabilen tek dosyalık okunabilir HTML raporu üretir."""
    e = html_lib.escape
    b = build_readable_bundle(state)
    c = b["counts"]
    t = b["tech"]
    chair_notice = external_chair_notice(state)
    participants_notice = external_participants_notice(state)
    chair_notice_html = (
        (f"<li>{e(chair_notice)}</li>" if chair_notice else "")
        + (f"<li>{e(participants_notice)}</li>" if participants_notice else "")
    )
    plan_html = _plan_md_to_html(format_plan_for_reading(b["plan_md"]))

    if b["agreed"]:
        agreed_html = "<ul>" + "".join(
            f'<li><span class="badge ok">{e(k["label"])}</span> '
            f'<em>(Tur {e(str(k["round"]))}, {e(k["proposer"])})</em>: '
            f'{_inline_md_to_html(label_inline_codes(k["summary"]))}</li>'
            for k in b["agreed"]
        ) + "</ul>"
    else:
        agreed_html = '<p class="muted">Doğrulanmış ortak karar yok — <strong>insan incelemesi gerekir</strong>.</p>'

    disputed_cards: list[str] = []
    for k in b["disputed"]:
        sub_items: list[str] = []
        for obj in k["objections"]:
            sub_items.append(
                f'<div class="sub-item warn-item"><strong>{e(obj["label"])} ({e(obj["speaker"])}, '
                f'Tur {e(str(obj["round"]))}):</strong> {_inline_md_to_html(label_inline_codes(obj["reason"]))}</div>'
            )
        for opp in k["opponents"]:
            tur_t = f", Tur {opp['round']}" if opp.get("round") else ""
            sub_items.append(
                f'<div class="sub-item warn-item"><strong>Karşı görüş ({e(opp["speaker"] + tur_t)}):</strong> '
                f'{_inline_md_to_html(label_inline_codes(opp["reason"]))}</div>'
            )
        disputed_cards.append(
            f'<div class="card-item"><div class="card-head"><span class="badge warn">{e(k["label"])}</span> '
            f'<span class="meta">Tur {e(str(k["round"]))} · {e(k["proposer"])}</span></div>'
            f'<p>{_inline_md_to_html(label_inline_codes(k["summary"]))}</p>{"".join(sub_items)}</div>'
        )
    disputed_html = "".join(disputed_cards) or '<p class="muted">Kayıtlı açık itiraz yok.</p>'

    review_html = ""
    if b["review_required"]:
        r_cards = []
        for k in b["review_required"]:
            r_notes = []
            for ch in k["pending_updates"]:
                r_notes.append(
                    f'<div class="sub-item review-item"><strong>{e(ch["speaker"])} gerekçesiz değişiklik önerdi:</strong> '
                    f'{_inline_md_to_html(label_inline_codes(ch["text"]))}</div>'
                )
            for cf in k["user_conflicts"]:
                ref_lbl = label_code(cf["reference"]) if cf["reference"] else "Kullanıcı müdahalesi"
                r_notes.append(
                    f'<div class="sub-item review-item"><strong>{e(ref_lbl)} ile olası çelişki ({e(cf["speaker"])}):</strong> '
                    f'{_inline_md_to_html(label_inline_codes(cf["text"]))}</div>'
                )
            if not r_notes:
                r_notes.append('<div class="sub-item review-item">Yeniden inceleme işareti mevcut; insan kontrolü gereklidir.</div>')
            r_cards.append(
                f'<div class="card-item"><div class="card-head"><span class="badge review">{e(k["label"])}</span> '
                f'<span class="meta">Tur {e(str(k["round"]))} · {e(k["proposer"])}</span></div>'
                f'<p>{_inline_md_to_html(label_inline_codes(k["summary"]))}</p>{"".join(r_notes)}</div>'
            )
        review_html = "<h3>Yeniden İnceleme Bekleyen Öneriler</h3>" + "".join(r_cards)

    user_obj_html = ""
    if b["user_objections"]:
        u_cards = []
        for u in b["user_objections"]:
            reps = "".join(
                f'<div class="sub-item"><strong>{e(r["speaker"])} (Tur {e(str(r["round"]))}):</strong> '
                f'{_inline_md_to_html(r["text"])}</div>'
                for r in u["replies"]
            )
            u_cards.append(
                f'<div class="card-item"><div class="card-head"><span class="badge warn">{e(u["label"])}</span> '
                f'<span class="meta">Tur {e(str(u["round"]))}</span></div><p>{_inline_md_to_html(u["text"])}</p>{reps}</div>'
            )
        user_obj_html = "<h3>Kullanıcı İtirazları</h3>" + "".join(u_cards)

    missing_rows = "".join(
        f'<tr><td><span class="badge info">{e(k["label"])}</span></td>'
        f'<td>Tur {e(str(k["round"]))}</td>'
        f'<td>{_inline_md_to_html(label_inline_codes(k["summary"]))}</td>'
        f'<td>{e(", ".join(k["missing_support"]) or "—")}</td></tr>'
        for k in b["missing_support"]
    )
    missing_html = (
        f"<table><thead><tr><th>Öneri</th><th>Tur</th><th>İçerik</th><th>Eksik Kalan Destek</th></tr></thead>"
        f"<tbody>{missing_rows}</tbody></table>"
        if missing_rows
        else '<p class="muted">Bu bölümde kayıt yok.</p>'
    )

    q_rows: list[str] = []
    for s in b["questions"]:
        ans_parts = [f"{a['speaker']}: {a['text']}" if a["speaker"] else a["text"] for a in s["answers"]]
        ans_text = " / ".join(ans_parts) or "Henüz yanıt yok"
        q_rows.append(
            f'<tr><td><span class="badge q">{e(s["label"])}</span> {_inline_md_to_html(s["text"])}</td>'
            f'<td>{e(s["from"])} → {e(s["to"])}</td>'
            f'<td><span class="pill">{e(s["status"])}</span></td>'
            f'<td>{_inline_md_to_html(label_inline_codes(ans_text))}</td></tr>'
        )
    questions_html = (
        f"<table><thead><tr><th>Soru</th><th>Kim → Muhatap</th><th>Durum</th><th>Yanıt</th></tr></thead>"
        f"<tbody>{''.join(q_rows)}</tbody></table>"
        if q_rows
        else '<p class="muted">Bu bölümde kayıt yok.</p>'
    )

    shift_items: list[str] = []
    for g in b["evolved"]:
        new_lbl = label_code(g["new_id"]) if g["new_id"] != "İPTAL" else "İptal edildi"
        meta_bits = []
        if g.get("round"):
            meta_bits.append(f"Tur {g['round']}")
        if g.get("message_id"):
            meta_bits.append(label_code(g["message_id"]))
        meta_html = f" <span class='meta'>({e(', '.join(meta_bits))})</span>" if meta_bits else ""
        reason = f" — {label_inline_codes(g['reason'])}" if g["reason"] else ""
        shift_items.append(
            f"<li><strong>{e(label_code(g['old_id']))} → {e(new_lbl)}</strong>{meta_html}{_inline_md_to_html(reason)}</li>"
        )
    for f in b["opinion_shifts"]:
        shift_items.append(
            f"<li><strong>Tur {e(str(f['round']))} · {e(f['speaker'])} "
            f"({e(label_inline_codes(f['topic']))}):</strong> "
            f"<em>{e(f['previous'])}</em> → <strong>{e(f['current'])}</strong> "
            f"<span class='meta'>({e(f['reason'])})</span></li>"
        )
    shifts_html = f"<ul>{''.join(shift_items)}</ul>" if shift_items else '<p class="muted">Bu bölümde kayıt yok.</p>'

    warn_items = "".join(f"<li>{e(w)}</li>" for w in t["sample_meta_warnings"])
    warn_html = (
        f"<details><summary>Örnek takip uyarılarını göster ({len(t['sample_meta_warnings'])} / {t['meta_warning_count']})</summary>"
        f"<ul>{warn_items}</ul></details>"
        if warn_items
        else ""
    )

    return f"""<!DOCTYPE html>
<html lang="tr">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>AI-Boardroom · Okunabilir Oturum Raporu</title>
<style>
  :root {{ --bg:#f6f7fb; --card:#ffffff; --ink:#1d2433; --muted:#5b657a; --line:#e3e7f0; --accent:#2f4fd8; --ok:#2b8a3e; --warn:#c92a2a; --info:#1971c2; --q:#6741d9; }}
  * {{ box-sizing:border-box; }}
  body {{ margin:0; font-family:"Segoe UI",system-ui,-apple-system,sans-serif; background:var(--bg); color:var(--ink); line-height:1.65; }}
  .wrap {{ max-width:980px; margin:28px auto 64px; padding:0 18px; }}
  .hero {{ background:var(--card); border:1px solid var(--line); border-radius:14px; padding:24px 26px; margin-bottom:18px; }}
  .hero-top {{ display:flex; align-items:flex-start; justify-content:space-between; gap:16px; flex-wrap:wrap; }}
  h1 {{ margin:0 0 6px; font-size:1.55rem; }}
  h2 {{ margin:0 0 14px; font-size:1.22rem; border-bottom:1px solid var(--line); padding-bottom:8px; }}
  h3 {{ margin:18px 0 8px; font-size:1.05rem; color:var(--accent); }}
  h4 {{ margin:14px 0 6px; font-size:0.98rem; }}
  .print-btn {{ background:var(--accent); color:#fff; border:none; border-radius:8px; padding:8px 14px; font-size:0.88rem; font-weight:600; cursor:pointer; }}
  .print-btn:hover {{ opacity:0.92; }}
  .note {{ background:#edf2ff; border-left:4px solid var(--accent); padding:10px 14px; border-radius:8px; font-size:0.93rem; margin:14px 0 16px; }}
  .stats {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(168px,1fr)); gap:12px; margin:16px 0; }}
  .stat {{ background:var(--bg); border:1px solid var(--line); border-radius:10px; padding:12px 14px; }}
  .stat .num {{ font-size:1.35rem; font-weight:700; display:block; }}
  .stat .lbl {{ font-size:0.84rem; color:var(--muted); }}
  nav {{ display:flex; flex-wrap:wrap; gap:8px; margin-top:12px; }}
  nav a {{ text-decoration:none; font-size:0.88rem; color:var(--accent); background:#edf2ff; padding:5px 11px; border-radius:999px; }}
  section {{ background:var(--card); border:1px solid var(--line); border-radius:14px; padding:22px 26px; margin-bottom:18px; }}
  .callout {{ background:#fff9db; border-left:4px solid #e67700; padding:10px 14px; border-radius:8px; margin:10px 0; }}
  .badge {{ display:inline-block; font-size:0.8rem; font-weight:600; padding:2px 8px; border-radius:6px; margin-right:4px; }}
  .badge.ok {{ background:#ebfbee; color:var(--ok); }}
  .badge.warn {{ background:#fff5f5; color:var(--warn); }}
  .badge.review {{ background:#fff9db; color:#b35c00; }}
  .badge.info {{ background:#e7f5ff; color:var(--info); }}
  .badge.q {{ background:#f3f0ff; color:var(--q); }}
  .pill {{ display:inline-block; font-size:0.78rem; padding:2px 8px; border-radius:999px; background:#edf2ff; color:var(--accent); white-space:nowrap; }}
  .card-item {{ border:1px solid var(--line); border-radius:10px; padding:12px 15px; margin-bottom:12px; background:#fcfcfd; }}
  .sub-item {{ margin-top:8px; padding:8px 12px; border-radius:8px; font-size:0.93rem; background:#f8f9fa; }}
  .warn-item {{ background:#fff5f5; border-left:3px solid var(--warn); }}
  .review-item {{ background:#fff9db; border-left:3px solid #e67700; }}
  table {{ width:100%; border-collapse:collapse; margin-top:8px; font-size:0.93rem; }}
  th, td {{ border:1px solid var(--line); padding:9px 11px; text-align:left; vertical-align:top; }}
  th {{ background:#f1f3f9; font-weight:600; }}
  code {{ background:#f1f3f5; padding:1px 5px; border-radius:4px; font-size:0.88em; }}
  .meta, .muted {{ color:var(--muted); font-size:0.9rem; }}
  details {{ margin-top:10px; background:var(--bg); border:1px solid var(--line); border-radius:8px; padding:10px 14px; }}
  summary {{ cursor:pointer; font-weight:600; }}
  ul {{ padding-left:20px; margin:6px 0; }}
  li {{ margin-bottom:5px; }}
  @media print {{ body {{ background:#fff; }} nav, .print-btn {{ display:none; }} section, .hero {{ break-inside:avoid; border:none; padding:10px 0; }} }}
</style>
</head>
<body>
<div class="wrap">
  <div class="hero">
    <div class="hero-top">
      <div>
        <h1>Okunabilir Oturum Raporu</h1>
        <div class="meta">AI-Boardroom · Tarih: {e(b['date'] or '—')} · Durum: <strong>{e(b['status_label'])}</strong></div>
      </div>
      <button type="button" class="print-btn" onclick="window.print()">Yazdır / PDF</button>
    </div>
    <div class="note"><strong>Okuma görünümü:</strong> Bu sayfa oturumdaki karar, itiraz, soru ve uygulama planı kayıtlarını içeriğini değiştirmeden okunabilir düzende sunar. Uygulama öncesinde insan incelemesi gereklidir.</div>
    <div class="stats">
      <div class="stat"><span class="num">{c['agreed']}</span><span class="lbl">Uzlaşılan Karar</span></div>
      <div class="stat"><span class="num">{c['disputed']}</span><span class="lbl">İtiraz / Görüş Ayrılığı</span></div>
      {f'<div class="stat"><span class="num">{c["review_required"]}</span><span class="lbl">Yeniden İnceleme</span></div>' if c['review_required'] else ''}
      <div class="stat"><span class="num">{c['missing_support']}</span><span class="lbl">Onay Kaydı Eksik</span></div>
      <div class="stat"><span class="num">{len(b['questions'])}</span><span class="lbl">Kurul / Kullanıcı Sorusu</span></div>
      <div class="stat"><span class="num">${t['known_cost_usd']:.4f}</span><span class="lbl">{t['api_calls']} Çağrı · {t['api_errors']} Hata</span></div>
    </div>
    <div class="meta"><strong>Kurul Üyeleri:</strong> {e(', '.join(b['participants']) or 'Kayıt yok')} · <strong>Özeti Hazırlayan:</strong> {e(b['summary_model'])}</div>
    <nav>
      <a href="#konu">Konu</a>
      <a href="#plan">Uygulanabilir Plan</a>
      <a href="#kararlar">Kararlar &amp; İtirazlar</a>
      <a href="#sorular">Sorular ({len(b['questions'])})</a>
      <a href="#degisim">Fikir Değişiklikleri</a>
      <a href="#teknik">Teknik &amp; Maliyet</a>
      <a href="#anahtar">Kod Anahtarı</a>
    </nav>
  </div>

  <section id="konu">
    <h2>1. Oturum Konusu</h2>
    <pre style="white-space:pre-wrap;font-family:inherit;margin:0;">{e(b['topic'] or 'Kayıt yok.')}</pre>
  </section>

  <section id="plan">
    <h2>2. Uygulanabilir Plan</h2>
    {plan_html}
  </section>

  <section id="kararlar">
    <h2>3. Kararlar ve Görüş Ayrılıkları</h2>
    <h3>A) Üzerinde Uzlaşılan Kararlar</h3>
    {agreed_html}
    <h3>B) Görüş Ayrılığı ve Açık İtirazlar</h3>
    {disputed_html}
    {review_html}
    {user_obj_html}
    <h3>C) Onay Kaydı Eksik Kalan Öneriler</h3>
    {missing_html}
  </section>

  <section id="sorular">
    <h2>4. Sorular ve Yanıtlar</h2>
    {questions_html}
  </section>

  <section id="degisim">
    <h2>5. Fikir Değişiklikleri ve Öneri Güncellemeleri</h2>
    {shifts_html}
  </section>

  <section id="teknik">
    <h2>6. Teknik Notlar ve Maliyet Özeti</h2>
    <ul>
      <li>Toplam API çağrısı: <strong>{t['api_calls']}</strong> · Hata: <strong>{t['api_errors']}</strong> · Uzunluk sınırında kesilen: <strong>{t['truncated']}</strong></li>
      <li>Bilinen toplam maliyet: <strong>${t['known_cost_usd']:.4f}</strong> (maliyeti bildirilmeyen: {t['unknown_cost_calls']})</li>
      {chair_notice_html}
      <li>META takip uyarısı sayısı: <strong>{t['meta_warning_count']}</strong></li>
    </ul>
    {warn_html}
  </section>

  <section id="anahtar">
    <h2>7. Kod Anahtarı (Rapor Terimleri)</h2>
    <table>
      <thead><tr><th>Kod</th><th>Türkçe Karşılığı</th><th>Açıklama</th></tr></thead>
      <tbody>
        <tr><td><code>D#</code></td><td><strong>Öneri / Karar</strong></td><td>Kurul üyelerinin kayda geçirdiği karar maddesi</td></tr>
        <tr><td><code>Q#</code></td><td><strong>Soru</strong></td><td>Üyeler arası veya kullanıcı sorusu</td></tr>
        <tr><td><code>O#</code></td><td><strong>Resmi İtiraz</strong></td><td>Mevcut bir öneriye konulan gerekçeli itiraz</td></tr>
        <tr><td><code>M#</code></td><td><strong>Konuşma Kaydı</strong></td><td>Müzakere konuşma sırası</td></tr>
        <tr><td><code>U#</code></td><td><strong>Kullanıcı İtirazı</strong></td><td>Oturum sırasında kullanıcının girdiği itiraz</td></tr>
        <tr><td><code>N#</code></td><td><strong>Kullanıcı Notu</strong></td><td>Kullanıcının ek yönlendirmesi</td></tr>
        <tr><td><code>E#</code></td><td><strong>Ek Tur Görevi</strong></td><td>Ek açılan turun odak talimatı</td></tr>
        <tr><td><code>K#</code></td><td><strong>Beklenti Maddesi</strong></td><td>Konu metnindeki numaralı beklenti</td></tr>
        <tr><td><code>I#</code></td><td><strong>Açık Konu</strong></td><td>Açıklığa kavuşturulması gereken nokta</td></tr>
      </tbody>
    </table>
  </section>
</div>
</body>
</html>
"""


def load_session_state(session_path: Path) -> dict[str, Any] | None:
    """Oturum klasöründeki transcript.json dosyasını okur; yoksa None döner."""
    transcript_file = Path(session_path) / "transcript.json"
    if not transcript_file.is_file():
        return None
    try:
        data = json.loads(transcript_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return sanitize_state_for_export(data, secrets=local_agent_secrets(session_path)) if isinstance(data, dict) else None


def write_readable_html(session_path: Path, state: dict[str, Any]) -> Path:
    """okunabilir_rapor.html dosyasını oturum klasörüne güvenli biçimde yazar."""
    out_path = Path(session_path) / "okunabilir_rapor.html"
    atomic_write(out_path, build_readable_html(state))
    return out_path
