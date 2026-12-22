import re

from .plan_options import FENCED_CODE, filter_code_blocks
from .session_log import build_user_objection_report, cancellation_details, question_answers

# Persona cevabinin sonuna eklenen, kullaniciya gosterilmeyen yapilandirilmis blok.
# Bu sayede ekstra bir API cagrisi yapmadan (ayni cevabin icinde) Issue/Decision
# takibi yapabiliyoruz.
META_BLOCK_MARKER = "---META---"
META_SEPARATOR_RE = re.compile(
    r"(?m)^[ \t]*(?:#{1,6}[ \t]+)?(?:\*\*)?" + re.escape(META_BLOCK_MARKER) + r"(?:\*\*)?[ \t]*\r?$"
)
META_KEYS = {
    "ACIK": "acik", "AÇIK": "acik", "COZULDU": "cozuldu", "ÇÖZÜLDÜ": "cozuldu",
    "KARAR": "karar", "IPTAL": "iptal", "İPTAL": "iptal",
    "GUNCELLE": "guncelle", "GÜNCELLE": "guncelle",
    "YENIDEN_AC": "yeniden_ac", "YENİDEN_AÇ": "yeniden_ac",
    "SORU": "soru", "YANIT": "yanit", "GORUS": "gorus", "GÖRÜŞ": "gorus",
    "ITIRAZ": "itiraz", "İTİRAZ": "itiraz",
    "ITIRAZ_COZULDU": "itiraz_cozuldu", "İTİRAZ_ÇÖZÜLDÜ": "itiraz_cozuldu",
    "DESTEK": "destek", "KARSI": "karsi", "KARŞI": "karsi",
    "MUDAHALE_YANITI": "mudahale_yaniti", "MÜDAHALE_YANITI": "mudahale_yaniti",
}
META_LINE_RE = re.compile(r"^(" + "|".join(META_KEYS) + r")\s*[:|]\s*(.*)$", re.IGNORECASE)
QUESTION_IDS_RE = re.compile(r"#?Q\d+(?:\s*/\s*#?Q\d+)*", re.IGNORECASE)
DECISION_IDS_RE = re.compile(r"#?D\d+(?:\s*[,/]\s*#?D\d+)*", re.IGNORECASE)
META_REFERENCE_PREFIX = {"cozuldu": "I", "iptal": "D", "yanit": "Q", "itiraz": "D",
                         "itiraz_cozuldu": "O", "destek": "D", "karsi": "D", "mudahale_yaniti": "U",
                         "guncelle": "D", "yeniden_ac": "D"}
META_VALUE_PARTS = {"soru": 2, "yanit": 2, "gorus": 3, "itiraz": 2, "itiraz_cozuldu": 2,
                    "destek": 2, "karsi": 2, "mudahale_yaniti": 2, "guncelle": 3, "yeniden_ac": 3}


def context_excerpt(text, limit):
    if len(text) <= limit:
        return text
    marker = "\n[Mesajın orta bölümü kısaltıldı]\n"
    available = limit - len(marker)
    head = available // 2
    return text[:head] + marker + text[-(available - head):]


def meta_values(meta, key):
    values = meta.get(key, [])
    if isinstance(values, str):
        values = [values]
    return [v.strip() for v in values if v.strip().lower() not in ("yok", "-", "")]


def parse_meta_record(line, *, from_visible=False):
    normalized = line.strip().removeprefix("- ").replace("**", "")
    match = META_LINE_RE.match(normalized)
    if not match:
        return None
    key = META_KEYS[match[1].upper().translate(str.maketrans("ÇĞİÖŞÜ", "CGIOSU"))]
    value = match[2].strip()
    if value.casefold() in ("yok", "-"):
        return (key, value) if not from_visible else None
    count = META_VALUE_PARTS.get(key, 1)
    parts = [part.strip() for part in value.split("|", count - 1)]
    missing_update_reason = (key == "guncelle" and len(parts) >= 2 and all(parts[:2])
                             and (len(parts) == 2 or not parts[2]))
    if not missing_update_reason and (len(parts) != count or not all(parts)):
        return None
    if key == "yeniden_ac" and not re.fullmatch(r"#?[MQUE]\d+", parts[1], re.IGNORECASE):
        return None
    prefix = META_REFERENCE_PREFIX.get(key)
    if prefix and (from_visible or key in ("guncelle", "yeniden_ac")):
        reference = parts[0].partition("|")[0].rstrip() if key == "iptal" else parts[0]
        if key == "yanit":
            valid_ref = QUESTION_IDS_RE.fullmatch(reference)
        elif key in ("destek", "karsi"):
            valid_ref = DECISION_IDS_RE.fullmatch(reference)
        else:
            valid_ref = re.fullmatch(rf"#?{prefix}\d+", reference, re.IGNORECASE)
        if not valid_ref:
            return None
    return key, value


