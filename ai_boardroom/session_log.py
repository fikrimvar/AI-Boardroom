import json
import hashlib
import os
import stat
import re
from dataclasses import dataclass
from html import escape
from textwrap import shorten
from uuid import uuid4
from datetime import datetime, timezone
from pathlib import Path

from .config import SESSIONS_DIR
from .plan_options import CODE_POLICIES, OUTPUT_LIMITS, PLAN_DETAILS, PROJECT_SCALES, normalize_plan_options, resolve_plan_detail
from .storage import atomic_write

PLAN_SECTION_TITLE = "Nihai öneri ve uygulanabilir sonraki adımlar"
PLAN_BODY_HEADING = "### Modelin önerisi — insan incelemesi gerekli"
PLAN_REVIEW_HEADING = "## Plan kontrol notları"


class SessionLockError(RuntimeError):
    pass


class SessionLock:
    """Persistent lock file with an OS-owned exclusive lock, released on process exit."""

    def __init__(self, session_path, *, filename="session.lock", update_metadata=True):
        directory = Path(session_path)
        self.path = directory / filename
        if not update_metadata and not self.path.exists() and not self.path.is_symlink():
            # Legacy source directories did not have lock files. Keep the
            # original directory intact while serializing its resume/revision.
            digest = hashlib.sha256(directory.name.encode("utf-8")).hexdigest()
            self.path = directory.parent / f".{digest}.session.lock"
        self._stream = None
        self.update_metadata = update_metadata

    def acquire(self):
        if self._stream is not None:
            raise SessionLockError("Oturum kilidi zaten alındı.")
        try:
            if self.path.is_symlink() or (self.path.exists() and
                    getattr(self.path.lstat(), "st_file_attributes", 0) &
                    getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)):
                raise SessionLockError("Oturum kilidi geçersiz.")
            stream = self.path.open("a+b")
        except OSError:
            raise SessionLockError("Oturum kilit dosyası açılamadı.") from None
        try:
            if os.name == "nt":
                import msvcrt
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            stream.seek(0, os.SEEK_END)
            if self.update_metadata or stream.tell() == 0:
                stream.seek(0)
                stream.truncate()
                stream.write(json.dumps({"pid": os.getpid(), "timestamp": datetime.now(timezone.utc).isoformat()}).encode("utf-8"))
                stream.flush()
        except OSError:
            stream.close()
            raise SessionLockError("Oturum başka bir işlem tarafından kilitlendi.") from None
        self._stream = stream
        return self

    def release(self):
        stream, self._stream = self._stream, None
        if stream is not None:
            stream.close()

    def __enter__(self):
        return self.acquire()

    def __exit__(self, *exc):
        self.release()


def sanitize_state_for_export(state, *, secrets=()):
    """Return a detached public value without transport credentials or local identities."""
    private_fields = {
        "threadid", "conversationid", "clisessionid", "agentsessionid", "agentsessions",
        "localagentsessions", "apikey", "apikeys", "paidapikeys", "authorization",
        "accesstoken", "refreshtoken", "token", "secret", "password",
    }
    secret_values = {value for value in secrets if isinstance(value, str) and len(value) >= 4}

    def collect(value):
        if isinstance(value, dict):
            for key, item in value.items():
                if re.sub(r"[^a-z0-9]", "", str(key).lower()) in private_fields:
                    if isinstance(item, str) and len(item) >= 4:
                        secret_values.add(item)
                    elif isinstance(item, dict):
                        secret_values.update(v for v in item.values() if isinstance(v, str) and len(v) >= 4)
                else:
                    collect(item)
        elif isinstance(value, (list, tuple)):
            for item in value:
                collect(item)

    collect(state)

    def clean(value):
        if isinstance(value, dict):
            return {clean(key): clean(item) for key, item in value.items()
                    if re.sub(r"[^a-z0-9]", "", str(key).lower()) not in private_fields}
        if isinstance(value, (list, tuple)):
            return [clean(item) for item in value]
        if isinstance(value, str):
            for secret in sorted(secret_values, key=len, reverse=True):
                value = value.replace(secret, "[gizli]")
            value = re.sub(r"(?i)(?:[a-z]:[\\/]+users[\\/]+|/home/|/Users/)[^\s\"'<>|]+",
                           "[kişisel yol]", value)
            value = re.sub(r"(?i)\b(?:sk-(?:or-v1-)?|AIza)[A-Za-z0-9_-]{12,}\b", "[gizli]", value)
            value = re.sub(r"(?i)(\b(?:thread_id|conversation_id|api_key|authorization)[\"']?\s*[:=]\s*)(?:Bearer\s+)?[\"']?[^\s,;\"']+[\"']?",
                           r"\1[gizli]", value)
        return value

    return clean(state)


def local_agent_secrets(session_path):
    """Known raw IDs are redacted even if an agent echoes one in free text."""
    if session_path is None:
        return ()
    path = Path(session_path) / "agent_sessions.local.json"
    try:
        if path.is_symlink() or not path.is_file():
            return ()
        records = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(records, dict):
            return ()
        return tuple(record[key] for record in records.values() if isinstance(record, dict)
                     for key in ("thread_id", "conversation_id") if isinstance(record.get(key), str))
    except (OSError, ValueError):
        return ()


