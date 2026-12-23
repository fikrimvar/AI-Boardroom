import json
from copy import deepcopy
from datetime import datetime
import shutil
from pathlib import Path

from .plan_options import normalize_plan_options
from .storage import atomic_write

CONFIG_DIR = Path.home() / ".yz_panel"
CONFIG_FILE = CONFIG_DIR / "config.json"
SESSIONS_DIR = CONFIG_DIR / "sessions"

# These suggestions are checked against the catalog before a free request.
OPENROUTER_MODELS = (
    "liquid/lfm-3-1.7b:free",
    "meta/muse-ember-1.1:free",
    "nvidia/nemotron-3-ultra-550b-a55b:free",
    "nvidia/nemotron-3.5-lightning:free",
)

DEFAULT_ROUTING = {
    "mode": "free", "paid_enabled": False, "automatic_fallback": False,
    "free_interval_seconds": 6, "paid_interval_seconds": 3, "max_retries": 1,
    "backoff_seconds": 20, "max_fallbacks": 3,
    "free_fallbacks": list(OPENROUTER_MODELS), "paid_fallbacks": [],
    "free_catalog_fallback": False, "free_max_fallbacks": 0, "free_retry_same_model": False,
    "response_timeout_seconds": 60,
}

PAID_PLAN_CRITIC = "anthropic/claude-haiku-4.5"
PAID_PLAN_PARTICIPANTS = (
    {"name": "Planlayıcı", "role": "İlk sürümün kapsamını ve uygulanabilir adımları öner.",
     "provider": "openrouter", "model": "google/gemini-3.1-flash-lite"},
    {"name": "Eleştirmen", "role": "Planın varsayımlarını sorgula, somut riskleri ve daha basit seçenekleri değerlendir.",
     "provider": "openrouter", "model": PAID_PLAN_CRITIC},
)
PAID_PLAN_MODERATOR = "openai/gpt-5.4-mini"
PAID_PLAN_SONNET = "anthropic/claude-sonnet-5.5"
PAID_PLAN_TERRA = "openai/gpt-5.6-terra"
TECHNICAL_PLAN_PARTICIPANTS = (
    {"name": "Planlayıcı", "provider": "openrouter", "model": PAID_PLAN_PARTICIPANTS[0]["model"],
     "role": "Ekip, süre ve çalışma ortamı kısıtlarına uyan en sade teknoloji yığınını, modül yapısını ve teslim sırasını öner."},
    {"name": "Mimar", "provider": "openrouter", "model": PAID_PLAN_SONNET,
     "role": "En basit çalışan mimariyi seç. Veri modeli, yetki, güvenlik, eşzamanlılık, yeniden deneme ve yedekleme risklerinden "
             "konuyla ilgili olanları somut çözümlerle ele al. Çözümün seçilen teknolojiyle uyumunu kontrol et."},
    {"name": "Ürün-UX", "provider": "openrouter", "model": PAID_PLAN_MODERATOR,
     "role": "Kullanıcı rolleri için akışları, durum geçişlerini, hata tepkilerini ve kritik senaryoların kabul testlerini netleştir."},
)

PLAN_NEON = "google/gemini-4-neon"
PLAN_OPUS = "anthropic/claude-opus-5.5"
PLAN_SOL = "openai/gpt-6.2-sol"
PLAN_HAIKU = "anthropic/claude-haiku-5.5"
PLAN_MUSE_EMBER = "meta/muse-ember"
PLAN_ASTRA = "openai/gpt-6.2-astra"
PLAN_FABLE = "anthropic/claude-fable-5.2"
PLAN_CHAIR_SHORTCUTS = (
    ("GPT‑6.2 Astra", PLAN_ASTRA),
    ("Claude Fable 5.2", PLAN_FABLE),
)
PLAN_TEAM_PRESETS = {
    "economy": {
        "label": "Ekonomik · Uzman Başkan",
        "models": (PAID_PLAN_PARTICIPANTS[0]["model"], PLAN_HAIKU, PAID_PLAN_MODERATOR),
        "chair": PLAN_SOL,
        "scale": "individual",
    },
    "technical": {
        "label": "Dengeli · Teknik Proje",
        "models": ("openai/gpt-6.1-terra", PAID_PLAN_SONNET, PLAN_SOL),
        "chair": PLAN_NEON,
        "scale": "small_team",
    },
    "expert": {
        "label": "Tam Uzman",
        "models": (PLAN_NEON, PLAN_OPUS, PLAN_SOL),
        "chair": PLAN_OPUS,
        "scale": None,
    },
}
PAID_PLAN_MODELS = frozenset({
    PAID_PLAN_MODERATOR, PAID_PLAN_SONNET, PAID_PLAN_TERRA, PLAN_MUSE_EMBER,
    *(persona["model"] for persona in PAID_PLAN_PARTICIPANTS),
    *(model for _, model in PLAN_CHAIR_SHORTCUTS),
    *(model for preset in PLAN_TEAM_PRESETS.values() for model in (*preset["models"], preset["chair"])),
})

