"""FastAPI + SSE localhost backend wrapping AI-Boardroom's Qt-free core."""
from __future__ import annotations

import asyncio
from collections import deque
from contextlib import asynccontextmanager
from copy import deepcopy
import json
import logging
from pathlib import Path
import threading
from typing import Any

import anyio
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from .. import account, api_transport, config, model_catalog, session_service
from ..agent_bridge import AgentBridge
from ..agent_catalog import (
    SUPPORTED_CLI_AGENTS,
    AgentCatalogError,
    discover_agent_catalog,
    validate_agent_selection,
)
from ..agent_transport import AgentCleanupError, AgentTransportError
from ..cli_session import CliSession, CommandError
from ..coding_handoff import launch_coding_handoff
from ..custom_cli import (
    CUSTOM_CLI_PRESETS,
    compute_custom_cli_digest,
    passive_custom_cli_catalog,
    resolve_custom_cli_executable,
    verify_custom_cli_profile,
)
from ..orchestrator import DEFAULT_MODELS, is_cli_agent_participant, is_managed_agent
from ..plan_options import normalize_plan_options
from ..process_console import DEFAULT_CONSOLE, ProcessConsole
from ..readable_report import build_readable_html, load_session_state
from ..storage import atomic_write
from ..session_log import (
    extract_application_task,
    extract_plan_review,
    local_agent_secrets,
    sanitize_state_for_export,
)
from .security import generate_session_token, is_loopback_host, mask_api_key, verify_api_request


logger = logging.getLogger(__name__)
STATIC_DIR = Path(__file__).resolve().parent / "static"
APP_ICON_PATH = Path(__file__).resolve().parents[1] / "assets" / "ai-boardroom.ico"
WEB_PREFS_FILE = config.CONFIG_DIR / "web_prefs.json"
PROVIDERS = ("openrouter", "openai", "anthropic", "gemini", "groq")