def extract_application_task(summary):
    """Return only the moderator's task from the saved summary envelope."""
    _, section, remainder = summary.partition(f"\n## {PLAN_SECTION_TITLE}\n")
    _, heading, body = remainder.partition(f"\n{PLAN_BODY_HEADING}\n")
    if not section or not heading:
        return ""
    lines = body.strip().splitlines()
    if lines and lines[0].strip("#*_ ").casefold() == PLAN_SECTION_TITLE.casefold():
        lines.pop(0)
    return "\n".join(lines).strip()


def extract_plan_review(summary):
    evidence = summary.partition(f"\n## {PLAN_SECTION_TITLE}\n")[0]
    return evidence.partition(f"\n{PLAN_REVIEW_HEADING}\n")[2].strip()


SESSION_STATUS_LABELS = {
    "running": "Sürüyor", "paused": "Tur sonunda bekliyor", "round_incomplete": "Eksik · Yanıt bekliyor",
    "awaiting_plan": "Plan veya ek tur seçimi bekleniyor",
    "awaiting_external_chair": "Harici başkan yanıtı bekleniyor",
    "awaiting_external_participant": "Harici katılımcı yanıtı bekleniyor",
    "summarizing": "Plan hazırlanıyor", "completed": "Tamamlandı", "stopped": "Eksik · Durduruldu",
    "failed": "Eksik · Hata oluştu", "summary_failed": "Eksik · Plan oluşturulamadı",
    "review_required": "Eksik · İnsan incelemesi gerekli", "save_failed": "Eksik · Kayıt hatası",
    "legacy": "Eski kayıt",
}


def session_status_label(status):
    return SESSION_STATUS_LABELS.get(status, "Durum bilinmiyor")


def external_chair_notice(state):
    chair = state.get("chair") or {}
    if not isinstance(chair, dict) or chair.get("kind") not in ("external", "cli_agent"):
        return ""
    agent_name = chair.get("agent")
    agent = agent_name.capitalize() if agent_name in ("codex", "antigravity") else "Bilinmiyor"
    label = "CLI ajan başkan" if chair.get("kind") == "cli_agent" else "Harici başkan"
    identity = " · ".join(str(chair[key]) for key in ("model", "reasoning_effort") if chair.get(key))
    if identity:
        agent += " · " + identity
    return (f"{label} (bildirilen kaynak: {agent}). Başkan için AI-Boardroom API çağrısı yapılmaz. "
            "Harici abonelik tüketimi ve maliyeti API sayaçlarına dahil değildir."
            + (" CLI abonelik kullanımı API maliyetine dahil değildir." if chair.get("kind") == "cli_agent" else ""))


def external_participants_notice(state):
    participants = [p for p in (state.get("participants") or [])
                    if isinstance(p, dict) and p.get("kind") in ("external", "cli_agent")]
    if not participants:
        return ""
    agents = []
    for p in participants:
        agent_name = p.get("agent")
        label = agent_name.capitalize() if agent_name in ("codex", "antigravity") else "Bilinmiyor"
        if p.get("kind") == "cli_agent":
            label += " (CLI ajan)"
        if label not in agents:
            agents.append(label)
    return (f"Harici katılımcılar (bildirilen kaynak: {', '.join(agents)}). "
            "Harici katılımcılar için AI-Boardroom API çağrısı yapılmaz. "
            "Harici abonelik tüketimi ve maliyeti API sayaçlarına dahil değildir."
            + (" CLI abonelik kullanımı API maliyetine dahil değildir."
               if any(p.get("kind") == "cli_agent" for p in participants) else ""))


def new_session_dir(project_text, sessions_dir=None):
    project_text = sanitize_state_for_export(project_text)
    safe_title = "".join(c if c.isalnum() else "_" for c in project_text[:30]).strip("_")
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    dir_name = f"{timestamp}_{safe_title}_{uuid4().hex[:8]}"
    root = SESSIONS_DIR if sessions_dir is None else sessions_dir
    session_path = root / dir_name
    session_path.mkdir(parents=True, exist_ok=True)
    return session_path


def save_transcript_json(session_path, project, transcript, **state):
    data = {
        "project": project,
        "timestamp": datetime.now().isoformat(),
        "transcript": transcript
    }
    data.update(state)
    atomic_write(session_path / "transcript.json", json.dumps(
        sanitize_state_for_export(data, secrets=local_agent_secrets(session_path)), ensure_ascii=False, indent=4))


def build_user_objection_report(objections):
    lines = ["### Kullanıcı itirazları", ""]
    for objection in objections:
        status = "Yanıt kaydedildi · insan incelemesi gerekli" if objection["replies"] else "Yanıt bekliyor"
        lines.append(f"- {objection['id']} ({objection['message_id']}, Tur {objection['round']}): "
                     f"{objection['text']} — **{status}**")
        for reply in objection["replies"]:
            lines.append(f"  - {reply['message_id']}, Tur {reply['round']}, {reply['speaker']}: {reply['text']}")
    return "\n".join(lines)


def cancellation_details(decision):
    actor = decision.get("cancelled_by")
    reason = (decision.get("cancellation") or "").partition("|")[2].strip()
    return " · ".join(part for part in (f"İptal eden {actor}" if actor else "", reason) if part)


def question_answers(question):
    """Read all recorded answers, falling back to the original single-answer schema."""
    if "answers" in question:
        return question["answers"]
    if answer := question.get("answer"):
        return [{"speaker": question.get("answered_by"), "round": question.get("answered_round"),
                 "text": answer}]
    return []


