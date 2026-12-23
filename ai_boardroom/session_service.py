"""Qt-independent session lifecycle, validation, recovery, handoff, and export services."""
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import queue
import shutil
import stat
import re

from .config import (
    PAID_PLAN_MODELS,
    active_api_keys,
    custom_cli_agents_map,
    custom_provider_endpoint_digest,
    custom_providers_map,
    is_custom_cli_agent,
    is_custom_provider,
    is_loopback_url,
)
from .custom_cli import passive_custom_cli_catalog
from .orchestrator import (
    DiscussionEngine,
    EXTERNAL_CHAIR_AGENTS,
    is_external_participant,
    is_cli_agent_participant,
    is_managed_agent,
    managed_chair_definition,
    validate_external_participant_definition,
)
from .plan_options import normalize_plan_options
from .session_log import (SessionLock, SessionLockError, build_summary_report, extract_application_task, new_session_dir,
                          read_session_state, sanitize_state_for_export, session_status_label)
from .storage import atomic_write


def load_local_agent_sessions(session_path):
    path = Path(session_path) / "agent_sessions.local.json"
    if not path.exists():
        return {}
    if _is_link_or_reparse(path):
        raise ValueError("Yerel ajan oturum dosyası geçersiz.")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Yerel ajan oturum kaydı geçersiz.")
    return data


def save_local_agent_session(session_path, role_session_ref, record):
    if not isinstance(role_session_ref, str) or not re.fullmatch(r"(?:chair|participant-[1-9][0-9]*)", role_session_ref):
        raise ValueError("Rol oturum referansı geçersiz.")
    if not isinstance(record, dict):
        raise ValueError("Yerel ajan oturum kaydı geçersiz.")
    path = Path(session_path) / "agent_sessions.local.json"
    with SessionLock(session_path, filename="agent_sessions.local.lock"):
        data = load_local_agent_sessions(session_path)
        local_record = sanitize_state_for_export(record)
        for field in ("thread_id", "conversation_id"):
            if field in record:
                if not isinstance(record[field], str) or not record[field].strip():
                    raise ValueError("Yerel ajan oturum kimliği geçersiz.")
                local_record[field] = record[field]
        data[role_session_ref] = local_record
        atomic_write(path, json.dumps(data, ensure_ascii=False, indent=2))
        if os.name != "nt":
            path.chmod(0o600)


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


def validate_custom_cli_roles(cfg, routes, *, expected_cli_digests=None, executable_resolver=None):
    cli_roles = [
        item for item in routes
        if is_cli_agent_participant(item) and is_custom_cli_agent(item.get("agent"))
    ]
    if not cli_roles:
        return None
    cli_map = custom_cli_agents_map(cfg)
    has_expected_scope = expected_cli_digests is not None
    expected = expected_cli_digests if isinstance(expected_cli_digests, dict) else {}
    for item in cli_roles:
        agent_id = item["agent"]
        profile = cli_map.get(agent_id)
        if not isinstance(profile, dict):
            return ValidationIssue(
                "custom_cli_missing",
                "Özel CLI ajanı bulunamadı",
                f"Kayıtlı özel CLI ajanı bulunamadı: {agent_id}. Ayarlardan ekleyin veya rolü güncelleyin.",
                open_settings=True,
            )
        info = (
            passive_custom_cli_catalog(profile, executable_resolver=executable_resolver)
            if callable(executable_resolver)
            else passive_custom_cli_catalog(profile)
        )
        if not info.get("available"):
            return ValidationIssue(
                "cli_not_found",
                "CLI komutu bulunamadı",
                info.get("readonly_reason") or f"{profile['name']} komutu bulunamadı.",
                open_settings=True,
            )
        if info.get("needs_verification") or not info.get("readonly_supported"):
            return ValidationIssue(
                "cli_agent_unverified",
                "Özel CLI doğrulaması gerekli",
                info.get("readonly_reason") or f"{profile['name']} için 'Test Et ve Doğrula' tamamlanmadan kurula alınamaz.",
                open_settings=True,
            )
        if has_expected_scope and (agent_id not in expected or info.get("current_digest") != expected.get(agent_id)):
            return ValidationIssue(
                "custom_cli_changed",
                "Özel CLI profili değişti",
                f"{profile['name']} profili veya yürütülebilir dosyası oturum kaydından sonra değişmiş; güvenli devam için yeni oturum başlatın.",
                open_settings=True,
            )
        model = str(item.get("model") or "").strip()
        effort = str(item.get("reasoning_effort") or "default").strip() or "default"
        matched = next(
            (opt for opt in (info.get("options") or []) if opt.get("model") == model and (opt.get("effort") or "default") == effort),
            None,
        )
        if matched is None:
            return ValidationIssue(
                "model_unavailable",
                "Doğrulanmamış model seçimi",
                f"{profile['name']} için seçilen model/seviye ({model} / {effort}) doğrulanmış seçenekler arasında değil.",
                open_settings=True,
            )
    return None