DEFAULT_CONFIG = {
    "api_keys": {
        "anthropic": "",
        "openai": "",
        "gemini": "",
        "groq": "",
        "openrouter": ""
    },
    "rounds": 2,
    "summary_provider": "openrouter",
    "summary_model": OPENROUTER_MODELS[0],
    "personas": [
        {
            "name": "Mimar",
            "role": "Sistem mimarı, performans ve veritabanı uzmanı. Sağlam altyapı tasarlar.",
            "provider": "openrouter",
            "model": OPENROUTER_MODELS[0]
        },
        {
            "name": "Eleştirmen",
            "role": "Kritik yaklaşım sergileyen, güvenlik açıklarını ve mantık hatalarını yakalayan uzman.",
            "provider": "openrouter",
            "model": "nvidia/nemotron-3-ultra-550b-a55b:free"
        },
        {
            "name": "Ürün-UX",
            "role": "Kullanıcı deneyimi, akış hızı ve işlevsellik odaklı ürün yöneticisi.",
            "provider": "openrouter",
            "model": OPENROUTER_MODELS[0]
        }
    ]
}


def apply_paid_plan_preset(cfg):
    cfg.update(rounds=2, summary_provider="openrouter", summary_model=PAID_PLAN_MODERATOR,
               personas=deepcopy(list(PAID_PLAN_PARTICIPANTS)))
    cfg.setdefault("routing", {}).update(
        mode="paid", paid_plan_only=True, paid_enabled=False, automatic_fallback=False,
        max_retries=0, max_fallbacks=0, paid_fallbacks=[],
    )


def apply_technical_plan_preset(cfg):
    cfg.update(rounds=2, summary_provider="openrouter", summary_model=PAID_PLAN_TERRA,
               personas=deepcopy(list(TECHNICAL_PLAN_PARTICIPANTS)),
               discussion_options={"scale": "small_team", "code": "short_example", "detail": "balanced", "output_limit": 0})


def apply_plan_team_preset(cfg, key):
    preset = PLAN_TEAM_PRESETS[key]
    options = normalize_plan_options(cfg.get("discussion_options"))
    options.update(scale=preset["scale"] or options["scale"], detail="balanced")
    cfg.update(rounds=2, summary_provider="openrouter", summary_model=preset["chair"], discussion_options=options,
               personas=[{**persona, "model": model} for persona, model in
                         zip(TECHNICAL_PLAN_PARTICIPANTS, preset["models"], strict=True)])


def load_config():
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    SESSIONS_DIR.mkdir(parents=True, exist_ok=True)
    if not CONFIG_FILE.exists():
        data = deepcopy(DEFAULT_CONFIG)
        data.update(routing=deepcopy(DEFAULT_ROUTING), paid_api_keys={p: "" for p in DEFAULT_CONFIG["api_keys"]}, custom_models=[])
        apply_paid_plan_preset(data)
        save_config(data)
        return data
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        if "api_keys" not in data:
            data["api_keys"] = deepcopy(DEFAULT_CONFIG["api_keys"])
        else:
            for k in DEFAULT_CONFIG["api_keys"]:
                if k not in data["api_keys"]:
                    data["api_keys"][k] = ""
        if "rounds" not in data:
            data["rounds"] = 2
        if "summary_provider" not in data:
            data["summary_provider"] = DEFAULT_CONFIG["summary_provider"]
        if "summary_model" not in data:
            data["summary_model"] = DEFAULT_CONFIG["summary_model"]
        if "personas" not in data:
            data["personas"] = deepcopy(DEFAULT_CONFIG["personas"])
        data["routing"] = {**deepcopy(DEFAULT_ROUTING), **data.get("routing", {})}
        data.setdefault("paid_api_keys", {p: "" for p in DEFAULT_CONFIG["api_keys"]})
        data.setdefault("custom_models", [])
        return data
    except Exception:
        data = deepcopy(DEFAULT_CONFIG)
        data.update(routing=deepcopy(DEFAULT_ROUTING), paid_api_keys={p: "" for p in DEFAULT_CONFIG["api_keys"]}, custom_models=[])
        return data


def save_config(cfg):
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    if CONFIG_FILE.exists():
        backup_dir = CONFIG_DIR / "backups"
        backup_dir.mkdir(exist_ok=True)
        shutil.copy2(CONFIG_FILE, backup_dir / ("config_" + datetime.now().strftime("%Y%m%d_%H%M%S_%f") + ".json"))
    atomic_write(CONFIG_FILE, json.dumps(cfg, ensure_ascii=False, indent=4))


def active_api_keys(cfg, mode=None):
    mode = mode or cfg.get("routing", {}).get("mode", "free")
    if mode == "free":
        return {"openrouter": cfg.get("api_keys", {}).get("openrouter", "")}
    return dict(cfg.get("paid_api_keys", {}))
