import logging
import hashlib
import re
import queue
import threading
import json
import time
from collections import Counter, deque
from contextlib import ExitStack
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import uuid4
from . import api_transport

logger = logging.getLogger(__name__)

from .session_log import (PLAN_BODY_HEADING, PLAN_REVIEW_HEADING, PLAN_SECTION_TITLE,
                          question_answers, save_incomplete_report, save_summary_md, save_transcript_json,
                          sanitize_state_for_export, local_agent_secrets, SessionLock)
from . import routing
from .config import (OPENROUTER_MODELS, PAID_PLAN_CRITIC, PAID_PLAN_MODELS, PAID_PLAN_SONNET,
                     PLAN_ASTRA, PLAN_FABLE, PLAN_HAIKU, PLAN_MUSE_EMBER, PLAN_NEON, PLAN_OPUS, PLAN_SOL,
                     custom_provider_endpoint_digest, is_custom_cli_agent, is_custom_provider, is_loopback_url)
from .negotiation import (DECISION_IDS_RE, META_BLOCK_MARKER, META_KEYS, META_LINE_RE,
                          META_REFERENCE_PREFIX, META_SEPARATOR_RE, META_VALUE_PARTS, QUESTION_IDS_RE,
                          answer_records, build_evidence_report, context_excerpt, decision_assessments,
                          find_reference, format_decision_reviews, format_decision_updates,
                          format_decisions, format_open_issues, meta_values, model_revision,
                          parse_meta_block, parse_meta_block_details, parse_meta_record,
                          question_for_answer, render_tracked_reply)
from .plan_options import (DETAIL_PROFILES, OUTPUT_LIMITS, filter_code_blocks,
                           normalize_plan_options, plan_review, resolve_plan_detail)
from .prompts import FLOW_REVIEW, build_summary_prompt, build_turn_prompts
from .routing import RoutePolicy, PolicyError, RoutesExhausted, DailyQuotaExhausted, EmptyResponseError, error_kind, retry_after_seconds

# --- Ayarlanabilir sabitler ---
MAX_RETRIES = 2               # rate-limit hatasinda ayni saglayiciyi kac kez daha dene
EXTERNAL_AGENTS = ("codex", "antigravity")
EXTERNAL_CHAIR_AGENTS = EXTERNAL_AGENTS
LOW_REASONING_PLAN_MODELS = frozenset({PLAN_HAIKU, PLAN_MUSE_EMBER})
HIGH_REASONING_PLAN_MODELS = frozenset({PLAN_NEON, PLAN_OPUS, PLAN_ASTRA, PLAN_FABLE, PLAN_SOL})

DEFAULT_MODELS = {
    "gemini": "gemini-2.0-flash",
    "anthropic": "claude-3-5-sonnet-20241022",
    "openai": "gpt-4o-mini",
    "groq": "llama-3.3-70b-versatile",
    "openrouter": OPENROUTER_MODELS[0],
}

PROVIDER_LABELS = {
    "anthropic": "Anthropic (Claude)",
    "openai": "OpenAI (GPT)",
    "gemini": "Google (Gemini)",
    "groq": "Groq (Llama vb.)",
    "openrouter": "OpenRouter (Cesitli)",
}

ROLE_ROUTE_FAILURES = {
    "empty_response", "response_timeout", "upstream_rate_limit", "rate_limit",
    "user_skip", "model_unavailable", "temporary", "failure", "output_limit",
}


class DiscussionStopped(Exception):
    pass


class CallbackError(RuntimeError):
    """An observer callback failed; distinct from provider, transport, and disk errors."""

    def __init__(self, callback_name, error_type):
        type_name = error_type if isinstance(error_type, str) else type(error_type).__name__
        super().__init__(f"Bildirim hatası ({callback_name}): {type_name}.")
        self.callback_name = callback_name
        self.error_type = type_name


class SummaryFailed(RuntimeError):
    """Public error with a fixed message; SDK errors may contain credentials."""


def is_external_participant(persona):
    return isinstance(persona, dict) and persona.get("kind") == "external"


def is_cli_agent_participant(persona):
    return isinstance(persona, dict) and persona.get("kind") == "cli_agent"


def is_managed_agent(entry):
    return is_external_participant(entry) or is_cli_agent_participant(entry)


def validate_external_participant_definition(persona):
    if not isinstance(persona, dict):
        raise ValueError("Katılımcı tanımı geçersiz.")
    if not is_managed_agent(persona):
        if "kind" in persona and persona.get("kind") != "api":
            raise ValueError("Katılımcı türü geçersiz.")
        return
    if "provider" in persona and (is_cli_agent_participant(persona) or persona.get("provider") is not None):
        raise ValueError("Harici katılımcı provider alanı içeremez.")
    agent = persona.get("agent")
    if is_cli_agent_participant(persona):
        if agent not in EXTERNAL_AGENTS and not is_custom_cli_agent(agent):
            raise ValueError("Geçersiz CLI katılımcı ajanı.")
    elif agent not in EXTERNAL_AGENTS:
        raise ValueError("Geçersiz harici katılımcı ajanı.")
    for field, limit in (("model", 160), ("reasoning_effort", 64)):
        value = persona.get(field)
        if value is not None or is_cli_agent_participant(persona):
            if not isinstance(value, str) or not value.strip() or len(value.strip()) > limit:
                raise ValueError(f"Harici katılımcı {field} alanı geçersiz.")


def managed_chair_definition(value):
    if isinstance(value, str):
        value = {"kind": "external", "agent": value}
    if not is_managed_agent(value) or set(value) - {"kind", "agent", "model", "reasoning_effort"}:
        raise ValueError("Geçersiz harici başkan.")
    validate_external_participant_definition(value)
    return {key: item.strip() for key, item in value.items() if item is not None}


class ChairSubmissionError(ValueError):
    """A rejected external chair submission with a stable protocol error code."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


class ParticipantSubmissionError(ValueError):
    """A rejected external participant submission with a stable protocol error code."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


class RoleResponseUnavailable(RoutesExhausted):
    """A participant missed its turn while the other roles can still run."""

    def __init__(self, message, response_detail=None):
        super().__init__(message)
        self.response_detail = response_detail


@dataclass
class DiscussionCallbacks:
    on_message: object = None
    on_status: object = None
    on_round_paused: object = None
    on_finished: object = None
    on_error: object = None
    on_session_ended: object = None
    on_state_changed: object = None
    on_routing_event: object = None
    on_callback_error: object = None
    on_chair_requested: object = None
    on_participant_requested: object = None


@dataclass(frozen=True)
class ParticipantRequestContext:
    persona: dict
    round_number: int
    offered_objection_ids: frozenset
    offered_user_question_ids: frozenset


@dataclass(frozen=True)
class SummaryContext:
    prompt: str
    evidence: str
    requirements: dict
    require_default_sections: bool
    open_questions: tuple
    consensus_ids: tuple
    code_policy: str