def validate_session_routes(cfg, routes, *, allow_custom_remote=False, expected_custom_digests=None,
                            expected_cli_digests=None, custom_cli_resolver=None):
    cli_issue = validate_custom_cli_roles(
        cfg,
        routes,
        expected_cli_digests=expected_cli_digests,
        executable_resolver=custom_cli_resolver,
    )
    if cli_issue is not None:
        return cli_issue
    api_routes = [item for item in routes if not is_managed_agent(item)]
    if not api_routes:
        return None
    custom_routes = [item for item in api_routes if is_custom_provider(item.get("provider"))]
    builtin_routes = [item for item in api_routes if not is_custom_provider(item.get("provider"))]
    if custom_routes:
        custom_map = custom_providers_map(cfg)
        expected_digests = expected_custom_digests if isinstance(expected_custom_digests, dict) else {}
        for item in custom_routes:
            prov = item["provider"]
            if prov not in custom_map:
                return ValidationIssue(
                    "custom_provider_missing",
                    "Özel sağlayıcı bulunamadı",
                    f"Kayıtlı özel sağlayıcı bulunamadı: {prov}. Ayarlardan ekleyin veya rolü güncelleyin.",
                    open_settings=True,
                )
            info = custom_map[prov]
            if not str(item.get("model") or info.get("default_model") or "").strip():
                return ValidationIssue(
                    "custom_model_missing",
                    "Model eksik",
                    f"{info['name']} için bir model kimliği belirtilmelidir.",
                    open_settings=True,
                )
            if prov in expected_digests:
                current_digest = custom_provider_endpoint_digest(info["base_url"])
                if current_digest != expected_digests[prov]:
                    return ValidationIssue(
                        "custom_provider_changed",
                        "Özel sağlayıcı değişti",
                        f"{info['name']} uç noktası oturum kaydından sonra değişmiş; güvenli devam için yeni oturum başlatın.",
                        open_settings=True,
                    )
            if not is_loopback_url(info["base_url"]) and not allow_custom_remote:
                return ValidationIssue(
                    "custom_remote_confirmation_required",
                    "Uzak özel sağlayıcı onayı",
                    f"{info['name']} uzak bir adrese bağlanıyor ve ücretlendirme politikası bilinmiyor. "
                    "Başlatmadan önce uzak sağlayıcı iznini onaylayın.",
                    open_settings=False,
                )
    if not builtin_routes:
        return None
    route = cfg["routing"]
    providers = {item["provider"] for item in builtin_routes}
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
        chosen_models = {item["model"] for item in builtin_routes}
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
    if is_custom_provider(engine.summary_provider):
        custom_map = custom_providers_map(cfg)
        if engine.summary_provider not in custom_map:
            return ValidationIssue("custom_provider_missing", "Özel sağlayıcı", "Başkanın kullandığı özel sağlayıcı artık kayıtlı değil.")
        return None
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
    if external_chair is not None:
        external_chair = managed_chair_definition(external_chair)
        if not require_plan_approval:
            raise ValueError("Harici başkan seçimi ve zorunlu plan onayı geçerli olmalı.")
    summary_provider = cfg.get("summary_provider")
    summary_model = cfg.get("summary_model")
    session_path = new_session_dir(project, sessions_dir=sessions_dir)
    kwargs = dict(engine_kwargs)
    kwargs.setdefault("custom_providers", custom_providers_map(cfg))
    kwargs.setdefault("custom_cli_agents", custom_cli_agents_map(cfg))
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
        **kwargs,
    )


def can_resume_session(state, *, allow_external_chair=False, allow_external_participants=False, allow_cli_agents=False):
    chair = state.get("chair") or {}
    if not isinstance(chair, dict):
        return False
    if chair.get("kind") == "external":
        if not allow_external_chair or chair.get("agent") not in EXTERNAL_CHAIR_AGENTS:
            return False
    if is_cli_agent_participant(chair) and not allow_cli_agents:
        return False
    participants = state.get("participants")
    if isinstance(participants, list) and any(is_external_participant(p) for p in participants):
        if not allow_external_participants:
            return False
    if isinstance(participants, list) and any(is_cli_agent_participant(p) for p in participants) and not allow_cli_agents:
        return False
    return DiscussionEngine.can_resume_round(state)