def parse_meta_block_details(response_text, code_policy="plan_only"):
    """Separate the visible reply from tracking records and expose pre-filter visibility."""
    if not response_text:
        return "", {}, "", False
    # Preserve offsets while ignoring markers and labels inside code examples.
    searchable = FENCED_CODE.sub(lambda match: re.sub(r"[^\n]", " ", match[0]), response_text)
    separator = META_SEPARATOR_RE.search(searchable)
    body_end = separator.start() if separator else len(response_text)
    body = response_text[:body_end]
    tail = ""
    meta = {}
    if separator:
        malformed = []
        offset = separator.end()
        for original, line in zip(response_text[offset:].splitlines(keepends=True),
                                  searchable[offset:].splitlines(keepends=True)):
            token = line.strip()
            if (meta or malformed) and (token == "---" or META_SEPARATOR_RE.fullmatch(token)):
                tail = response_text[offset + len(original):]
                break
            record = parse_meta_record(token)
            if record:
                key, value = record
                meta.setdefault(key, []).append(value)
            elif META_LINE_RE.match(token.removeprefix("- ").replace("**", "")):
                malformed.append(token)
            elif original.strip():
                tail = response_text[offset:]
                meta.setdefault("warnings", []).append("META bloğunun bitişi belirsiz; sonraki metin görüşte korundu.")
                break
            offset += len(original)
        if malformed:
            meta.setdefault("warnings", []).append(
                f"Okunamayan META kaydı ({len(malformed)} satır). İlk satır: {malformed[0][:250]}"
            )
    if not any(meta_values(meta, key) for key in meta if key != "warnings"):
        visible_lines, recovered = [], {}
        for original, searchable_line in zip(body.split("\n"), searchable[:body_end].split("\n")):
            record = parse_meta_record(searchable_line, from_visible=True)
            # A broken explicit block must not turn prose headings into new decisions or issues.
            if record and not (separator and record[0] in ("karar", "acik")):
                key, value = record
                recovered.setdefault(key, []).append(value)
            else:
                visible_lines.append(original)
        if recovered:
            body = "\n".join(visible_lines)
            meta.update(recovered)
            reason = "META bölümü boş veya okunamadı" if separator else "META ayırıcı yok"
            meta.setdefault("warnings", []).append(f"{reason}. Görünür yanıttaki açık takip kayıtları okundu.")
    visible = "\n\n".join(part.strip() for part in (body, tail) if part.strip())
    has_meta_section = bool(separator or any(meta_values(meta, key) for key in meta if key != "warnings"))
    return filter_code_blocks(visible, code_policy), meta, visible, has_meta_section


def parse_meta_block(response_text, code_policy="plan_only"):
    """Separate the visible reply from the tracking records."""
    visible, meta, _, _ = parse_meta_block_details(response_text, code_policy)
    return visible, meta


def answer_records(meta):
    for value in meta_values(meta, "yanit"):
        reference, _, answer = value.partition("|")
        reference = reference.strip()
        identifiers = (dict.fromkeys(token.strip().lstrip("#").upper() for token in reference.split("/"))
                       if QUESTION_IDS_RE.fullmatch(reference) else [reference])
        for identifier in identifiers:
            yield identifier, answer.strip(), value


def question_for_answer(questions, offered_user_question_ids, identifier, speaker):
    question = next((item for item in questions if item["id"] == identifier), None)
    if question and (question["to"] == speaker or (question["to"] == "Kurul" and
                     identifier in offered_user_question_ids)):
        return question
    return None


