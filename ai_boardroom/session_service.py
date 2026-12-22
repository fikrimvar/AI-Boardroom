"""Qt-independent session lifecycle, validation, recovery, handoff, and export services."""
from dataclasses import dataclass
import json
import os
from pathlib import Path
import queue
import shutil
import stat

from .config import PAID_PLAN_MODELS, active_api_keys
from .orchestrator import (
    DiscussionEngine,
    EXTERNAL_CHAIR_AGENTS,
    is_external_participant,
    validate_external_participant_definition,
)
from .plan_options import normalize_plan_options
from .session_log import build_summary_report, new_session_dir, read_session_state, session_status_label


@dataclass(frozen=True)
class ValidationIssue:
    code: str
    title: str
    message: str
    open_settings: bool = False


def validate_project(project):
    if not str(project or "").strip():
        return ValidationIssue("empty_project", "Eksik bilgi", "Konu veya proje açıklaması giriniz.")
    return None


def validate_participants(personas):
    if not isinstance(personas, list) or not personas:
        return ValidationIssue(
            "invalid_participants",
            "Katılımcılar",
            "Katılımcı isimleri benzersiz olmalı; Sen adı ayrılmıştır.",
        )
    for persona in personas:
        try:
            validate_external_participant_definition(persona)
        except ValueError as exc:
            return ValidationIssue("invalid_participants", "Katılımcılar", str(exc))
    names = [p["name"].casefold() for p in personas]
    if len(names) != len(set(names)) or "sen" in names:
        return ValidationIssue(
            "invalid_participants",
            "Katılımcılar",
            "Katılımcı isimleri benzersiz olmalı; Sen adı ayrılmıştır.",
        )
    return None


def validate_session_routes(cfg, routes):
    api_routes = [item for item in routes if not is_external_participant(item)]
    if not api_routes:
        return None
    route = cfg["routing"]
    providers = {item["provider"] for item in api_routes}
    if route["mode"] == "paid" and not route["paid_enabled"]:
        return ValidationIssue(
            "paid_disabled",
            "Ücretli katman kapalı",
            "API Ayarları'nda ücretli çağrı iznini etkinleştirin.",
            open_settings=True,
        )
    if route["mode"] == "free" and providers != {"openrouter"}:
        return ValidationIssue(
            "free_provider_mismatch",
            "Ücretsiz katman",
            "Ücretsiz modda yalnızca doğrulanmış OpenRouter modelleri kullanılır. Ayarlardaki ücretsiz şablon "
            "düğmesiyle sağlayıcıları değiştirebilir veya Model Seç'i kullanabilirsiniz. Eski ayarlar kendiliğinden "
            "değiştirilmez.",
            open_settings=True,
        )
    keys = active_api_keys(cfg)
    if route.get("paid_plan_only"):
        chosen_models = {item["model"] for item in api_routes}
        if providers != {"openrouter"} or not chosen_models <= PAID_PLAN_MODELS:
            return ValidationIssue(
                "paid_plan_scope",
                "Model seçimi",
                "Başkan ve katılımcı modellerini Ayarlar'daki seçim düğmelerinden seçin.",
                open_settings=True,
            )
    if any(not keys.get(provider) for provider in providers):
        return ValidationIssue(
            "missing_api_key",
            "API anahtarı",
            "Seçili katmanda kullanılan sağlayıcıların anahtarlarını girin.",
            open_settings=True,
        )
    return None


def validate_summary_retry(engine, cfg):
    if engine.external_chair is not None:
        return ValidationIssue("external_chair", "Harici başkan", "Harici başkan oturumunda API özeti yenilenemez.")
    if engine.completed_rounds != engine.rounds or engine.session_status not in ("completed", "summary_failed"):
        return ValidationIssue("incomplete_session", "Eksik oturum", "Nihai rapor için tüm turlar tamamlanmış olmalı.")
    if cfg["routing"]["mode"] != engine.routing_config["mode"]:
        return ValidationIssue(
            "layer_changed",
            "Katman değişti",
            "Bu oturumun özeti aynı kullanım katmanında üretilmelidir. Katman değişikliği için yeni oturum açın.",
        )
    if cfg["routing"]["mode"] == "paid" and not cfg["routing"]["paid_enabled"]:
        return ValidationIssue("paid_disabled", "Ücretli katman", "Ücretli çağrı izni kapalı.")
    return None


