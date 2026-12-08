import re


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
FENCED_CODE = re.compile(r"(?ms)^[ \t]*(`{3,}|~{3,})[^\n]*\n(.*?)(?:^[ \t]*\1[ \t]*(?:\n|$)|\Z)")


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
        if kept or len(match[2].splitlines()) > 10:
            return ""
        kept = True
        return match[0]

    return FENCED_CODE.sub(retain_short_example, text).strip()