def prepare_resumed_engine(source, cfg, *, sessions_dir, require_plan_approval=True,
                           allow_external_chair=False, allow_external_participants=False, allow_cli_agents=False,
                           allow_custom_remote=False, **engine_kwargs):
    """Validate and restore an incomplete session into a fresh session directory without mutating the source."""
    path = _source_session_path(sessions_dir, source)
    with SessionLock(path, update_metadata=False):
        state = read_session_state(path)
        return _prepare_restored_engine(state, source, cfg, sessions_dir=sessions_dir,
                                        require_plan_approval=require_plan_approval,
                                        allow_external_chair=allow_external_chair,
                                        allow_external_participants=allow_external_participants,
                                        allow_cli_agents=allow_cli_agents,
                                        allow_custom_remote=allow_custom_remote, **engine_kwargs)


def _prepare_restored_engine(state, source, cfg, *, sessions_dir, require_plan_approval,
                             allow_external_chair, allow_external_participants, allow_cli_agents,
                             allow_custom_remote=False, **engine_kwargs):
    root = Path(sessions_dir)
    if not DiscussionEngine.can_resume_round(state):
        raise ValueError("Eksik tur bulunamadı")
    chair = state.get("chair") or {}
    if not isinstance(chair, dict):
        return None, None, ValidationIssue("invalid_chair", "Başkan", "Kayıttaki başkan seçimi geçersiz.")
    external_chair = None
    if is_managed_agent(chair):
        allowed = allow_cli_agents if is_cli_agent_participant(chair) else allow_external_chair
        agent_ok = (
            chair.get("agent") in EXTERNAL_CHAIR_AGENTS
            or (is_cli_agent_participant(chair) and is_custom_cli_agent(chair.get("agent")))
        )
        if not allowed or not agent_ok:
            return None, None, ValidationIssue(
                "external_chair", "Harici başkan",
                "Bu oturumu sürdürmek için harici başkanı destekleyen bağlı bir denetleyici gerekir.",
            )
        external_chair = managed_chair_definition(chair)
    personas = state["participants"]
    if any(is_external_participant(p) for p in personas) and not allow_external_participants:
        return None, None, ValidationIssue(
            "external_participants", "Harici katılımcı",
            "Bu oturumu sürdürmek için harici katılımcıları destekleyen bağlı bir denetleyici gerekir.",
        )
    if any(is_cli_agent_participant(p) for p in personas) and not allow_cli_agents:
        return None, None, ValidationIssue("cli_agents", "CLI ajan", "CLI ajan destekli denetleyici gerekli.")
    summary = {
        "provider": state.get("summary_provider", cfg["summary_provider"]),
        "model": state.get("summary_model", cfg["summary_model"]),
    }
    api_personas = [p for p in personas if not is_managed_agent(p)]
    cli_personas = [p for p in personas if is_cli_agent_participant(p)]
    pinned_routes = [
        {"provider": entry["provider"], "model": entry["route_model"]}
        for entry in state.get("role_models", {}).values()
    ]
    routes = [*api_personas, *pinned_routes, *cli_personas]
    if external_chair is None:
        routes.append(summary)
    elif is_cli_agent_participant(external_chair):
        routes.append(external_chair)
    builtin_routes = [r for r in routes if not is_managed_agent(r) and not is_custom_provider(r.get("provider"))]
    if builtin_routes and state["usage_mode"] != cfg["routing"]["mode"]:
        return None, None, ValidationIssue(
            "layer_mismatch",
            "Kullanım katmanı",
            "Devam etmek için bu kayıtta kullanılan API katmanını seçin.",
            open_settings=True,
        )
    issue = validate_session_routes(
        cfg,
        routes,
        allow_custom_remote=allow_custom_remote,
        expected_custom_digests=state.get("custom_provider_digests"),
        expected_cli_digests=state.get("custom_cli_digests") if isinstance(state.get("custom_cli_digests"), dict) else {},
    )
    if issue is not None:
        return None, None, issue
    options = normalize_plan_options(state.get("discussion_options"))
    kwargs = dict(engine_kwargs)
    kwargs.setdefault("custom_providers", custom_providers_map(cfg))
    kwargs.setdefault("custom_cli_agents", custom_cli_agents_map(cfg))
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
        **kwargs,
    )
    engine.restore_round(state, source)
    engine.session_path = new_session_dir(engine.project, sessions_dir=root)
    engine._source_session = source
    for role_ref, record in load_local_agent_sessions(root / source).items():
        if (role_ref == "chair" and engine.external_chair) or role_ref in engine.role_session_refs.values():
            save_local_agent_session(engine.session_path, role_ref, record)
    return engine, options, None