def create_discussion_engine(project, personas, rounds, cfg, *, sessions_dir=None, require_plan_approval=True,
                             external_chair=None,
                             **engine_kwargs):
    if external_chair is not None and (external_chair not in EXTERNAL_CHAIR_AGENTS or not require_plan_approval):
        raise ValueError("Harici başkan seçimi ve zorunlu plan onayı geçerli olmalı.")
    summary_provider = cfg.get("summary_provider")
    summary_model = cfg.get("summary_model")
    session_path = new_session_dir(project, sessions_dir=sessions_dir)
    return DiscussionEngine(
        project,
        personas,
        rounds,
        active_api_keys(cfg),
        queue.Queue(),
        summary_provider=summary_provider,
        summary_model=summary_model,
        session_path=session_path,
        routing_config=cfg["routing"],
        discussion_options=cfg.get("discussion_options"),
        require_plan_approval=require_plan_approval,
        external_chair=external_chair,
        **engine_kwargs,
    )


def can_resume_session(state, *, allow_external_chair=False, allow_external_participants=False):
    chair = state.get("chair") or {}
    if not isinstance(chair, dict):
        return False
    if chair.get("kind") == "external":
        if not allow_external_chair or chair.get("agent") not in EXTERNAL_CHAIR_AGENTS:
            return False
    participants = state.get("participants")
    if isinstance(participants, list) and any(is_external_participant(p) for p in participants):
        if not allow_external_participants:
            return False
    return DiscussionEngine.can_resume_round(state)


def prepare_resumed_engine(source, cfg, *, sessions_dir, require_plan_approval=True,
                           allow_external_chair=False, allow_external_participants=False, **engine_kwargs):
    """Validate and restore an incomplete session into a fresh session directory without mutating the source."""
    root = Path(sessions_dir)
    state = read_session_state(root / source)
    if not DiscussionEngine.can_resume_round(state):
        raise ValueError("Eksik tur bulunamadı")
    chair = state.get("chair") or {}
    if not isinstance(chair, dict):
        return None, None, ValidationIssue("invalid_chair", "Başkan", "Kayıttaki başkan seçimi geçersiz.")
    external_chair = None
    if chair.get("kind") == "external":
        if not allow_external_chair or chair.get("agent") not in EXTERNAL_CHAIR_AGENTS:
            return None, None, ValidationIssue(
                "external_chair", "Harici başkan",
                "Bu oturumu sürdürmek için harici başkanı destekleyen bağlı bir denetleyici gerekir.",
            )
        external_chair = chair["agent"]
    personas = state["participants"]
    if any(is_external_participant(p) for p in personas) and not allow_external_participants:
        return None, None, ValidationIssue(
            "external_participants", "Harici katılımcı",
            "Bu oturumu sürdürmek için harici katılımcıları destekleyen bağlı bir denetleyici gerekir.",
        )
    summary = {
        "provider": state.get("summary_provider", cfg["summary_provider"]),
        "model": state.get("summary_model", cfg["summary_model"]),
    }
    api_personas = [p for p in personas if not is_external_participant(p)]
    pinned_routes = [
        {"provider": entry["provider"], "model": entry["route_model"]}
        for entry in state.get("role_models", {}).values()
    ]
    routes = [*api_personas, *pinned_routes]
    if external_chair is None:
        routes.append(summary)
    if routes and state["usage_mode"] != cfg["routing"]["mode"]:
        return None, None, ValidationIssue(
            "layer_mismatch",
            "Kullanım katmanı",
            "Devam etmek için bu kayıtta kullanılan API katmanını seçin.",
            open_settings=True,
        )
    issue = validate_session_routes(cfg, routes)
    if issue is not None:
        return None, None, issue
    options = normalize_plan_options(state.get("discussion_options"))
    engine = DiscussionEngine(
        state["project"],
        personas,
        state["rounds"],
        active_api_keys(cfg),
        queue.Queue(),
        summary_provider=summary["provider"],
        summary_model=summary["model"],
        routing_config=cfg["routing"],
        discussion_options=options,
        require_plan_approval=require_plan_approval,
        external_chair=external_chair,
        **engine_kwargs,
    )
    engine.restore_round(state, source)
    engine.session_path = new_session_dir(engine.project, sessions_dir=root)
    return engine, options, None


def _is_safe_session_name(name):
    return (
        isinstance(name, str)
        and bool(name)
        and name not in (".", "..")
        and "/" not in name
        and "\\" not in name
        and Path(name).name == name
    )


def _is_link_or_reparse(path):
    if path.is_symlink():
        return True
    if hasattr(os.path, "isjunction") and os.path.isjunction(path):
        return True
    try:
        st = os.lstat(path)
    except OSError:
        return True
    reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    return bool(reparse_flag and (getattr(st, "st_file_attributes", 0) & reparse_flag))