def _order_summary_for_report(summary_text):
    """Put the actionable plan before negotiation evidence in exported Markdown."""
    evidence_part, marker, plan_part = summary_text.partition(f"\n## {PLAN_SECTION_TITLE}\n")
    if not marker:
        return summary_text
    evidence_body, review_marker, review_body = evidence_part.partition(f"\n{PLAN_REVIEW_HEADING}\n")
    sections = [f"## {PLAN_SECTION_TITLE}\n\n{plan_part.strip()}"]
    if review_marker and review_body.strip():
        sections.append(f"{PLAN_REVIEW_HEADING}\n\n{review_body.strip()}")
    if evidence_body.strip():
        sections.extend(["---", evidence_body.strip()])
    return "\n\n".join(sections)


def build_summary_report(project, transcript, summary_text, summary_source_label="Bilinmiyor", session_status="completed", state=None):
    """Ozet (kim cikardi) + tur tur tartisma dokumu tek bir Markdown metninde."""
    project, transcript, summary_text, summary_source_label, state = sanitize_state_for_export(
        [project, transcript, summary_text, summary_source_label, state])
    date = (state or {}).get("timestamp") or datetime.now().isoformat()
    last_error = (state or {}).get("last_error")
    option_lines = []
    if saved_options := (state or {}).get("discussion_options"):
        options = normalize_plan_options(saved_options)
        option_lines = [f"**Proje ölçeği:** {PROJECT_SCALES[options['scale']]}",
                        f"**Kod örneği:** {CODE_POLICIES[options['code']]}"]
        if "detail" in saved_options:
            detail = PLAN_DETAILS[resolve_plan_detail(options)]
            if options["detail"] == "auto":
                detail = f"Otomatik · {detail}"
            option_lines.append(f"**Plan ayrıntısı:** {detail}")
        if options["output_limit"]:
            option_lines.append(f"**Seçili yanıt tavanı:** {OUTPUT_LIMITS[options['output_limit']]}")
    if format_note := (state or {}).get("plan_format_note"):
        option_lines.append(f"**Plan biçimi:** {format_note}")
    lines = [
        "# Özet ve Plan" if session_status == "completed" else "# Oturum Kaydı — Eksik / İşlem Sürüyor",
        "",
        f"**Konu:** {project}",
        *option_lines,
        f"**Ozeti cikaran:** {summary_source_label}",
        f"**Oturum durumu:** {session_status_label(session_status)}",
        "**İnsan incelemesi gereklidir.**",
        f"**Tarih:** {str(date)[:16].replace('T', ' ')}",
        *([f"**Son hata:** {last_error}"] if last_error and session_status != "completed" else []),
        "",
        "---",
        "",
        _order_summary_for_report(summary_text),
        "",
        "---",
        "",
    ]
    if state:
        if state.get("resumed_from"):
            lines.extend([f"**Devam edilen oturum:** {state['resumed_from']}", ""])
        handoffs = state.get("model_handoffs", [])
        if handoffs:
            lines.extend(["## Kullanıcı seçimiyle model devirleri", ""])
            for item in handoffs:
                old, new = item["from"], item["to"]
                lines.append(f"- Tur {item['round']} · {item['speaker']} · "
                             f"{old['provider']} / {old['actual_model']} → {new['provider']} / {new['actual_model']} "
                             f"({item['message_id']}).")
            lines.append("")
        failures = state.get("round_failures", [])
        if failures:
            lines.extend(["## Turda eksik kalan yanıtlar ve yeniden denemeler", ""])
            for failure in failures:
                outcome = (f"Yanıt: {failure['recovered_by']}" if failure["recovered_by"] else "Yanıt eksik")
                target = f" · Devir adayı: {failure['handoff_target']}" if failure.get("handoff_target") else ""
                lines.append(f"- Tur {failure['round']} · {failure['speaker']} / {failure['model']} · "
                             f"{outcome}{target}. {failure['reason']}")
            lines.append("")
        if session_status != "completed" and state.get("user_objections"):
            lines.extend([build_user_objection_report(state["user_objections"]), "", "---", ""])
        lines.extend([build_routing_report(state), "", "---", ""])
    lines.append(build_discussion_report(transcript, state))
    return "\n".join(lines)