def render_tracked_reply(meta, speaker, questions, offered_user_question_ids):
    """Display the participant's own words when it returns usable records without prose."""
    paragraphs = []
    for identifier, answer, _ in answer_records(meta):
        question = question_for_answer(questions, offered_user_question_ids, identifier, speaker)
        if question and answer and (question["status"] == "open" or (question["to"] == "Kurul" and
                not any(reply.get("speaker") == speaker for reply in question_answers(question)))):
            paragraphs.append(f"{question['id']} yanıtı — {answer}")
    for value in meta_values(meta, "gorus"):
        topic, opinion, reason = [part.strip() for part in value.split("|", 2)]
        paragraphs.append(f"{topic} — {opinion}\nGerekçe: {reason}")
    paragraphs.extend(f"Öneri — {value}" for value in meta_values(meta, "karar"))
    return "\n\n".join(paragraphs)


def find_reference(records, value, field):
    token = value.split("|", 1)[0].strip().lstrip("#")
    by_id = [item for item in records if item["id"].casefold() == token.casefold()]
    if by_id:
        return by_id[0]
    exact = [item for item in records if item[field].casefold() == token.casefold()]
    return exact[0] if len(exact) == 1 else None


def model_revision(model_handoffs, speaker):
    return sum(item["speaker"] == speaker for item in model_handoffs)


def decision_assessments(personas, decisions, votes, objections, model_handoffs,
                         rounds, last_full_round, round_extensions):
    assessments = []
    names = {p["name"] for p in personas}
    revisions = {name: model_revision(model_handoffs, name) for name in names}
    evidence_round = last_full_round if round_extensions else rounds
    for decision in decisions:
        if decision["durum"] != "AKTİF":
            continue
        decision_votes = [v for v in votes if v["decision_id"] == decision["id"]
                          and v.get("model_revision", 0) == revisions.get(v["speaker"])]
        latest = {v["speaker"]: v for v in decision_votes}
        full_round_votes = {v["speaker"]: v["stance"] for v in decision_votes if v["round"] == evidence_round}
        supporters = [n for n in sorted(names) if full_round_votes.get(n) == "support"
                      and latest[n]["stance"] == "support"]
        opponents = [v for v in latest.values() if v["stance"] == "oppose"]
        open_objections = [o for o in objections if o["decision_id"] == decision["id"] and o["status"] == "open"]
        review_required = bool(decision.get("pending_updates") or decision.get("user_conflicts"))
        assessments.append({"id": decision["id"], "text": decision["ozet"], "review_required": review_required,
                            "consensus": bool(names and set(supporters) == names and not opponents
                                              and not open_objections and not review_required),
                            "supporters": supporters, "opponents": opponents, "objections": open_objections,
                            "missing_final_support": sorted(names - set(supporters))})
    return assessments


def format_open_issues(issues):
    open_issues = [i for i in issues if i["durum"] == "AÇIK"]
    if not open_issues:
        return "Şu an açık konu yok."
    return "\n".join(f"- (#{i['id']}, Tur {i['tur']}, {i['acan']}) {i['baslik']}" for i in open_issues)


def format_decisions(decisions):
    active_decisions = [d for d in decisions if d["durum"] == "AKTİF"]
    if not active_decisions:
        return "Henüz alınmış bir karar yok."
    lines = []
    for decision in active_decisions:
        source = f", {decision['message_id']}" if decision.get("message_id") else ""
        status = " — yeniden inceleme bekliyor" if decision.get("pending_updates") or decision.get("user_conflicts") else ""
        lines.append(f"- (#{decision['id']}, Tur {decision['tur']}{source}) {decision['ozet']}{status}")
    return "\n".join(lines)


def format_decision_reviews(decisions):
    lines = []
    for decision in decisions:
        if decision["durum"] != "AKTİF":
            continue
        identifier = decision["id"]
        for change in decision.get("pending_updates", []):
            lines.append(f"- {identifier} — {change['speaker']} gerekçesiz değişiklik önerdi: {change['text']}")
        for conflict in decision.get("user_conflicts", []):
            lines.append(f"- {identifier} — {conflict['reference']} ile olası çelişki ({conflict['speaker']}): {conflict['text']}")
    return "\n".join(lines)


def format_decision_updates(decisions):
    return "\n".join(f"- {d['replaces']} → {d['id']} (Tur {d['tur']}"
                     + (f", {d['message_id']}" if d.get("message_id") else "")
                     + f"): {d['update_reason']}"
                     for d in decisions if d.get("replaces"))