def _source_session_path(sessions_dir, source):
    if not _is_safe_session_name(source):
        raise ValueError("Oturum kimliği geçersiz.")
    path = Path(sessions_dir) / source
    if not path.is_dir() or _is_link_or_reparse(path):
        raise ValueError("Oturum bulunamadı.")
    return path


def prepare_revision_engine(source, cfg, *, sessions_dir, revision_note="", participants=None,
                            require_plan_approval=True, allow_external_chair=False,
                            allow_external_participants=False, allow_cli_agents=False,
                            allow_custom_remote=False, **engine_kwargs):
    path = _source_session_path(sessions_dir, source)
    with SessionLock(path, update_metadata=False):
        state = read_session_state(path)
        if state.get("status") != "completed" or not state.get("summary"):
            raise ValueError("Revizyon için tamamlanmış bir plan gerekli.")
        if not isinstance(revision_note, str):
            raise ValueError("Revizyon notu metin olmalı.")
        names = [p["name"] for p in state["participants"]]
        selected = names if participants is None else participants
        if not isinstance(selected, list) or not selected or any(name not in names for name in selected):
            raise ValueError("Revizyon katılımcıları geçersiz.")
        previous_summary = state["summary"]
        state.update(status="awaiting_plan", summary="")
        engine, options, issue = _prepare_restored_engine(
            state, source, cfg, sessions_dir=sessions_dir, require_plan_approval=require_plan_approval,
            allow_external_chair=allow_external_chair, allow_external_participants=allow_external_participants,
            allow_cli_agents=allow_cli_agents, allow_custom_remote=allow_custom_remote, **engine_kwargs)
        if issue:
            return engine, options, issue
        engine.resumed_from = None
        engine.revised_from = source
        engine.previous_summary = previous_summary
        engine.plan_version = state.get("plan_version", 1) + 1
        if revision_note.strip() or participants is not None:
            if revision_note.strip():
                engine.submit_user_message(revision_note.strip())
            engine.rounds += 1
            engine.round_extensions.append({"round": engine.rounds,
                "kind": "full" if set(selected) == set(names) else "focused",
                "participants": [name for name in names if name in selected],
                "instruction": revision_note.strip()[:400]})
            engine._restore_stage = None
            engine.session_status = "running"
        engine.checkpoint()
        return engine, options, None


def build_coding_handoff(engine_or_state, *, session_id=None, target_agent=None, workspace_path=None):
    if isinstance(engine_or_state, DiscussionEngine):
        engine = engine_or_state
        state = engine.snapshot()
        state["project"] = sanitize_state_for_export(engine.project, secrets=engine.export_secrets())
        session_id = session_id or (engine.session_path.name if engine.session_path else None)
    else:
        state = sanitize_state_for_export(engine_or_state)
    if state.get("status") != "completed" or not state.get("summary"):
        raise ValueError("Devir için tamamlanmış bir plan gerekli.")
    task = extract_application_task(state["summary"])
    if not task:
        raise ValueError("Doğrulanabilir uygulama görevi bulunamadı.")
    if target_agent is not None and target_agent not in EXTERNAL_CHAIR_AGENTS:
        raise ValueError("Hedef ajan geçersiz.")
    if workspace_path is not None and not isinstance(workspace_path, str):
        raise ValueError("Çalışma alanı metin olmalı.")
    consensus = {item["id"] for item in state.get("assessments", []) if item.get("consensus")}
    return sanitize_state_for_export({
        "session_id": session_id, "target_agent": target_agent, "workspace_path": workspace_path,
        "application_task": task, "plan_digest": hashlib.sha256(task.encode("utf-8")).hexdigest(),
        "plan_version": state.get("plan_version", 1),
        "consensus_decisions": [item for item in state.get("decisions", []) if item["id"] in consensus],
        "open_issues": [item for item in state.get("issues", []) if item.get("durum") == "AÇIK"],
        "unanswered_questions": [item for item in state.get("questions", []) if item.get("status") == "open"],
        "scope": {"project": state.get("project", ""), "discussion_options": state.get("discussion_options", {})},
        "plan_review_diagnostics": state.get("plan_review_diagnostics", {}),
    })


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
            "resumable": can_resume_session(state, allow_external_chair=True, allow_external_participants=True,
                                            allow_cli_agents=True),
        })
    return entries


def find_recoverable_session(sessions, *, allow_external_chair=False, allow_external_participants=False,
                             allow_cli_agents=False):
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
            allow_cli_agents=allow_cli_agents,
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
            *[p for p in engine.personas if not is_managed_agent(p)],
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
                if is_managed_agent(persona):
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