def build_discussion_report(transcript, state=None, *, include_trace=True):
    transcript, state = sanitize_state_for_export([transcript, state])
    lines = ["## Tur Tur Tartisma" if include_trace else "## Tur Tur Tartışma", ""]

    grouped = {}
    order = []
    for entry in transcript:
        key = entry.get("round") or 0
        if key not in grouped:
            grouped[key] = []
            order.append(key)
        grouped[key].append(entry)

    extensions = {item["round"]: item for item in (state or {}).get("round_extensions", [])}
    for key in sorted(set(order) | extensions.keys(), key=lambda k: (k == 0, k)):
        extension = extensions.get(key)
        title = "Ek Notlar" if key == 0 else f"Tur {key}"
        if extension:
            title += " · Odaklı ek değerlendirme" if extension["kind"] == "focused" else " · Tam kurul ek turu"
        lines.append(f"### {title}")
        lines.append("")
        if extension:
            lines.extend([f"**Seçilen roller:** {', '.join(extension['participants'])}", ""])
            if extension["instruction"]:
                lines.extend([f"**Kullanıcı isteği:** {extension['instruction']}", ""])
        for entry in grouped.get(key, []):
            if entry.get("participant_kind") in ("external", "cli_agent"):
                ext_bits = [part for part in (entry.get("agent"), entry.get("model"), entry.get("reasoning_effort")) if part]
                model_txt = f" — {' · '.join(ext_bits)}" if ext_bits else " — Harici ajan"
            else:
                model_txt = f" — {entry['model']}" if entry.get("model") else ""
            references = " · ".join(entry[key] for key in ("message_id", "user_question_id", "user_objection_id")
                                    if include_trace and entry.get(key))
            reference_text = f" [{references}]" if references else ""
            lines.append(f"**{entry['speaker']}{model_txt}{reference_text}:**")
            lines.append("")
            if include_trace and entry.get("provider"):
                lines.append(f"API: {entry['provider']} | Yanıtlayan model: {entry.get('model', 'bilinmiyor')}")
                if entry.get("requested_model"):
                    lines.append(f"İstenen: {entry.get('requested_provider', entry['provider'])} / {entry['requested_model']}")
                if entry.get("fallback_used"):
                    lines.append("**Yedek model kullanıldı; ajan rolü korundu.**")
                if entry.get("model_handoff"):
                    item = entry["model_handoff"]
                    lines.append(f"**Kullanıcı seçimiyle model devri: {item['from']['actual_model']} → "
                                 f"{item['to']['actual_model']}.**")
                lines.append("")
            elif include_trace and entry.get("participant_kind") in ("external", "cli_agent"):
                src_labels = {"reported": "bildirilen", "declared": "tanımlanan"}
                agent_label = entry.get("agent") or "bilinmiyor"
                model_val = entry.get("model") or "bildirilmedi"
                model_src = src_labels.get(entry.get("model_source"), "")
                model_part = f"{model_val} ({model_src})" if model_src else model_val
                label = "CLI ajan" if entry.get("participant_kind") == "cli_agent" else "Harici ajan"
                parts = [f"{label}: {agent_label}", f"Model: {model_part}"]
                if entry.get("reasoning_effort"):
                    effort_src = src_labels.get(entry.get("reasoning_effort_source"), "")
                    effort_part = f"{entry['reasoning_effort']} ({effort_src})" if effort_src else entry["reasoning_effort"]
                    parts.append(f"Düşünme seviyesi: {effort_part}")
                lines.append(" | ".join(parts))
                lines.append("")
            lines.append(entry["text"])
            lines.append("")

    return "\n".join(lines)


def save_summary_md(session_path, project, transcript, summary, summary_source_label="Bilinmiyor", state=None):
    content = build_summary_report(project, transcript, summary, summary_source_label, state=state)
    atomic_write(session_path / "ozet.md", content)


def save_incomplete_report(session_path, project, transcript, state):
    text = "Nihai karar raporu oluşturulmadı. Bu dosya tamamlanan konuşmaları ve deneme geçmişini koruyan eksik oturum raporudur."
    content = build_summary_report(project, transcript, text, "Nihai özet yok",
                                  session_status=state.get("status", "failed"), state=state)
    atomic_write(session_path / "oturum_raporu.md", content)


def build_routing_report(state):
    state = sanitize_state_for_export(state)
    calls = state.get("api_calls", [])
    events = state.get("routing_events", [])
    mode = {"free": "Ücretsiz", "paid": "Ücretli / diğer", "legacy": "Eski kayıt"}.get(state.get("usage_mode", "legacy"), "Bilinmiyor")
    known = [c["cost"] for c in calls if isinstance(c.get("cost"), (int, float))]
    unknown = len(calls) - len(known)
    lines = ["## API kullanımı ve model değişimleri", "", f"Kullanım katmanı: {mode}",
             f"Uygulama denemesi: {sum(e.get('event') == 'attempt' for e in events) if events else 'eski kayıtta bilinmiyor'} | Yanıt kaydı: {len(calls)} | Hata kaydı: {len(state.get('api_errors', []))}",
             f"Bilinen maliyet toplamı: ${sum(known):.8f} | Maliyeti bildirilmeyen çağrı: {unknown}",
             "Bilinmeyen maliyet sıfır kabul edilmez. Kullanım bilgisi dönmeyen hatalı/yanıtsız denemelerin maliyeti doğrulanamaz. Uygulama sayacı sağlayıcının günlük kota sayacı değildir.", ""]
    if notice := external_chair_notice(state):
        lines.extend([notice, ""])
    if p_notice := external_participants_notice(state):
        lines.extend([p_notice, ""])
    if state.get("agent_calls"):
        lines.extend(["### Ajan aboneliği kullanımı", "API maliyetine dahil değildir.", ""])
        for call in state["agent_calls"]:
            lines.append("- " + " | ".join(str(call.get(key) or "—") for key in
                         ("kind", "speaker", "agent", "purpose", "model", "reasoning_effort",
                          "role_session_ref", "status", "error_code")))
    quota = state.get("free_quota")
    if quota:
        lines.append(f"Başlangıç günlük kota sorgusu: {quota.get('used', '?')}/{quota.get('limit', '?')}; kalan {quota.get('remaining', '?')} (sorgu anındaki değer).")
    for role, identity in state.get("role_models", {}).items():
        lines.append(f"- Sabit rol: {role} → {identity['provider']} / {identity['actual_model']}")
    for call in calls:
        original = call.get("original_requested_model", call.get("requested_model", "?"))
        reasoning = call.get("reasoning_tokens")
        reasoning_detail = f" | Düşünme tokenı: {reasoning}" if reasoning is not None else ""
        ceiling = f" | Çıkış tavanı: {call['output_token_limit']}" if call.get("output_token_limit") else ""
        lines.append(f"- İstenen: {original} → Yanıtlayan: {call.get('provider', '?')} / {call.get('actual_model', '?')}"
                     f" | Giriş/çıkış token: {call.get('prompt_tokens', '?')}/{call.get('completion_tokens', '?')}"
                     f"{ceiling}{reasoning_detail} | Bitiş: {call.get('finish_reason') or '—'}"
                     f" | Maliyet: {call.get('cost') if call.get('cost') is not None else 'bildirilmedi'}")
    labels = {"plan": "Model sırası", "failure": "Hata", "retry": "Yeniden deneme", "fallback": "Yedek modele geçiş",
              "wait": "Bekleme", "skipped": "Atlandı", "attempt": "İstek", "success": "Yanıt alındı"}
    for event in events:
        if event.get("event") == "plan":
            lines.append("- Bu adımın model sırası: " + " → ".join(item["model"] for item in event.get("candidates", [])))
        lines.append(f"- {event.get('time', '')} | {labels.get(event.get('event'), event.get('event', '?'))}"
                     f" | {event.get('purpose', '')} | {event.get('provider', '')} / {event.get('model', '')}"
                     f" | HTTP: {event.get('http_status', '—')} | Neden: {event.get('reason', '—')}"
                     + (f" | Önceki deneme: {event['previous_purpose']} / {event['previous_reason']}"
                        if event.get("previous_reason") else "")
                     + f" | Sınır kaynağı: {event.get('limit_source') or '—'}"
                     f" | Yanıt ayrıntısı: {event.get('response_detail') or '—'} | Bekleme: {event.get('seconds', '—')} sn")
    return "\n".join(lines)


