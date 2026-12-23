"""Official Model Context Protocol (MCP) stdio server for AI-Boardroom v2.2.0.

Reuses CliSession, DiscussionEngine, session_service, and AgentBridge without
reimplementing discussion, persistence, or cost-control logic.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
from pathlib import Path
import sys
from typing import Any

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ResourceError, ResourceNotFoundError, ToolError
from mcp.types import ToolAnnotations

from . import config, session_service
from .agent_bridge import AgentBridge
from .agent_catalog import SUPPORTED_CLI_AGENTS, discover_agent_catalog
from .agent_transport import NESTED_MCP_ENV, AgentCleanupError
from .cli_session import CliSession, CommandError
from .model_catalog import cached_catalog, filter_catalog_entries
from .negotiation import META_BLOCK_MARKER
from .plan_options import PLAN_REVIEW_MARKER
from .prompts import FLOW_REVIEW
from .session_log import load_session_report, local_agent_secrets, sanitize_state_for_export


logger = logging.getLogger(__name__)

MAX_WAIT_SECONDS = 60.0


class McpToolError(ToolError):
    """Structured MCP tool error with stable machine-readable code."""

    def __init__(self, code: str, message: str):
        super().__init__(f"[{code}] {message}")
        self.code = code
        self.message = message


def _check_nested_mcp() -> None:
    if os.environ.get(NESTED_MCP_ENV) == "1":
        raise McpToolError(
            "nested_mcp_forbidden",
            "Alt ajan süreçlerinden iç içe AI-Boardroom oturumu başlatılamaz.",
        )


def _require_active_session_id(session: CliSession, session_id: str) -> None:
    if not isinstance(session_id, str) or not session_id.strip():
        raise McpToolError("invalid_params", "session_id zorunludur.")
    if session.session_id is None:
        raise McpToolError("no_session", "Henüz aktif bir tartışma oturumu yok.")
    if session_id.strip() != session.session_id:
        raise McpToolError("session_mismatch", "Verilen session_id aktif oturumla eşleşmiyor.")


def _next_action(status_payload: dict[str, Any]) -> str:
    if status_payload.get("pending_participant_request"):
        req = status_payload["pending_participant_request"]
        if req.get("kind") == "external":
            return "submit_participant_response"
        return "wait_cli_agent"
    if status_payload.get("pending_chair_request"):
        req = status_payload["pending_chair_request"]
        if req.get("kind") == "external":
            return "submit_chair_plan"
        return "wait_cli_agent"
    state = status_payload.get("state") or {}
    st = state.get("status")
    if st == "awaiting_plan":
        return "request_plan_or_extra_round"
    if st in ("paused", "round_incomplete"):
        return "continue_or_message"
    if st == "completed":
        return "plan_decision_save_revise_or_handoff"
    if st in ("running", "summarizing"):
        return "wait"
    if st is None:
        return "start_or_resume"
    return "inspect_status"


def _run_controller(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except CommandError as exc:
        raise McpToolError(exc.code, str(exc)) from None


def _sanitize_payload(payload: Any, session: CliSession) -> Any:
    secrets = session.engine.export_secrets() if session.engine is not None else ()
    return sanitize_state_for_export(payload, secrets=secrets)


class BoardroomMcpApp:
    """Binds a single CliSession + AgentBridge instance to an official MCPServer."""

    def __init__(
        self,
        *,
        config_loader=config.load_config,
        sessions_dir: str | Path | None = None,
        workspace_dir: str | Path | None = None,
        engine_kwargs: dict[str, Any] | None = None,
        agent_bridge: AgentBridge | None = None,
        agent_discoverer=discover_agent_catalog,
        catalog_reader=cached_catalog,
    ):
        self.sessions_dir = config.SESSIONS_DIR if sessions_dir is None else Path(sessions_dir)
        self.agent_discoverer = agent_discoverer
        self.catalog_reader = catalog_reader
        self.bridge = (
            agent_bridge
            if agent_bridge is not None
            else AgentBridge(
                workspace_dir=workspace_dir,
                discoverer=agent_discoverer,
                custom_cli_loader=lambda: config.custom_cli_agents_map(config_loader()),
            )
        )
        self.session = CliSession(
            lambda _event: None,
            config_loader=config_loader,
            sessions_dir=self.sessions_dir,
            engine_kwargs=engine_kwargs,
            agent_bridge=self.bridge,
        )
        self.server = MCPServer(
            name="ai-boardroom",
            instructions=(
                "AI-Boardroom çoklu-model müzakere ve karar sunucusu. "
                "Ücretli API, model değişikliği, plan üretimi ve kodlama devri için açık kullanıcı onayı alın. "
                "boardroom_plan_decision(action='handoff') yalnızca doğrulanmış devir paketi döndürür; "
                "kodlamayı kullanıcı onayı olmadan başlatmayın."
            ),
        )
        self._register_tools()
        self._register_resources()
        self._register_prompts()

    def close(self) -> None:
        self.session.close()

    def _enriched_status(self) -> dict[str, Any]:
        snap = self.session.status()
        events_meta = self.session.events_since(self.session._sequence)
        snap["latest_seq"] = events_meta["latest_seq"]
        snap["dropped_before_seq"] = events_meta["dropped_before_seq"]
        snap["next_action"] = _next_action(snap)
        return _sanitize_payload(snap, self.session)

    def _run_for_session(self, session_id: str, fn, *args, **kwargs):
        """Atomically verify active session_id and invoke controller action under _command_lock."""
        with self.session._command_lock:
            _require_active_session_id(self.session, session_id)
            return _run_controller(fn, *args, **kwargs)

    def _register_tools(self) -> None:
        srv = self.server

        @srv.tool(
            name="boardroom_list_agents",
            title="Abonelik Ajanlarını Listele",
            description="Yerel Codex ve Antigravity CLI erişimi, oturum durumu, salt okunur sınırı ve canlı model/düşünme seçeneklerini listeler.",
            annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
            structured_output=True,
        )
        def boardroom_list_agents(agent: str | None = None) -> dict[str, Any]:
            targets = SUPPORTED_CLI_AGENTS if agent is None else (agent,)
            for target in targets:
                if target not in SUPPORTED_CLI_AGENTS:
                    raise McpToolError("invalid_params", "agent codex veya antigravity olmalı.")
            agents = {}
            for target in targets:
                try:
                    agents[target] = self.bridge.discover_catalog(target, refresh=True)
                except AgentCleanupError as exc:
                    raise McpToolError(exc.code, str(exc)) from None
            return _sanitize_payload({"agents": agents}, self.session)

        @srv.tool(
            name="boardroom_list_models",
            title="API Model Kataloğunu Listele",
            description="OpenRouter ve kayıtlı yerel API modellerini ücretsiz/ücretli katmanına göre listeler.",
            annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
            structured_output=True,
        )
        def boardroom_list_models(mode: str = "all") -> dict[str, Any]:
            if mode not in ("free", "paid", "all"):
                raise McpToolError("invalid_params", "mode free, paid veya all olmalı.")
            cfg = self.session._settings()
            catalog = self.catalog_reader()
            entries = filter_catalog_entries(catalog, cfg.get("custom_models", []))
            if mode != "all":
                entries = [e for e in entries if (e.get("tier") == "free") == (mode == "free")]
            return _sanitize_payload(
                {"mode": mode, "checked_at": catalog.get("checked_at", ""), "models": entries},
                self.session,
            )

        @srv.tool(
            name="boardroom_configure_roster",
            title="Kurul Kadrosunu Yapılandır",
            description="Katılımcıları (api, external, cli_agent) ve başkanı yapılandırır veya mevcut kadroyu döndürür.",
            annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=True, open_world_hint=False),
            structured_output=True,
        )
        def boardroom_configure_roster(
            participants: list[dict[str, Any]] | None = None,
            chair: dict[str, Any] | None = None,
        ) -> dict[str, Any]:
            res = _run_controller(self.session.participants, participants=participants, chair=chair)
            return _sanitize_payload(res, self.session)

        @srv.tool(
            name="boardroom_start",
            title="Yeni Kurul Oturumu Başlat",
            description=(
                "Yeni bir AI-Boardroom tartışma oturumu başlatır. Otomatik model değişimi varsayılan kapalıdır "
                "(allow_fallback=False) ve ücretli API çağrısı için açık allow_paid=True gerekir."
            ),
            annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=True),
            structured_output=True,
        )
        def boardroom_start(
            project: str,
            participants: list[dict[str, Any]] | None = None,
            chair: dict[str, Any] | None = None,
            rounds: int | None = None,
            mode: str | None = None,
            allow_paid: bool = False,
            allow_fallback: bool = False,
            allow_custom_remote: bool = False,
            discussion_options: dict[str, Any] | None = None,
        ) -> dict[str, Any]:
            _check_nested_mcp()
            res = _run_controller(
                self.session.start,
                project=project,
                participants=participants,
                chair=chair,
                rounds=rounds,
                mode=mode,
                allow_paid=allow_paid,
                allow_fallback=allow_fallback,
                allow_custom_remote=allow_custom_remote,
                discussion_options=discussion_options,
            )
            status = self._enriched_status()
            return _sanitize_payload(
                {**res, "latest_seq": status["latest_seq"], "next_action": status["next_action"]},
                self.session,
            )

        @srv.tool(
            name="boardroom_resume",
            title="Yarım Oturumu Sürdür",
            description="Kaydedilmiş yarım bir oturumu kaynak kaydı bozmadan yeni bir oturum kimliğiyle sürdürür.",
            annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=True),
            structured_output=True,
        )
        def boardroom_resume(
            source: str,
            allow_paid: bool = False,
            allow_fallback: bool = False,
            allow_cli_agents: bool = True,
            allow_custom_remote: bool = False,
        ) -> dict[str, Any]:
            _check_nested_mcp()
            res = _run_controller(
                self.session.resume,
                source=source,
                allow_paid=allow_paid,
                allow_fallback=allow_fallback,
                allow_cli_agents=allow_cli_agents,
                allow_custom_remote=allow_custom_remote,
            )
            status = self._enriched_status()
            return _sanitize_payload(
                {**res, "latest_seq": status["latest_seq"], "next_action": status["next_action"]},
                self.session,
            )

        @srv.tool(
            name="boardroom_status",
            title="Oturum Durumunu Oku",
            description="Aktif oturum durumunu, bekleyen harici katılımcı/başkan isteklerini ve sıradaki eylemi döndürür.",
            annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
            structured_output=True,
        )
        def boardroom_status() -> dict[str, Any]:
            return self._enriched_status()

        @srv.tool(
            name="boardroom_wait",
            title="Olay veya Durum Değişikliği Bekle",
            description="since_seq sonrası yeni olayları veya duraklama/harici istek durumunu sınırlı süre içinde bekler.",
            annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
            structured_output=True,
        )
        def boardroom_wait(since_seq: int = 0, timeout_seconds: float = 15.0) -> dict[str, Any]:
            if type(since_seq) is not int or since_seq < 0:
                raise McpToolError("invalid_params", "since_seq 0 veya pozitif tam sayı olmalı.")
            if not isinstance(timeout_seconds, (int, float)) or isinstance(timeout_seconds, bool) or timeout_seconds < 0:
                raise McpToolError("invalid_params", "timeout_seconds 0 veya pozitif sayı olmalı.")
            clamped = min(float(timeout_seconds), MAX_WAIT_SECONDS)
            batch = self.session.wait_events(since_seq=since_seq, timeout=clamped)
            status = self._enriched_status()
            overflowed = bool(since_seq > 0 and batch["dropped_before_seq"] > since_seq)
            return _sanitize_payload(
                {
                    "session_id": status["session_id"],
                    "events": batch["events"],
                    "latest_seq": batch["latest_seq"],
                    "dropped_before_seq": batch["dropped_before_seq"],
                    "overflowed": overflowed,
                    "active": status["active"],
                    "is_paused": status.get("is_paused", False),
                    "pending_participant_request": status["pending_participant_request"],
                    "pending_chair_request": status["pending_chair_request"],
                    "status": (status["state"] or {}).get("status"),
                    "next_action": status["next_action"],
                },
                self.session,
            )

        @srv.tool(
            name="boardroom_message",
            title="Kullanıcı Müdahalesi Gönder",
            description="Aktif tartışmaya kullanıcı notu, sorusu veya itirazı ekler.",
            annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=False),
            structured_output=True,
        )
        def boardroom_message(session_id: str, text: str, kind: str = "message") -> dict[str, Any]:
            res = self._run_for_session(session_id, self.session.message, text=text, kind=kind)
            return _sanitize_payload(res, self.session)

        @srv.tool(
            name="boardroom_continue",
            title="Sonraki Tura Geç veya Eksik Turu Dene",
            description="Duraklatılmış veya eksik kalan turu devam ettirir.",
            annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=True),
            structured_output=True,
        )
        def boardroom_continue(session_id: str) -> dict[str, Any]:
            res = self._run_for_session(session_id, self.session.continue_round)
            return _sanitize_payload(res, self.session)

        @srv.tool(
            name="boardroom_extra_round",
            title="Ek Tur Aç",
            description="Plan aşamasında seçilen katılımcılar için ek değerlendirme turu açar.",
            annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=True),
            structured_output=True,
        )
        def boardroom_extra_round(session_id: str, participants: list[str], instruction: str = "") -> dict[str, Any]:
            res = self._run_for_session(
                session_id, self.session.extra_round, participants=participants, instruction=instruction
            )
            return _sanitize_payload(res, self.session)

        @srv.tool(
            name="boardroom_request_plan",
            title="Plan Hazırlama İzni Ver",
            description=(
                "Turlar tamamlandıktan sonra başkanın nihai uygulama planını üretmesine izin verir. "
                "Bu işlem planı kabul etmez veya kodlama başlatmaz; nihai karar boardroom_plan_decision ile verilir."
            ),
            annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=True),
            structured_output=True,
        )
        def boardroom_request_plan(
            session_id: str,
            format_note: str = "",
            allow_unanswered_questions: bool = False,
        ) -> dict[str, Any]:
            res = self._run_for_session(
                session_id,
                self.session.approve,
                format_note=format_note,
                allow_unanswered_questions=allow_unanswered_questions,
            )
            return _sanitize_payload(res, self.session)

        @srv.tool(
            name="boardroom_submit_participant_response",
            title="Harici Katılımcı Yanıtını Teslim Et",
            description="Bekleyen harici katılımcı (kind='external') isteğine yanıt teslim eder (request_id + prompt_digest zorunlu, idempotent).",
            annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=True, open_world_hint=False),
            structured_output=True,
        )
        def boardroom_submit_participant_response(
            session_id: str,
            participant_request_id: str,
            prompt_digest: str,
            text: str,
            model: str | None = None,
            reasoning_effort: str | None = None,
        ) -> dict[str, Any]:
            if not isinstance(prompt_digest, str) or not prompt_digest.strip():
                raise McpToolError("invalid_params", "prompt_digest zorunludur.")
            with self.session._command_lock:
                _require_active_session_id(self.session, session_id)
                pending = self.session.status().get("pending_participant_request")
                if pending and pending.get("participant_request_id") == participant_request_id and pending.get("kind") != "external":
                    raise McpToolError(
                        "invalid_state",
                        "Bu istek yerel CLI ajanı tarafından yürütülüyor; MCP üzerinden harici yanıt teslim edilemez.",
                    )
                res = _run_controller(
                    self.session.submit_participant_response,
                    session_id=session_id,
                    participant_request_id=participant_request_id,
                    text=text,
                    prompt_digest=prompt_digest,
                    model=model,
                    reasoning_effort=reasoning_effort,
                )
            return _sanitize_payload(res, self.session)

        @srv.tool(
            name="boardroom_submit_chair_plan",
            title="Harici Başkan Planını Teslim Et",
            description="Bekleyen harici başkan (kind='external') isteğine nihai uygulama planını teslim eder (request_id + prompt_digest zorunlu, idempotent).",
            annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=True, open_world_hint=False),
            structured_output=True,
        )
        def boardroom_submit_chair_plan(
            session_id: str,
            chair_request_id: str,
            prompt_digest: str,
            text: str,
            model: str | None = None,
            reasoning_effort: str | None = None,
        ) -> dict[str, Any]:
            if not isinstance(prompt_digest, str) or not prompt_digest.strip():
                raise McpToolError("invalid_params", "prompt_digest zorunludur.")
            with self.session._command_lock:
                _require_active_session_id(self.session, session_id)
                pending = self.session.status().get("pending_chair_request")
                if pending and pending.get("chair_request_id") == chair_request_id and pending.get("kind") != "external":
                    raise McpToolError(
                        "invalid_state",
                        "Bu başkan isteği yerel CLI ajanı tarafından yürütülüyor; MCP üzerinden harici plan teslim edilemez.",
                    )
                res = _run_controller(
                    self.session.submit_chair_plan,
                    session_id=session_id,
                    chair_request_id=chair_request_id,
                    text=text,
                    prompt_digest=prompt_digest,
                    model=model,
                    reasoning_effort=reasoning_effort,
                )
            return _sanitize_payload(res, self.session)

        @srv.tool(
            name="boardroom_plan_decision",
            title="Nihai Plan Kararı (Kaydet / Revize Et / Devret)",
            description=(
                "Tamamlanan nihai plan için 3 seçenekten birini uygular: "
                "'save' (planı dışa aktar/kaydet), 'revise' (revizyon turu aç), "
                "'handoff' (aktif kodlama ajanına doğrulanmış devir paketi hazırla). "
                "'handoff' doğrudan kodlama başlatmaz; istemci kullanıcıdan açık kodlama onayı almalıdır."
            ),
            annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=False),
            structured_output=True,
        )
        def boardroom_plan_decision(
            session_id: str,
            action: str,
            format: str = "md",
            revision_note: str = "",
            participants: list[str] | None = None,
            target_agent: str | None = None,
            workspace_path: str | None = None,
            allow_paid: bool = False,
            allow_custom_remote: bool = False,
        ) -> dict[str, Any]:
            if action == "revise":
                _check_nested_mcp()
            res = _run_controller(
                self.session.plan_decision,
                action=action,
                session_id=session_id,
                format=format,
                revision_note=revision_note,
                participants=participants,
                target_agent=target_agent,
                workspace_path=workspace_path,
                allow_paid=allow_paid,
                allow_custom_remote=allow_custom_remote,
            )
            if action == "handoff":
                res = {
                    **res,
                    "coding_started": False,
                    "requires_explicit_user_approval": True,
                    "approval_notice": (
                        "Bu devir paketi yalnızca plan_digest ve kapsam doğrulaması içerir. "
                        "Kodlama veya dosya değişikliği başlatmadan önce kullanıcıdan açık onay alın."
                    ),
                }
            return _sanitize_payload(res, self.session)

        @srv.tool(
            name="boardroom_stop",
            title="Aktif Oturumu Durdur",
            description="Çalışan tartışmayı ve yerel ajan alt süreçlerini güvenle durdurur; tamamlanan görüşleri korur.",
            annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=False),
            structured_output=True,
        )
        def boardroom_stop(session_id: str) -> dict[str, Any]:
            res = self._run_for_session(session_id, self.session.stop)
            return _sanitize_payload(res, self.session)

        @srv.tool(
            name="boardroom_export",
            title="Oturumu Dışa Aktar",
            description="Aktif veya geçmiş oturumu gizlilik süzgecinden geçirilmiş JSON veya Markdown biçiminde döndürür.",
            annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
            structured_output=True,
        )
        def boardroom_export(format: str = "md", session_id: str | None = None) -> dict[str, Any]:
            res = _run_controller(self.session.export, format=format, session_id=session_id)
            return _sanitize_payload(res, self.session)

        @srv.tool(
            name="boardroom_history",
            title="Geçmiş Oturumları Listele",
            description="Yerel oturum arşivindeki kayıtları durum ve sürdürülebilirlik bilgisiyle listeler.",
            annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
            structured_output=True,
        )
        def boardroom_history() -> dict[str, Any]:
            res = _run_controller(self.session.history)
            return _sanitize_payload(res, self.session)

    def _register_resources(self) -> None:
        srv = self.server

        @srv.resource(
            "boardroom://sessions",
            name="boardroom_sessions",
            description="AI-Boardroom yerel oturum geçmişi (gizlilik süzgeçli JSON).",
            mime_type="application/json",
        )
        def list_sessions_resource() -> str:
            payload = _sanitize_payload(self.session.history(), self.session)
            return json.dumps(payload, ensure_ascii=False, indent=2)

        @srv.resource(
            "boardroom://sessions/{session_id}/state",
            name="boardroom_session_state",
            description="Belirli bir oturumun gizlilik süzgecinden geçirilmiş durum kaydı (JSON).",
            mime_type="application/json",
        )
        def session_state_resource(session_id: str) -> str:
            if session_id == self.session.session_id and self.session.engine is not None:
                data = _sanitize_payload(self.session.engine.export_snapshot()["state"], self.session)
                return json.dumps(data, ensure_ascii=False, indent=2)
            entry = next(
                (item for item in session_service.list_sessions(self.sessions_dir) if item["name"] == session_id),
                None,
            )
            if entry is None:
                raise ResourceNotFoundError("[session_not_found] Oturum kaydı bulunamadı.")
            _, state = load_session_report(entry["path"])
            if not state:
                raise ResourceError("[format_unavailable] Bu eski kaydın JSON durumu yok.")
            return json.dumps(sanitize_state_for_export(state), ensure_ascii=False, indent=2)

        @srv.resource(
            "boardroom://sessions/{session_id}/export.md",
            name="boardroom_session_export_md",
            description="Belirli bir oturumun gizlilik süzgeçli Markdown raporu.",
            mime_type="text/markdown",
        )
        def session_export_md_resource(session_id: str) -> str:
            try:
                res = _run_controller(self.session.export, format="md", session_id=session_id)
            except McpToolError as exc:
                if exc.code == "session_not_found":
                    raise ResourceNotFoundError(str(exc)) from None
                raise ResourceError(str(exc)) from None
            entry = next(
                (item for item in session_service.list_sessions(self.sessions_dir) if item["name"] == session_id),
                None,
            )
            extra_secrets = local_agent_secrets(entry["path"]) if entry is not None else ()
            return str(sanitize_state_for_export(_sanitize_payload(res["content"], self.session), secrets=extra_secrets))

    def _register_prompts(self) -> None:
        srv = self.server

        @srv.prompt(
            name="boardroom_participant_turn",
            description="Harici katılımcı turu için AI-Boardroom META ve müzakere yönerge şablonu.",
        )
        def participant_turn_prompt(speaker: str = "", role: str = "") -> str:
            pending = self.session.status().get("pending_participant_request")
            header = f"Katılımcı: {speaker or (pending or {}).get('speaker', 'Katılımcı')} · Rol: {role or (pending or {}).get('role', 'Uzman')}\n\n"
            body = (
                f"{FLOW_REVIEW}\n\n"
                f"Görüşünü açık ve somut biçimde yaz; ardından tek satırda `{META_BLOCK_MARKER}` koyup "
                "en az bir `GÖRÜŞ:` ve ilgili `KARAR:`/`DESTEK:`/`KARŞI:`/`İTİRAZ:`/`YANIT:` satırlarını ekle."
            )
            if pending:
                body += (
                    f"\n\nAktif istek: participant_request_id={pending['participant_request_id']} · "
                    f"prompt_digest={pending['prompt_digest']}\n\n"
                    f"{pending.get('system_prompt', '')}\n\n{pending.get('prompt', '')}"
                )
            return header + body

        @srv.prompt(
            name="boardroom_chair_plan",
            description="Harici başkan plan sentezi için AI-Boardroom plan kontrol şablonu.",
        )
        def chair_plan_prompt() -> str:
            pending = self.session.status().get("pending_chair_request")
            body = (
                "Yalnız doğrulanmış kurul kayıtlarına dayalı uygulanabilir görev planını yaz "
                "(Kullan / Yap / Yapma / Doğrula) ve sonunda "
                f"`{PLAN_REVIEW_MARKER}` bloğunu ekle. Çelişkili kararları kullanıcıya bırak."
            )
            if pending:
                body += (
                    f"\n\nAktif istek: chair_request_id={pending['chair_request_id']} · "
                    f"prompt_digest={pending['prompt_digest']}\n\n{pending.get('prompt', '')}"
                )
            return body


def create_mcp_app(**kwargs) -> BoardroomMcpApp:
    return BoardroomMcpApp(**kwargs)


def main(argv: list[str] | None = None, **kwargs) -> int:
    parser = argparse.ArgumentParser(description="AI-Boardroom resmî MCP (stdio) sunucusu")
    parser.add_argument("--sessions-dir", default=None, help="Oturum kayıt dizini")
    parser.add_argument("--workspace-dir", default=None, help="Yerel CLI ajanları için çalışma dizini")
    args = parser.parse_args(argv)
    logging.basicConfig(stream=sys.stderr, level=logging.WARNING, force=True)
    app = create_mcp_app(
        sessions_dir=args.sessions_dir if args.sessions_dir is not None else kwargs.get("sessions_dir"),
        workspace_dir=args.workspace_dir if args.workspace_dir is not None else kwargs.get("workspace_dir"),
        **{k: v for k, v in kwargs.items() if k not in ("sessions_dir", "workspace_dir")},
    )
    try:
        app.server.run(transport="stdio")
    finally:
        app.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
