import re
from unicodedata import normalize


PROJECT_SCALES = {
    "individual": "Bireysel",
    "small_team": "Küçük ekip (2–5 kişi)",
    "organization": "Kurumsal",
}
CODE_POLICIES = {"plan_only": "Yalnızca plan", "short_example": "Gerekirse kısa örnek"}
PLAN_DETAILS = {"auto": "Otomatik", "short": "Kısa", "balanced": "Dengeli", "detailed": "Ayrıntılı"}
OUTPUT_LIMITS = {0: "Otomatik", 8000: "8.000 token", 16000: "16.000 token",
                 32000: "32.000 token", 64000: "64.000 token"}
DETAIL_BY_SCALE = {"individual": "short", "small_team": "balanced", "organization": "detailed"}
DETAIL_PROFILES = {
    "short": {
        "contribution": "Özlü yaz. Soruyu kapatmak ve öneriyi uygulamak için gereken ayrıntıyı ver.",
        "plan": "İşi devralmak için gerekli kararları, adımları ve kabul kontrollerini özlü anlat.",
        "summary_excerpt_chars": 1000,
        "output_limits": {"participant": 1200, "critic": 1800, "summary": 1600},
    },
    "balanced": {
        "contribution": "Gerekçeleri, gerekli uygulama ayrıntısını ve temel riskleri açıkla.",
        "plan": "Adımları, bağımlılıkları ve doğrulama koşullarını işi devralacak kişinin uygulayabileceği açıklıkta ver.",
        "summary_excerpt_chars": 1600,
        "output_limits": {"participant": 4000, "critic": 6000, "sonnet": 8000, "summary": 8000},
    },
    "detailed": {
        "contribution": "Bağımlılıkları, teknik kararları, istisnaları ve riskleri uygulanabilecek ayrıntıda açıkla.",
        "plan": "İşin gerektirdiği alt adımları, istisnaları, hata durumlarını ve bunların kabul kontrollerini somutlaştır.",
        "summary_excerpt_chars": 2400,
        "output_limits": {"participant": 6500, "critic": 8000, "summary": 10000},
    },
}

SCALE_RULES = {
    "individual": "Tek kişinin uygulayabileceği ve sürdürebileceği bir kapsam öner. Ayrı ekip veya işletim yükü gerektiren altyapıyı ancak açık bir gereksinim varsa düşün.",
    "small_team": "2–5 kişinin uygulayabileceği bir kapsam öner. İş bölümünü ve bakım yükünü bu kapasiteye göre tut.",
    "organization": "Somut ihtiyaç varsa ekip sorumluluklarını, güvenliği ve işletimi ele al. İlk uygulamayı gerekli işlerle sınırla.",
}
CODE_RULES = {
    "plan_only": "Kaynak kod, kod bloğu veya kurulum betiği verme. Uygulamayı düz yazıyla tarif et.",
    "short_example": "Bir kararı açıklamak için gerekirse en fazla 10 satırlık tek bir örnek veya sözde kod ver. Tam dosya ve kurulum betiği verme.",
}
FENCED_CODE = re.compile(
    r"(?ms)^[ \t]*(?P<fence>(?P<ch>[`~])(?P=ch){2,})[^\n]*\n(?P<body>.*?)(?:^[ \t]*(?P=fence)(?P=ch)*[ \t]*(?:\n|$)|\Z)"
)
PLAN_REVIEW_MARKER = "---PLAN-KONTROL---"
PLAN_REVIEW_SEPARATOR = re.compile(
    rf"(?m)^[ \t]*(?:#{{1,6}}[ \t]+)?(?:\*\*)?{PLAN_REVIEW_MARKER}(?:\*\*)?[ \t]*\r?$"
)
PLAN_REVIEW_RECORD_RE = re.compile(
    r"^(?:(?:[-*•]|[0-9]+[.)])\s+)?(?:\*\*)?KAPSAM(?:\*\*)?\s*[:|](?:\*\*)?\s*(.*)$",
    re.IGNORECASE,
)
PLAN_TEXT_TRANSLATION = str.maketrans("ı", "i", "`*_\u0307")
PLAN_STATUS_TRANSLATION = str.maketrans("çş", "cs")
PLAN_SECTIONS = {"kullan": "Kullan", "yap": "Yap", "yapma": "Yapma", "doğrula": "Doğrula"}
PLAN_SECTION_ALIASES = {
    "kullanim": "kullan", "kullanin": "kullan", "yapin": "yap",
    "yapmayin": "yapma", "doğrulayin": "doğrula",
}
PLAN_STEP_RE = re.compile(r"^ {0,3}(\d+)[.)][ \t]+\S")
PLAN_STEP_LOCATION_RE = re.compile(r"(?:yap|adim)(?:\s*#\s*|\s+)([0-9]+)")