def build_api_html(state):
    state = sanitize_state_for_export(state)
    from html import escape
    def safe(value):
        return escape(str(value))
    calls = state.get("api_calls", [])
    known = [c["cost"] for c in calls if isinstance(c.get("cost"), (float, int))]
    mode = {"free": "Ücretsiz", "paid": "Ücretli / diğer"}.get(state.get("usage_mode"), "Eski kayıt")
    header = (f"<h2>API Kullanımı</h2><p>Katman: {safe(mode)} | "
              f"Yanıt kaydı: {len(calls)} | Bilinen maliyet: ${sum(known):.8f} | "
              f"Maliyeti bildirilmeyen: {len(calls) - len(known)}</p>"
              f"<p>Uygulama denemesi: {sum(e.get('event') == 'attempt' for e in state.get('routing_events', []))} | Hata kaydı: {len(state.get('api_errors', []))}</p>"
              "<p>Bilinmeyen maliyet sıfır sayılmaz. Kullanım bilgisi dönmeyen hatalı/yanıtsız denemelerin maliyeti doğrulanamaz. Maliyetler API'nin bildirdiği değerlerdir; bu sayaç sağlayıcının günlük kotası değildir.</p>")
    if notice := external_chair_notice(state):
        header += f"<p>{safe(notice)}</p>"
    if p_notice := external_participants_notice(state):
        header += f"<p>{safe(p_notice)}</p>"
    quota = state.get("free_quota")
    if quota:
        header += f"<p>Başlangıç günlük kota sorgusu: {safe(quota.get('used', '?'))}/{safe(quota.get('limit', '?'))}; kalan {safe(quota.get('remaining', '?'))}. Bu değer sorgu anına aittir.</p>"
    for role, identity in state.get("role_models", {}).items():
        header += f"<p>Sabit rol: {safe(role)} → {safe(identity['provider'])} / {safe(identity['actual_model'])}</p>"
    header += ('<table border="1" cellpadding="5"><tr><th>İstenen</th><th>Yanıtlayan</th><th>API</th>'
               '<th>Giriş/çıkış token</th><th>Çıkış tavanı</th><th>Düşünme tokenı</th><th>Bitiş</th><th>Maliyet</th></tr>')
    for call in calls:
        header += "<tr>" + "".join(f"<td>{safe(value)}</td>" for value in (
            call.get("original_requested_model", call.get("requested_model", "?")), call.get("actual_model", "?"),
            call.get("provider", "?"), f"{call.get('prompt_tokens', '?')} / {call.get('completion_tokens', '?')}",
            call.get("output_token_limit") or "—",
            call["reasoning_tokens"] if call.get("reasoning_tokens") is not None else "—",
            call.get("finish_reason") or "—",
            call.get("cost") if call.get("cost") is not None else "Bildirilmiyor")) + "</tr>"
    header += "</table><h3>Bekleme, hata ve geçiş günlüğü</h3>"
    labels = {"plan": "Model sırası", "attempt": "İstek", "success": "Yanıt alındı", "failure": "Hata", "retry": "Yeniden deneme",
              "fallback": "Yedek modele geçiş", "wait": "Bekleme", "skipped": "Atlandı"}
    reasons = {"rate_limit": "Hız/kota sınırı", "daily_quota": "Günlük ortak kota dolu",
               "upstream_rate_limit": "Model sağlayıcısının ortak kapasite sınırı",
               "account_rate_limit": "Hesabın ortak hız sınırı", "primary_unavailable": "İlk model yanıt veremedi",
               "model_cooldown": "Model geçici beklemede", "provider_blocked": "Sağlayıcı kotası/erişimi kapalı",
               "session_model_failed": "Önceki rolde başarısız oldu veya atlandı. Yeni istek gönderilmedi",
               "configuration": "Anahtar veya hesap erişim sorunu", "temporary": "Geçici servis hatası",
               "model_unavailable": "Model kullanılamıyor", "empty_response": "Görünür yanıt metni yok",
               "output_limit": "Yanıt token sınırında kesildi"}
    reasons.update(response_timeout="Toplam yanıt süresi doldu", user_skip="Kullanıcı diğer modeli seçti")
    for event in state.get("routing_events", []):
        detail = {"meta_only": "Yalnızca META geldi", "empty_content": "Boş içerik",
                  "tracked_reply": "Görüş takip kayıtlarından gösterildi"}.get(event.get("response_detail"), "")
        if event.get("previous_reason"):
            previous = reasons.get(event["previous_reason"], event["previous_reason"])
            detail = " · ".join(part for part in (detail, f"Önceki deneme: {event['previous_purpose']} / {previous}") if part)
        if event.get("event") == "plan":
            header += "<p><b>Bu adımın model sırası:</b> " + safe(" → ".join(item["model"] for item in event.get("candidates", []))) + "</p>"
        header += "<p>" + safe(f"{event.get('time', '')} | {labels.get(event.get('event'), event.get('event'))} | {event.get('purpose', '')} | "
                              f"{event.get('provider', '')} / {event.get('model', '')} | {reasons.get(event.get('reason'), event.get('reason', ''))} | "
                              f"HTTP {event.get('http_status', '—')} | {detail} | {event.get('seconds', '—')} sn") + "</p>"
    if state.get("agent_calls"):
        fields = ("kind", "agent", "speaker", "purpose", "model", "reasoning_effort",
                  "role_session_ref", "status", "error_code")
        header += ("<h3>Ajan aboneliği kullanımı</h3><p>API maliyetine dahil değildir.</p>"
                   "<table border='1' cellpadding='5'><tr><th>Tür</th><th>Ajan</th><th>Rol</th>"
                   "<th>Amaç</th><th>Model</th><th>Düşünme seviyesi</th><th>Rol referansı</th>"
                   "<th>Durum</th><th>Hata</th></tr>")
        for call in state["agent_calls"]:
            header += "<tr>" + "".join(f"<td>{safe(call.get(field) or '—')}</td>" for field in fields) + "</tr>"
        header += "</table>"
    return header