def _load_web_prefs(prefs_path: Path = WEB_PREFS_FILE) -> dict[str, Any]:
    default = {"theme": "light", "drawer_width": 320}
    try:
        raw = json.loads(prefs_path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return default
        theme = raw.get("theme") if raw.get("theme") in ("light", "dark", "system") else "light"
        dw = raw.get("drawer_width")
        drawer_width = int(dw) if isinstance(dw, (int, float)) and 250 <= dw <= 520 else 320
        return {"theme": theme, "drawer_width": drawer_width}
    except Exception:
        return default


def _save_web_prefs(prefs: dict[str, Any], prefs_path: Path = WEB_PREFS_FILE) -> dict[str, Any]:
    cleaned = _load_web_prefs(prefs_path)
    if prefs.get("theme") in ("light", "dark", "system"):
        cleaned["theme"] = prefs["theme"]
    dw = prefs.get("drawer_width")
    if isinstance(dw, (int, float)) and 250 <= dw <= 520:
        cleaned["drawer_width"] = int(dw)
    prefs_path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(prefs_path, json.dumps(cleaned, indent=2))
    return cleaned


def _session_secrets(session: CliSession, session_path: Path | None = None) -> tuple[str, ...]:
    secrets: list[str] = []
    engine = session.engine
    if engine is not None:
        secrets.extend(engine.export_secrets())
        if session_path is None:
            session_path = engine.session_path
    if session_path is not None:
        secrets.extend(local_agent_secrets(session_path))
    return tuple(dict.fromkeys(s for s in secrets if isinstance(s, str) and s))


def _sanitize(payload: Any, session: CliSession, session_path: Path | None = None) -> Any:
    return sanitize_state_for_export(payload, secrets=_session_secrets(session, session_path))


def _next_action(snap: dict[str, Any]) -> str:
    state = snap.get("state") or {}
    status = state.get("status")
    if not snap.get("session_id"):
        return "start_session"
    if status == "paused" and snap.get("is_paused"):
        return "continue_round"
    if status == "round_incomplete" and snap.get("is_paused"):
        return "retry_or_handoff"
    if status == "awaiting_plan" and snap.get("is_paused"):
        return "approve_plan_or_extra_round"
    if status == "completed":
        return "plan_decision"
    if status in ("failed", "summary_failed", "stopped", "review_required"):
        return "resume_or_inspect"
    if snap.get("active"):
        return "wait"
    return "idle"


def _normalize_chair_for_ui(cfg: dict[str, Any]) -> dict[str, Any]:
    chair = cfg.get("chair")
    if isinstance(chair, dict) and is_cli_agent_participant(chair):
        return {
            "kind": "cli_agent",
            "agent": chair["agent"],
            "model": chair.get("model", ""),
            "reasoning_effort": chair.get("reasoning_effort", ""),
        }
    return {
        "kind": "api",
        "provider": cfg.get("summary_provider", "openrouter"),
        "model": cfg.get("summary_model", config.OPENROUTER_MODELS[0]),
    }


def _masked_custom_providers(cfg: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for entry in config.normalize_custom_providers(cfg.get("custom_providers")):
        is_local = config.is_loopback_url(entry["base_url"])
        out.append({
            "id": entry["id"],
            "provider": f"{config.CUSTOM_PROVIDER_PREFIX}{entry['id']}",
            "name": entry["name"],
            "base_url": entry["base_url"],
            "default_model": entry["default_model"],
            "has_key": bool(entry["api_key"]),
            "masked": mask_api_key(entry["api_key"]),
            "is_local": is_local,
            "insecure_remote_http": (not is_local) and entry["base_url"].startswith("http://"),
            "endpoint_digest": config.custom_provider_endpoint_digest(entry["base_url"]),
        })
    return out


def _masked_custom_cli_agents(
    cfg: dict[str, Any],
    *,
    executable_resolver=resolve_custom_cli_executable,
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for entry in config.normalize_custom_cli_agents(cfg.get("custom_cli_agents")):
        info = passive_custom_cli_catalog(entry, executable_resolver=executable_resolver)
        out.append({
            "id": entry["id"],
            "agent": f"{config.CUSTOM_CLI_PREFIX}{entry['id']}",
            "name": entry["name"],
            "command": entry["command"],
            "args": list(entry["args"]),
            "help_args": list(entry["help_args"]),
            "required_help_tokens": list(entry["required_help_tokens"]),
            "prompt_mode": entry["prompt_mode"],
            "model_flag": entry["model_flag"],
            "effort_flag": entry["effort_flag"],
            "output_mode": entry["output_mode"],
            "models": list(entry["models"]),
            "efforts": list(entry["efforts"]),
            "default_model": entry["default_model"],
            "install_hint": entry["install_hint"],
            "login_hint": entry["login_hint"],
            "installed": bool(info.get("available")),
            "verified": bool(info.get("readonly_supported") and not info.get("needs_verification")),
            "needs_verification": bool(info.get("needs_verification")),
            "readonly_supported": bool(info.get("readonly_supported")),
            "readonly_reason": info.get("readonly_reason") or "",
            "verified_at": entry.get("verified_at") or "",
            "verified_options": list(info.get("options") or []),
            "error": info.get("error"),
        })
    return out


_ROLE_TEMPLATES: tuple[dict[str, str], ...] = (
    {
        "name": "Planlayıcı",
        "role": "Ekip, süre ve çalışma ortamı kısıtlarına uyan en sade teknoloji yığınını, modül yapısını ve teslim sırasını öner.",
    },
    {
        "name": "Mimar",
        "role": "En basit çalışan mimariyi seç. Veri modeli, yetki, güvenlik, eşzamanlılık ve yedekleme risklerini somut çözümlerle ele al.",
    },
    {
        "name": "Eleştirmen",
        "role": "Planın varsayımlarını sorgula, somut riskleri, mantık açıklarını ve daha basit seçenekleri değerlendir.",
    },
    {
        "name": "Ürün-UX",
        "role": "Kullanıcı rolleri için akışları, durum geçişlerini, hata tepkilerini ve kritik senaryoların kabul testlerini netleştir.",
    },
    {
        "name": "Güvenlik",
        "role": "Kimlik doğrulama, veri gizliliği, yetki sınırları ve tedarik/komut güvenliği risklerini denetle.",
    },
)


def _build_team_presets() -> list[dict[str, Any]]:
    presets: list[dict[str, Any]] = [
        {
            "key": "free",
            "label": "Ücretsiz Kadro",
            "description": "Mimar · Eleştirmen · Ürün-UX (ücretsiz OpenRouter modelleri)",
            "tier": "free",
            "rounds": 2,
            "personas": deepcopy(config.DEFAULT_CONFIG["personas"]),
            "chair": {
                "kind": "api",
                "provider": "openrouter",
                "model": config.OPENROUTER_MODELS[0],
            },
            "routing_patch": {
                "mode": "free",
                "paid_plan_only": False,
                "paid_enabled": False,
                "automatic_fallback": False,
                "free_catalog_fallback": False,
            },
            "discussion_patch": {"scale": "individual", "code": "plan_only", "detail": "auto"},
        }
    ]
    for key, spec in config.PLAN_TEAM_PRESETS.items():
        personas = [
            {**deepcopy(base), "provider": "openrouter", "model": model}
            for base, model in zip(config.TECHNICAL_PLAN_PARTICIPANTS, spec["models"], strict=True)
        ]
        presets.append({
            "key": key,
            "label": spec["label"],
            "description": f"Planlayıcı · Mimar · Ürün-UX → Başkan: {spec['chair']} (ücretli OpenRouter, açık onay gerekir)",
            "tier": "paid",
            "rounds": 2,
            "personas": personas,
            "chair": {"kind": "api", "provider": "openrouter", "model": spec["chair"]},
            "routing_patch": {
                "mode": "paid",
                "paid_plan_only": True,
                "paid_enabled": False,
                "automatic_fallback": False,
                "free_catalog_fallback": False,
            },
            "discussion_patch": {
                **({"scale": spec["scale"]} if spec.get("scale") else {}),
                "detail": "balanced",
            },
        })
    return presets


def _masked_settings_view(cfg: dict[str, Any], *, custom_cli_resolver=resolve_custom_cli_executable) -> dict[str, Any]:
    free_keys = cfg.get("api_keys") or {}
    paid_keys = cfg.get("paid_api_keys") or {}
    return {
        "rounds": int(cfg.get("rounds", 2)),
        "personas": deepcopy(cfg.get("personas") or []),
        "chair": _normalize_chair_for_ui(cfg),
        "summary_provider": cfg.get("summary_provider", "openrouter"),
        "summary_model": cfg.get("summary_model", config.OPENROUTER_MODELS[0]),
        "routing": deepcopy(cfg.get("routing") or config.DEFAULT_ROUTING),
        "discussion_options": normalize_plan_options(cfg.get("discussion_options")),
        "custom_models": deepcopy(cfg.get("custom_models") or []),
        "custom_providers": _masked_custom_providers(cfg),
        "custom_cli_agents": _masked_custom_cli_agents(cfg, executable_resolver=custom_cli_resolver),
        "custom_cli_presets": deepcopy(list(CUSTOM_CLI_PRESETS)),
        "team_presets": _build_team_presets(),
        "role_templates": deepcopy(list(_ROLE_TEMPLATES)),
        "paid_plan_models": sorted(config.PAID_PLAN_MODELS),
        "api_keys_status": {
            p: {"has_key": bool((free_keys.get(p) or "").strip()), "masked": mask_api_key(free_keys.get(p))}
            for p in PROVIDERS
        },
        "paid_api_keys_status": {
            p: {"has_key": bool((paid_keys.get(p) or "").strip()), "masked": mask_api_key(paid_keys.get(p))}
            for p in PROVIDERS
        },
        "providers": list(PROVIDERS),
        "default_models": dict(DEFAULT_MODELS),
    }


def _http_error(status_code: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"code": code, "message": message})


def _strict_bool(value: Any, field: str, *, default: bool = False) -> bool:
    if value is None:
        return default
    if type(value) is not bool:
        raise _http_error(400, "invalid_params", f"{field} yalnızca true veya false olabilir.")
    return value


def _safe_session_dir(sessions_dir: Path, session_id: str) -> Path:
    try:
        return session_service._source_session_path(sessions_dir, session_id)
    except ValueError:
        raise _http_error(404, "session_not_found", "Oturum kaydı bulunamadı.") from None


class BoardroomWebApp:
    """Owns the shared CliSession + AgentBridge and builds the FastAPI application."""

    def __init__(
        self,
        *,
        token: str | None = None,
        config_loader=config.load_config,
        config_saver=config.save_config,
        sessions_dir: str | Path | None = None,
        workspace_dir: str | Path | None = None,
        engine_kwargs: dict[str, Any] | None = None,
        agent_bridge: AgentBridge | None = None,
        agent_discoverer=discover_agent_catalog,
        catalog_reader=model_catalog.cached_catalog,
        catalog_fetcher=model_catalog.fetch_catalog,
        catalog_saver=model_catalog.save_catalog,
        account_fetcher=account.fetch_account,
        custom_models_fetcher=api_transport.fetch_custom_provider_models,
        custom_cli_verifier=verify_custom_cli_profile,
        custom_cli_resolver=resolve_custom_cli_executable,
        handoff_launcher=launch_coding_handoff,
        directory_picker=None,
        static_dir: Path | None = None,
        process_console: ProcessConsole | None = None,
        prefs_file: Path | None = None,
    ):
        self.token = token or generate_session_token()
        self.config_loader = config_loader
        self.config_saver = config_saver
        self.sessions_dir = config.SESSIONS_DIR if sessions_dir is None else Path(sessions_dir)
        self.workspace_dir = Path(workspace_dir) if workspace_dir is not None else Path.cwd()
        self.agent_discoverer = agent_discoverer
        self.catalog_reader = catalog_reader
        self.catalog_fetcher = catalog_fetcher
        self.catalog_saver = catalog_saver
        self.account_fetcher = account_fetcher
        self.custom_models_fetcher = custom_models_fetcher
        self.custom_cli_verifier = custom_cli_verifier
        self.custom_cli_resolver = custom_cli_resolver
        self.handoff_launcher = handoff_launcher
        self.directory_picker = directory_picker
        self.static_dir = static_dir if static_dir is not None else STATIC_DIR
        self.console = process_console if process_console is not None else DEFAULT_CONSOLE
        self.prefs_file = prefs_file if prefs_file is not None else WEB_PREFS_FILE
        self._shutdown_event = threading.Event()
        self._close_lock = threading.Lock()
        self._closed = False
        self._agents_cache: dict[str, dict[str, Any]] = {}
        self._agents_lock = threading.Lock()
        self._settings_lock = threading.RLock()

        self.bridge = (
            agent_bridge
            if agent_bridge is not None
            else AgentBridge(
                workspace_dir=self.workspace_dir,
                discoverer=agent_discoverer,
                custom_cli_loader=lambda: config.custom_cli_agents_map(self.config_loader()),
                custom_cli_resolver=custom_cli_resolver,
            )
        )
        self.session = CliSession(
            lambda _event: None,
            config_loader=config_loader,
            sessions_dir=self.sessions_dir,
            engine_kwargs=engine_kwargs,
            agent_bridge=self.bridge,
        )
        self.app = self._build_fastapi()

    def close(self) -> None:
        with self._close_lock:
            if self._closed:
                return
            self._closed = True
        self._shutdown_event.set()
        try:
            self.bridge.request_cancel()
            engine = self.session.engine
            if engine is not None:
                engine.stop()
            worker = self.session.worker
            if worker is not None and worker.is_alive():
                worker.join(timeout=5.0)
            self.bridge.cancel(join_timeout=5.0)
        except Exception:
            logger.warning("BoardroomWebApp session close failed", exc_info=True)

    def _enriched_status(self) -> dict[str, Any]:
        with self.session._event_condition:
            snap = self.session.status()
            snap["latest_seq"] = self.session._sequence
            snap["dropped_before_seq"] = self.session.dropped_before_seq
        engine = self.session.engine
        snap["next_action"] = _next_action(snap)
        snap["bridge_busy"] = self.bridge.is_busy()
        snap["cleanup_blocked"] = self.bridge.is_cleanup_blocked()
        if engine is not None:
            if isinstance(snap.get("state"), dict):
                with engine._lock:
                    snap["state"]["project"] = engine.project
                    snap["state"]["transcript"] = deepcopy(engine.transcript)
            snap["has_pending_user_messages"] = engine.has_pending_user_messages()
            snap["unanswered_questions"] = engine.unanswered_user_question_ids()
            snap["handoff_targets"] = engine.handoff_targets()
            snap["missing_round_roles"] = engine.missing_round_roles()
            snap["plan_review_present"] = bool(extract_plan_review(engine.summary_text or ""))
            snap["application_task"] = extract_application_task(engine.summary_text or "")
            try:
                catalog = self.catalog_reader()
                cfg = self.config_loader()
                entries = model_catalog.merged_models(catalog, cfg.get("custom_models") or [])
                snap["available_handoffs"] = session_service.available_handoff_options(engine, entries, PROVIDERS)
            except Exception:
                snap["available_handoffs"] = {}
        else:
            snap["has_pending_user_messages"] = False
            snap["unanswered_questions"] = []
            snap["handoff_targets"] = []
            snap["missing_round_roles"] = []
            snap["plan_review_present"] = False
            snap["application_task"] = ""
            snap["available_handoffs"] = {}
        return _sanitize(snap, self.session)

    def _clear_agent_caches(self) -> None:
        self.bridge.clear_catalog_cache()
        with self._agents_lock:
            self._agents_cache.clear()

    def _discover_agents(self, *, refresh: bool = False, agent: str | None = None) -> dict[str, dict[str, Any]]:
        cfg = self.config_loader()
        custom_map = config.custom_cli_agents_map(cfg)
        if agent is not None:
            if agent not in SUPPORTED_CLI_AGENTS and agent not in custom_map:
                raise _http_error(400, "invalid_agent", "Desteklenmeyen CLI ajanı.")
            targets: tuple[str, ...] = (agent,)
        else:
            targets = (*SUPPORTED_CLI_AGENTS, *sorted(custom_map.keys()))
        result: dict[str, dict[str, Any]] = {}
        for name in targets:
            if config.is_custom_cli_agent(name):
                # Passive inspection only — never auto-run unverified custom CLI commands.
                result[name] = passive_custom_cli_catalog(custom_map[name], executable_resolver=self.custom_cli_resolver)
                continue
            with self._agents_lock:
                cached = None if refresh else self._agents_cache.get(name)
            if cached is not None:
                result[name] = deepcopy(cached)
                continue
            try:
                info = self.bridge.discover_catalog(name, refresh=refresh)
            except AgentCleanupError as exc:
                raise _http_error(409, exc.code, str(exc)) from None
            except AgentCatalogError as exc:
                info = {
                    "agent": name, "available": False, "authenticated": False,
                    "readonly_supported": False, "readonly_reason": str(exc),
                    "use_sandbox_flag": False, "options": [], "error": str(exc),
                }
            with self._agents_lock:
                self._agents_cache[name] = deepcopy(info)
            result[name] = info
        return result

    def _validate_cli_roles(self, participants: list[dict[str, Any]], chair: dict[str, Any] | None) -> None:
        if self.bridge.is_cleanup_blocked():
            raise _http_error(
                409,
                "cleanup_failed",
                "Önceki CLI ajan süreç ağacının kapandığı doğrulanamadığı için yeni oturum engellendi.",
            )
        cli_roles = [p for p in participants if is_cli_agent_participant(p)]
        if isinstance(chair, dict) and is_cli_agent_participant(chair):
            cli_roles.append(chair)
        for role in cli_roles:
            agent = role["agent"]
            info = self._discover_agents(refresh=False, agent=agent)[agent]
            try:
                validate_agent_selection(agent, role.get("model", ""), role.get("reasoning_effort", ""), catalog=info)
            except AgentCatalogError as exc:
                raise _http_error(400, exc.code, str(exc)) from None

    def _pick_directory_local(self, initial: str = "") -> str | None:
        if callable(self.directory_picker):
            return self.directory_picker(initial)
        try:
            import tkinter as tk
            from tkinter import filedialog
            root = tk.Tk()
            root.withdraw()
            try:
                root.attributes("-topmost", True)
            except Exception:
                pass
            chosen = filedialog.askdirectory(initialdir=initial or str(self.workspace_dir), title="Hedef Çalışma Klasörü Seç")
            root.destroy()
            return chosen or None
        except Exception:
            return None

    def _build_fastapi(self) -> FastAPI:
        @asynccontextmanager
        async def lifespan(_app: FastAPI):
            try:
                yield
            finally:
                self.close()

        app = FastAPI(title="AI-Boardroom Local Web API", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)

        @app.middleware("http")
        async def security_middleware(request: Request, call_next):
            path = request.url.path
            if path.startswith("/api/"):
                err = verify_api_request(request, self.token)
                if err is not None:
                    return err
            else:
                host = request.headers.get("host")
                if host and not is_loopback_host(host):
                    return JSONResponse({"code": "forbidden_host", "message": "Yalnızca yerel erişim izinlidir."}, status_code=403)
            response = await call_next(request)
            response.headers.setdefault("X-Content-Type-Options", "nosniff")
            response.headers.setdefault("X-Frame-Options", "DENY")
            response.headers.setdefault("Referrer-Policy", "no-referrer")
            if path.startswith("/api/"):
                response.headers["Cache-Control"] = "no-store"
            return response

        @app.exception_handler(HTTPException)
        async def http_exc_handler(_request: Request, exc: HTTPException):
            detail = exc.detail if isinstance(exc.detail, dict) else {"code": "error", "message": str(exc.detail)}
            return JSONResponse(detail, status_code=exc.status_code)

        def _call_session(fn, *args, **kwargs):
            try:
                return fn(*args, **kwargs)
            except CommandError as exc:
                status = 409 if exc.code in ("session_busy", "session_locked", "invalid_state") else (
                    404 if exc.code in ("no_session", "session_not_found") else 400
                )
                raise _http_error(status, exc.code, str(exc)) from None
            except (AgentCatalogError, AgentTransportError) as exc:
                raise _http_error(400, exc.code, str(exc)) from None
            except ValueError as exc:
                raise _http_error(400, "invalid_params", str(exc)) from None

        @app.get("/api/bootstrap")
        def api_bootstrap():
            cfg = self.config_loader()
            sessions = session_service.list_sessions(self.sessions_dir)
            recovery = session_service.find_recoverable_session(sessions, allow_cli_agents=True)
            catalog = self.catalog_reader()
            with self._agents_lock:
                cached_agents = deepcopy(self._agents_cache)
            return {
                "version": "2.5.0",
                "status": self._enriched_status(),
                "settings": _masked_settings_view(cfg, custom_cli_resolver=self.custom_cli_resolver),
                "preferences": _load_web_prefs(self.prefs_file),
                "cli_agents": cached_agents,
                "catalog_checked_at": catalog.get("checked_at", ""),
                "history_count": len(sessions),
                "recovery_candidate": (
                    {
                        "session_id": recovery["name"],
                        "topic": recovery["topic"],
                        "completed_rounds": recovery["state"].get("completed_rounds", 0),
                        "rounds": recovery["state"].get("rounds", 0),
                        "status": recovery["state"].get("status", ""),
                    }
                    if recovery else None
                ),
            }

        @app.get("/api/status")
        def api_status():
            return self._enriched_status()

        @app.get("/api/events")
        async def api_events(request: Request, since_seq: int = Query(default=0, ge=0)):
            header_id = request.headers.get("last-event-id")
            if header_id and header_id.isdigit():
                cursor = max(since_seq, int(header_id))
            else:
                cursor = since_seq

            async def event_generator():
                nonlocal cursor
                pending_console: deque[dict[str, Any]] = deque(maxlen=250)
                console_lock = threading.Lock()

                def _on_console(entry: dict[str, Any]):
                    with console_lock:
                        pending_console.append(entry)
                    with self.session._event_condition:
                        self.session._event_condition.notify_all()

                unsubscribe_console = self.console.add_listener(_on_console)

                def _wait_next(seq: int, timeout: float) -> tuple[dict[str, Any], list[dict[str, Any]]]:
                    with self.session._event_condition:
                        self.session._event_condition.wait_for(
                            lambda: self.session._sequence > seq or bool(pending_console) or self._shutdown_event.is_set(),
                            timeout=timeout,
                        )
                        batch_data = self.session.events_since(seq)
                    with console_lock:
                        console_items = list(pending_console)
                        pending_console.clear()
                    return batch_data, console_items

                try:
                    initial = self._enriched_status()
                    yield f"event: snapshot\ndata: {json.dumps(initial, ensure_ascii=False)}\n\n"
                    if cursor == 0:
                        cursor = int(initial.get("latest_seq") or 0)
                    while not self._shutdown_event.is_set():
                        if await request.is_disconnected():
                            break
                        batch, console_items = await anyio.to_thread.run_sync(_wait_next, cursor, 10.0)
                        sent_any = False
                        for c_entry in console_items:
                            sent_any = True
                            yield f"event: console\ndata: {json.dumps(c_entry, ensure_ascii=False)}\n\n"
                        if batch["dropped_before_seq"] > cursor:
                            snap = self._enriched_status()
                            cursor = int(snap.get("latest_seq") or 0)
                            yield f"id: {cursor}\nevent: resync_required\ndata: {json.dumps(snap, ensure_ascii=False)}\n\n"
                            continue
                        events = batch.get("events") or []
                        for ev in events:
                            sent_any = True
                            seq = int(ev.get("seq") or cursor)
                            cursor = max(cursor, seq)
                            ev_name = str(ev.get("event") or "message")
                            payload = _sanitize(ev, self.session)
                            yield f"id: {seq}\nevent: {ev_name}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
                        if not sent_any:
                            yield ": keepalive\n\n"
                        await asyncio.sleep(0)
                finally:
                    unsubscribe_console()

            return StreamingResponse(
                event_generator(),
                media_type="text/event-stream",
                headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
            )

        @app.post("/api/session/start")
        def api_session_start(body: dict[str, Any]):
            cfg = self.config_loader()
            participants = body.get("participants")
            if participants is None:
                participants = deepcopy(cfg.get("personas") or [])
            chair = body.get("chair")
            if chair is None:
                chair = _normalize_chair_for_ui(cfg)
            allow_paid = _strict_bool(body.get("allow_paid"), "allow_paid", default=False)
            allow_fallback = _strict_bool(body.get("allow_fallback"), "allow_fallback", default=False)
            allow_custom_remote = _strict_bool(body.get("allow_custom_remote"), "allow_custom_remote", default=False)
            self._validate_cli_roles(participants, chair)
            with self.session._command_lock:
                # Reload latest saved settings before starting when idle.
                if not self.session._busy():
                    self.session.settings = None
                res = _call_session(
                    self.session.start,
                    project=body.get("project"),
                    participants=participants,
                    chair=chair,
                    rounds=body.get("rounds"),
                    mode=body.get("mode"),
                    allow_paid=allow_paid,
                    discussion_options=body.get("discussion_options"),
                    allow_fallback=allow_fallback,
                    allow_custom_remote=allow_custom_remote,
                )
            self.console.record("info", "session", f"Yeni müzakere oturumu başlatıldı ({res.get('rounds')} tur, {len(participants)} katılımcı).")
            return {"result": _sanitize(res, self.session), "status": self._enriched_status()}

        @app.post("/api/session/resume")
        def api_session_resume(body: dict[str, Any]):
            source = str(body.get("source") or "").strip()
            if not source:
                raise _http_error(400, "invalid_params", "Devam edilecek oturum kimliği zorunludur.")
            allow_paid = _strict_bool(body.get("allow_paid"), "allow_paid", default=False)
            allow_fallback = _strict_bool(body.get("allow_fallback"), "allow_fallback", default=False)
            allow_custom_remote = _strict_bool(body.get("allow_custom_remote"), "allow_custom_remote", default=False)
            entry = next((s for s in session_service.list_sessions(self.sessions_dir) if s["name"] == source), None)
            if entry is not None:
                st = entry["state"]
                self._validate_cli_roles(st.get("participants") or [], st.get("chair"))
            with self.session._command_lock:
                if not self.session._busy():
                    self.session.settings = None
                res = _call_session(
                    self.session.resume,
                    source=source,
                    allow_paid=allow_paid,
                    allow_fallback=allow_fallback,
                    allow_cli_agents=True,
                    allow_custom_remote=allow_custom_remote,
                )
            return {"result": _sanitize(res, self.session), "status": self._enriched_status()}

        @app.post("/api/session/message")
        def api_session_message(body: dict[str, Any]):
            res = _call_session(
                self.session.message,
                text=body.get("text"),
                kind=body.get("kind", "message"),
            )
            return {"result": res, "status": self._enriched_status()}

        @app.post("/api/session/cancel-decision")
        def api_cancel_decision(body: dict[str, Any]):
            decision_id = str(body.get("decision_id") or "").strip()
            if not decision_id:
                raise _http_error(400, "invalid_params", "İptal edilecek karar kimliği zorunludur.")
            res = _call_session(self.session.message, text=f"İPTAL: {decision_id}", kind="message")
            return {"result": res, "status": self._enriched_status()}

        @app.post("/api/session/continue")
        def api_session_continue(body: dict[str, Any] | None = None):
            payload = body or {}
            if payload.get("output_limit") is not None and self.session.engine is not None:
                self.session.engine.set_output_limit(payload["output_limit"])
            res = _call_session(self.session.continue_round)
            return {"result": res, "status": self._enriched_status()}

        @app.post("/api/session/extra-round")
        def api_session_extra_round(body: dict[str, Any]):
            res = _call_session(
                self.session.extra_round,
                participants=body.get("participants"),
                instruction=body.get("instruction", ""),
            )
            return {"result": res, "status": self._enriched_status()}

        @app.post("/api/session/approve-plan")
        def api_session_approve_plan(body: dict[str, Any] | None = None):
            payload = body or {}
            allow_unanswered = _strict_bool(payload.get("allow_unanswered_questions"), "allow_unanswered_questions", default=False)
            if payload.get("output_limit") is not None and self.session.engine is not None:
                self.session.engine.set_output_limit(payload["output_limit"])
            res = _call_session(
                self.session.approve,
                format_note=payload.get("format_note", ""),
                allow_unanswered_questions=allow_unanswered,
            )
            return {"result": res, "status": self._enriched_status()}

        @app.post("/api/session/skip-model")
        def api_skip_model(body: dict[str, Any]):
            request_id = str(body.get("request_id") or "").strip()
            engine = self.session.engine
            if engine is None or not request_id:
                raise _http_error(400, "invalid_state", "Atlanacak aktif model isteği bulunamadı.")
            ok = engine.request_skip_current_model(request_id)
            return {"accepted": bool(ok), "status": self._enriched_status()}

        @app.post("/api/session/model-handoff")
        def api_model_handoff(body: dict[str, Any]):
            engine = self.session.engine
            if engine is None:
                raise _http_error(404, "no_session", "Aktif oturum bulunamadı.")
            speaker = str(body.get("speaker") or "").strip()
            provider = str(body.get("provider") or "").strip()
            model = str(body.get("model") or body.get("id") or "").strip()
            if not speaker or not provider or not model:
                raise _http_error(400, "invalid_params", "speaker, provider ve model zorunludur.")
            cfg = self.config_loader()
            entries = model_catalog.merged_models(self.catalog_reader(), cfg.get("custom_models") or [])
            options = session_service.available_handoff_options(engine, entries, PROVIDERS).get(speaker, [])
            candidate = next((opt for opt in options if opt.get("provider") == provider and opt.get("id") == model), None)
            if candidate is None:
                raise _http_error(409, "invalid_state", "Bu rol veya model doğrulanmış devir seçenekleri arasında değil.")
            ok = engine.request_handoff(speaker, candidate)
            if not ok:
                raise _http_error(409, "invalid_state", "Bu rol veya model devir için uygun değil.")
            return {"accepted": True, "status": self._enriched_status()}

        @app.post("/api/session/stop")
        def api_session_stop():
            res = _call_session(self.session.stop)
            return {"result": res, "status": self._enriched_status()}

        @app.post("/api/session/plan-decision")
        def api_plan_decision(body: dict[str, Any]):
            action = body.get("action")
            session_id = body.get("session_id") or self.session.session_id
            if action == "save":
                fmt = str(body.get("format") or "md").lower()
                if fmt == "html":
                    if not session_id:
                        raise _http_error(404, "no_session", "Kaydedilecek oturum bulunamadı.")
                    path = _safe_session_dir(self.sessions_dir, str(session_id))
                    state = load_session_state(path)
                    if not state:
                        raise _http_error(404, "session_not_found", "Oturum kaydı bulunamadı.")
                    safe = _sanitize(state, self.session, path)
                    return {
                        "action": "save",
                        "format": "html",
                        "filename": f"{session_id}.html",
                        "mime_type": "text/html; charset=utf-8",
                        "content": build_readable_html(safe),
                    }
                res = _call_session(self.session.plan_decision, action="save", session_id=session_id, format=fmt)
                return {
                    **res,
                    "filename": f"{res.get('session_id', 'plan')}.{fmt}",
                    "mime_type": "application/json; charset=utf-8" if fmt == "json" else "text/markdown; charset=utf-8",
                }

            if action == "revise":
                allow_paid = _strict_bool(body.get("allow_paid"), "allow_paid", default=False)
                allow_custom_remote = _strict_bool(body.get("allow_custom_remote"), "allow_custom_remote", default=False)
                with self.session._command_lock:
                    if not self.session._busy():
                        self.session.settings = None
                    res = _call_session(
                        self.session.plan_decision,
                        action="revise",
                        session_id=session_id,
                        revision_note=body.get("revision_note", ""),
                        allow_paid=allow_paid,
                        allow_custom_remote=allow_custom_remote,
                    )
                return {"result": _sanitize(res, self.session), "status": self._enriched_status()}

            if action == "handoff":
                confirmed = _strict_bool(body.get("confirmed_by_user"), "confirmed_by_user", default=False)
                target_agent = body.get("target_agent")
                workspace_path = body.get("workspace_path")
                res = _call_session(
                    self.session.plan_decision,
                    action="handoff",
                    session_id=session_id,
                    target_agent=target_agent,
                    workspace_path=workspace_path,
                )
                if not confirmed:
                    return {"result": _sanitize(res, self.session), "launched": False}
                if target_agent not in SUPPORTED_CLI_AGENTS:
                    raise _http_error(400, "invalid_handoff", "Kodlama devri yalnızca yerleşik Codex veya Antigravity CLI ile yapılabilir.")
                handoff_model = str(body.get("model") or "").strip()
                handoff_effort = str(body.get("reasoning_effort") or "").strip()
                if handoff_model or handoff_effort:
                    live_info = self._discover_agents(refresh=True, agent=target_agent)[target_agent]
                    try:
                        validate_agent_selection(target_agent, handoff_model, handoff_effort, catalog=live_info)
                    except AgentCatalogError as exc:
                        raise _http_error(400, exc.code, str(exc)) from None
                selection = {
                    "agent": target_agent,
                    "model": body.get("model"),
                    "reasoning_effort": body.get("reasoning_effort"),
                    "workspace_path": workspace_path,
                    "confirmed_by_user": True,
                }
                sdir = _safe_session_dir(self.sessions_dir, str(session_id)) if session_id else None
                try:
                    launch_info = self.handoff_launcher(res, selection, session_dir=sdir)
                except ValueError as exc:
                    raise _http_error(400, "invalid_handoff", str(exc)) from None
                except Exception as exc:
                    raise _http_error(500, "launch_failed", f"Kodlama ajanı başlatılamadı ({type(exc).__name__}).") from None
                return {"result": _sanitize(res, self.session), "launch": launch_info, "launched": True}

            raise _http_error(400, "invalid_params", "action save, revise veya handoff olmalı.")

        @app.get("/api/sessions")
        def api_sessions(q: str = "", status: str = ""):
            items = session_service.list_sessions(self.sessions_dir)
            query = q.strip().casefold()
            wanted_status = status.strip().lower()
            out = []
            for item in items:
                st = item["state"]
                sid = item["name"]
                topic = str(item.get("topic") or st.get("project") or "")
                st_status = str(st.get("status") or "")
                is_revision = bool(st.get("revised_from"))
                if query and query not in topic.casefold() and query not in sid.casefold():
                    continue
                if wanted_status == "completed" and st_status != "completed":
                    continue
                if wanted_status == "incomplete" and st_status == "completed":
                    continue
                if wanted_status == "revision" and not is_revision:
                    continue
                out.append({
                    "session_id": sid,
                    "topic": topic,
                    "timestamp": st.get("timestamp") or "",
                    "status": st_status,
                    "rounds": st.get("rounds", 0),
                    "completed_rounds": st.get("completed_rounds", 0),
                    "plan_version": st.get("plan_version", 1),
                    "revised_from": st.get("revised_from"),
                    "resumed_from": st.get("resumed_from"),
                    "resumable": bool(item["resumable"] and session_service.can_resume_session(st, allow_cli_agents=True)),
                    "has_summary": bool(st.get("summary")),
                    "participants": [
                        {
                            "name": p.get("name", ""),
                            "kind": p.get("kind", "api"),
                            "agent": p.get("agent"),
                            "provider": p.get("provider"),
                            "model": p.get("model", ""),
                            "reasoning_effort": p.get("reasoning_effort"),
                        }
                        for p in (st.get("participants") or [])
                    ],
                    "chair": st.get("chair") or {"kind": "api", "provider": st.get("summary_provider"), "model": st.get("summary_model")},
                })
            return {"sessions": _sanitize(out, self.session)}

        @app.get("/api/sessions/{session_id}")
        def api_session_detail(session_id: str):
            path = _safe_session_dir(self.sessions_dir, session_id)
            state = load_session_state(path)
            if not state:
                raise _http_error(404, "session_not_found", "Oturum kaydı okunamadı.")
            safe = _sanitize(state, self.session, path)
            return {
                "session_id": session_id,
                "state": safe,
                "resumable": bool(session_service.can_resume_session(state, allow_cli_agents=True)),
                "application_task": extract_application_task(safe.get("summary") or ""),
            }

        @app.get("/api/sessions/{session_id}/export")
        def api_session_export(session_id: str, format: str = Query(default="md")):
            fmt = format.lower()
            if fmt == "html":
                path = _safe_session_dir(self.sessions_dir, session_id)
                state = load_session_state(path)
                if not state:
                    raise _http_error(404, "session_not_found", "Oturum kaydı okunamadı.")
                html = build_readable_html(_sanitize(state, self.session, path))
                return HTMLResponse(
                    html,
                    headers={"Content-Disposition": f'attachment; filename="{session_id}.html"'},
                )
            res = _call_session(self.session.export, format=fmt, session_id=session_id)
            media = "application/json; charset=utf-8" if fmt == "json" else "text/markdown; charset=utf-8"
            return PlainTextResponse(
                res["content"],
                media_type=media,
                headers={"Content-Disposition": f'attachment; filename="{session_id}.{fmt}"'},
            )

        @app.delete("/api/sessions/{session_id}")
        def api_session_delete(session_id: str):
            if self.session._busy() and self.session.session_id == session_id:
                raise _http_error(409, "session_busy", "Aktif çalışan oturum silinemez.")
            deleted = session_service.delete_sessions(self.sessions_dir, [session_id])
            if not deleted:
                raise _http_error(404, "session_not_found", "Silinecek oturum bulunamadı.")
            return {"deleted": deleted}

        @app.get("/api/settings")
        def api_get_settings():
            return _masked_settings_view(self.config_loader(), custom_cli_resolver=self.custom_cli_resolver)

        @app.put("/api/settings")
        def api_put_settings(body: dict[str, Any]):
            if self.session._busy():
                raise _http_error(409, "session_busy", "Oturum sürerken kalıcı ayarlar değiştirilemez.")
            with self._settings_lock:
                current = deepcopy(self.config_loader())

                if "rounds" in body:
                    rounds = body["rounds"]
                    if type(rounds) is not int or not 1 <= rounds <= 10:
                        raise _http_error(400, "invalid_params", "Tur sayısı 1 ile 10 arasında olmalıdır.")
                    current["rounds"] = rounds

                if "personas" in body:
                    personas = body["personas"]
                    if not isinstance(personas, list) or not personas:
                        raise _http_error(400, "invalid_params", "En az bir katılımcı tanımlanmalıdır.")
                    issue = session_service.validate_participants(personas)
                    if issue is not None:
                        raise _http_error(400, issue.code, issue.message)
                    current["personas"] = deepcopy(personas)

                if "chair" in body and isinstance(body["chair"], dict):
                    chair = body["chair"]
                    if chair.get("kind") == "cli_agent":
                        current["chair"] = {
                            "kind": "cli_agent",
                            "agent": str(chair.get("agent") or ""),
                            "model": str(chair.get("model") or ""),
                            "reasoning_effort": str(chair.get("reasoning_effort") or "default"),
                        }
                    else:
                        current.pop("chair", None)
                        current["summary_provider"] = str(chair.get("provider") or current.get("summary_provider", "openrouter"))
                        current["summary_model"] = str(chair.get("model") or current.get("summary_model", config.OPENROUTER_MODELS[0]))

                if "routing" in body and isinstance(body["routing"], dict):
                    merged_routing = {**deepcopy(config.DEFAULT_ROUTING), **(current.get("routing") or {})}
                    for key in (
                        "mode", "paid_enabled", "paid_plan_only", "automatic_fallback", "free_catalog_fallback",
                        "free_interval_seconds", "paid_interval_seconds", "response_timeout_seconds",
                    ):
                        if key in body["routing"]:
                            merged_routing[key] = body["routing"][key]
                    current["routing"] = merged_routing

                if "discussion_options" in body and isinstance(body["discussion_options"], dict):
                    current["discussion_options"] = normalize_plan_options(body["discussion_options"])

                if "custom_models" in body and isinstance(body["custom_models"], list):
                    current["custom_models"] = deepcopy(body["custom_models"])

                if "custom_providers" in body:
                    raw_providers = body["custom_providers"]
                    if not isinstance(raw_providers, list):
                        raise _http_error(400, "invalid_params", "custom_providers bir liste olmalıdır.")
                    existing_by_id = {
                        entry["id"]: entry
                        for entry in config.normalize_custom_providers(current.get("custom_providers"))
                    }
                    merged_entries = []
                    for item in raw_providers:
                        if not isinstance(item, dict):
                            raise _http_error(400, "invalid_params", "Her özel sağlayıcı kaydı bir nesne olmalıdır.")
                        pid = str(item.get("id") or "").strip().lower()
                        if pid.startswith(config.CUSTOM_PROVIDER_PREFIX):
                            pid = pid[len(config.CUSTOM_PROVIDER_PREFIX):]
                        clear_key = bool(item.get("clear_api_key"))
                        incoming_key = str(item.get("api_key") or "").strip()
                        existing_entry = existing_by_id.get(pid)
                        try:
                            incoming_url = config.normalize_custom_provider_url(str(item.get("base_url") or ""))
                        except ValueError as exc:
                            raise _http_error(400, "invalid_params", str(exc)) from None
                        same_endpoint = bool(existing_entry and existing_entry.get("base_url") == incoming_url)
                        if clear_key:
                            effective_key = ""
                        elif incoming_key:
                            effective_key = incoming_key
                        elif same_endpoint:
                            effective_key = existing_entry.get("api_key", "")
                        else:
                            # base_url değiştiyse eski sunucunun API anahtarı yeni sunucuya taşınmaz.
                            effective_key = ""
                        merged_entries.append({
                            "id": pid,
                            "name": item.get("name", pid),
                            "base_url": incoming_url,
                            "api_key": effective_key,
                            "default_model": item.get("default_model", ""),
                        })
                    try:
                        current["custom_providers"] = config.normalize_custom_providers(merged_entries, strict=True)
                    except ValueError as exc:
                        raise _http_error(400, "invalid_params", str(exc)) from None

                cli_changed = False
                if "custom_cli_agents" in body:
                    raw_clis = body["custom_cli_agents"]
                    if not isinstance(raw_clis, list):
                        raise _http_error(400, "invalid_params", "custom_cli_agents bir liste olmalıdır.")
                    existing_clis = {
                        entry["id"]: entry
                        for entry in config.normalize_custom_cli_agents(current.get("custom_cli_agents"))
                    }
                    sanitized_input = []
                    for item in raw_clis:
                        if not isinstance(item, dict):
                            raise _http_error(400, "invalid_params", "Her özel CLI ajanı bir nesne olmalıdır.")
                        # Never trust client-supplied verification fields!
                        clean_item = {
                            k: v for k, v in item.items()
                            if k not in ("verified_digest", "verified_at", "verified_options")
                        }
                        sanitized_input.append(clean_item)
                    try:
                        normalized_clis = config.normalize_custom_cli_agents(sanitized_input, strict=True)
                    except ValueError as exc:
                        raise _http_error(400, "invalid_params", str(exc)) from None
                    # Preserve server-side verification ONLY when the profile's canonical digest is unchanged.
                    for entry in normalized_clis:
                        prev = existing_clis.get(entry["id"])
                        if prev and prev.get("verified_digest"):
                            resolved = self.custom_cli_resolver(entry["command"])
                            if resolved:
                                try:
                                    live_digest = compute_custom_cli_digest(entry, resolved)
                                except OSError:
                                    live_digest = ""
                                if live_digest and live_digest == prev["verified_digest"]:
                                    entry["verified_digest"] = prev["verified_digest"]
                                    entry["verified_at"] = prev.get("verified_at", "")
                                    entry["verified_options"] = deepcopy(prev.get("verified_options") or [])
                    current["custom_cli_agents"] = normalized_clis
                    cli_changed = True

                # API keys: never blank an existing key unless explicitly listed in clear_api_keys.
                for field_in, clear_in, cfg_key in (
                    ("api_keys_update", "clear_api_keys", "api_keys"),
                    ("paid_api_keys_update", "clear_paid_api_keys", "paid_api_keys"),
                ):
                    bucket = dict(current.get(cfg_key) or {})
                    clear_list = body.get(clear_in)
                    if isinstance(clear_list, list):
                        for prov in clear_list:
                            if prov in PROVIDERS:
                                bucket[prov] = ""
                    updates = body.get(field_in)
                    if isinstance(updates, dict):
                        for prov, val in updates.items():
                            if prov not in PROVIDERS or not isinstance(val, str):
                                continue
                            cleaned = val.strip()
                            if cleaned:
                                bucket[prov] = cleaned
                    current[cfg_key] = bucket

                self.config_saver(current)
                if cli_changed:
                    self._clear_agent_caches()
                with self.session._command_lock:
                    if not self.session._busy():
                        self.session.settings = None
                return _masked_settings_view(self.config_loader(), custom_cli_resolver=self.custom_cli_resolver)

        @app.post("/api/custom-cli-agents/verify")
        def api_verify_custom_cli_agent(body: dict[str, Any]):
            if not isinstance(body, dict):
                raise _http_error(400, "invalid_params", "İstek gövdesi nesne olmalıdır.")
            confirmed = _strict_bool(body.get("confirmed_by_user"), "confirmed_by_user", default=False)
            if not confirmed:
                raise _http_error(
                    400,
                    "confirmation_required",
                    "Üçüncü taraf CLI doğrulaması için açık kullanıcı onayı (confirmed_by_user=true) zorunludur.",
                )
            raw_id = str(body.get("id") or body.get("agent_id") or "").strip().lower()
            if raw_id.startswith(config.CUSTOM_CLI_PREFIX):
                raw_id = raw_id[len(config.CUSTOM_CLI_PREFIX):]
            if not raw_id:
                raise _http_error(400, "invalid_params", "Doğrulanacak CLI profili kimliği zorunludur.")
            test_model = str(body.get("model") or "").strip()
            test_effort = str(body.get("effort") or "").strip()

            with self._settings_lock:
                cfg_before = deepcopy(self.config_loader())
                clis_before = config.normalize_custom_cli_agents(cfg_before.get("custom_cli_agents"))
                profile = next((item for item in clis_before if item["id"] == raw_id), None)
                if profile is None:
                    raise _http_error(404, "custom_cli_missing", f"Özel CLI profili bulunamadı: {raw_id}. Önce kaydedin.")
                profile_snapshot = deepcopy(profile)

            def _revoke_verification() -> None:
                with self._settings_lock:
                    cfg_rev = deepcopy(self.config_loader())
                    clis_rev = config.normalize_custom_cli_agents(cfg_rev.get("custom_cli_agents"))
                    changed = False
                    for item in clis_rev:
                        if item["id"] == raw_id and (item.get("verified_digest") or item.get("verified_options")):
                            item["verified_digest"] = ""
                            item["verified_at"] = ""
                            item["verified_options"] = []
                            changed = True
                    if changed:
                        cfg_rev["custom_cli_agents"] = clis_rev
                        self.config_saver(cfg_rev)
                        self._clear_agent_caches()
                        with self.session._command_lock:
                            if not self.session._busy():
                                self.session.settings = None

            try:
                result = self.custom_cli_verifier(
                    profile_snapshot,
                    test_model=test_model,
                    test_effort=test_effort,
                    executable_resolver=self.custom_cli_resolver,
                )
            except AgentCleanupError as exc:
                _revoke_verification()
                raise _http_error(409, exc.code, str(exc)) from None
            except AgentTransportError as exc:
                _revoke_verification()
                raise _http_error(400, exc.code, str(exc)) from None
            except Exception as exc:
                _revoke_verification()
                raise _http_error(500, "verification_failed", f"CLI doğrulaması tamamlanamadı ({type(exc).__name__}).") from None

            with self._settings_lock:
                cfg_now = deepcopy(self.config_loader())
                clis_now = config.normalize_custom_cli_agents(cfg_now.get("custom_cli_agents"))
                target = next((item for item in clis_now if item["id"] == raw_id), None)
                if target is None:
                    raise _http_error(409, "profile_changed", "Doğrulama sırasında profil silindi.")
                resolved_now = self.custom_cli_resolver(target["command"])
                if not resolved_now or compute_custom_cli_digest(target, resolved_now) != result["verified_digest"]:
                    raise _http_error(409, "profile_changed", "Doğrulama sırasında profil veya CLI dosyası değişti; lütfen yeniden test edin.")
                new_opt = result["verified_option"]
                existing_opts = (
                    list(target.get("verified_options") or [])
                    if target.get("verified_digest") == result["verified_digest"]
                    else []
                )
                if not any(o.get("model") == new_opt["model"] and o.get("effort") == new_opt["effort"] for o in existing_opts):
                    existing_opts.append(new_opt)
                target["verified_digest"] = result["verified_digest"]
                target["verified_at"] = result["verified_at"]
                target["verified_options"] = existing_opts
                cfg_now["custom_cli_agents"] = clis_now
                self.config_saver(cfg_now)
                self._clear_agent_caches()
                with self.session._command_lock:
                    if not self.session._busy():
                        self.session.settings = None
                updated_settings = _masked_settings_view(self.config_loader(), custom_cli_resolver=self.custom_cli_resolver)

            self.console.record("info", "custom-cli", f"{profile_snapshot['name']} doğrulandı ({new_opt['label']}).")
            return {
                "verification": result,
                "settings": updated_settings,
            }

        @app.post("/api/custom-providers/models")
        def api_custom_provider_models(body: dict[str, Any]):
            if not isinstance(body, dict):
                raise _http_error(400, "invalid_params", "İstek gövdesi nesne olmalıdır.")
            cfg = self.config_loader()
            stored_map = config.custom_providers_map(cfg)
            provider_id = str(body.get("provider_id") or "").strip().lower()
            stored = None
            if provider_id:
                key_name = provider_id if provider_id.startswith(config.CUSTOM_PROVIDER_PREFIX) else f"{config.CUSTOM_PROVIDER_PREFIX}{provider_id}"
                stored = stored_map.get(key_name)
            raw_url = str(body.get("base_url") or (stored.get("base_url") if stored else "") or "").strip()
            try:
                clean_url = config.normalize_custom_provider_url(raw_url)
            except ValueError as exc:
                raise _http_error(400, "invalid_params", str(exc)) from None
            clear_key = bool(body.get("clear_api_key"))
            incoming_key = str(body.get("api_key") or "").strip()
            same_stored_url = bool(stored and stored.get("base_url") == clean_url)
            if clear_key:
                effective_key = ""
            elif incoming_key:
                effective_key = incoming_key
            elif same_stored_url:
                effective_key = stored.get("api_key", "")
            else:
                # Kayıtlı anahtar yalnızca aynı doğrulanmış base_url için yeniden kullanılır.
                effective_key = ""
            try:
                models = self.custom_models_fetcher(clean_url, api_key=effective_key)
            except ValueError as exc:
                raise _http_error(400, "invalid_params", str(exc)) from None
            except Exception as exc:
                safe_msg = sanitize_state_for_export(str(exc), secrets=(effective_key,) if effective_key else ())
                raise _http_error(502, "custom_models_fetch_failed", safe_msg or "Model listesi alınamadı.") from None
            return {
                "base_url": clean_url,
                "is_local": config.is_loopback_url(clean_url),
                "models": models,
            }

        @app.get("/api/agents")
        def api_agents(refresh: bool = False, agent: str | None = None):
            return {"agents": self._discover_agents(refresh=refresh, agent=agent)}

        @app.get("/api/models")
        def api_models():
            cfg = self.config_loader()
            catalog = self.catalog_reader()
            entries = model_catalog.merged_models(catalog, cfg.get("custom_models") or [])
            return {
                "checked_at": catalog.get("checked_at", ""),
                "models": [
                    {**entry, "price_label": model_catalog.price_label(entry)}
                    for entry in entries
                ],
            }

        @app.post("/api/models/refresh")
        def api_models_refresh():
            try:
                data = self.catalog_fetcher()
                self.catalog_saver(data)
            except Exception as exc:
                raise _http_error(502, "catalog_refresh_failed", f"OpenRouter model kataloğu yenilenemedi ({type(exc).__name__}).") from None
            cfg = self.config_loader()
            entries = model_catalog.merged_models(data, cfg.get("custom_models") or [])
            return {
                "checked_at": data.get("checked_at", ""),
                "models": [
                    {**entry, "price_label": model_catalog.price_label(entry)}
                    for entry in entries
                ],
            }

        @app.post("/api/account")
        def api_account(body: dict[str, Any] | None = None):
            payload = body or {}
            source = str(payload.get("source") or "free")
            management_key = str(payload.get("management_key") or "").strip()
            cfg = self.config_loader()
            keys = cfg.get("paid_api_keys") if source == "paid" else cfg.get("api_keys")
            api_key = str((keys or {}).get("openrouter") or "").strip()
            if not api_key:
                return {"quota_error": "Seçili katmanda OpenRouter API anahtarı yok.", "credits_error": "API anahtarı gerekli."}
            try:
                data = self.account_fetcher(api_key, management_key)
                return _sanitize(data, self.session)
            except Exception:
                return {"quota_error": "Sorgu tamamlanamadı.", "credits_error": "Sorgu tamamlanamadı."}

        @app.get("/api/console")
        def api_console(limit: int = Query(default=250, ge=1, le=400)):
            return {"entries": self.console.entries(limit=limit)}

        @app.post("/api/console/clear")
        def api_console_clear():
            cleared_up_to = self.console.clear()
            return {"cleared": True, "cleared_up_to": cleared_up_to}

        @app.get("/api/preferences")
        def api_get_preferences():
            return _load_web_prefs(self.prefs_file)

        @app.put("/api/preferences")
        def api_put_preferences(body: dict[str, Any]):
            if not isinstance(body, dict):
                raise _http_error(400, "invalid_params", "Tercihler nesne olmalıdır.")
            return _save_web_prefs(body, self.prefs_file)

        @app.post("/api/pick-directory")
        def api_pick_directory(body: dict[str, Any] | None = None):
            initial = str((body or {}).get("initial") or "").strip()
            chosen = self._pick_directory_local(initial)
            return {"path": chosen}

        @app.get("/favicon.ico")
        def serve_favicon():
            if APP_ICON_PATH.is_file():
                return FileResponse(str(APP_ICON_PATH), media_type="image/x-icon")
            raise _http_error(404, "not_found", "Simge bulunamadı.")

        # Serve built frontend SPA when present.
        assets_dir = self.static_dir / "assets"
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

        @app.get("/{full_path:path}")
        def serve_spa(full_path: str):
            if full_path.startswith("api/"):
                raise _http_error(404, "not_found", "API uç noktası bulunamadı.")
            index_file = self.static_dir / "index.html"
            if not index_file.is_file():
                return HTMLResponse(
                    "<html><body style='font-family:sans-serif;padding:32px'>"
                    "<h2>AI-Boardroom Web Arayüzü henüz derlenmemiş</h2>"
                    "<p><code>cd frontend &amp;&amp; npm run build</code> komutunu çalıştırın.</p>"
                    "</body></html>",
                    status_code=503,
                )
            html = index_file.read_text(encoding="utf-8")
            prefs = _load_web_prefs(self.prefs_file)
            meta = (
                f'<meta name="boardroom-token" content="{self.token}">\n'
                f'  <meta name="boardroom-theme" content="{prefs["theme"]}">'
            )
            if "</head>" in html:
                html = html.replace("</head>", f"  {meta}\n</head>", 1)
            else:
                html = meta + html
            return HTMLResponse(html, headers={"Cache-Control": "no-store"})

        return app


def create_app(**kwargs) -> tuple[FastAPI, BoardroomWebApp]:
    wrapper = BoardroomWebApp(**kwargs)
    return wrapper.app, wrapper