def list_sessions(sessions_dir):
    root = Path(sessions_dir)
    if not root.exists():
        return []
    entries = []
    dirs = sorted((d for d in root.iterdir() if d.is_dir() and not _is_link_or_reparse(d)), reverse=True)
    for directory in dirs:
        if not (directory.joinpath("transcript.json").is_file() or directory.joinpath("ozet.md").is_file()):
            continue
        try:
            state = read_session_state(directory)
        except (OSError, ValueError):
            state = {}
        date = str(state.get("timestamp") or "")[:16].replace("T", " ")
        topic = " ".join(str(state.get("project") or directory.name).split())
        heading = " · ".join(part for part in (session_status_label(state.get("status", "legacy")), date) if part)
        entries.append({
            "name": directory.name,
            "path": directory,
            "state": state,
            "date": date,
            "topic": topic,
            "heading": heading,
            "resumable": can_resume_session(state, allow_external_chair=True, allow_external_participants=True),
        })
    return entries


def find_recoverable_session(sessions, *, allow_external_chair=False, allow_external_participants=False):
    resumed_sources = set()
    candidates = []
    for item in sessions:
        state = item["state"]
        source = state.get("resumed_from")
        if isinstance(source, str) and source:
            resumed_sources.add(source)
        if item["resumable"] and can_resume_session(
            state,
            allow_external_chair=allow_external_chair,
            allow_external_participants=allow_external_participants,
        ):
            candidates.append((str(state.get("timestamp") or item["name"]), item["name"], item))
    latest = max((entry for entry in candidates if entry[1] not in resumed_sources), default=None, key=lambda e: e[:2])
    return latest[2] if latest else None


def delete_sessions(sessions_dir, names):
    root = Path(sessions_dir).resolve()
    deleted = []
    for name in names:
        if not _is_safe_session_name(name):
            continue
        raw_candidate = root / name
        if not raw_candidate.exists() or _is_link_or_reparse(raw_candidate) or not raw_candidate.is_dir():
            continue
        resolved = raw_candidate.resolve()
        if resolved.parent != root or os.path.normcase(str(resolved)) != os.path.normcase(str(raw_candidate)):
            continue
        try:
            shutil.rmtree(raw_candidate)
            deleted.append(name)
        except Exception:
            pass
    return deleted


def available_handoff_options(engine, catalog_entries, providers):
    targets = engine.handoff_targets() if engine else []
    if not targets:
        return {}
    entries = list(catalog_entries)
    if engine.routing_config["mode"] == "paid":
        routes = [
            *[p for p in engine.personas if not is_external_participant(p)],
            *engine.routing_config.get("paid_fallbacks", []),
        ]
        if engine.external_chair is None:
            routes.append({"provider": engine.summary_provider, "model": engine.summary_model})
        known = {(entry["provider"], entry["id"]) for entry in entries}
        for route in routes:
            provider, model = route.get("provider"), route.get("model")
            if provider in providers and provider != "openrouter" and model and (provider, model) not in known:
                entries.append({"provider": provider, "id": model, "name": model, "tier": "unverified"})
                known.add((provider, model))
    return {speaker: options for speaker in targets if (options := engine.handoff_options(speaker, entries))}


def output_retry_increases(engine, output_limit, summary_provider, summary_model, *,
                           include_missing=True, include_summary=True):
    role_increases = []
    if include_missing:
        missing = engine.missing_round_roles()
        if missing:
            for persona in engine.personas:
                if is_external_participant(persona):
                    continue
                name = persona["name"]
                if name not in missing:
                    continue
                route = engine.role_models.get(name) or persona
                model = route.get("route_model") or route["model"]
                growth = engine.retry_output_increase(
                    route["provider"], model, f"Tur {engine.completed_rounds + 1} / {name}", output_limit
                )
                if growth:
                    role_increases.append((name, growth[0], growth[1]))
    summary_growth = (
        engine.retry_output_increase(summary_provider, summary_model, "summary", output_limit)
        if include_summary and engine.external_chair is None else None
    )
    return role_increases, summary_growth


def render_session_export(engine, fmt="md"):
    exported = engine.export_snapshot()
    state = exported["state"]
    if fmt == "json":
        return json.dumps(
            {"project": exported["project"], "transcript": exported["transcript"], **state},
            ensure_ascii=False,
            indent=2,
        )
    return build_summary_report(
        exported["project"],
        exported["transcript"],
        exported["summary_text"] or "Nihai rapor oluşturulmadı.",
        exported["summary_source"] or "—",
        session_status=exported["session_status"],
        state=state,
    )