def read_session_state(session_path):
    json_path = session_path / "transcript.json"
    if not json_path.is_file():
        return {}
    data = json.loads(json_path.read_text(encoding="utf-8-sig"))
    return sanitize_state_for_export(data, secrets=local_agent_secrets(session_path)) if isinstance(data, dict) else {}


def load_session_report(session_path):
    """Prefer the authoritative checkpoint; preserve legacy Markdown-only sessions."""
    md_path = session_path / "ozet.md"
    data = read_session_state(session_path)
    if "status" in data:
        report = build_summary_report(data.get("project", ""), data.get("transcript", []),
            data.get("summary") or "Nihai rapor oluşturulmadı.",
            data.get("summary_source") or "—", session_status=data["status"], state=data)
    elif md_path.exists():
        report = sanitize_state_for_export(md_path.read_text(encoding="utf-8"))
    elif data:
        report = build_summary_report(data.get("project", ""), data.get("transcript", []),
                                      "Eski kayıt; nihai durum bilgisi yok.", session_status="legacy")
    else:
        report = "Kayıt bulunamadı."
    return report, data


@dataclass
class HistoryViews:
    overview: str
    discussion: str
    technical_html: str
    task: str = ""


def _history_header(state, title, *, full_topic=False):
    topic = str(state.get("project") or "Konu kaydedilmemiş")
    topic = " ".join(topic.split()) if full_topic else shorten(topic, width=120, placeholder="…")
    details = [session_status_label(state.get("status", "legacy"))]
    if date := state.get("timestamp"):
        details.append(str(date)[:16].replace("T", " "))
    if state.get("rounds") is not None and state.get("completed_rounds") is not None:
        details.append(f"{state['completed_rounds']}/{state['rounds']} tur")
    if participants := state.get("participants"):
        details.append(", ".join(str(p["name"]) for p in participants))
    return f"# {title}\n\n**Konu:** {escape(topic)}\n\n{escape(' · '.join(details))}\n\n"