def _normalize_plan_text(value):
    return " ".join(normalize("NFC", value).casefold().translate(PLAN_TEXT_TRANSLATION).split())


def _plan_location_key(value):
    normalized = _normalize_plan_text(value.strip().rstrip(":"))
    if step := PLAN_STEP_LOCATION_RE.fullmatch(normalized):
        return f"yap #{step[1].lstrip('0') or '0'}"
    return PLAN_SECTION_ALIASES.get(normalized, normalized)


def _plan_locations(visible):
    sections = {"giriş": []}
    steps = {}
    section = "giriş"
    step = None
    for line in visible.splitlines():
        heading = _plan_location_key(line.strip().strip("#* "))
        if heading in PLAN_SECTIONS:
            section, step = heading, None
            sections.setdefault(section, [])
            continue
        sections[section].append(line)
        if section == "yap":
            if match := PLAN_STEP_RE.match(line):
                step = f"yap #{match[1].lstrip('0') or '0'}"
                steps.setdefault(step, []).append([])
            if step:
                steps[step][-1].append(line)
    locations = {key: _normalize_plan_text("\n".join(lines)) for key, lines in sections.items()}
    # Repeated numbers do not identify a unique implementation step.
    locations.update((key, _normalize_plan_text("\n".join(items[0])))
                     for key, items in steps.items() if len(items) == 1)
    return locations