class DiscussionEngine:
    def __init__(self, project, personas, rounds, api_keys, pending_user_msgs=None,
                 summary_provider=None, summary_model=None, session_path=None,
                 routing_config=None, catalog_loader=None, pacer=None, request_runner=None, quota_loader=None,
                 discussion_options=None, require_plan_approval=False, callbacks=None, *, external_chair=None, chair=None,
                 custom_providers=None, custom_cli_agents=None):
        if chair is not None:
            if is_managed_agent(chair):
                external_chair = chair
            else:
                summary_provider, summary_model = chair["provider"], chair["model"]
        managed_chair = managed_chair_definition(external_chair) if external_chair is not None else None
        if external_chair is not None and not require_plan_approval:
            raise ValueError("Harici başkan için kullanıcı plan onayı zorunludur.")
        self.project = project
        self.personas = deepcopy(personas)
        for persona in self.personas:
            validate_external_participant_definition(persona)
            if is_managed_agent(persona):
                for field in ("model", "reasoning_effort"):
                    if persona.get(field) is not None:
                        persona[field] = persona[field].strip()
        self.has_external_participants = any(is_managed_agent(p) for p in self.personas)
        self.rounds = rounds
        self.last_full_round = 0
        self.round_extensions = []
        self.require_plan_approval = require_plan_approval
        self.plan_approved = False
        self.plan_format_note = ""
        self.api_keys = dict(api_keys)
        self.custom_providers = deepcopy(custom_providers or {})
        self.custom_cli_agents = deepcopy(custom_cli_agents or {})
        self.pending_user_msgs = pending_user_msgs if pending_user_msgs is not None else queue.Queue()
        self.callbacks = callbacks or DiscussionCallbacks()
        self.chair = managed_chair or {"provider": summary_provider, "model": summary_model}
        self.external_chair = managed_chair["agent"] if managed_chair else None
        self.role_session_refs = {p["name"]: f"participant-{i}" for i, p in enumerate(self.personas, 1)
                                  if is_managed_agent(p)}
        self.summary_provider = summary_provider if external_chair is None else None
        self.summary_model = summary_model if external_chair is None else None
        self._chair_request = None
        self._chair_context = None
        self._chair_result = None
        self._chair_failure = None
        self._chair_callback_error = None
        self._external_chair_record = None
        self._chair_wakeup = threading.Event()
        self._participant_request = None
        self._participant_context = None
        self._participant_committed = None
        self._participant_failure = None
        self._participant_callback_error = None
        self._external_participant_record = None
        self._participant_wakeup = threading.Event()
        self.discussion_options = normalize_plan_options(discussion_options)
        self.plan_detail = resolve_plan_detail(self.discussion_options)
        self.is_running = False
        self._active_operation = None
        self._operation_sequence = 0
        self._active_operation_id = None
        self._active_operation_callbacks = None
        self._run_started = False
        self.is_paused = False
        self.transcript = []
        self.session_path = session_path
        self.session_status = "running"
        self.completed_rounds = 0
        self.round_failures = []
        self.model_handoffs = []
        self._pending_handoff = None
        self._retrying_round = False
        self.resumed_from = None
        self.revised_from = None
        self.previous_summary = ""
        self.plan_version = 1
        self._source_session = None
        self._restore_stage = None
        self.interrupted_stage = None
        self.summary_text = ""
        self.summary_source = ""
        self.plan_review_diagnostics = {}
        self.last_error = ""
        self._stop_event = threading.Event()
        self._skip_event = threading.Event()
        self._network_active = False
        self._request_sequence = 0
        self._current_request_id = None
        self._request_runner = request_runner or api_transport.run_request
        self._lock = threading.RLock()
        self._event_lock = threading.Lock()
        self._event_queue = deque()
        self._draining_events = False
        self._draining_operation_id = None
        self._pause_sequence = 0
        self._active_pause = None
        self._pause_callback_error = None
        self.accepting_messages = True
        self.user_instructions = []
        self.user_objections = []
        self._offered_user_question_ids = set()
        self._previous_round_snapshot = None
        self._offered_objection_ids = set()
        self.unresolved_references = []
        self.questions = []
        self.opinions = []
        self.objections = []
        self.votes = []
        self.meta_warnings = []
        self.api_calls = []
        self.agent_calls = []
        self.api_errors = []
        self.callback_errors = []
        self._last_call_details = {}
        self._catalog_loader = catalog_loader
        self.route_policy = RoutePolicy(routing_config, self._catalog_loader, custom_providers=self.custom_providers)
        self.routing_config = self.route_policy.config
        self.pacer = pacer or routing.PACER
        self.routing_events = []
        self._last_response_info = {}
        self._request_context = {}
        self._active_route = {}
        self._timeout_bonus_seconds = 0
        self._model_cooldowns = {}
        self._failed_role_routes = {}
        self.role_models = {}
        self.free_quota = None
        self._quota_checked = False
        self._quota_loader = quota_loader or routing.fetch_free_quota

        # --- Issue / Decision takibi ---
        # Ham transkripti tekrar tekrar modele gondermek yerine, her turda
        # acilan/kapanan konularin ve alinan kararlarin kucuk, yapilandirilmis
        # bir ozetini tutuyoruz; tum onceki konusmalar yeniden gonderilmiyor.
        self.issues = []      # [{id, baslik, durum, acan, tur}]
        self.decisions = []   # [{id, ozet, tur}]
        self._issue_counter = 0
        self._decision_counter = 0

    def export_secrets(self):
        custom_secrets = []
        for info in self.custom_providers.values():
            if not isinstance(info, dict):
                continue
            if info.get("api_key"):
                custom_secrets.append(info["api_key"])
            if info.get("base_url"):
                custom_secrets.append(info["base_url"])
        for info in self.custom_cli_agents.values():
            if not isinstance(info, dict):
                continue
            cmd = str(info.get("command") or "").strip()
            if cmd and ("/" in cmd or "\\" in cmd):
                custom_secrets.append(cmd)
        return (*self.api_keys.values(), *custom_secrets, *local_agent_secrets(self.session_path))

    def _custom_provider_digests(self):
        used = {
            p.get("provider") for p in self.personas
            if not is_managed_agent(p) and is_custom_provider(p.get("provider"))
        }
        if self.external_chair is None and is_custom_provider(self.summary_provider):
            used.add(self.summary_provider)
        for entry in self.role_models.values():
            if is_custom_provider(entry.get("provider")):
                used.add(entry["provider"])
        digests = {}
        for prov in sorted(used):
            info = self.custom_providers.get(prov)
            if isinstance(info, dict) and info.get("base_url"):
                try:
                    digests[prov] = custom_provider_endpoint_digest(info["base_url"])
                except ValueError:
                    pass
        return digests

    def _custom_cli_digests(self):
        used = {
            p.get("agent") for p in self.personas
            if is_cli_agent_participant(p) and is_custom_cli_agent(p.get("agent"))
        }
        if is_cli_agent_participant(self.chair) and is_custom_cli_agent(self.chair.get("agent")):
            used.add(self.chair["agent"])
        digests = {}
        for agent_id in sorted(used):
            info = self.custom_cli_agents.get(agent_id)
            if isinstance(info, dict) and info.get("verified_digest"):
                digests[agent_id] = str(info["verified_digest"])
        return digests

    def _provider_label(self, prov):
        info = self.custom_providers.get(prov)
        if isinstance(info, dict) and info.get("name"):
            return info["name"]
        return PROVIDER_LABELS.get(prov, prov)

    def snapshot(self):
        with self._lock:
            with self.pending_user_msgs.mutex:
                pending_ids = [entry["message_id"] for entry in self.pending_user_msgs.queue]
            return sanitize_state_for_export({
                "schema_version": 2, "participants": self.personas,
                "status": self.session_status, "rounds": self.rounds,
                "summary_provider": self.summary_provider, "summary_model": self.summary_model,
                "chair": self.chair if self.external_chair else
                         {"provider": self.summary_provider, "model": self.summary_model},
                "role_session_refs": self.role_session_refs,
                "chair_role_session_ref": "chair" if self.external_chair else None,
                "revised_from": self.revised_from, "previous_summary": self.previous_summary,
                "plan_version": self.plan_version,
                "external_chair": self._external_chair_record,
                "external_participant": self._external_participant_record,
                "resumed_from": self.resumed_from,
                "interrupted_stage": self.interrupted_stage,
                "completed_rounds": self.completed_rounds,
                "last_full_round": self.last_full_round,
                "round_extensions": self.round_extensions,
                "plan_approved": self.plan_approved,
                "plan_format_note": self.plan_format_note,
                "discussion_options": self.discussion_options,
                "resolved_plan_detail": self.plan_detail,
                "round_failures": self.round_failures,
                "model_handoffs": self.model_handoffs,
                "issues": self.issues, "decisions": self.decisions,
                "user_instructions": self.user_instructions,
                "pending_user_message_ids": pending_ids,
                "user_objections": self.user_objections,
                "unresolved_references": self.unresolved_references,
                "questions": self.questions, "opinions": self.opinions,
                "objections": self.objections, "votes": self.votes,
                "meta_warnings": self.meta_warnings,
                "assessments": self.decision_assessments(),
                "summary": self.summary_text, "summary_source": self.summary_source,
                "plan_review_diagnostics": self.plan_review_diagnostics,
                "last_error": self.last_error,
                "api_calls": self.api_calls, "agent_calls": self.agent_calls,
                "api_errors": self.api_errors,
                "usage_mode": self.routing_config["mode"],
                "routing_events": self.routing_events,
                "catalog_checked_at": self.route_policy.catalog_checked_at,
                "role_models": self.role_models, "free_quota": self.free_quota,
                "custom_provider_digests": self._custom_provider_digests(),
                "custom_cli_digests": self._custom_cli_digests(),
            }, secrets=self.export_secrets())

    def export_snapshot(self):
        with self._lock:
            return sanitize_state_for_export({
                "project": self.project,
                "transcript": deepcopy(self.transcript),
                "summary_text": self.summary_text,
                "summary_source": self.summary_source,
                "session_status": self.session_status,
                "state": self.snapshot(),
            }, secrets=self.export_secrets())

    def is_stopping(self):
        return self._stop_event.is_set()

    def has_pending_user_messages(self):
        with self._lock:
            return not self.pending_user_msgs.empty()

    def set_output_limit(self, limit):
        with self._lock:
            normalized = normalize_plan_options({**self.discussion_options, "output_limit": limit})
            self.discussion_options["output_limit"] = normalized["output_limit"]

    def prepare_summary_retry(self, api_keys, routing_config, output_limit=None, catalog_loader=None):
        with self._lock:
            if self.external_chair is not None:
                raise RuntimeError("Harici başkan oturumunda API özeti yenilenemez.")
            if self._active_operation is not None:
                raise RuntimeError("Motor çalışırken özet yenileme hazırlığı yapılamaz.")
            if self.has_pending_events():
                raise RuntimeError("Bekleyen bildirimlerin teslimi tamamlanmadan özet yenileme hazırlığı yapılamaz.")
            if catalog_loader is not None:
                self._catalog_loader = catalog_loader
            self.api_keys = dict(api_keys)
            self.route_policy = RoutePolicy(deepcopy(routing_config), self._catalog_loader, custom_providers=self.custom_providers)
            self.routing_config = self.route_policy.config
            if output_limit is not None:
                self.set_output_limit(output_limit)
            self._stop_event.clear()

    def set_callbacks(self, callbacks=None):
        with self._event_lock:
            self.callbacks = callbacks or DiscussionCallbacks()

    def _enqueue_event(self, name, *args, pause_token=None):
        with self._event_lock:
            target = self._active_operation_callbacks or self.callbacks
            callback = getattr(target, name, None)
            error_cb = getattr(target, "on_callback_error", None)
            op_id = self._active_operation_id
            self._event_queue.append((name, args, callback, error_cb, op_id, pause_token))

    def _invoke_callback(self, name, args, callback, error_cb, pause_token=None):
        if callback is None:
            return
        payload = args[0] if args and isinstance(args[0], dict) else None
        chair_request_id = payload.get("chair_request_id") if (name == "on_chair_requested" and payload) else None
        participant_request_id = (
            payload.get("participant_request_id") if (name == "on_participant_requested" and payload) else None
        )
        try:
            callback(*args)
        except Exception as exc:
            error_type = type(exc).__name__
            record = {"callback": name, "error_type": error_type}
            with self._event_lock:
                self.callback_errors.append(record)
                if (name == "on_round_paused" and pause_token is not None
                        and self._active_pause == pause_token and self.is_paused):
                    self._pause_callback_error = (pause_token, error_type)
            if name == "on_chair_requested" and chair_request_id is not None:
                with self._lock:
                    if (self.session_status == "awaiting_external_chair" and self._chair_request
                            and self._chair_request["chair_request_id"] == chair_request_id):
                        self._chair_callback_error = error_type
                        self._chair_wakeup.set()
            if name == "on_participant_requested" and participant_request_id is not None:
                with self._lock:
                    if (self.session_status == "awaiting_external_participant" and self._participant_request
                            and self._participant_request["participant_request_id"] == participant_request_id):
                        self._participant_callback_error = error_type
                        self._participant_wakeup.set()
            logger.warning("DiscussionEngine callback '%s' failed (%s)", name, error_type)
            if error_cb is not None and name != "on_callback_error":
                try:
                    error_cb(name, exc)
                except Exception as cb_exc:
                    logger.warning("DiscussionEngine callback 'on_callback_error' failed (%s)",
                                   type(cb_exc).__name__)

    def _flush_events(self):
        with self._event_lock:
            if self._draining_events or not self._event_queue:
                return
            self._draining_events = True
        try:
            while True:
                with self._event_lock:
                    self._draining_operation_id = None
                    if not self._event_queue:
                        self._draining_events = False
                        return
                    name, args, callback, error_cb, op_id, pause_token = self._event_queue.popleft()
                    self._draining_operation_id = op_id
                self._invoke_callback(name, args, callback, error_cb, pause_token=pause_token)
        except BaseException:
            with self._event_lock:
                self._draining_events = False
                self._draining_operation_id = None
            raise

    def _has_pending_events_locked(self, operation_id=None):
        if operation_id is None:
            return bool(self._event_queue) or self._draining_events
        if self._draining_events and self._draining_operation_id == operation_id:
            return True
        return any(item[4] == operation_id for item in self._event_queue)

    def has_pending_events(self, operation_id=None):
        with self._event_lock:
            return self._has_pending_events_locked(operation_id)

    def _clear_active_pause(self, pause_token=None):
        with self._event_lock:
            if pause_token is None or self._active_pause == pause_token:
                self._active_pause = None
                if (pause_token is not None and self._pause_callback_error
                        and self._pause_callback_error[0] == pause_token):
                    self._pause_callback_error = None

    def _get_pause_error(self, pause_token):
        with self._event_lock:
            if self._pause_callback_error and self._pause_callback_error[0] == pause_token:
                return self._pause_callback_error[1]
            return None

    def _consume_pause_error(self, pause_token):
        with self._event_lock:
            if self._pause_callback_error and self._pause_callback_error[0] == pause_token:
                err = self._pause_callback_error[1]
                self._pause_callback_error = None
                return err
            return None

    def _emit(self, name, *args):
        self._enqueue_event(name, *args)
        self._flush_events()

    def _write_checkpoint(self):
        with self._lock:
            state = self.snapshot()
            if self.session_path:
                project, transcript = sanitize_state_for_export([self.project, self.transcript], secrets=self.export_secrets())
                save_transcript_json(self.session_path, project, transcript, **state)
            return state

    def _checkpoint_locked(self):
        state = self._write_checkpoint()
        self._enqueue_event("on_state_changed", state)
        return state

    def checkpoint(self):
        with self._lock:
            self._checkpoint_locked()
        self._flush_events()

    def _record_locked(self, entry):
        entry.setdefault("message_id", f"M{len(self.transcript) + 1}")
        self.transcript.append(entry)
        try:
            state = self._write_checkpoint()
        except Exception:
            # Keep even a failed-to-save message visible and available to manual export.
            self._enqueue_event("on_message", entry)
            raise
        self._enqueue_event("on_state_changed", state)
        self._enqueue_event("on_message", entry)

    def _record(self, entry):
        try:
            with self._lock:
                self._record_locked(entry)
        finally:
            self._flush_events()

    def submit_user_message(self, text, *, objection=False, question=False):
        queued = False
        try:
            with self._lock:
                if not self.accepting_messages or self._stop_event.is_set():
                    return False
                self.user_instructions.append(text)
                round_number = self.completed_rounds + 1
                if self.session_status != "awaiting_plan":
                    round_number = min(round_number, self.rounds)
                entry = {"speaker": "Sen", "round": round_number, "text": text,
                         "message_id": f"M{len(self.transcript) + 1}"}
                command = None
                if not objection and not question and len(text.strip().splitlines()) == 1:
                    candidate = self._meta_record(text, from_visible=True)
                    if candidate and candidate[0] in ("iptal", "guncelle"):
                        command = candidate
                question = not objection and (question or (not command and text.rstrip().endswith("?")))
                if command:
                    self._apply_meta({command[0]: [command[1]]}, "Sen", round_number, entry["message_id"])
                if objection:
                    reference = f"U{len(self.user_objections) + 1}"
                    entry["user_objection_id"] = reference
                    self.user_objections.append({"id": reference, "text": text, "round": round_number,
                                                 "message_id": entry["message_id"], "replies": []})
                elif question:
                    reference = f"Q{len(self.questions) + 1}"
                    entry["user_question_id"] = reference
                    self.questions.append({"id": reference, "from": "Sen", "to": "Kurul", "text": text,
                                           "round": round_number, "status": "open", "answer": ""})
                self.pending_user_msgs.put(entry)
                queued = True
                self._record_locked(entry)
                return True
        finally:
            if queued:
                self._flush_events()

    def _drain_user_messages(self, context):
        while True:
            try:
                entry = self.pending_user_msgs.get_nowait()
            except queue.Empty:
                return
            ref = entry.get("user_question_id") or entry.get("user_objection_id")
            prefix = f"[{ref}] " if ref else ""
            context.append(f"Sen (Kullanıcı): {prefix}{entry['text']}")

    @staticmethod
    def can_resume_round(state):
        completed, rounds = state.get("completed_rounds"), state.get("rounds")
        chair = state.get("chair") or {}
        if not isinstance(chair, dict):
            return False
        if state.get("status") == "awaiting_external_chair" and not is_managed_agent(chair):
            return False
        if is_managed_agent(chair):
            try:
                managed_chair_definition(chair)
            except ValueError:
                return False
        participants = state.get("participants")
        if not isinstance(participants, list) or not participants:
            return False
        try:
            for item in participants:
                validate_external_participant_definition(item)
        except ValueError:
            return False
        has_external = any(is_managed_agent(item) for item in participants)
        if state.get("status") == "awaiting_external_participant" and not has_external:
            return False
        return (state.get("schema_version") == 2 and state.get("status") in
                ("running", "paused", "round_incomplete", "awaiting_plan", "awaiting_external_chair",
                 "awaiting_external_participant", "summarizing", "stopped", "summary_failed", "review_required")
                and isinstance(completed, int) and isinstance(rounds, int)
                and 0 <= completed <= rounds and rounds > 0
                and isinstance(state.get("transcript"), list) and not state.get("summary"))

    def restore_round(self, state, source):
        if not self.can_resume_round(state):
            raise ValueError("Kayıtta sürdürülebilecek eksik bir tur yok.")
        saved_chair = state.get("chair") or {}
        if not isinstance(saved_chair, dict):
            raise ValueError("Kayıttaki başkan seçimi geçersiz.")
        if (is_managed_agent(saved_chair) or self.external_chair) and saved_chair != self.chair:
            raise ValueError("Kayıttaki başkan kimliği değiştirilerek oturum sürdürülemez.")
        saved_external = [p for p in state.get("participants", []) if is_managed_agent(p)]
        current_external = [p for p in self.personas if is_managed_agent(p)]
        if saved_external != current_external:
            raise ValueError("Kayıttaki harici katılımcılar değiştirilerek oturum sürdürülemez.")
        for name in ("transcript", "completed_rounds", "last_full_round", "round_extensions", "round_failures",
                     "model_handoffs", "role_models", "user_instructions", "user_objections", "unresolved_references",
                     "questions", "opinions", "objections", "votes", "meta_warnings", "issues", "decisions",
                     "api_calls", "agent_calls", "api_errors", "routing_events", "plan_format_note", "plan_review_diagnostics",
                     "revised_from", "previous_summary", "plan_version"):
            if name in state:
                setattr(self, name, deepcopy(state[name]))
        for call in self.agent_calls:
            if call["status"] in ("waiting", "submitted"):
                call.update(status="interrupted", error_code="session_interrupted")
        self._issue_counter = max((int(issue["id"][1:]) for issue in self.issues), default=0)
        self._decision_counter = max((int(decision["id"][1:]) for decision in self.decisions), default=0)
        self._request_sequence = len(self.routing_events)
        self.resumed_from = source
        notes = [entry for entry in self.transcript if entry["speaker"] == "Sen"]
        pending_ids = state.get("pending_user_message_ids")
        if pending_ids is None:
            pending_ids = [entry["message_id"] for entry in notes if entry["round"] > self.rounds]
            if not pending_ids and notes and state["status"] == "review_required":
                pending_ids = [notes[-1]["message_id"]]
        pending_ids = set(pending_ids)
        for entry in notes:
            if entry["message_id"] in pending_ids:
                self.pending_user_msgs.put(entry)
        old_stage = state.get("interrupted_stage") or state["status"]
        self.session_status = ("awaiting_plan" if self.completed_rounds == self.rounds else
                               "paused" if old_stage == "paused" else "round_incomplete")
        self._restore_stage = self.session_status

    def acquire_session_locks(self):
        locks = ExitStack()
        try:
            if self.session_path and self._source_session:
                locks.enter_context(SessionLock(self.session_path.parent / self._source_session, update_metadata=False))
            if self.session_path:
                locks.enter_context(SessionLock(self.session_path))
        except BaseException:
            locks.close()
            raise
        return locks

    def run(self, *, session_locks=None):
        with self._lock:
            if self._active_operation is not None:
                raise RuntimeError("Bu tartışma motoru zaten çalışıyor.")
            if self._run_started:
                raise RuntimeError("Bu tartışma oturumu zaten çalıştırıldı.")
            if self.has_pending_events():
                raise RuntimeError("Bekleyen bildirimlerin teslimi tamamlanmadan tartışma başlatılamaz.")
        with (session_locks if session_locks is not None else self.acquire_session_locks()):
            self._run_session()

    def _run_session(self):
        with self._lock:
            if self._active_operation is not None:
                raise RuntimeError("Bu tartışma motoru zaten çalışıyor.")
            if self._run_started:
                raise RuntimeError("Bu tartışma oturumu zaten çalıştırıldı.")
            if self.has_pending_events():
                raise RuntimeError("Bekleyen bildirimlerin teslimi tamamlanmadan tartışma başlatılamaz.")
            with self._event_lock:
                if self.external_chair is not None and not callable(self.callbacks.on_chair_requested):
                    raise RuntimeError("Harici başkan için bağlı bir denetleyici gerekli.")
                if self.has_external_participants and not callable(self.callbacks.on_participant_requested):
                    raise RuntimeError("Harici katılımcı için bağlı bir denetleyici gerekli.")
                self._operation_sequence += 1
                op_id = self._operation_sequence
                self._active_operation = "discussion"
                self._run_started = True
                self.is_running = True
                self._active_operation_id = op_id
                self._active_operation_callbacks = self.callbacks
        try:
            self.checkpoint()
            restore_stage, self._restore_stage = self._restore_stage, None
            if restore_stage in ("paused", "awaiting_plan"):
                self._pause_round(self.completed_rounds, restore_stage)
            while self.completed_rounds < self.rounds:
                self._check_stop()
                r = self.completed_rounds + 1
                extension = self._round_extension(r)
                focused = bool(extension and extension["kind"] == "focused")
                self._emit("on_status", f"Ek değerlendirme {r} yürütülüyor..." if focused else f"Tur {r} yürütülüyor...")
                with self._lock:
                    self._previous_round_snapshot = (r, self._previous_round_context(r))
                round_context = []
                participants = self._round_participants(r)
                restoring = restore_stage == "round_incomplete"
                if restoring:
                    restore_stage = None
                    with self._lock:
                        participants = self._unanswered_participants(r)
                        with self.pending_user_msgs.mutex:
                            queued_ids = {entry["message_id"] for entry in self.pending_user_msgs.queue}
                        for entry in self.transcript:
                            if entry["round"] != r or entry["message_id"] in queued_ids:
                                continue
                            ref = entry.get("user_question_id") or entry.get("user_objection_id") or entry["message_id"]
                            round_context.append(f"[{ref}] {entry['speaker']}: {entry['text']}")
                    if participants:
                        self._pause_round(r, "round_incomplete")
                self._run_round(r, round_context, participants, retrying=restoring)
                with self._lock:
                    self.completed_rounds = r
                    if not focused:
                        self.last_full_round = r
                    self._checkpoint_locked()
                self._flush_events()
                if r < self.rounds:
                    self._pause_round(r, "paused")
                elif self.require_plan_approval:
                    self._pause_round(r, "awaiting_plan")
            review_required = False
            with self._lock:
                self._check_stop()
                self.accepting_messages = False
                if not self.pending_user_msgs.empty():
                    self.session_status = "review_required"
                    self._enqueue_event("on_status", "Son konuşmadan sonra müdahale geldi; nihai rapor oluşturulmadı.")
                    review_required = True
                else:
                    self.session_status = "summarizing"
                    self._checkpoint_locked()
            self._flush_events()
            if review_required:
                return
            if self.external_chair is not None:
                summary, diagnostics = self._await_external_summary()
                label = "CLI ajan başkan" if self.chair["kind"] == "cli_agent" else "Harici başkan"
                source = f"{label} · {self.external_chair} (bildirilen kaynak)"
                self._save_external_summary(summary, source, diagnostics)
            else:
                summary, prov, model = self.synthesize(self.summary_provider, self.summary_model)
                source = f"{PROVIDER_LABELS.get(prov, prov)} · {model}"
                self.save_summary_result(summary, source, check_stop=True)
            self._emit("on_finished", summary, self.transcript, source)
        except DiscussionStopped:
            self.interrupted_stage = self.session_status
            self.session_status = "stopped"
            self._emit("on_status", "Durduruldu. Tamamlanan mesajlar korundu; oturum eksik.")
        except SummaryFailed as exc:
            self.session_status = "summary_failed"
            self.last_error = str(exc)
            self._emit("on_error", self.last_error)
        except (PolicyError, RoutesExhausted, DailyQuotaExhausted) as exc:
            self.session_status = "failed"
            self.last_error = str(exc)
            self._emit("on_error", self.last_error)
        except CallbackError as exc:
            self.session_status = "failed"
            self.last_error = str(exc)
            self._emit("on_error", self.last_error)
        except Exception as exc:
            self.session_status = "summary_failed" if self.completed_rounds == self.rounds else "failed"
            self.last_error = f"İşlem başarısız ({type(exc).__name__}); tamamlanan mesajlar korundu."
            self._emit("on_error", self.last_error)
        finally:
            with self._lock:
                try:
                    self.accepting_messages = False
                    if self._external_chair_record and self._external_chair_record["status"] in ("waiting", "submitted"):
                        self._external_chair_record["status"] = self.session_status
                        self._external_chair_record["finished_at"] = datetime.now(timezone.utc).isoformat()
                    self._chair_request = self._chair_context = self._chair_result = None
                    self._chair_wakeup.set()
                    if self._external_participant_record and self._external_participant_record["status"] == "waiting":
                        self._external_participant_record["status"] = self.session_status
                        self._external_participant_record["finished_at"] = datetime.now(timezone.utc).isoformat()
                    self._participant_request = self._participant_context = self._participant_committed = None
                    self._participant_wakeup.set()
                    for call in self.agent_calls:
                        if call["status"] in ("waiting", "submitted"):
                            call.update(status=self.session_status, error_code=self.session_status)
                    state = None
                    try:
                        state = self._write_checkpoint()
                        if self.session_path and self.session_status != "completed":
                            save_incomplete_report(self.session_path, self.project, self.transcript, state)
                    except Exception:
                        self.session_status = "save_failed"
                        self._enqueue_event("on_error", "Kayıt diske yazılamadı. Uygulamayı kapatmadan konuşmayı dışa aktarın.")
                    if state is not None:
                        self._enqueue_event("on_state_changed", state)
                    self._enqueue_event("on_session_ended", self.session_status)
                finally:
                    self.is_running = False
                    self._active_operation = None
                    with self._event_lock:
                        self._active_operation_id = None
                        self._active_operation_callbacks = None
            self._flush_events()

    def _pause_round(self, round_number, status):
        self._check_stop()
        with self._lock:
            self._pause_sequence += 1
            pause_token = (self._pause_sequence, round_number)
            self.is_paused = True
            self.session_status = status
            with self._event_lock:
                self._active_pause = pause_token
                self._pause_callback_error = None
            self._checkpoint_locked()
            self._enqueue_event("on_round_paused", round_number, pause_token=pause_token)
        self._flush_events()
        try:
            while self.is_paused and not self._get_pause_error(pause_token):
                self._check_stop()
                self._stop_event.wait(0.05)
            err = self._consume_pause_error(pause_token)
            if err:
                self.stop()
                raise CallbackError("on_round_paused", err)
        finally:
            self._clear_active_pause(pause_token)
        self._check_stop()
        with self._lock:
            self.session_status = "running"
            self._checkpoint_locked()
        self._flush_events()

    def _round_extension(self, number):
        return next((item for item in reversed(self.round_extensions) if item["round"] == number), None)

    def _round_participants(self, number):
        extension = self._round_extension(number)
        return [p for p in self.personas if p["name"] in extension["participants"]] if extension else self.personas

    def _unanswered_participants(self, number):
        answered = {entry["speaker"] for entry in self.transcript if entry["round"] == number}
        return [p for p in self._round_participants(number) if p["name"] not in answered]

    def _run_round(self, round_number, context, participants=None, *, retrying=False):
        pending = self.personas if participants is None else participants
        with self._lock:
            handoff, self._pending_handoff = self._pending_handoff, None
        self._retrying_round = retrying
        while pending:
            missing = []
            for persona in pending:
                self._check_stop()
                speaker = persona["name"]
                if handoff and speaker != handoff["speaker"]:
                    missing.append(persona)
                    continue
                try:
                    self._speak(persona, context, round_number, handoff)
                except RoleResponseUnavailable as exc:
                    missing.append(persona)
                    with self._lock:
                        pinned = self.role_models.get(speaker)
                        self.round_failures.append({"round": round_number, "speaker": speaker,
                                                    "model": pinned["actual_model"] if pinned else (persona.get("model") or persona.get("agent")),
                                                    "reason": str(exc), "recovered_by": None,
                                                    "response_detail": exc.response_detail,
                                                    **getattr(exc, "agent_failure", {}),
                                                    "handoff_target": handoff["model"] if handoff else None})
                        self._checkpoint_locked()
                    self._flush_events()
                    if not self._retrying_round:
                        context.append(f"{speaker}: Bu turdaki yanıt henüz alınamadı."
                                       + (" Önceki görüşü ortak kayıttadır." if pinned else ""))
                    self._emit("on_status", f"Tur {round_number} · {speaker} yanıt veremedi. Kalan katılımcılar kontrol ediliyor.")
            if missing:
                self._pause_round(round_number, "round_incomplete")
                self._retrying_round = True
                with self._lock:
                    handoff, self._pending_handoff = self._pending_handoff, None
            pending = missing
        self._retrying_round = False

    def _speak(self, persona, context, round_number, handoff=None):
        if is_managed_agent(persona):
            message_id, clean_text = self._await_external_participant(persona, context, round_number)
            context.append(f"[{message_id}] {persona['name']} ({persona['role']}): {clean_text}")
            self._check_stop()
            return
        self._last_response_info = {}
        self._offered_objection_ids = set()
        self._offered_user_question_ids = set()
        raw_resp = (self.call_llm(persona, context, round_number, handoff=handoff)
                    if handoff else self.call_llm(persona, context, round_number))
        if not raw_resp or not raw_resp.strip():
            raise RuntimeError("Sağlayıcı boş cevap döndürdü.")
        clean_text, meta = self._parse_meta_block(raw_resp)
        speaker = persona["name"]
        provider = persona["provider"]
        requested_model = persona.get("model") or DEFAULT_MODELS.get(provider, "")
        recorded = False
        try:
            with self._lock:
                message_id = f"M{len(self.transcript) + 1}"
                route = self._last_response_info
                transfer = None
                if handoff:
                    previous = self.role_models[speaker]
                    replacement = {"provider": route["provider"], "route_model": handoff["model"], "actual_model": route["model"]}
                    transfer = {"round": round_number, "speaker": speaker, "from": dict(previous), "to": replacement,
                                "message_id": message_id}
                    self.model_handoffs.append(transfer)
                    self.role_models[speaker] = replacement
                    provider, requested_model = handoff["provider"], handoff["model"]
                if not meta:
                    self.meta_warnings.append(f"Tur {round_number}, {speaker}: META yok veya okunamadı; görüş takibi eksik olabilir.")
                opinion_count = len(self.opinions)
                self._apply_meta(meta, speaker, round_number, message_id)
                if meta and len(self.opinions) == opinion_count:
                    self.meta_warnings.append(f"Tur {round_number}, {speaker}: geçerli GÖRÜŞ kaydı yok; görüş takibi eksik.")
                self._apply_user_objection_replies(meta, speaker, round_number, message_id)
                for failure in self.round_failures:
                    if failure["round"] == round_number and failure["speaker"] == speaker and not failure["recovered_by"]:
                        failure["recovered_by"] = message_id
                recorded = True
                self._record_locked({"speaker": speaker, "round": round_number, "text": clean_text, "message_id": message_id,
                                     "provider": route.get("provider", provider),
                                     "model": route.get("model", self._actual_model(provider, requested_model)),
                                     "requested_provider": provider, "requested_model": requested_model,
                                     "fallback_used": route.get("fallback_used", False), "route_attempts": route.get("attempts", []),
                                     **({"model_handoff": transfer} if transfer else {})})
        finally:
            if recorded:
                self._flush_events()
        takeover = f" [Model devri: {transfer['from']['actual_model']} → {transfer['to']['actual_model']}]" if transfer else ""
        context.append(f"[{message_id}] {speaker} ({persona['role']}){takeover}: {clean_text}")
        self._check_stop()

    def _check_stop(self):
        if self._stop_event.is_set():
            raise DiscussionStopped()

    def resume(self):
        with self._lock:
            if self.session_status != "awaiting_plan":
                self.is_paused = False
                self._clear_active_pause()

    def unanswered_user_question_ids(self):
        with self._lock:
            return [q["id"] for q in self.questions if q["from"] == "Sen" and q["status"] == "open"]

    def request_plan(self, format_note="", *, allow_unanswered_questions=False):
        with self._lock:
            if (self.session_status != "awaiting_plan" or not self.is_paused or self._stop_event.is_set()
                    or not self.pending_user_msgs.empty()):
                return False
            if not allow_unanswered_questions and self.unanswered_user_question_ids():
                return False
            self.plan_format_note = format_note.strip()[:240]
            self.plan_approved = True
            self.accepting_messages = False
            self.is_paused = False
            self._clear_active_pause()
            return True

    def request_extra_round(self, participants, instruction=""):
        with self._lock:
            if self.session_status != "awaiting_plan" or not self.is_paused or self._stop_event.is_set():
                return False
            requested = set(participants)
            names = [p["name"] for p in self.personas if p["name"] in requested]
            if not names or set(names) != requested:
                return False
            self.rounds += 1
            self.round_extensions.append({
                "round": self.rounds, "kind": "full" if len(names) == len(self.personas) else "focused",
                "participants": names, "instruction": instruction.strip()[:400],
            })
            self.is_paused = False
            self._clear_active_pause()
            return True

    def missing_round_roles(self):
        with self._lock:
            if not self.is_paused or self.session_status != "round_incomplete" or self._stop_event.is_set():
                return []
            return [p["name"] for p in self._unanswered_participants(self.completed_rounds + 1)]

    def handoff_targets(self):
        with self._lock:
            return [name for name in self.missing_round_roles() if name in self.role_models]

    def handoff_options(self, speaker, entries):
        with self._lock:
            if speaker not in self.handoff_targets():
                return []
            previous = self.role_models[speaker]
            if self.routing_config.get("paid_plan_only"):
                # An approved model can speak under a different role on explicit handoff.
                tried = {("openrouter", gap["handoff_target"]) for gap in self.round_failures
                         if gap["round"] == self.completed_rounds + 1 and gap["speaker"] == speaker and gap["handoff_target"]}
            else:
                tried = {(e.get("provider"), e.get("model")) for e in self.routing_events if e.get("event") == "attempt"}
                tried.update((call["provider"], call["actual_model"]) for call in self.api_calls)
            tried.add((previous["provider"], previous["actual_model"]))
            tried.add((previous["provider"], previous["route_model"]))
            mode = self.routing_config["mode"]
            return [entry for entry in entries
                    if entry.get("id") and (entry["provider"], entry["id"]) not in tried
                    and entry["id"] not in ("openrouter/free", "openrouter/auto")
                    and (not self.routing_config.get("paid_plan_only") or
                         (entry["provider"] == "openrouter" and entry["id"] in PAID_PLAN_MODELS))
                    and self.api_keys.get(entry["provider"])
                    and (entry["provider"] == "openrouter" and entry.get("tier") == "free" if mode == "free"
                         else self.routing_config.get("paid_enabled") and entry.get("tier") != "free")]

    def request_handoff(self, speaker, entry):
        with self._lock:
            if not self.handoff_options(speaker, [entry]):
                return False
            self._pending_handoff = {"speaker": speaker, "provider": entry["provider"], "model": entry["id"]}
            self.is_paused = False
            self._clear_active_pause()
            return True

    def stop(self):
        if self.external_chair is not None or self.has_external_participants:
            with self._lock:
                if self.session_status == "completed":
                    return False
                self._request_stop()
                self._chair_wakeup.set()
                self._participant_wakeup.set()
            return True
        self._request_stop()

    def _request_stop(self):
        self.accepting_messages = False
        self._stop_event.set()
        self.is_paused = False
        self._clear_active_pause()

    def save_summary_result(self, summary, source, *, check_stop=False):
        with self._lock:
            if self.external_chair is not None:
                raise RuntimeError("Harici başkan sonucu yalnızca bekleyen başkan isteğiyle kaydedilebilir.")
            if check_stop:
                self._check_stop()
            self._save_summary_result_locked(summary, source)
        self._flush_events()

    def _save_summary_result_locked(self, summary, source):
        previous = (self.summary_text, self.summary_source, self.session_status, self.last_error)
        self.summary_text, self.summary_source = summary, source
        self.session_status = "completed"
        self.last_error = ""
        try:
            state = self._write_checkpoint()
        except Exception:
            self.summary_text, self.summary_source, self.session_status, self.last_error = previous
            raise
        if self.session_path:
            try:
                exported = self.export_snapshot()
                save_summary_md(self.session_path, exported["project"], exported["transcript"],
                                exported["summary_text"], exported["summary_source"], state=state)
            except OSError:
                self._enqueue_event("on_status", "Plan oturum kaydına yazıldı. Markdown dosyası oluşturulamadı.")
        self._enqueue_event("on_state_changed", state)

    def _save_external_summary(self, summary, source, diagnostics):
        with self._lock:
            self._check_stop()
            previous_record = dict(self._external_chair_record)
            previous_diagnostics = self.plan_review_diagnostics
            previous_call = dict(self.agent_calls[-1])
            self.agent_calls[-1].update(status="completed", error_code=None)
            self._external_chair_record.update(status="completed", finished_at=datetime.now(timezone.utc).isoformat())
            self.plan_review_diagnostics = diagnostics
            try:
                self._save_summary_result_locked(summary, source)
            except Exception:
                self._external_chair_record = previous_record
                self.plan_review_diagnostics = previous_diagnostics
                self.agent_calls[-1] = previous_call
                raise
        self._flush_events()

    def generate_summary_only(self, provider=None, model=None):
        with self._lock:
            if self.external_chair is not None:
                raise RuntimeError("Harici başkan oturumunda API özeti yenilenemez.")
            if self._active_operation is not None:
                raise RuntimeError("Motor başka bir işlem yürütürken özet yenilenemez.")
            if self.has_pending_events():
                raise RuntimeError("Bekleyen bildirimlerin teslimi tamamlanmadan özet yenilenemez.")
        with self.acquire_session_locks():
            return self._generate_summary_only(provider, model)

    def _generate_summary_only(self, provider=None, model=None):
        with self._lock:
            if self.external_chair is not None:
                raise RuntimeError("Harici başkan oturumunda API özeti yenilenemez.")
            if self._active_operation is not None:
                raise RuntimeError("Motor başka bir işlem yürütürken özet yenilenemez.")
            if self.has_pending_events():
                raise RuntimeError("Bekleyen bildirimlerin teslimi tamamlanmadan özet yenilenemez.")
            if self.completed_rounds != self.rounds or self.session_status == "review_required":
                raise RuntimeError("Tüm turlar tamamlanmadan nihai rapor üretilemez.")
            self._operation_sequence += 1
            op_id = self._operation_sequence
            self._active_operation = "summary"
            self.is_running = True
            with self._event_lock:
                self._active_operation_id = op_id
                self._active_operation_callbacks = self.callbacks
        try:
            summary, prov, mdl = self.synthesize(provider, model)
            return summary, f"{PROVIDER_LABELS.get(prov, prov)} · {mdl}"
        finally:
            with self._lock:
                self.is_running = False
                self._active_operation = None
                with self._event_lock:
                    self._active_operation_id = None
                    self._active_operation_callbacks = None
            self._flush_events()

    # ------------------------------------------------------------------
    # Meta blok ayristirma / uygulama
    # ------------------------------------------------------------------
    def _parse_meta_block(self, response_text):
        return parse_meta_block(response_text, self.discussion_options["code"])

    @staticmethod
    def _meta_record(line, *, from_visible=False):
        return parse_meta_record(line, from_visible=from_visible)

    @staticmethod
    def _values(meta, key):
        return meta_values(meta, key)

    def _answer_records(self, meta):
        return answer_records(meta)

    def _question_for_answer(self, identifier, speaker):
        return question_for_answer(self.questions, self._offered_user_question_ids, identifier, speaker)

    def _render_tracked_reply(self, meta, speaker):
        return render_tracked_reply(meta, speaker, self.questions, self._offered_user_question_ids)

    @staticmethod
    def _reference(records, value, field):
        return find_reference(records, value, field)

    def _new_decision(self, text, persona_name, current_round, message_id):
        self._decision_counter += 1
        decision = {"id": f"D{self._decision_counter}", "ozet": text, "tur": current_round,
                    "durum": "AKTİF", "proposer": persona_name}
        if message_id:
            decision["message_id"] = message_id
        self.decisions.append(decision)
        return decision

    def _apply_meta(self, meta, persona_name, current_round, message_id=None, *, actual_model=None):
        self.meta_warnings.extend(f"{persona_name}: {warning}" for warning in meta.get("warnings", []))
        for title in self._values(meta, "acik"):
            if not any(i["baslik"].casefold() == title.casefold() for i in self.issues):
                self._issue_counter += 1
                self.issues.append({"id": f"I{self._issue_counter}", "baslik": title,
                                    "durum": "AÇIK", "acan": persona_name, "tur": current_round})
        for value in self._values(meta, "cozuldu"):
            issue = self._reference(self.issues, value, "baslik")
            if issue:
                issue["durum"] = "ÇÖZÜLDÜ"
            else:
                self.unresolved_references.append({"type": "cozuldu", "value": value, "speaker": persona_name})
        for value in self._values(meta, "guncelle"):
            parts = [part.strip() for part in value.split("|", 2)]
            previous = (self._reference(self.decisions, parts[0], "ozet")
                        if re.fullmatch(r"#?D\d+", parts[0], re.IGNORECASE) else None)
            if len(parts) < 2 or not parts[1] or not previous or previous["durum"] != "AKTİF":
                self.meta_warnings.append(f"{persona_name}: güncelleme eşleştirilemedi: {value}")
                continue
            if persona_name not in ("Sen", previous.get("proposer")):
                self.meta_warnings.append(f"{persona_name}: {previous['id']} güncellenmedi. Yalnızca öneren rol veya kullanıcı güncelleyebilir.")
                continue
            replacement = parts[1]
            reason = parts[2] if len(parts) == 3 else ""
            if not reason:
                changes = previous.setdefault("pending_updates", [])
                if not any(change["text"] == replacement and change["speaker"] == persona_name for change in changes):
                    changes.append({"text": replacement, "speaker": persona_name, "round": current_round,
                                    "message_id": message_id})
                continue
            if previous["ozet"].casefold() != replacement.casefold():
                new = self._new_decision(replacement, persona_name, current_round, message_id)
                new.update(replaces=previous["id"], topic_id=previous.get("topic_id", previous["id"]), update_reason=reason)
                previous.update(durum="YERİNİ BIRAKTI", replaced_by=new["id"])
            else:
                previous.pop("pending_updates", None)
                if persona_name == "Sen":
                    previous.pop("user_conflicts", None)
        if conflicts := self._values(meta, "yeniden_ac"):
            # A participant can flag a conflict with a later user message; it cannot rewrite the proposal.
            interventions = {identifier: rnd for rnd, identifier, _, _ in self._user_interventions()}
            message_order = {}
            for index, entry in enumerate(self.transcript):
                for key in ("message_id", "user_question_id", "user_objection_id"):
                    if entry.get(key):
                        message_order[entry[key]] = index
            for value in conflicts:
                target, reference, reason = [part.strip() for part in value.split("|", 2)]
                reference = reference.lstrip("#").upper()
                decision = self._reference(self.decisions, target, "ozet")
                user_round = interventions.get(reference, 0)
                if not decision or decision["durum"] != "AKTİF":
                    self.meta_warnings.append(f"{persona_name}: yeniden inceleme için aktif öneri bulunamadı: {target}")
                    continue
                user_position = user_round, message_order.get(reference, -1)
                decision_position = decision["tur"], message_order.get(decision.get("message_id"), -1)
                if user_round > current_round or user_position <= decision_position:
                    self.meta_warnings.append(f"{persona_name}: kullanıcı müdahalesine bağlı yeniden inceleme eşleştirilemedi: {value}")
                    continue
                reviews = decision.setdefault("user_conflicts", [])
                if not any(review["reference"] == reference for review in reviews):
                    reviews.append({"reference": reference, "text": reason, "speaker": persona_name,
                                    "round": current_round, "message_id": message_id})
        for text in self._values(meta, "karar"):
            if not any(d["ozet"].casefold() == text.casefold() for d in self.decisions):
                self._new_decision(text, persona_name, current_round, message_id)
        for value in self._values(meta, "iptal"):
            decision = self._reference(self.decisions, value, "ozet")
            if not decision:
                self.unresolved_references.append({"type": "iptal", "value": value, "speaker": persona_name})
            elif persona_name not in ("Sen", decision.get("proposer")):
                self.meta_warnings.append(f"{persona_name}: {decision['id']} iptal edilmedi. Öneriyi yalnızca öneren rol veya kullanıcı iptal edebilir.")
            elif decision["durum"] == "AKTİF":
                decision["durum"] = "İPTAL"
                decision["cancelled_by"] = persona_name
                decision["cancellation"] = value
        self._apply_negotiation(meta, persona_name, current_round, message_id, actual_model=actual_model)

    def _apply_negotiation(self, meta, speaker, current_round, message_id=None, *, actual_model=None):
        names = [p["name"] for p in self.personas]
        revision = self._model_revision(speaker)
        if actual_model is None:
            actual_model = self.role_models.get(speaker, {}).get("actual_model")
        for value in self._values(meta, "soru"):
            parts = value.split("|", 1)
            target = next((name for name in names if name.casefold() == parts[0].strip().casefold()), None)
            if len(parts) != 2 or not target or target == speaker or not parts[1].strip():
                self.meta_warnings.append(f"{speaker}: geçersiz soru hedefi/biçimi: {value}")
                continue
            if not any(q["from"] == speaker and q["to"] == target and q["text"] == parts[1].strip()
                       and q["status"] == "open" for q in self.questions):
                self.questions.append({"id": f"Q{len(self.questions) + 1}", "from": speaker,
                                       "to": target, "text": parts[1].strip(), "round": current_round,
                                       "status": "open", "answer": ""})
        for identifier, answer, value in self._answer_records(meta):
            question = self._question_for_answer(identifier, speaker)
            if not answer or not question:
                self.meta_warnings.append(f"{speaker}: yanıt eşleştirilemedi ({identifier}): {value}")
                continue
            replies = question_answers(question)
            if any(reply.get("speaker") == speaker for reply in replies):
                self.meta_warnings.append(f"{speaker}: yinelenen soru yanıtı ({identifier}).")
                continue
            if question["to"] == "Kurul":
                reply = {"speaker": speaker, "text": answer, "round": current_round}
                if message_id:
                    reply["message_id"] = message_id
                question["answers"] = [*replies, reply]
            if question["status"] == "open":
                question.update(status="answered", answer=answer, answered_by=speaker, answered_round=current_round)
        for value in self._values(meta, "gorus"):
            parts = [part.strip() for part in value.split("|", 2)]
            if len(parts) != 3 or not all(parts):
                self.meta_warnings.append(f"{speaker}: görüş için konu, görüş ve gerekçe gerekli: {value}")
                continue
            topic, stance, reason = parts
            ref = re.fullmatch(r"#?([ID])\d+", topic, re.IGNORECASE)
            if ref:
                issue = ref[1].upper() == "I"
                reference = self._reference(self.issues if issue else self.decisions, topic, "baslik" if issue else "ozet")
                if not reference:
                    self.meta_warnings.append(f"{speaker}: görüş konusu eşleştirilemedi: {topic}")
                    continue
                topic = reference.get("topic_id", reference["id"])
            previous = next((o for o in reversed(self.opinions)
                             if o["speaker"] == speaker and o.get("model_revision", 0) == revision
                             and o["topic"].casefold() == topic.casefold()), None)
            self.opinions.append({"speaker": speaker, "topic": topic, "stance": stance,
                                  "reason": reason, "round": current_round,
                                  "model_revision": revision, "model": actual_model,
                                  **({"message_id": message_id} if message_id else {}),
                                  "previous": previous["stance"] if previous else "",
                                  "changed": bool(previous and previous["stance"].casefold() != stance.casefold())})
        for value in self._values(meta, "itiraz"):
            parts = value.split("|", 1)
            decision = self._reference(self.decisions, parts[0].strip(), "ozet")
            if len(parts) != 2 or not parts[1].strip() or not decision or decision["durum"] != "AKTİF":
                self.meta_warnings.append(f"{speaker}: itiraz eşleştirilemedi: {value}")
                continue
            if any(o["decision_id"] == decision["id"] and o["speaker"] == speaker
                   and o.get("model_revision", 0) == revision
                   and o["reason"] == parts[1].strip() and o["status"] == "open" for o in self.objections):
                continue
            self.objections.append({"id": f"O{len(self.objections) + 1}", "decision_id": decision["id"],
                                    "speaker": speaker, "reason": parts[1].strip(), "round": current_round,
                                    "status": "open", "model_revision": revision})
        for value in self._values(meta, "itiraz_cozuldu"):
            parts = value.split("|", 1)
            objection = self._reference(self.objections, parts[0].strip(), "reason")
            if (len(parts) == 2 and parts[1].strip() and objection and objection["speaker"] == speaker
                    and objection.get("model_revision", 0) == revision):
                objection.update(status="resolved", resolution=parts[1].strip(), resolved_round=current_round)
            else:
                self.meta_warnings.append(f"{speaker}: yalnızca kendi itirazını gerekçeyle kapatabilir: {value}")
        for key, stance in (("destek", "support"), ("karsi", "oppose")):
            for value in self._values(meta, key):
                reference, separator, reason = value.partition("|")
                reference, reason = reference.strip(), reason.strip()
                if not separator or not reason or speaker not in names:
                    self.meta_warnings.append(f"{speaker}: destek/karşı görüş eşleştirilemedi: {value}")
                    continue
                references = (dict.fromkeys(re.split(r"\s*[,/]\s*", reference.upper().replace("#", "")))
                              if DECISION_IDS_RE.fullmatch(reference) else [reference])
                for identifier in references:
                    decision = self._reference(self.decisions, identifier, "ozet")
                    if not decision or decision["durum"] != "AKTİF":
                        self.meta_warnings.append(f"{speaker}: destek/karşı görüş eşleştirilemedi: {identifier} | {reason}")
                        continue
                    self.votes.append({"decision_id": decision["id"], "speaker": speaker, "stance": stance,
                                       "reason": reason, "round": current_round, "model_revision": revision,
                                       "model": actual_model})

    def _model_revision(self, speaker):
        return model_revision(self.model_handoffs, speaker)

    def decision_assessments(self):
        return decision_assessments(
            self.personas, self.decisions, self.votes, self.objections,
            self.model_handoffs, self.rounds, self.last_full_round, self.round_extensions,
        )

    def _apply_user_objection_replies(self, meta, speaker, round_number, message_id):
        for value in self._values(meta, "mudahale_yaniti"):
            identifier, separator, reply = value.partition("|")
            identifier = identifier.strip().lstrip("#").upper()
            if separator and reply.strip() and identifier in self._offered_objection_ids:
                objection = next(item for item in self.user_objections if item["id"] == identifier)
                if not any(item["message_id"] == message_id for item in objection["replies"]):
                    objection["replies"].append({"speaker": speaker, "round": round_number,
                                                 "message_id": message_id, "text": reply.strip()})
            else:
                self.meta_warnings.append(f"{speaker}: kullanıcı itirazı yanıtı eşleştirilemedi: {value}")

    def evidence_report(self, *, include_technical_warnings=True):
        return build_evidence_report(
            self.decision_assessments(), self.issues, self.opinions, self.questions,
            self.user_objections, self.decisions, self.unresolved_references,
            self.meta_warnings, self.round_extensions, self.last_full_round,
            include_technical_warnings=include_technical_warnings,
        )

    def _previous_round_context(self, round_number):
        lines = []
        for entry in self.transcript:
            if entry["round"] != round_number - 1:
                continue
            text = context_excerpt(entry["text"], 3200)
            reference = entry.get("user_question_id") or entry.get("user_objection_id") or entry.get("message_id")
            prefix = f"[{reference}] " if reference else ""
            lines.append(f"{prefix}{entry['speaker']}: {text}")
        return "\n\n".join(lines) or "Önceki tur kaydı yok."

    def _latest_opinions(self):
        latest = {}
        for opinion in self.opinions:
            latest[(opinion["speaker"], opinion["topic"], opinion.get("model_revision", 0))] = opinion
        return list(latest.values())

    def _user_interventions(self):
        records = []
        seen = Counter()
        for index, entry in enumerate(self.transcript, start=1):
            if entry["speaker"] != "Sen":
                continue
            kind = "Soru" if entry.get("user_question_id") else "İtiraz" if entry.get("user_objection_id") else "Not"
            identifier = entry.get("user_question_id") or entry.get("user_objection_id") or entry.get("message_id", f"M{index}")
            records.append((entry.get("round", 0), identifier, kind, entry["text"]))
            seen[entry["text"]] += 1
        for index, text in enumerate(self.user_instructions, start=1):
            if seen[text]:
                seen[text] -= 1
            else:
                records.append((0, f"N{index}", "Not", text))
        records.extend((item["round"], f"E{item['round']}", "Ek tur görevi", item["instruction"])
                       for item in self.round_extensions if item.get("instruction"))
        records.sort(key=lambda item: item[0])
        return records

    def _user_context(self, *, include_project=True):
        """Give interventions and the original request stable references in every prompt."""
        records = self._user_interventions()
        sections = []
        requirements = {"K0": "Hedef"}
        if include_project:
            sections.append(f"Başlangıç hedefi ve şartları [K0]:\n{self.project}")
            items = re.findall(r"(?m)^[ \t]*(?:[-*•]|\d+[.)])[ \t]+(\S.*)$", self.project)
            if items:
                sections.append("Başlangıç konusundaki ayrı maddeler:\n" + "\n".join(
                    f"[K{index}] {item}" for index, item in enumerate(items, start=1)
                ))
                requirements.update((f"K{index}", "Madde") for index in range(1, len(items) + 1))
        if records:
            sections.extend(["Kullanıcı müdahaleleri (tur sırasıyla):", "\n".join(
                f"[{identifier} · {kind}" + (f" · Tur {rnd}" if rnd else "") + f"] {text}"
                for rnd, identifier, kind, text in records
            )])
        requirements.update((identifier, kind) for _, identifier, kind, _ in records)
        return "\n\n".join(sections), requirements

    def _negotiation_context(self, name):
        own_questions = [q for q in self.questions if q["status"] == "open" and (q["from"] == "Sen" or q["to"] == name)]
        own_question_ids = {q["id"] for q in own_questions}
        active_decisions = {d["id"] for d in self.decisions if d["durum"] == "AKTİF"}
        record = {"katilimcilar": [p["name"] for p in self.personas],
                           "son_gorusler": self._latest_opinions(),
                           "sana_sorulan_acik_sorular": own_questions,
                           "soru_ve_yanitlar": [q for q in self.questions if q["id"] not in own_question_ids],
                           "acik_itirazlar": [o for o in self.objections if o["status"] == "open"
                                             and o["decision_id"] in active_decisions],
                           "iptal_edilen_oneriler": [d for d in self.decisions if d["durum"] == "İPTAL"],
                           "kullanici_itirazlari": self.user_objections,
                           "model_devirleri": self.model_handoffs,
                           "eslesmeyen_islemler": self.unresolved_references}
        return json.dumps({field: value for field, value in record.items() if value},
                          ensure_ascii=False, separators=(",", ":"))

    def _format_open_issues(self):
        return format_open_issues(self.issues)

    def _format_decisions(self):
        return format_decisions(self.decisions)

    def _format_decision_reviews(self):
        return format_decision_reviews(self.decisions)

    def _format_decision_updates(self):
        return format_decision_updates(self.decisions)

    def _actual_model(self, provider, requested):
        details = self._last_call_details
        if details.get("provider") == provider and details.get("requested_model") == requested:
            return details.get("actual_model") or requested
        return requested

    def _save_call_usage(self, provider, requested, actual, prompt_tokens=None, completion_tokens=None,
                         cost=None, finish_reason=None, reasoning_tokens=None, output_token_limit=None):
        details = {"provider": provider, "requested_model": requested, "actual_model": actual or requested,
                   "original_requested_model": self._request_context.get("requested_model", requested),
                   "prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens, "reasoning_tokens": reasoning_tokens,
                   "total_tokens": prompt_tokens + completion_tokens if prompt_tokens is not None and completion_tokens is not None else None,
                   "cost": cost, "finish_reason": finish_reason, "layer": self.routing_config["mode"],
                   "output_token_limit": output_token_limit,
                   "purpose": self._request_context.get("purpose", "")}
        with self._lock:
            self._last_call_details = details
            self.api_calls.append(details)

    # ------------------------------------------------------------------
    # Alt seviye: tek bir saglayiciya ham cagri
    # ------------------------------------------------------------------
    def _last_model_call(self, provider, model, purpose):
        return next((call for call in reversed(self.api_calls)
                     if (call["purpose"], call["provider"], call["requested_model"]) == (purpose, provider, model)), None)

    def _output_token_limit(self, provider, model, *, purpose=None, selected_limit=None):
        if not self.routing_config.get("paid_plan_only"):
            return None
        if purpose is None:
            purpose = self._request_context.get("purpose", "")
        if selected_limit is None:
            selected_limit = self.discussion_options["output_limit"]
        job = "summary" if purpose == "summary" else "critic" if model in (PAID_PLAN_CRITIC, PAID_PLAN_SONNET) else "participant"
        limits = DETAIL_PROFILES[self.plan_detail]["output_limits"]
        automatic_limit = limits.get("sonnet", limits[job]) if job == "critic" and model == PAID_PLAN_SONNET else limits[job]
        if provider == "openrouter" and model in LOW_REASONING_PLAN_MODELS:
            automatic_limit = max(automatic_limit, 12000 if self.plan_detail == "detailed" else 8000)
        elif provider == "openrouter" and model in HIGH_REASONING_PLAN_MODELS:
            automatic_limit = max(automatic_limit, 16000 if job == "summary" or self.plan_detail == "detailed" else 8000)
        limit = selected_limit or automatic_limit
        previous = self._last_model_call(provider, model, purpose)
        if not previous:
            return limit
        used_limit = previous.get("output_token_limit") or limit
        if previous.get("finish_reason") == "length":
            used_limit = min(max(OUTPUT_LIMITS), max(8000, 2 * used_limit))
        return max(limit, used_limit)

    def retry_output_increase(self, provider, model, purpose, selected_limit):
        with self._lock:
            previous = self._last_model_call(provider, model, purpose)
            if not previous or previous.get("finish_reason") != "length" or not previous.get("output_token_limit"):
                return None
            next_limit = self._output_token_limit(provider, model, purpose=purpose, selected_limit=selected_limit)
            old_limit = previous["output_token_limit"]
            return (old_limit, next_limit) if next_limit and next_limit > old_limit else None

    def _response_timeout(self, output_limit, *, extra_seconds=0):
        timeout = max(30, min(60, float(self.routing_config.get("response_timeout_seconds", 60))))
        if output_limit and output_limit > 5000:
            timeout = max(timeout, min(600, (output_limit + 3999) // 4000 * 60))
        if extra_seconds > 0:
            return min(600, timeout + float(extra_seconds))
        return timeout

    def _raw_call(self, prov, model, prompt, key, system_prompt=None):
        limit = self._output_token_limit(prov, model)
        timeout = self._response_timeout(limit, extra_seconds=self._timeout_bonus_seconds)
        options = {}
        resolved_model = model or DEFAULT_MODELS.get(prov, "")
        if is_custom_provider(prov):
            info = self.custom_providers.get(prov)
            if not isinstance(info, dict) or not info.get("base_url"):
                raise PolicyError(f"Özel sağlayıcı bulunamadı: {prov}")
            if not resolved_model:
                resolved_model = str(info.get("default_model") or "").strip()
            options["base_url"] = info["base_url"]
        if limit is not None:
            options["max_output_tokens"] = limit
            if model == PAID_PLAN_CRITIC:
                options["reasoning_enabled"] = False
            elif prov == "openrouter" and model in LOW_REASONING_PLAN_MODELS:
                options["reasoning_effort"] = "low"
            elif prov == "openrouter" and model in HIGH_REASONING_PLAN_MODELS and self._request_context.get("purpose") == "summary":
                options["reasoning_effort"] = "medium"
        try:
            result = self._request_runner(provider=prov, model=resolved_model, prompt=prompt, key=key,
                system_prompt=system_prompt, mode=self.routing_config["mode"], timeout_seconds=timeout,
                cancel_event=self._stop_event, skip_event=self._skip_event, **options)
        except api_transport.RequestCancelled:
            raise DiscussionStopped() from None
        with self._lock:
            self._check_stop()
            if self._skip_event.is_set():
                raise api_transport.ModelSkipped("Kullanıcı diğer modeli seçti")
            self._network_active = False
            self._save_call_usage(prov, resolved_model, result.get("actual_model"),
                                  result.get("prompt_tokens"), result.get("completion_tokens"),
                                  result.get("cost"), result.get("finish_reason"), result.get("reasoning_tokens"),
                                  output_token_limit=limit)
        if limit is not None and result.get("finish_reason") == "length":
            raise routing.OutputLimitError("Model yanıtı token tavanında kesildi.")
        return result.get("text")

    def request_skip_current_model(self, expected_request_id=None):
        with self._lock:
            if not self._network_active or self._stop_event.is_set():
                return False
            if expected_request_id is not None and expected_request_id != self._current_request_id:
                return False
            self._skip_event.set()
            return True

    # ------------------------------------------------------------------
    # Orta seviye: gecikme + rate-limit'te otomatik yeniden deneme
    # ------------------------------------------------------------------
    def _route_event(self, kind, **details):
        event = {"time": datetime.now(timezone.utc).isoformat(), "event": kind,
                 "layer": self.routing_config["mode"], **self._request_context, **self._active_route, **details}
        with self._lock:
            self.routing_events.append(event)
            self._checkpoint_locked()
            self._enqueue_event("on_routing_event", dict(event))
        self._flush_events()
        return event

    def _routing_wait(self, seconds, reason="Bekleme"):
        self._check_stop()
        if seconds > 0:
            self._emit("on_status", f"{reason}: {seconds:.1f} sn. Durdur ile iptal edebilirsiniz.")
            self._route_event("wait", seconds=round(seconds, 2), reason=reason)
            if self._stop_event.wait(seconds):
                raise DiscussionStopped()

    def _call_provider_with_retry(self, prov, model, prompt, key, system_prompt=None, allow_retry=True):
        cfg = self.routing_config
        custom_info = self.custom_providers.get(prov) if is_custom_provider(prov) else None
        if custom_info and is_loopback_url(custom_info.get("base_url", "")):
            interval = 0.0
        else:
            interval = max(4, float(cfg["free_interval_seconds"])) if cfg["mode"] == "free" else max(0, float(cfg["paid_interval_seconds"]))
        pace_key = self.pacer.key(prov, key)
        paid_plan_recovery = bool(allow_retry and cfg.get("paid_plan_only") and cfg.get("paid_plan_auto_retry", True))
        retries = 1 if paid_plan_recovery else max(0, min(MAX_RETRIES, int(cfg["max_retries"])))
        if not paid_plan_recovery and (
            not allow_retry or cfg.get("paid_plan_only")
            or (cfg["mode"] == "free" and not cfg.get("free_retry_same_model", False))
        ):
            retries = 0
        timeout_bonus = 0
        for attempt in range(retries + 1):
            self._active_route.update(provider=prov, model=model, attempt=attempt + 1, attempt_limit=retries + 1)
            self._check_stop()
            if self.pacer.daily_blocked(pace_key):
                raise DailyQuotaExhausted("Sağlayıcının ortak günlük kotası dolu; aynı hesapta model değişimi kotayı yenilemez.")
            self.pacer.acquire(pace_key, interval, lambda delay: self._routing_wait(delay, "Çağrı aralığı / ortak kota beklemesi"))
            self._check_stop()
            self._emit("on_status", f"{self._provider_label(prov)} / {model}: yanıt bekleniyor...")
            with self._lock:
                self._skip_event.clear()
                self._request_sequence += 1
                self._current_request_id = f"request-{self._request_sequence}"
                self._network_active = True
                self._timeout_bonus_seconds = timeout_bonus
                output_limit = self._output_token_limit(prov, model)
                self._active_route.update(request_id=self._current_request_id,
                    timeout_seconds=self._response_timeout(output_limit, extra_seconds=timeout_bonus),
                    output_token_limit=output_limit)
            try:
                self._route_event("attempt", provider=prov, model=model, attempt=attempt + 1)
                text = self._raw_call(prov, model, prompt, key, system_prompt=system_prompt)
                with self._lock:
                    self._network_active = False
                if not text or not text.strip():
                    raise EmptyResponseError("Görünür yanıt metni yok")
                response_detail = None
                if system_prompt is not None or META_BLOCK_MARKER in text:
                    visible, meta = self._parse_meta_block(text)
                    if not visible:
                        speaker = self._request_context.get("role_name")
                        tracked = self._render_tracked_reply(meta, speaker) if speaker in self.role_models else ""
                        if not tracked:
                            raise routing.MetaOnlyResponseError("Yanıt yalnızca yapılandırılmış kayıt içeriyor; görünür görüş yok")
                        response_detail = "tracked_reply"
                        text = "Modelin takip kayıtlarından gösterilen yanıt\n\n" + tracked + "\n\n" + text
                if self._request_context.get("purpose") == "summary":
                    text = filter_code_blocks(text, self.discussion_options["code"])
                    if not text:
                        raise EmptyResponseError("Plan yanıtında gösterilebilir metin yok")
                self._route_event("success", provider=prov, model=self._actual_model(prov, model), attempt=attempt + 1,
                                  **({"response_detail": response_detail} if response_detail else {}))
                return text
            except (DiscussionStopped, CallbackError):
                raise
            except Exception as exc:
                with self._lock:
                    self._network_active = False
                self._check_stop()
                kind = error_kind(exc)
                retry_after = retry_after_seconds(exc)
                item = {"provider": prov, "model": model, "error_type": getattr(exc, "remote_error_type", type(exc).__name__),
                        "http_status": getattr(exc, "status_code", None), "attempt": attempt + 1,
                        "reason": kind, "retry_after": retry_after, "limit_source": routing.limit_source(exc),
                        "response_detail": "meta_only" if isinstance(exc, routing.MetaOnlyResponseError) else
                                           "empty_content" if isinstance(exc, EmptyResponseError) else None}
                self.api_errors.append(item)
                self._route_event("failure", **item)
                if kind == "daily_quota":
                    self.pacer.block_daily(pace_key)
                    raise DailyQuotaExhausted("Ortak günlük kota dolu; ücretsiz model havuzunda tekrar çağrı yapılmadı.") from None
                if kind == "account_rate_limit":
                    self.pacer.cooldown(pace_key, max(retry_after, float(cfg["backoff_seconds"])))
                if paid_plan_recovery and attempt < retries:
                    if kind == "output_limit":
                        next_limit = self._output_token_limit(prov, model)
                        if next_limit and output_limit and next_limit > output_limit:
                            self._route_event("retry", provider=prov, model=model, reason=kind, seconds=0,
                                              output_token_limit=next_limit)
                            self._emit("on_status",
                                f"{model}: yanıt {output_limit:,} token tavanında kesildi; "
                                f"{next_limit:,} tavanla yeniden deneniyor...".replace(",", ".")
                            )
                            continue
                    elif kind in ("response_timeout", "temporary"):
                        timeout_bonus = 60
                        next_timeout = self._response_timeout(output_limit, extra_seconds=timeout_bonus)
                        delay = (0.0 if kind == "response_timeout" else
                                 max(retry_after, min(5.0, float(cfg.get("paid_interval_seconds", 3)))))
                        if delay <= 120:
                            self._route_event("retry", provider=prov, model=model, reason=kind, seconds=delay,
                                              timeout_seconds=next_timeout)
                            if delay > 0:
                                self._routing_wait(delay, "Geçici servis hatası sonrası yeniden deneme")
                            else:
                                self._emit("on_status",
                                    f"{model}: yanıt süresi doldu; {next_timeout:.0f} sn süreyle yeniden deneniyor..."
                                )
                            continue
                if not paid_plan_recovery and kind in ("rate_limit", "upstream_rate_limit", "account_rate_limit", "temporary") and attempt < retries:
                    delay = max(retry_after, float(cfg["backoff_seconds"]) * (2 ** attempt))
                    if delay <= 120:
                        self._route_event("retry", provider=prov, model=model, seconds=delay)
                        self._routing_wait(delay, "Kota / geçici hata sonrası yeniden deneme")
                        continue
                if kind in ("rate_limit", "upstream_rate_limit", "response_timeout", "user_skip"):
                    self._model_cooldowns[(prov, model)] = time.monotonic() + max(retry_after, 60)
                raise
            finally:
                with self._lock:
                    self._network_active = False
                    self._timeout_bonus_seconds = 0

    def _request_with_fallback(self, provider, model, prompt, system_prompt=None, purpose="discussion", role_name=None,
                               handoff=False):
        self._check_stop()
        pinned = self.role_models.get(role_name) if role_name is not None else None
        if pinned and not handoff:
            provider, model = pinned["provider"], pinned["route_model"]
        requested = {"requested_provider": provider, "requested_model": model, "purpose": purpose}
        if role_name is not None:
            requested["role_name"] = role_name
        self._request_context = requested
        self._active_route = {}
        if provider == "openrouter" and self.routing_config["mode"] == "free" and not self._quota_checked:
            self._quota_checked = True
            try:
                self.free_quota = self._quota_loader(self.api_keys.get("openrouter", ""))
            except Exception:
                self._emit("on_status", "Ücretsiz kota sorgulanamadı; kalan kota bilinmiyor. API hataları ayrıca takip edilecek.")
            if self.free_quota:
                q = self.free_quota
                self._emit("on_status", f"OpenRouter günlük ücretsiz kota: kullanılan {q.get('used', '?')} / {q.get('limit', '?')}; kalan {q.get('remaining', '?')}.")
                self.checkpoint()
                if q.get("remaining") == 0:
                    self.pacer.block_daily(self.pacer.key("openrouter", self.api_keys.get("openrouter", "")))
                    has_other_providers = any(
                        is_managed_agent(p) or is_custom_provider(p.get("provider"))
                        for p in self.personas
                    )
                    if role_name is not None and has_other_providers:
                        raise RoleResponseUnavailable(
                            "OpenRouter günlük ücretsiz kota dolu; yerel/CLI katılımcılar etkilenmeden devam ediyor."
                        )
                    raise DailyQuotaExhausted("OpenRouter günlük ücretsiz kota dolu; kalan 0. Yeni model isteği gönderilmedi. Kota yenilenince yeni oturum başlatabilirsiniz.")
        try:
            candidates = self.route_policy.candidates(provider, model, self.api_keys)
        except PolicyError as exc:
            if handoff:
                raise RoleResponseUnavailable(f"Devir adayı {model} kullanılamıyor. {exc}") from None
            raise
        missing_primary = bool(candidates and (candidates[0]["provider"], candidates[0]["model"]) != (provider, model))
        history_skips = []
        track_role_candidates = role_name is not None and not pinned and self.routing_config.get("automatic_fallback")
        if track_role_candidates and self._failed_role_routes:
            for candidate in candidates:
                previous = self._failed_role_routes.get((candidate["provider"], candidate["model"]))
                if previous:
                    history_skips.append({**candidate, **previous})
            candidates = self.route_policy.candidates(provider, model, self.api_keys, excluded=self._failed_role_routes)
        if pinned:
            candidates = [c for c in candidates if (c["provider"], c["model"]) == (provider, model)]
            if handoff:
                self._emit("on_status", f"{role_name}: kullanıcı seçimiyle {model} devir için deneniyor.")
            else:
                self._emit("on_status", f"{role_name}: model sabit — {pinned['actual_model']}. Otomatik model değişimi kapalı.")
        event_start = len(self.routing_events)
        error_start = len(self.api_errors)
        self._route_event("plan", candidates=candidates,
                          automatic_fallback=not pinned and self.routing_config.get("automatic_fallback", False),
                          catalog_fallback=not pinned and self.routing_config.get("mode") == "free" and self.routing_config.get("free_catalog_fallback", False))
        if missing_primary and not pinned:
            self._route_event("skipped", provider=provider, model=model, reason="not_in_catalog")
        for previous in history_skips:
            self._route_event("skipped", reason="session_model_failed", **previous)
        attempts, blocked_providers = [], set()
        for index, candidate in enumerate(candidates):
            prov, mid = candidate["provider"], candidate["model"]
            self._active_route = {"provider": prov, "model": mid,
                                  "candidate_index": index + 1, "candidate_count": len(candidates)}
            self._check_stop()
            prov_key = self.api_keys.get(prov, "")
            if prov in blocked_providers or self.pacer.daily_blocked(self.pacer.key(prov, prov_key)):
                self._route_event("skipped", provider=prov, model=mid, reason="provider_blocked")
                continue
            cooldown = self._model_cooldowns.get((prov, mid), 0) - time.monotonic()
            if cooldown > 0:
                if pinned and self._retrying_round and cooldown <= 120:
                    self._routing_wait(cooldown, "Sabit modelin önceki hata sonrası bekleme süresi")
                else:
                    self._route_event("skipped", provider=prov, model=mid, reason="model_cooldown")
                    continue
            if (prov, mid) != (provider, model):
                self._emit("on_status", f"{model} yanıt veremedi; aynı katmanda {mid} deneniyor.")
                self._route_event("fallback", provider=prov, model=mid, reason="primary_unavailable")
            try:
                candidate_error_start = len(self.api_errors)
                if handoff:
                    text = self._call_provider_with_retry(prov, mid, prompt, prov_key,
                                                          system_prompt=system_prompt, allow_retry=False)
                elif system_prompt is None:
                    text = self._call_provider_with_retry(prov, mid, prompt, prov_key)
                else:
                    text = self._call_provider_with_retry(prov, mid, prompt, prov_key, system_prompt=system_prompt)
                actual = self._actual_model(prov, mid)
                if handoff and (prov, actual) == (pinned["provider"], pinned["actual_model"]):
                    raise RoleResponseUnavailable("Devir isteğini önceki model yanıtladı. Devir uygulanmadı.")
                if pinned and not handoff and actual != pinned["actual_model"]:
                    raise PolicyError("Sabit rolün gerçek model kimliği değişti; yanıt kabul edilmedi.")
                if role_name is not None and not pinned:
                    self.role_models[role_name] = {"provider": prov, "route_model": mid, "actual_model": actual}
                attempts.append({"provider": prov, "model": mid, "status": "success"})
                self._last_response_info = {**requested, "provider": prov, "model": actual,
                                            "fallback_used": (prov, mid) != (provider, model), "attempts": attempts}
                return text, prov, actual
            except (DiscussionStopped, CallbackError, RoleResponseUnavailable):
                raise
            except PolicyError:
                raise
            except api_transport.TransportCleanupError:
                raise PolicyError("Önceki istek işlemi sonlandırılamadı; arka planda birikme olmaması için yeni model denenmedi.") from None
            except DailyQuotaExhausted:
                blocked_providers.add(prov)
                attempts.append({"provider": prov, "model": mid, "status": "daily_quota"})
            except Exception as exc:
                kind = error_kind(exc)
                attempts.append({"provider": prov, "model": mid, "status": kind})
                if track_role_candidates and kind in ROLE_ROUTE_FAILURES:
                    logged_error = self.api_errors[-1] if len(self.api_errors) > candidate_error_start else {}
                    self._failed_role_routes[(prov, mid)] = {
                        "previous_reason": kind,
                        "previous_purpose": purpose,
                        "http_status": getattr(exc, "status_code", None),
                        "response_detail": logged_error.get("response_detail"),
                    }
                if kind == "configuration" or (kind == "account_rate_limit" and retry_after_seconds(exc) > 120):
                    blocked_providers.add(prov)
        current_events = self.routing_events[event_start:]
        tried = list(dict.fromkeys(e["model"] for e in current_events if e.get("event") == "attempt"))
        skipped = sum(e.get("event") == "skipped" for e in current_events)
        reasons = {"empty_response": "görünür yanıt metni yok", "rate_limit": "kota/hız sınırı",
                   "upstream_rate_limit": "model sağlayıcısının ortak kapasite sınırı",
                   "account_rate_limit": "hesabın ortak hız sınırı", "daily_quota": "ortak günlük kota dolu",
                   "configuration": "anahtar veya hesap erişim sorunu", "temporary": "geçici servis hatası",
                   "model_unavailable": "model kullanılamıyor", "response_timeout": "toplam yanıt süresi doldu",
                   "output_limit": "yanıt token sınırında kesildi", "user_skip": "kullanıcı diğer modeli seçti"}
        errors = self.api_errors[error_start:]
        last = errors[-1] if errors else {}
        if not last:
            skipped_events = [e for e in current_events if e.get("event") == "skipped"]
            if skipped_events:
                latest = skipped_events[-1]
                last = {"model": latest.get("model", model), "reason": latest.get("reason")}
                if last["reason"] == "provider_blocked" and self.pacer.daily_blocked(self.pacer.key(provider, self.api_keys.get(provider, ""))):
                    last["reason"] = "daily_quota"
        reasons.update(model_cooldown="önceki hata sonrası model geçici beklemede", provider_blocked="sağlayıcı erişimi kapalı",
                       session_model_failed="model bu oturumda daha önce başarısız oldu veya kullanıcı tarafından atlandı")
        cause = reasons.get(last.get("reason"), "uygun kullanılabilir model kalmadı")
        if last.get("response_detail") == "meta_only":
            cause = "model yalnızca takip kaydı gönderdi, gösterilebilir görüş yok"
        if last.get("http_status"):
            cause += f" (HTTP {last['http_status']})"
        detail = f"{len(tried)} model denendi, {skipped} aday atlandı. Son neden: {last.get('model', model)} — {cause}."
        if not self.routing_config.get("automatic_fallback"):
            detail += " Otomatik yedek seçimi ayarlarda kapalı."
        if handoff:
            raise RoleResponseUnavailable(detail + f" {model} ile devir tamamlanamadı. Önceki model sabit kaldı.",
                                          last.get("response_detail"))
        if pinned:
            detail += f" {role_name} rolü {pinned['actual_model']} modeline sabit; başka modele geçilmedi."
            if last.get("reason") in ROLE_ROUTE_FAILURES | {"model_cooldown"}:
                raise RoleResponseUnavailable(detail, last.get("response_detail"))
        if role_name and provider == "openrouter" and last.get("reason") == "daily_quota":
            if any(is_managed_agent(p) or is_custom_provider(p.get("provider")) for p in self.personas):
                raise RoleResponseUnavailable(detail, last.get("response_detail"))
        if role_name and self.routing_config.get("paid_plan_only") and (
                last.get("reason") == "output_limit" or last.get("response_detail") == "meta_only"):
            raise RoleResponseUnavailable(detail, last.get("response_detail"))
        raise RoutesExhausted(detail + " Katman dışına çıkılmadı; eksik oturum raporu kaydedildi.")

    # ------------------------------------------------------------------
    # Persona konuşma turu
    # ------------------------------------------------------------------
    def _prepare_turn_prompts(self, persona, round_context, current_round, handoff=None):
        name = persona["name"]
        extension = self._round_extension(current_round)

        with self._lock:
            self._drain_user_messages(round_context)
            user_context, _ = self._user_context(include_project=False)
            open_issues_str = self._format_open_issues()
            decisions_str = self._format_decisions()
            decision_updates = self._format_decision_updates()
            decision_reviews = self._format_decision_reviews()
            common_record = (self._previous_round_snapshot[1]
                             if self._previous_round_snapshot and self._previous_round_snapshot[0] == current_round
                             else self._previous_round_context(current_round))
            round_str = "\n".join(round_context) or "Bu turda henüz yeni mesaj yok."
            negotiation = self._negotiation_context(name)
            offered_objection_ids = {item["id"] for item in self.user_objections}
            offered_user_question_ids = {q["id"] for q in self.questions if q["from"] == "Sen"}
            self._offered_objection_ids = set(offered_objection_ids)
            self._offered_user_question_ids = set(offered_user_question_ids)
            unanswered_questions = self.unanswered_user_question_ids()

        handoff_previous_model = None
        if handoff:
            handoff_previous_model = self.role_models[name]["actual_model"]
        previous_gap = next((gap for gap in reversed(self.round_failures)
                             if gap["round"] == current_round and gap["speaker"] == name and not gap["recovered_by"]), None)
        meta_only_retry = bool(previous_gap and (previous_gap.get("response_detail") == "meta_only"
                                                 or "görünür yanıt metni yok" in previous_gap["reason"]))
        sys_prompt, prompt = build_turn_prompts(
            project=self.project,
            persona=persona,
            discussion_options=self.discussion_options,
            plan_detail=self.plan_detail,
            current_round=current_round,
            total_rounds=self.rounds,
            extension=extension,
            user_context=user_context,
            open_issues_str=open_issues_str,
            decisions_str=decisions_str,
            decision_updates=decision_updates,
            decision_reviews=decision_reviews,
            common_record=common_record,
            round_str=round_str,
            negotiation=negotiation,
            unanswered_questions=unanswered_questions,
            handoff_previous_model=handoff_previous_model,
            meta_only_retry=meta_only_retry,
        )
        if self.previous_summary:
            prompt += "\n\nÖnceki plan (revizyon kaynağı):\n" + self.previous_summary
        return sys_prompt, prompt, offered_objection_ids, offered_user_question_ids

    def call_llm(self, persona, round_context, current_round, handoff=None):
        prov = persona["provider"]
        model = persona["model"]
        name = persona["name"]
        sys_prompt, prompt, _, _ = self._prepare_turn_prompts(persona, round_context, current_round, handoff=handoff)
        if handoff:
            prov, model = handoff["provider"], handoff["model"]
        options = {"handoff": True} if handoff else {}
        text, _, _ = self._request_with_fallback(prov, model or DEFAULT_MODELS[prov], prompt, sys_prompt,
                                                purpose=f"Tur {current_round} / {name}", role_name=name, **options)
        return text

    # ------------------------------------------------------------------
    # Özet: istenirse belirli sağlayıcı/model, başarısız olursa otomatik yedek zincir
    # Donen deger: (ozet_metni, kullanilan_saglayici, kullanilan_model)
    # Not: artik ham transkript degil, biriktirilmis issues/decisions
    # kullaniliyor -> hem daha tutarli (yorum degil, veri) hem daha ucuz.
    # ------------------------------------------------------------------
    def _prepare_summary_context(self):
        if self.completed_rounds != self.rounds:
            raise RuntimeError("Nihai rapor için seçilen tüm turlar tamamlanmalı.")
        if self.require_plan_approval and not self.plan_approved:
            raise RuntimeError("Nihai rapor için Planı Hazırla seçilmeli.")
        evidence = self.evidence_report()
        user_context, requirements = self._user_context()
        working_evidence = self.evidence_report(include_technical_warnings=False)
        active_ids = {d["id"] for d in self.decisions if d["durum"] == "AKTİF"
                      and not (d.get("pending_updates") or d.get("user_conflicts"))}
        latest_votes = {(v["decision_id"], v["speaker"]): v for v in self.votes
                        if v["decision_id"] in active_ids and v.get("model_revision", 0) == self._model_revision(v["speaker"])}
        last_full_round = self.last_full_round or self.completed_rounds
        focused_rounds = {item["round"] for item in self.round_extensions if item["kind"] == "focused"}
        detail = DETAIL_PROFILES[self.plan_detail]
        excerpt_limit = detail["summary_excerpt_chars"]
        supplemental_records = {
            "guncel_oneriler": [d for d in self.decisions if d["id"] in active_ids],
            "gorusler": self._latest_opinions(),
            "yanitlanan_sorular": [q for q in self.questions if q["status"] != "open"],
            "kapanan_itirazlar": [o for o in self.objections if o["status"] != "open"],
            "destek_gerekceleri": [v for v in latest_votes.values() if v["stance"] == "support"],
            "model_devirleri": self.model_handoffs,
            "son_tam_kurul_yanitlari": [
                {"tur": entry["round"], "rol": entry["speaker"], "mesaj": entry.get("message_id"),
                 "gorus": context_excerpt(entry["text"], excerpt_limit)}
                for entry in self.transcript if entry["round"] == last_full_round and entry["speaker"] != "Sen"
            ],
            "ek_degerlendirme_yanitlari": [
                {"tur": entry["round"], "rol": entry["speaker"], "mesaj": entry["message_id"],
                 "gorus": context_excerpt(entry["text"], excerpt_limit)}
                for entry in self.transcript if entry["round"] in focused_rounds and entry["speaker"] != "Sen"
            ],
        }
        records = json.dumps({field: value for field, value in supplemental_records.items() if value},
                             ensure_ascii=False, separators=(",", ":"))
        prompt = build_summary_prompt(
            discussion_options=self.discussion_options,
            plan_detail=self.plan_detail,
            plan_format_note=self.plan_format_note,
            user_context=user_context,
            working_evidence=working_evidence,
            requirements=requirements,
            has_warnings=bool(self.meta_warnings or self.unresolved_references),
            records_json=records,
        )
        if self.previous_summary:
            prompt += "\n\nÖnceki plan (revizyon kaynağı):\n" + self.previous_summary
        return SummaryContext(
            prompt=prompt,
            evidence=evidence,
            requirements=deepcopy(requirements),
            require_default_sections=not self.plan_format_note,
            open_questions=tuple(self.unanswered_user_question_ids()),
            consensus_ids=tuple(a["id"] for a in self.decision_assessments() if a["consensus"]),
            code_policy=self.discussion_options["code"],
        )

    def synthesize(self, provider=None, model=None):
        if self.external_chair is not None:
            raise RuntimeError("Harici başkan oturumunda API sentezi kullanılamaz.")
        context = self._prepare_summary_context()
        prov = provider or self.summary_provider or "openrouter"
        resolved_model = model or self.summary_model or DEFAULT_MODELS[prov]
        try:
            text, used_prov, used_model = self._request_with_fallback(prov, resolved_model, context.prompt, purpose="summary")
        except DiscussionStopped:
            raise
        except (PolicyError, RoutesExhausted, DailyQuotaExhausted) as exc:
            raise SummaryFailed("Özet oluşturulamadı. " + str(exc)) from None
        self._check_stop()
        summary, diagnostics = self._finalize_summary_text(text, context)
        self.plan_review_diagnostics = diagnostics
        return summary, used_prov, used_model

    @staticmethod
    def _finalize_summary_text(text, context, *, external=False):
        if external:
            if META_BLOCK_MARKER in text:
                visible, _ = parse_meta_block(text, context.code_policy)
                if not visible:
                    raise SummaryFailed("Harici başkan yalnızca takip kaydı döndürdü.")
            text = filter_code_blocks(text, context.code_policy)
        if not text or not text.strip():
            raise SummaryFailed("Özet modeli boş yanıt döndürdü.")
        diagnostics = {}
        text, review_notes = plan_review(text, context.requirements,
                                          require_default_sections=context.require_default_sections,
                                          diagnostics=diagnostics, require_visible_task=external)
        if context.open_questions:
            review_notes.append("Tartışmada yanıtı doğrulanmamış kullanıcı soruları: " + ", ".join(context.open_questions))
        if not text:
            raise SummaryFailed("Özet modeli uygulama görevi döndürmedi.")
        evidence = context.evidence
        if review_notes:
            evidence += f"\n\n{PLAN_REVIEW_HEADING}\n\n" + "\n".join(f"- {note}" for note in review_notes)
        consensus_ids = context.consensus_ids
        verification = ("Kayıtlardan doğrulanmış uzlaşı: " + ", ".join(consensus_ids) + ".") if consensus_ids else "Kayıtlardan doğrulanmış uzlaşı YOK."
        notice = (f"> **Sistem doğrulaması:** {verification} Aşağıdaki bölüm model önerisidir; "
                  "doğrulanmış karar değildir. Çelişki halinde müzakere kayıtları esas alınmalıdır.\n\n"
                  f"{PLAN_BODY_HEADING}\n\n")
        return evidence + f"\n\n## {PLAN_SECTION_TITLE}\n\n" + notice + text, diagnostics

    def _await_external_summary(self):
        context = self._prepare_summary_context()
        prompt = (context.prompt + "\n\nHarici başkan olarak mevcut konuşma bağlamını kullanabilirsin. "
                  "Kurul ve kullanıcı kayıtlarıyla çelişen bağlamı sessizce uygulama; çelişkiyi açıkça "
                  "kullanıcının kararına bırak. Yalnız uygulama görevi ve plan kontrolünü döndür.")
        prompt = sanitize_state_for_export(prompt, secrets=self.export_secrets())
        request = {
            "chair_request_id": "chair-" + uuid4().hex,
            "agent": self.external_chair,
            "kind": self.chair["kind"],
            "declared_model": self.chair.get("model"),
            "declared_reasoning_effort": self.chair.get("reasoning_effort"),
            "role_session_ref": "chair",
            "prompt": prompt,
            "prompt_digest": hashlib.sha256(prompt.encode("utf-8")).hexdigest(),
            "requested_at": datetime.now(timezone.utc).isoformat(),
        }
        with self._lock:
            self._check_stop()
            with self._event_lock:
                callbacks = self._active_operation_callbacks
            if not callbacks or not callable(callbacks.on_chair_requested):
                raise SummaryFailed("Harici başkan için bağlı bir denetleyici yok.")
            self._chair_request = request
            self._chair_context = context
            self._chair_result = None
            self._chair_failure = None
            self._chair_callback_error = None
            self._chair_wakeup.clear()
            self._external_chair_record = {key: value for key, value in request.items() if key != "prompt"}
            self._external_chair_record["status"] = "waiting"
            self.session_status = "awaiting_external_chair"
            self._record_agent_call(request, "chair", "summary")
            self._checkpoint_locked()
            self._enqueue_event("on_chair_requested", deepcopy(request))
        self._flush_events()
        self._chair_wakeup.wait()
        with self._lock:
            self._check_stop()
            if self._chair_callback_error:
                raise CallbackError("on_chair_requested", self._chair_callback_error)
            if self._chair_failure:
                raise SummaryFailed(self._chair_failure["message"])
            return self._chair_result

    def pending_chair_request(self):
        with self._lock:
            if (self.session_status != "awaiting_external_chair" or self._stop_event.is_set()
                    or self._chair_callback_error or self._chair_failure):
                return None
            return sanitize_state_for_export(self._chair_request, secrets=self.export_secrets())

    def status_snapshot(self):
        with self._lock:
            return self.snapshot(), self.pending_chair_request()

    def _pending_participant_request_locked(self):
        if (self.session_status != "awaiting_external_participant" or self._stop_event.is_set()
                or self._participant_callback_error or self._participant_failure or not self._participant_request):
            return None
        return sanitize_state_for_export(self._participant_request, secrets=self.export_secrets())

    def controller_snapshot(self):
        with self._lock:
            return {
                "state": self.snapshot(),
                "pending_chair_request": self.pending_chair_request(),
                "pending_participant_request": self._pending_participant_request_locked(),
            }

    def _await_external_participant(self, persona, round_context, current_round):
        sys_prompt, prompt, offered_objections, offered_questions = self._prepare_turn_prompts(
            persona, round_context, current_round
        )
        sys_prompt, prompt = sanitize_state_for_export([sys_prompt, prompt], secrets=self.export_secrets())
        digest_payload = json.dumps([sys_prompt, prompt], ensure_ascii=False).encode("utf-8")
        request = {
            "participant_request_id": "part-" + uuid4().hex,
            "round": current_round,
            "speaker": persona["name"],
            "role": persona["role"],
            "agent": persona["agent"],
            "kind": persona["kind"],
            "role_session_ref": self.role_session_refs[persona["name"]],
            "declared_model": persona.get("model"),
            "declared_reasoning_effort": persona.get("reasoning_effort"),
            "system_prompt": sys_prompt,
            "prompt": prompt,
            "prompt_digest": hashlib.sha256(digest_payload).hexdigest(),
            "requested_at": datetime.now(timezone.utc).isoformat(),
        }
        context = ParticipantRequestContext(
            persona=deepcopy(persona),
            round_number=current_round,
            offered_objection_ids=frozenset(offered_objections),
            offered_user_question_ids=frozenset(offered_questions),
        )
        with self._lock:
            self._check_stop()
            with self._event_lock:
                callbacks = self._active_operation_callbacks
            if not callbacks or not callable(callbacks.on_participant_requested):
                raise RuntimeError("Harici katılımcı için bağlı bir denetleyici yok.")
            self._participant_request = request
            self._participant_context = context
            self._participant_committed = None
            self._participant_failure = None
            self._participant_callback_error = None
            self._participant_wakeup.clear()
            self._external_participant_record = {
                key: value for key, value in request.items() if key not in ("system_prompt", "prompt")
            }
            self._external_participant_record["status"] = "waiting"
            self.session_status = "awaiting_external_participant"
            self._record_agent_call(request, persona["name"], f"Tur {current_round} / {persona['name']}")
            self._checkpoint_locked()
            self._enqueue_event("on_participant_requested", deepcopy(request))
        self._flush_events()
        self._participant_wakeup.wait()
        with self._lock:
            if self._participant_committed is not None:
                committed = self._participant_committed
                self._participant_committed = None
                return committed
            self._check_stop()
            if self._participant_callback_error:
                raise CallbackError("on_participant_requested", self._participant_callback_error)
            if self._participant_failure:
                failure = self._participant_failure
                self._participant_request = self._participant_context = None
                self.session_status = "running"
                error = RoleResponseUnavailable(failure["message"], failure["error_code"])
                error.agent_failure = {"error_code": failure["error_code"], "retryable": failure["retryable"]}
                raise error
            raise RuntimeError("Harici katılımcı yanıtı alınamadı.")

    def _validate_participant_submission_locked(self, participant_request_id, prompt_digest):
        if (self.session_status != "awaiting_external_participant" or self._stop_event.is_set()
                or self._participant_callback_error or self._participant_failure or not self._participant_request or not self._participant_context):
            raise ParticipantSubmissionError("invalid_state", "Harici katılımcı yanıtı beklenmiyor.")
        request = self._participant_request
        if request["participant_request_id"] != participant_request_id:
            raise ParticipantSubmissionError("invalid_participant_request", "Harici katılımcı isteğinin kimliği geçersiz.")
        if prompt_digest is not None and prompt_digest != request["prompt_digest"]:
            raise ParticipantSubmissionError("invalid_participant_request", "Harici katılımcı isteğinin özeti uyuşmuyor.")

    @staticmethod
    def _clean_optional_identity(value, field, limit):
        if value is None:
            return None
        if not isinstance(value, str) or not value.strip() or len(value.strip()) > limit:
            raise ParticipantSubmissionError("invalid_params", f"{field} alanı geçersiz.")
        return value.strip()

    def submit_participant_response(self, participant_request_id, text, *, prompt_digest=None,
                                    model=None, reasoning_effort=None):
        with self._lock:
            self._validate_participant_submission_locked(participant_request_id, prompt_digest)
            code_policy = self.discussion_options["code"]
        if not isinstance(text, str):
            raise ParticipantSubmissionError("invalid_params", "text metin olmalı.")
        if not text.strip():
            raise ParticipantSubmissionError("empty_response", "Harici katılımcı yanıtı boş olamaz.")
        submitted_model = self._clean_optional_identity(model, "model", 160)
        submitted_effort = self._clean_optional_identity(reasoning_effort, "reasoning_effort", 64)
        clean_text, meta, pre_filter_visible, has_meta_section = parse_meta_block_details(text, code_policy)
        if not clean_text:
            if not pre_filter_visible.strip() and has_meta_section:
                raise ParticipantSubmissionError(
                    "meta_only",
                    "Harici katılımcı yanıtı yalnızca takip kaydı içeriyor; görünür görüş gerekli.",
                )
            raise ParticipantSubmissionError(
                "empty_response",
                "Harici katılımcı yanıtında gösterilebilir görünür metin yok.",
            )
        rollback_attrs = (
            "transcript", "issues", "decisions", "questions", "opinions", "objections", "votes",
            "user_objections", "unresolved_references", "meta_warnings", "round_failures",
            "_issue_counter", "_decision_counter", "_external_participant_record", "session_status", "agent_calls",
        )
        with self._lock:
            self._validate_participant_submission_locked(participant_request_id, prompt_digest)
            request = self._participant_request
            context = self._participant_context
            declared_model = request.get("declared_model")
            declared_effort = request.get("declared_reasoning_effort")
            if declared_model is not None and submitted_model is not None and submitted_model != declared_model:
                raise ParticipantSubmissionError(
                    "identity_mismatch",
                    "Teslim edilen model seçili harici katılımcı modeliyle uyuşmuyor.",
                )
            if declared_effort is not None and submitted_effort is not None and submitted_effort != declared_effort:
                raise ParticipantSubmissionError(
                    "identity_mismatch",
                    "Teslim edilen düşünme seviyesi seçili harici katılımcı seviyesiyle uyuşmuyor.",
                )
            resolved_model = submitted_model if submitted_model is not None else declared_model
            model_source = ("reported" if submitted_model is not None else
                            "declared" if declared_model is not None else None)
            resolved_effort = submitted_effort if submitted_effort is not None else declared_effort
            effort_source = ("reported" if submitted_effort is not None else
                             "declared" if declared_effort is not None else None)

            backup = {attr: deepcopy(getattr(self, attr)) for attr in rollback_attrs}
            prev_offered_objections = self._offered_objection_ids
            prev_offered_questions = self._offered_user_question_ids
            try:
                self._offered_objection_ids = set(context.offered_objection_ids)
                self._offered_user_question_ids = set(context.offered_user_question_ids)
                speaker = request["speaker"]
                round_number = context.round_number
                message_id = f"M{len(self.transcript) + 1}"
                if not meta:
                    self.meta_warnings.append(
                        f"Tur {round_number}, {speaker}: META yok veya okunamadı; görüş takibi eksik olabilir."
                    )
                opinion_count = len(self.opinions)
                self._apply_meta(meta, speaker, round_number, message_id, actual_model=resolved_model)
                if meta and len(self.opinions) == opinion_count:
                    self.meta_warnings.append(
                        f"Tur {round_number}, {speaker}: geçerli GÖRÜŞ kaydı yok; görüş takibi eksik."
                    )
                self._apply_user_objection_replies(meta, speaker, round_number, message_id)
                for failure in self.round_failures:
                    if failure["round"] == round_number and failure["speaker"] == speaker and not failure["recovered_by"]:
                        failure["recovered_by"] = message_id
                entry = {
                    "speaker": speaker,
                    "round": round_number,
                    "text": clean_text,
                    "message_id": message_id,
                    "participant_kind": request["kind"],
                    "role_session_ref": request["role_session_ref"],
                    "agent": request["agent"],
                    "model": resolved_model,
                    "reasoning_effort": resolved_effort,
                    "model_source": model_source,
                    "reasoning_effort_source": effort_source,
                    "participant_request_id": participant_request_id,
                }
                self.transcript.append(entry)
                self._external_participant_record.update(
                    status="completed",
                    submitted_at=datetime.now(timezone.utc).isoformat(),
                    model=resolved_model,
                    reasoning_effort=resolved_effort,
                    model_source=model_source,
                    reasoning_effort_source=effort_source,
                    message_id=message_id,
                )
                self.agent_calls[-1].update(status="completed", error_code=None, model=resolved_model,
                                            reasoning_effort=resolved_effort)
                self.session_status = "running"
                state = self._write_checkpoint()
            except Exception:
                for attr, value in backup.items():
                    setattr(self, attr, value)
                raise ParticipantSubmissionError("save_failed", "Harici katılımcı yanıtı diske kaydedilemedi.") from None
            finally:
                self._offered_objection_ids = prev_offered_objections
                self._offered_user_question_ids = prev_offered_questions
            self._participant_request = None
            self._participant_context = None
            self._participant_committed = (message_id, clean_text)
            self._enqueue_event("on_state_changed", state)
            self._enqueue_event("on_message", entry)
            self._participant_wakeup.set()
        self._flush_events()
        return True

    def _validate_chair_submission_locked(self, chair_request_id, prompt_digest):
        if (self.session_status != "awaiting_external_chair" or self._stop_event.is_set()
                or self._chair_callback_error or self._chair_failure or not self._chair_request):
            raise ChairSubmissionError("invalid_state", "Harici başkan yanıtı beklenmiyor.")
        request = self._chair_request
        if request["chair_request_id"] != chair_request_id:
            raise ChairSubmissionError("invalid_chair_request", "Harici başkan isteğinin kimliği geçersiz.")
        if prompt_digest is not None and prompt_digest != request["prompt_digest"]:
            raise ChairSubmissionError("invalid_chair_request", "Harici başkan isteğinin özeti uyuşmuyor.")

    def submit_chair_plan(self, chair_request_id, text, *, prompt_digest=None, model=None, reasoning_effort=None):
        with self._lock:
            self._validate_chair_submission_locked(chair_request_id, prompt_digest)
            context = self._chair_context
            request = self._chair_request
            try:
                model = self._clean_optional_identity(model, "model", 160)
                reasoning_effort = self._clean_optional_identity(reasoning_effort, "reasoning_effort", 64)
            except ParticipantSubmissionError as exc:
                raise ChairSubmissionError(exc.code, str(exc)) from None
            for field, submitted in (("model", model), ("reasoning_effort", reasoning_effort)):
                declared = request.get("declared_" + field)
                if declared is not None and submitted is not None and declared != submitted:
                    raise ChairSubmissionError("identity_mismatch", f"Teslim edilen {field} başkan kimliğiyle uyuşmuyor.")
            resolved_model = model or request.get("declared_model")
            resolved_effort = reasoning_effort or request.get("declared_reasoning_effort")
        if not isinstance(text, str) or not text.strip():
            raise ChairSubmissionError("invalid_plan", "Harici başkan planı boş olamaz.")
        try:
            result = self._finalize_summary_text(text, context, external=True)
        except SummaryFailed:
            raise ChairSubmissionError("invalid_plan", "Harici başkan yanıtında görünür uygulama görevi yok.") from None
        with self._lock:
            self._validate_chair_submission_locked(chair_request_id, prompt_digest)
            previous_record = dict(self._external_chair_record)
            previous_call = dict(self.agent_calls[-1])
            self._external_chair_record.update(status="submitted", submitted_at=datetime.now(timezone.utc).isoformat(),
                                               model=resolved_model, reasoning_effort=resolved_effort,
                                               model_source="reported" if model is not None else "declared" if resolved_model else None,
                                               reasoning_effort_source="reported" if reasoning_effort is not None else "declared" if resolved_effort else None)
            self.agent_calls[-1].update(status="submitted", model=resolved_model, reasoning_effort=resolved_effort)
            self.session_status = "summarizing"
            try:
                self._checkpoint_locked()
            except Exception:
                self._external_chair_record = previous_record
                self.agent_calls[-1] = previous_call
                self.session_status = "awaiting_external_chair"
                raise ChairSubmissionError("save_failed", "Harici başkan teslimi kaydedilemedi.") from None
            self._chair_result = result
            self._chair_wakeup.set()
        self._flush_events()
        return True

    def _record_agent_call(self, request, speaker, purpose):
        self.agent_calls.append({
            "kind": request["kind"], "agent": request["agent"], "speaker": speaker,
            "purpose": purpose, "model": request.get("declared_model"),
            "reasoning_effort": request.get("declared_reasoning_effort"),
            "role_session_ref": request["role_session_ref"], "status": "waiting", "error_code": None,
        })

    def fail_participant_request(self, participant_request_id, code, message, *, prompt_digest=None, retryable=True):
        with self._lock:
            self._validate_participant_submission_locked(participant_request_id, prompt_digest)
            if not isinstance(code, str) or not code.strip() or not isinstance(message, str) or not message.strip() or not isinstance(retryable, bool):
                raise ParticipantSubmissionError("invalid_params", "Ajan hata teslimi geçersiz.")
            failure = sanitize_state_for_export({"error_code": code, "message": message, "retryable": bool(retryable)},
                                                secrets=self.export_secrets())
            self._participant_failure = failure
            self._external_participant_record.update(status="failed", finished_at=datetime.now(timezone.utc).isoformat(), **failure)
            self.agent_calls[-1].update(status="failed", error_code=failure["error_code"])
            self._participant_wakeup.set()
        return True

    def fail_chair_request(self, chair_request_id, code, message, *, prompt_digest=None):
        with self._lock:
            self._validate_chair_submission_locked(chair_request_id, prompt_digest)
            if not isinstance(code, str) or not code.strip() or not isinstance(message, str) or not message.strip():
                raise ChairSubmissionError("invalid_params", "Başkan hata teslimi geçersiz.")
            failure = sanitize_state_for_export({"error_code": code, "message": message}, secrets=self.export_secrets())
            self._chair_failure = failure
            self._external_chair_record.update(status="failed", finished_at=datetime.now(timezone.utc).isoformat(), **failure)
            self.agent_calls[-1].update(status="failed", error_code=failure["error_code"])
            self._chair_wakeup.set()
        return True