def _history_overview(state, task):
    calls = state.get("api_calls", [])
    costs = [call["cost"] for call in calls if isinstance(call.get("cost"), (float, int))]
    cost = (f"Bildirilen maliyet: ${sum(costs):.8f}".rstrip("0").rstrip(".")
            if costs else "Maliyet bilgisi kaydedilmemiş.")
    unknown = len(calls) - len(costs)
    if unknown:
        cost += f" · {unknown} çağrının maliyeti bildirilmedi."

    lines = [_history_header(state, "Özet ve Plan").rstrip(), "", cost, ""]
    if notice := external_chair_notice(state):
        lines.extend([notice, ""])
    if p_notice := external_participants_notice(state):
        lines.extend([p_notice, ""])
    lines.extend(["## Uygulama Planı", ""])
    if task:
        lines.extend(["Plan, insan incelemesine sunulmuştur.", ""])
        if notes := extract_plan_review(state.get("summary") or ""):
            lines.extend(["**Plan kontrolü**", "", notes, ""])
        lines.append(task)
    elif state.get("status") == "completed":
        lines.append("Bu kayıtta ayrı bir uygulama görevi bulunamadı.")
    else:
        lines.append("Nihai plan oluşturulmadı.")
        if reason := state.get("last_error"):
            lines.extend(["", f"**Son durum:** {escape(str(reason))}"])

    decisions = state.get("decisions", [])
    assessments = {a["id"]: a for a in state.get("assessments", [])}
    if decisions:
        lines.extend(["", "## Kararlar ve öneriler", ""])
        active, other = [], []
        for decision in decisions:
            assessment = assessments.get(decision["id"], {})
            group = other
            if decision["durum"] == "İPTAL":
                label = "İptal edildi"
            elif decision["durum"] == "YERİNİ BIRAKTI":
                label = f"Yerini öneri {decision['replaced_by'][1:]} aldı"
            elif assessment.get("review_required"):
                label = "Yeniden inceleme bekliyor"
            elif assessment.get("opponents") or assessment.get("objections"):
                label = "Görüş ayrılığı sürüyor"
            else:
                group = active
                label = "Ortak destek doğrulandı" if assessment.get("consensus") else "Aktif öneri · Ortak destek doğrulanmadı"
            group.append(f"- {escape(decision['ozet'])} — **{label}**")
        lines.extend(["### Aktif kararlar ve öneriler", "", *(active or ["Kayıt yok."]), "",
                      "### Vazgeçilen, güncellenen veya inceleme bekleyenler", "", *(other or ["Kayıt yok."])])

    questions = state.get("questions", [])
    own_questions = [q for q in questions if q["from"] == "Sen"]
    open_questions = [q for q in questions if q["from"] != "Sen" and q["status"] != "answered"]
    for title, rows in (("Sorularınız ve yanıtlar", own_questions), ("Kurulda açık kalan sorular", open_questions)):
        if rows:
            lines.extend(["", f"## {title}", ""])
            for question in rows:
                text = escape(question["text"])
                if question["status"] == "answered":
                    lines.append(f"- {text} — **Yanıtlandı.**")
                    answers = question_answers(question)
                    for answer in answers:
                        label = f"**{escape(answer['speaker'])}** — " if answer.get("speaker") else ""
                        lines.append(f"  - {label}{escape(answer['text'])}")
                    if not answers:
                        lines.append("  - Yanıt metni kaydedilmemiş.")
                else:
                    lines.append(f"- {text} — **Yanıt bekliyor.**")
    return "\n".join(lines)


def load_history_views(session_path):
    """Build reader views from the saved checkpoint without changing it."""
    state = read_session_state(session_path)
    if "status" in state:
        task = extract_application_task(state.get("summary") or "") if state["status"] == "completed" else ""
        transcript = state.get("transcript", [])
        discussion = _history_header(state, "Tartışma", full_topic=True)
        discussion += (build_discussion_report(transcript, state, include_trace=False) if transcript
                       else "Bu oturumda konuşma kaydı bulunamadı.")
        topic = escape(shorten(str(state.get("project") or "—"), width=120, placeholder="…"))
        date = escape(str(state.get("timestamp") or "—")[:16].replace("T", " "))
        technical = f"<h1>Teknik Kayıtlar</h1><p><b>Konu:</b> {topic}</p><p><b>Tarih:</b> {date}</p>"
        technical += build_tracking_html(state) + build_api_html(state)
        return HistoryViews(_history_overview(state, task), discussion, technical, task), state

    # Older Markdown documents have no structured checkpoint to reconstruct the plan from.
    path = session_path / "ozet.md"
    legacy = path.read_text(encoding="utf-8-sig") if path.is_file() else ""
    overview = (_history_header(state, "Özet ve Plan") + legacy if legacy else
                _history_header(state, "Özet ve Plan") + "Bu eski kayıtta ayrı bir uygulama planı bulunamadı.")
    discussion = _history_header(state, "Tartışma", full_topic=True)
    transcript = state.get("transcript", [])
    discussion += (build_discussion_report(transcript, state, include_trace=False) if transcript else
                   "Ayrı bir konuşma kaydı bulunamadı. Eldeki raporu Özet ve Plan görünümünde okuyabilirsiniz.")
    technical = "<h1>Teknik Kayıtlar</h1><p>Bu eski kayıtta ayrı bir teknik kayıt bulunamadı.</p>"
    return HistoryViews(overview, discussion, technical), state