def plan_review(text, requirements, require_default_sections, *, diagnostics=None, require_visible_task=False):
    normalized = _normalize_plan_text

    searchable = FENCED_CODE.sub(lambda match: re.sub(r"[^\n]", " ", match[0]), text)
    marker = PLAN_REVIEW_SEPARATOR.search(searchable)
    task = (text[:marker.start()] if marker else text).strip()
    notes = []
    visible = FENCED_CODE.sub("", task)
    if require_visible_task and not visible.strip():
        return "", notes
    locations = _plan_locations(visible)
    if not require_default_sections:
        locations["metin"] = normalized(visible)
    checks = {}
    invalid_lines = []
    if diagnostics is not None:
        diagnostics.update(block_found=bool(marker), available_locations=list(locations), checks=checks,
                           invalid_line_count=0, invalid_lines=invalid_lines)
    if require_default_sections:
        missing = [name for key, name in PLAN_SECTIONS.items() if key not in locations]
        if missing:
            notes.append("Varsayılan plan bölümleri eksik: " + ", ".join(missing))
    if not requirements:
        return task, notes
    if not marker:
        notes.append("Plan kontrol bloğu bulunamadı. İsteklerin karşılığı kayıttan doğrulanamadı.")
        return task, notes

    visible_text = normalized(visible)
    pending_label_visible = normalized("Kullanıcı kararı bekliyor") in visible_text
    checked = {}
    invalid_line_count = 0
    for line in text[marker.end():].splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if match := PLAN_REVIEW_RECORD_RE.fullmatch(stripped):
            identifier, *fields = [part.strip() for part in match[1].split("|", 3)]
            identifier = identifier.strip("[]#* \t").upper()
            if identifier in requirements:
                checked.setdefault(identifier, []).append(fields)
                continue
        invalid_line_count += 1
        if len(invalid_lines) < 5:
            invalid_lines.append(line)
    if diagnostics is not None:
        diagnostics["invalid_line_count"] = invalid_line_count

    missing_records, malformed, mismatched = [], [], []
    pending = []
    for identifier, kind in requirements.items():
        entries = checked.get(identifier, [])
        if not entries:
            missing_records.append(identifier)
            checks[identifier] = {"result": "missing_record"}
            continue
        if len(entries) != 1 or len(entries[0]) not in (2, 3) or not all(entries[0]):
            malformed.append(identifier)
            checks[identifier] = {"result": "duplicate_record" if len(entries) > 1 else "invalid_format",
                                  "fields": entries}
            continue
        raw_status, *fields = entries[0]
        status = normalized(raw_status).translate(PLAN_STATUS_TRANSLATION)
        detail = fields[-1]
        evidence = normalized(detail)
        check = {"status": raw_status, "detail": detail}
        checks[identifier] = check
        if status == "karsilandi":
            evidence = evidence.strip("\"'“”").strip()
            if len(fields) != 2:
                malformed.append(identifier)
                check["result"] = "missing_location"
                continue
            location = _plan_location_key(fields[0])
            check.update(location=fields[0], normalized_location=location)
            if location not in locations:
                check["result"] = "location_not_found"
            elif not evidence or evidence not in locations[location]:
                check["result"] = "quote_not_at_location"
            else:
                check["result"] = "matched"
            if check["result"] != "matched":
                mismatched.append(identifier)
        elif len(fields) != 1:
            malformed.append(identifier)
            check.update(result="invalid_format", fields=fields)
        elif status == "acik":
            check["result"] = "decision_pending"
            notes.append(f"Kullanıcı kararı bekliyor ({identifier}): {detail}")
            if evidence not in visible_text or not pending_label_visible:
                pending.append(detail)
        elif status == "eksik":
            check["result"] = "declared_missing"
            notes.append(f"Başkanın eksik bildirdiği istek ({identifier}): {detail}")
        elif status == "bilgi" and kind in ("Not", "Madde"):
            check["result"] = "informational"
        else:
            malformed.append(identifier)
            check["result"] = "invalid_status"
    if missing_records:
        notes.append("Kapsam kaydı eksik: " + ", ".join(missing_records))
    if malformed:
        notes.append("Kapsam kaydı hatalı veya yinelenmiş: " + ", ".join(malformed))
    if invalid_line_count or not checked:
        notes.append("Kontrol bloğunda okunamayan veya bilinmeyen kimlikli kapsam satırları var." if invalid_line_count
                     else "Plan kontrol bloğu boş.")
    if mismatched:
        notes.append("Plan bölümü, adımı veya alıntısı eşleşmedi: " + ", ".join(mismatched))
    if task and pending:
        decisions = " ".join(dict.fromkeys(pending))
        task = f"> Kullanıcı kararı bekliyor. {decisions}\n\n{task}"
    return task, notes


def normalize_plan_options(options=None):
    options = options or {}
    scale, code, detail = options.get("scale"), options.get("code"), options.get("detail")
    limit = options.get("output_limit")
    return {
        "scale": scale if scale in PROJECT_SCALES else "individual",
        "code": code if code in CODE_POLICIES else "plan_only",
        "detail": detail if detail in PLAN_DETAILS else "auto",
        "output_limit": limit if type(limit) is int and limit in OUTPUT_LIMITS else 0,
    }


def resolve_plan_detail(options):
    return DETAIL_BY_SCALE[options["scale"]] if options["detail"] == "auto" else options["detail"]


def plan_rules(options):
    return f"{SCALE_RULES[options['scale']]} {CODE_RULES[options['code']]}"


def filter_code_blocks(text, policy):
    if policy == "plan_only":
        return FENCED_CODE.sub("", text).strip()
    kept = False

    def retain_short_example(match):
        nonlocal kept
        if kept or len(match["body"].splitlines()) > 10:
            return ""
        kept = True
        return match[0]

    return FENCED_CODE.sub(retain_short_example, text).strip()