def build_evidence_report(assessments, issues, opinions, questions, user_objections, decisions,
                          unresolved_references, meta_warnings, round_extensions, last_full_round,
                          *, include_technical_warnings=True):
    """Consensus is computed from recorded evidence, never invented by the summary model."""
    agreed = [a for a in assessments if a["consensus"]]
    disputed = [a for a in assessments if a["opponents"] or a["objections"]]
    pending = [a for a in assessments if not (a["consensus"] or a["opponents"] or a["objections"] or a["review_required"])]
    lines = ["## Üzerinde uzlaşılan konular", ""]
    lines += [f"- {a['id']}: {a['text']} — son tam kurul turunda tüm katılımcılar açıkça destekledi."
              for a in agreed] or ["Açık destek kayıtlarıyla doğrulanmış ortak karar yok."]
    lines += ["", "## Görüş ayrılığı devam eden konular", ""]
    for item in disputed:
        lines.append(f"- {item['id']}: {item['text']} — uzlaşı doğrulanmadı.")
        for vote in item["opponents"]:
            lines.append(f"  Karşı görüş ({vote['speaker']}): {vote['reason']}")
        for objection in item["objections"]:
            lines.append(f"  Açık itiraz {objection['id']} ({objection['speaker']}): {objection['reason']}")
    if not disputed:
        lines.append("Kayıtlı karşı görüş veya açık itiraz yok.")
    if pending:
        lines += ["", "## Onay/destek kaydı eksik", ""]
        for item in pending:
            lines.append(f"- {item['id']}: {item['text']} — uzlaşı doğrulanmadı.")
            lines.append("  Son tam turda geçerli destek kaydı eksik olanlar: " + ", ".join(item["missing_final_support"]))
    open_issues = [i for i in issues if i["durum"] == "AÇIK"]
    if open_issues:
        lines += ["", "## Açık konular", "", *(f"- {i['id']}: {i['baslik']}" for i in open_issues)]
    lines += ["", "## Fikrini değiştiren ajanlar ve gerekçeleri", ""]
    changes = [o for o in opinions if o["changed"]]
    lines += [f"- Tur {o['round']}, {o['speaker']} / {o['topic']}: {o['previous']} → {o['stance']}. Gerekçe: {o['reason']}" for o in changes] or ["Kayıtlı görüş değişikliği yok."]
    lines += ["", "## Cevaplanmamış sorular", ""]
    open_questions = [q for q in questions if q["status"] == "open"]
    lines += [f"- {q['id']}: {q['from']} → {q['to']}: {q['text']}" for q in open_questions] or ["Kayıtlı cevapsız soru yok."]
    if user_objections:
        lines += ["", build_user_objection_report(user_objections)]
    if include_technical_warnings and (unresolved_references or meta_warnings):
        lines += ["", "### Takip uyarıları", "", "META takibi eksik veya eşleşmeyen işlemler var; insan incelemesi gerekli."]
        lines += [f"- {r['speaker']}, {r['type']}: {r['value']}" for r in unresolved_references]
        lines += [f"- {warning}" for warning in meta_warnings]
    cancelled = [d for d in decisions if d["durum"] == "İPTAL"]
    if cancelled:
        lines += ["", "### İptal edilen öneriler", ""]
        for decision in cancelled:
            details = cancellation_details(decision)
            lines.append(f"- {decision['id']}: {decision['ozet']}" + (f" — {details}" if details else ""))
    if any(d.get("replaces") for d in decisions):
        lines.extend(["", "## Öneri değişiklikleri", "", format_decision_updates(decisions)])
    if reviews := format_decision_reviews(decisions):
        lines.extend(["", "## Yeniden incelenecek öneriler", "", reviews])
    if round_extensions:
        lines += ["", "## Ek turlar", "", f"Uzlaşı için esas alınan son tam kurul turu: {last_full_round}."]
        for item in round_extensions:
            label = "Odaklı ek değerlendirme" if item["kind"] == "focused" else "Tam kurul ek turu"
            detail = f" — {item['instruction']}" if item["instruction"] else ""
            lines.append(f"- Tur {item['round']} · {label} · {', '.join(item['participants'])}{detail}")
    return "\n".join(lines)