def build_tracking_html(state):
    """Readable current and historical evidence without exposing raw JSON."""
    state = sanitize_state_for_export(state)
    def safe(value):
        return escape(str(value))

    def reference(value, label):
        number = str(value)[1:]
        return f"{label} {number} ({value})" if number.isdecimal() else value

    def table(headings, rows):
        header = "".join(f"<th>{safe(h)}</th>" for h in headings)
        body = "".join("<tr>" + "".join(f"<td>{safe(c)}</td>" for c in row) + "</tr>" for row in rows)
        return f'<table border="1" cellpadding="6" cellspacing="0"><tr>{header}</tr>{body}</table>' if body else "<p>Kayıt yok.</p>"

    labels = {"running": "Tartışılıyor", "paused": "Tur sonunda bekliyor", "stopped": "Durduruldu / eksik",
              "awaiting_plan": "Plan veya ek tur seçimi bekleniyor",
              "awaiting_external_chair": "Harici başkan yanıtı bekleniyor",
              "awaiting_external_participant": "Harici katılımcı yanıtı bekleniyor",
              "round_incomplete": "Tur eksik · model yeniden denenebilir",
              "failed": "Hata / eksik", "summary_failed": "Turlar tamam; rapor başarısız",
              "summarizing": "Nihai rapor hazırlanıyor", "completed": "Rapor hazır — insan incelemesi gerekli",
              "review_required": "Son müdahale değerlendirilmedi / eksik", "save_failed": "Kayıt hatası"}
    status = state.get("status", "legacy")
    result = f"<h2>Müzakere takibi</h2><p>{safe(labels.get(status, status))} — Tamamlanan tur: {safe(state.get('completed_rounds', '?'))}/{safe(state.get('rounds', '?'))}</p>"
    if state.get("round_extensions"):
        result += f"<p>Son tamamlanan tam kurul turu: {safe(state.get('last_full_round', '—'))}</p>"
        result += "<h3>Ek turlar</h3>" + table(
            ["Tur", "Tür", "Roller", "Kullanıcı isteği"],
            [(item["round"], "Odaklı ek değerlendirme" if item["kind"] == "focused" else "Tam kurul ek turu",
              ", ".join(item["participants"]), item["instruction"] or "—")
             for item in state["round_extensions"]])
    if state.get("round_failures"):
        result += "<h3>Eksik yanıtlar ve yeniden denemeler</h3>" + table(
            ["Tur", "Katılımcı", "Model", "Yanıt", "Neden"],
            [(f["round"], f["speaker"], f["model"], f["recovered_by"] or "Yanıt eksik", f["reason"])
             for f in state["round_failures"]])
    if state.get("model_handoffs"):
        result += "<h3>Kullanıcı seçimiyle model devirleri</h3>" + table(
            ["Tur", "Rol", "Önceki model", "Yeni model", "Devralma yanıtı"],
            [(item["round"], item["speaker"], item["from"]["actual_model"], item["to"]["actual_model"], item["message_id"])
             for item in state["model_handoffs"]])
    result += "<h3>Tur bazında görüşler</h3>" + table(
        ["Tur", "Katılımcı", "Model", "Konu", "Görüş", "Önceki görüş", "Değişiklik", "Gerekçe"],
        [(o["round"], o["speaker"], o.get("model") or "—", o["topic"], o["stance"], o["previous"],
          "Değişti" if o["changed"] else "—", o["reason"])
         for o in state.get("opinions", [])])
    assessments = {a["id"]: a for a in state.get("assessments", [])}
    result += "<h3>Öneriler ve ortak destek</h3>" + table(
        ["Kimlik", "Öneri", "Durum", "Ortak destek"],
        [(reference(d["id"], "Öneri"), d["ozet"], d["durum"],
          (cancellation_details(d) or "İptal") if d["durum"] == "İPTAL" else
          f"Yerini {reference(d['replaced_by'], 'Öneri')} aldı" if d.get("replaced_by") else
          "Yeniden inceleme bekliyor" if assessments.get(d["id"], {}).get("review_required") else
          "Son tam kurul turunda tüm katılımcılar destekledi" if assessments.get(d["id"], {}).get("consensus") else
          "Uzlaşı doğrulanmadı") for d in state.get("decisions", [])])
    reviews = [d for d in state.get("decisions", []) if d["durum"] == "AKTİF"
               and (d.get("pending_updates") or d.get("user_conflicts"))]
    if reviews:
        result += "<h3>Yeniden incelenecek öneriler</h3>" + table(
            ["Öneri", "Kaynak", "İnceleme nedeni"],
            [(reference(d["id"], "Öneri"), change["speaker"], "Gerekçesiz değişiklik önerisi: " + change["text"])
             for d in reviews for change in d.get("pending_updates", [])]
            + [(reference(d["id"], "Öneri"), conflict["reference"], "Kullanıcı isteğiyle olası çelişki: " + conflict["text"])
               for d in reviews for conflict in d.get("user_conflicts", [])])
    result += "<h3>Sorular ve yanıtlar</h3>" + table(
        ["Kimlik", "Soran", "Muhatap", "Soru", "Durum", "Yanıt"],
        [(reference(q["id"], "Soru"), q["from"], q["to"], q["text"],
          "Yanıtlandı" if q["status"] == "answered" else "Açık",
          " / ".join(f"{a['speaker']}: {a['text']}" if a.get("speaker") else a["text"] for a in question_answers(q)))
         for q in state.get("questions", [])])
    result += "<h3>İtirazlar</h3>" + table(
        ["Kimlik", "Öneri", "Katılımcı", "Gerekçe", "Durum", "Çözüm"],
        [(o["id"], o["decision_id"], o["speaker"], o["reason"],
          "Açık" if o["status"] == "open" else "Çözüldü", o.get("resolution", "")) for o in state.get("objections", [])])
    result += "<h3>Kullanıcı itirazları</h3>" + table(
        ["Kimlik", "Tur", "İtiraz", "Durum", "Yanıtlar"],
        [(o["id"], o["round"], o["text"],
          "İnsan incelemesi gerekli" if o["replies"] else "Yanıt bekliyor",
          " / ".join(f"{r['message_id']} · Tur {r['round']} · {r['speaker']}: {r['text']}" for r in o["replies"])
          or "—") for o in state.get("user_objections", [])])
    result += "<h3>Destek ve karşı görüş geçmişi</h3>" + table(
        ["Tur", "Öneri", "Katılımcı", "Model", "Tutum", "Gerekçe"],
        [(v["round"], v["decision_id"], v["speaker"], v.get("model") or "—",
          "Destek" if v["stance"] == "support" else "Karşı", v["reason"])
         for v in state.get("votes", [])])
    warnings = list(state.get("meta_warnings", []))
    warnings += [f"{r['speaker']} / {r['type']}: {r['value']} — eşleşmedi" for r in state.get("unresolved_references", [])]
    result += "<h3>Takip uyarıları</h3>" + ("<ul>" + "".join(f"<li>{safe(w)}</li>" for w in warnings) + "</ul>" if warnings else "<p>Uyarı yok.</p>")
    return result
