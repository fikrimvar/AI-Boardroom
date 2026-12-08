import re
import queue
import threading
import json
import time
from datetime import datetime, timezone
from . import api_transport
from copy import deepcopy

from PyQt6.QtCore import QThread, pyqtSignal

from .session_log import (PLAN_BODY_HEADING, PLAN_SECTION_TITLE, build_user_objection_report, cancellation_details,
                          save_transcript_json, save_summary_md)
from . import routing
from .config import OPENROUTER_MODELS, PAID_PLAN_CRITIC, PAID_PLAN_MODELS, PAID_PLAN_SONNET
from .plan_options import (DETAIL_PROFILES, FENCED_CODE, OUTPUT_LIMITS, filter_code_blocks,
                           normalize_plan_options, plan_rules, resolve_plan_detail)
from .routing import RoutePolicy, PolicyError, RoutesExhausted, DailyQuotaExhausted, EmptyResponseError, error_kind, retry_after_seconds

# --- Ayarlanabilir sabitler ---
CALL_DELAY_SECONDS = 3       # her API cagrisindan once bu kadar bekle (free-tier limitine takilmamak icin)
MAX_RETRIES = 2               # rate-limit hatasinda ayni saglayiciyi kac kez daha dene
RETRY_BACKOFF_SECONDS = 10    # yeniden denemeden once ek bekleme
SUMMARY_FALLBACK_ORDER = ["gemini", "groq", "openai", "anthropic", "openrouter"]

RATE_LIMIT_MARKERS = ["429", "rate limit", "ratelimit", "quota", "resource_exhausted", "resource exhausted"]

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

# Persona cevabinin sonuna eklenen, kullaniciya gosterilmeyen yapilandirilmis blok.
# Bu sayede ekstra bir API cagrisi yapmadan (ayni cevabin icinde) Issue/Decision
# takibi yapabiliyoruz.
META_BLOCK_MARKER = "---META---"
META_SEPARATOR_RE = re.compile(r"(?m)^[ \t]*(?:\*\*)?" + re.escape(META_BLOCK_MARKER) + r"(?:\*\*)?[ \t]*\r?$")
META_KEYS = {
    "ACIK": "acik", "AÇIK": "acik", "COZULDU": "cozuldu", "ÇÖZÜLDÜ": "cozuldu",
    "KARAR": "karar", "IPTAL": "iptal", "İPTAL": "iptal",
    "SORU": "soru", "YANIT": "yanit", "GORUS": "gorus", "GÖRÜŞ": "gorus",
    "ITIRAZ": "itiraz", "İTİRAZ": "itiraz",
    "ITIRAZ_COZULDU": "itiraz_cozuldu", "İTİRAZ_ÇÖZÜLDÜ": "itiraz_cozuldu",
    "DESTEK": "destek", "KARSI": "karsi", "KARŞI": "karsi",
    "MUDAHALE_YANITI": "mudahale_yaniti", "MÜDAHALE_YANITI": "mudahale_yaniti",
}
META_LINE_RE = re.compile(r"^(" + "|".join(META_KEYS) + r")\s*[:|]\s*(.*)$", re.IGNORECASE)
QUESTION_IDS_RE = re.compile(r"#?Q\d+(?:\s*/\s*#?Q\d+)*", re.IGNORECASE)
META_REFERENCE_PREFIX = {"cozuldu": "I", "iptal": "D", "yanit": "Q", "itiraz": "D",
                         "itiraz_cozuldu": "O", "destek": "D", "karsi": "D", "mudahale_yaniti": "U"}
META_VALUE_PARTS = {"soru": 2, "yanit": 2, "gorus": 3, "itiraz": 2, "itiraz_cozuldu": 2,
                    "destek": 2, "karsi": 2, "mudahale_yaniti": 2}
FLOW_REVIEW = (
    "Kritik akışı baştan sona yürüt. Her adımda eylemi, sistemin veya sorumlunun tepkisini, "
    "değişen veriyi ve sonraki durumu belirle. Uygunsa tekrar veya eşzamanlı girişleri, "
    "kilitlemeyi, yeniden başlatmayı ve hata veya erişim sorunu sonrası devamı ele al. "
    "Geri alınabilir eksik ayrıntı için tek makul seçim yap ve 'Varsayım:' diye belirt. "
    "Kapsamı, maliyeti veya veri kullanımını değiştiren kararı kullanıcıya bırak. "
)
ROLE_ROUTE_FAILURES = {
    "empty_response", "response_timeout", "upstream_rate_limit", "rate_limit",
    "user_skip", "model_unavailable", "temporary", "failure", "output_limit",
}


class DiscussionStopped(Exception):
    pass


class SummaryFailed(RuntimeError):
    """Public error with a fixed message; SDK errors may contain credentials."""


class RoleResponseUnavailable(RoutesExhausted):
    """A participant missed its turn while the other roles can still run."""

    def __init__(self, message, response_detail=None):
        super().__init__(message)
        self.response_detail = response_detail


def context_excerpt(text, limit):
    if len(text) <= limit:
        return text
    marker = "\n[Mesajın orta bölümü kısaltıldı]\n"
    available = limit - len(marker)
    head = available // 2
    return text[:head] + marker + text[-(available - head):]


class DiscussionWorker(QThread):
    message_ready = pyqtSignal(dict)
    status = pyqtSignal(str)
    round_paused = pyqtSignal(int)
    finished_all = pyqtSignal(str, list, str)
    error = pyqtSignal(str)
    session_ended = pyqtSignal(str)
    state_changed = pyqtSignal(dict)
    routing_event = pyqtSignal(dict)

    def __init__(self, project, personas, rounds, api_keys, pending_user_msgs,
                 summary_provider=None, summary_model=None, session_path=None,
                 routing_config=None, catalog_loader=None, pacer=None, request_runner=None, quota_loader=None,
                 discussion_options=None, require_plan_approval=False):
        super().__init__()
        self.project = project
        self.personas = deepcopy(personas)
        self.rounds = rounds
        self.last_full_round = 0
        self.round_extensions = []
        self.require_plan_approval = require_plan_approval
        self.plan_approved = False
        self.plan_format_note = ""
        self.api_keys = dict(api_keys)
        self.pending_user_msgs = pending_user_msgs
        self.summary_provider = summary_provider
        self.summary_model = summary_model
        self.discussion_options = normalize_plan_options(discussion_options)
        self.plan_detail = resolve_plan_detail(self.discussion_options)
        self.is_running = True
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
        self._restore_stage = None
        self.interrupted_stage = None
        self.summary_text = ""
        self.summary_source = ""
        self.last_error = ""
        self._stop_event = threading.Event()
        self._skip_event = threading.Event()
        self._network_active = False
        self._request_sequence = 0
        self._current_request_id = None
        self._request_runner = request_runner or api_transport.run_request
        self._lock = threading.RLock()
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
        self.api_errors = []
        self._last_call_details = {}
        self.route_policy = RoutePolicy(routing_config, catalog_loader)
        self.routing_config = self.route_policy.config
        self.pacer = pacer or routing.PACER
        self.routing_events = []
        self._last_response_info = {}
        self._request_context = {}
        self._active_route = {}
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

    def snapshot(self):
        with self._lock:
            with self.pending_user_msgs.mutex:
                pending_ids = [entry["message_id"] for entry in self.pending_user_msgs.queue]
            return deepcopy({
                "schema_version": 2, "participants": self.personas,
                "status": self.session_status, "rounds": self.rounds,
                "summary_provider": self.summary_provider, "summary_model": self.summary_model,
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
                "last_error": self.last_error,
                "api_calls": self.api_calls,
                "api_errors": self.api_errors,
                "usage_mode": self.routing_config["mode"],
                "routing_events": self.routing_events,
                "catalog_checked_at": self.route_policy.catalog_checked_at,
                "role_models": self.role_models, "free_quota": self.free_quota,
            })

    def checkpoint(self):
        with self._lock:
            state = self.snapshot()
            if self.session_path:
                save_transcript_json(self.session_path, self.project, self.transcript, **state)
            self.state_changed.emit(state)

    def _record(self, entry):
        with self._lock:
            entry.setdefault("message_id", f"M{len(self.transcript) + 1}")
            self.transcript.append(entry)
            try:
                self.checkpoint()
            except Exception:
                # Keep even a failed-to-save message visible and available to manual export.
                self.message_ready.emit(entry)
                raise
        self.message_ready.emit(entry)

    def submit_user_message(self, text, *, objection=False, question=False):
        with self._lock:
            if not self.accepting_messages or self._stop_event.is_set():
                return False
            self.user_instructions.append(text)
            round_number = self.completed_rounds + 1
            if self.session_status != "awaiting_plan":
                round_number = min(round_number, self.rounds)
            entry = {"speaker": "Sen", "round": round_number, "text": text,
                     "message_id": f"M{len(self.transcript) + 1}"}
            command = None if objection or question else re.fullmatch(
                r"(?:İPTAL|IPTAL)\s*:\s*(#?D\d+(?:\s*\|[^\r\n]+)?)", text.strip(), re.I
            )
            question = not objection and (question or (not command and text.rstrip().endswith("?")))
            if command:
                self._apply_meta({"iptal": [command[1]]}, "Sen", round_number)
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
            self._record(entry)
            return True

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
        return (state.get("schema_version") == 2 and state.get("status") in
                ("running", "paused", "round_incomplete", "awaiting_plan", "summarizing", "stopped",
                 "summary_failed", "review_required") and isinstance(completed, int) and isinstance(rounds, int)
                and 0 <= completed <= rounds and rounds > 0 and bool(state.get("participants"))
                and isinstance(state.get("transcript"), list) and not state.get("summary"))

    def restore_round(self, state, source):
        if not self.can_resume_round(state):
            raise ValueError("Kayıtta sürdürülebilecek eksik bir tur yok.")
        for name in ("transcript", "completed_rounds", "last_full_round", "round_extensions", "round_failures",
                     "model_handoffs", "role_models", "user_instructions", "user_objections", "unresolved_references",
                     "questions", "opinions", "objections", "votes", "meta_warnings", "issues", "decisions",
                     "api_calls", "api_errors", "routing_events", "plan_format_note"):
            if name in state:
                setattr(self, name, deepcopy(state[name]))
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

    def run(self):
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
                self.status.emit(f"Ek değerlendirme {r} yürütülüyor..." if focused else f"Tur {r} yürütülüyor...")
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
                    self.checkpoint()
                if r < self.rounds:
                    self._pause_round(r, "paused")
                elif self.require_plan_approval:
                    self._pause_round(r, "awaiting_plan")
            with self._lock:
                self._check_stop()
                self.accepting_messages = False
                if not self.pending_user_msgs.empty():
                    self.session_status = "review_required"
                    self.status.emit("Son konuşmadan sonra müdahale geldi; nihai rapor oluşturulmadı.")
                    return
                self.session_status = "summarizing"
                self.checkpoint()
            summary, prov, model = self.synthesize(self.summary_provider, self.summary_model)
            self._check_stop()
            source = f"{PROVIDER_LABELS.get(prov, prov)} · {model}"
            self.save_summary_result(summary, source)
            self.finished_all.emit(summary, self.transcript, source)
        except DiscussionStopped:
            self.interrupted_stage = self.session_status
            self.session_status = "stopped"
            self.status.emit("Durduruldu. Tamamlanan mesajlar korundu; oturum eksik.")
        except SummaryFailed as exc:
            self.session_status = "summary_failed"
            self.last_error = str(exc)
            self.error.emit(self.last_error)
        except (PolicyError, RoutesExhausted, DailyQuotaExhausted) as exc:
            self.session_status = "failed"
            self.last_error = str(exc)
            self.error.emit(self.last_error)
        except Exception as exc:
            self.session_status = "summary_failed" if self.completed_rounds == self.rounds else "failed"
            self.last_error = f"İşlem başarısız ({type(exc).__name__}); tamamlanan mesajlar korundu."
            self.error.emit(self.last_error)
        finally:
            self.accepting_messages = False
            try:
                self.checkpoint()
                if self.session_path and self.session_status != "completed":
                    from .session_log import save_incomplete_report
                    save_incomplete_report(self.session_path, self.project, self.transcript, self.snapshot())
            except Exception:
                self.session_status = "save_failed"
                self.error.emit("Kayıt diske yazılamadı. Uygulamayı kapatmadan konuşmayı dışa aktarın.")
            self.session_ended.emit(self.session_status)

    def _pause_round(self, round_number, status):
        self._check_stop()
        self.is_paused = True
        self.session_status = status
        self.checkpoint()
        self.round_paused.emit(round_number)
        while self.is_paused:
            self._check_stop()
            self._stop_event.wait(0.05)
        self._check_stop()
        self.session_status = "running"
        self.checkpoint()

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
                                                    "model": pinned["actual_model"] if pinned else persona["model"],
                                                    "reason": str(exc), "recovered_by": None,
                                                    "response_detail": exc.response_detail,
                                                    "handoff_target": handoff["model"] if handoff else None})
                        self.checkpoint()
                    if not self._retrying_round:
                        context.append(f"{speaker}: Bu turdaki yanıt henüz alınamadı."
                                       + (" Önceki görüşü ortak kayıttadır." if pinned else ""))
                    self.status.emit(f"Tur {round_number} · {speaker} yanıt veremedi. Kalan katılımcılar kontrol ediliyor.")
            if missing:
                self._pause_round(round_number, "round_incomplete")
                self._retrying_round = True
                with self._lock:
                    handoff, self._pending_handoff = self._pending_handoff, None
            pending = missing
        self._retrying_round = False

    def _speak(self, persona, context, round_number, handoff=None):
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
        requested_model = persona.get("model") or DEFAULT_MODELS[provider]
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
            self._apply_meta(meta, speaker, round_number)
            if meta and len(self.opinions) == opinion_count:
                self.meta_warnings.append(f"Tur {round_number}, {speaker}: geçerli GÖRÜŞ kaydı yok; görüş takibi eksik.")
            self._apply_user_objection_replies(meta, speaker, round_number, message_id)
            for failure in self.round_failures:
                if failure["round"] == round_number and failure["speaker"] == speaker and not failure["recovered_by"]:
                    failure["recovered_by"] = message_id
            self._record({"speaker": speaker, "round": round_number, "text": clean_text, "message_id": message_id,
                          "provider": route.get("provider", provider),
                          "model": route.get("model", self._actual_model(provider, requested_model)),
                          "requested_provider": provider, "requested_model": requested_model,
                          "fallback_used": route.get("fallback_used", False), "route_attempts": route.get("attempts", []),
                          **({"model_handoff": transfer} if transfer else {})})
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
            return True

    def stop(self):
        self.is_running = False
        self.accepting_messages = False
        self._stop_event.set()
        self.is_paused = False

    def save_summary_result(self, summary, source):
        self.summary_text, self.summary_source = summary, source
        self.session_status = "completed"
        self.last_error = ""
        self.checkpoint()
        if self.session_path:
            try:
                save_summary_md(self.session_path, self.project, self.transcript, summary, source, state=self.snapshot())
            except OSError:
                self.status.emit("Plan oturum kaydına yazıldı. Markdown dosyası oluşturulamadı.")

    def generate_summary_only(self, provider=None, model=None):
        if self.completed_rounds != self.rounds or self.session_status == "review_required":
            raise RuntimeError("Tüm turlar tamamlanmadan nihai rapor üretilemez.")
        summary, prov, mdl = self.synthesize(provider, model)
        return summary, f"{PROVIDER_LABELS.get(prov, prov)} · {mdl}"

    # ------------------------------------------------------------------
    # Meta blok ayristirma / uygulama
    # ------------------------------------------------------------------
    def _parse_meta_block(self, response_text):
        """Separate the visible reply from the tracking records."""
        if not response_text:
            return "", {}
        # Preserve offsets while ignoring markers and labels inside code examples.
        searchable = FENCED_CODE.sub(lambda match: re.sub(r"[^\n]", " ", match[0]), response_text)
        separator = META_SEPARATOR_RE.search(searchable)
        body_end = separator.start() if separator else len(response_text)
        visible = response_text[:body_end]
        meta = {}
        if separator:
            for line in response_text[separator.end():].splitlines():
                record = self._meta_record(line)
                if record:
                    key, value = record
                    meta.setdefault(key, []).append(value)
                elif line.strip() and not line.strip().startswith(("```", "~~~")) and line.strip() != META_BLOCK_MARKER:
                    meta.setdefault("warnings", []).append("Okunamayan META satırı: " + line.strip())

        if not any(self._values(meta, key) for key in meta if key != "warnings"):
            visible_lines, recovered = [], {}
            for original, searchable_line in zip(visible.split("\n"), searchable[:body_end].split("\n")):
                record = self._meta_record(searchable_line, from_visible=True)
                # A broken explicit block must not turn prose headings into new decisions or issues.
                if record and not (separator and record[0] in ("karar", "acik")):
                    key, value = record
                    recovered.setdefault(key, []).append(value)
                else:
                    visible_lines.append(original)
            if recovered:
                visible = "\n".join(visible_lines)
                meta.update(recovered)
                reason = "META bölümü boş veya okunamadı" if separator else "META ayırıcı yok"
                meta.setdefault("warnings", []).append(f"{reason}. Görünür yanıttaki açık takip kayıtları okundu.")
        return filter_code_blocks(visible, self.discussion_options["code"]), meta

    @staticmethod
    def _meta_record(line, *, from_visible=False):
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
        if len(parts) != count or not all(parts):
            return None
        prefix = META_REFERENCE_PREFIX.get(key)
        if from_visible and prefix:
            reference = parts[0].partition("|")[0].rstrip() if key == "iptal" else parts[0]
            valid_ref = (QUESTION_IDS_RE.fullmatch(reference) if key == "yanit" else
                         re.fullmatch(rf"#?{prefix}\d+", reference, re.IGNORECASE))
            if not valid_ref:
                return None
        return key, value

    @staticmethod
    def _values(meta, key):
        values = meta.get(key, [])
        if isinstance(values, str):
            values = [values]
        return [v.strip() for v in values if v.strip().lower() not in ("yok", "-", "")]

    def _answer_records(self, meta):
        for value in self._values(meta, "yanit"):
            reference, _, answer = value.partition("|")
            reference = reference.strip()
            identifiers = (dict.fromkeys(token.strip().lstrip("#").upper() for token in reference.split("/"))
                           if QUESTION_IDS_RE.fullmatch(reference) else [reference])
            for identifier in identifiers:
                yield identifier, answer.strip(), value

    def _render_tracked_reply(self, meta, speaker):
        """Display the participant's own words when it returns usable records without prose."""
        paragraphs = []
        for identifier, answer, _ in self._answer_records(meta):
            question = self._reference(self.questions, identifier, "text")
            if question and question["to"] in (speaker, "Kurul") and answer:
                paragraphs.append(f"{question['id']} yanıtı — {answer}")
        for value in self._values(meta, "gorus"):
            topic, opinion, reason = [part.strip() for part in value.split("|", 2)]
            paragraphs.append(f"{topic} — {opinion}\nGerekçe: {reason}")
        paragraphs.extend(f"Öneri — {value}" for value in self._values(meta, "karar"))
        return "\n\n".join(paragraphs)

    @staticmethod
    def _reference(records, value, field):
        token = value.split("|", 1)[0].strip().lstrip("#")
        by_id = [item for item in records if item["id"].casefold() == token.casefold()]
        if by_id:
            return by_id[0]
        exact = [item for item in records if item[field].casefold() == token.casefold()]
        return exact[0] if len(exact) == 1 else None

    def _apply_meta(self, meta, persona_name, current_round):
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
        for text in self._values(meta, "karar"):
            if not any(d["ozet"].casefold() == text.casefold() for d in self.decisions):
                self._decision_counter += 1
                self.decisions.append({"id": f"D{self._decision_counter}", "ozet": text,
                                       "tur": current_round, "durum": "AKTİF", "proposer": persona_name})
        for value in self._values(meta, "iptal"):
            decision = self._reference(self.decisions, value, "ozet")
            if not decision:
                self.unresolved_references.append({"type": "iptal", "value": value, "speaker": persona_name})
            elif persona_name not in ("Sen", decision.get("proposer")):
                self.meta_warnings.append(f"{persona_name}: {decision['id']} iptal edilmedi. Öneriyi yalnızca öneren rol veya kullanıcı iptal edebilir.")
            elif decision["durum"] != "İPTAL":
                decision["durum"] = "İPTAL"
                decision["cancelled_by"] = persona_name
                decision["cancellation"] = value
        self._apply_negotiation(meta, persona_name, current_round)

    def _apply_negotiation(self, meta, speaker, current_round):
        names = [p["name"] for p in self.personas]
        revision = self._model_revision(speaker)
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
            question = self._reference(self.questions, identifier, "text")
            can_answer = question and (question["id"] in self._offered_user_question_ids
                                       if question["from"] == "Sen" else question["to"] == speaker)
            if answer and can_answer and question["status"] == "open":
                question.update(status="answered", answer=answer, answered_by=speaker, answered_round=current_round)
            else:
                self.meta_warnings.append(f"{speaker}: yanıt eşleştirilemedi ({identifier}): {value}")
        for value in self._values(meta, "gorus"):
            parts = [part.strip() for part in value.split("|", 2)]
            if len(parts) != 3 or not all(parts):
                self.meta_warnings.append(f"{speaker}: görüş için konu, görüş ve gerekçe gerekli: {value}")
                continue
            topic, stance, reason = parts
            previous = next((o for o in reversed(self.opinions)
                             if o["speaker"] == speaker and o.get("model_revision", 0) == revision
                             and o["topic"].casefold() == topic.casefold()), None)
            self.opinions.append({"speaker": speaker, "topic": topic, "stance": stance,
                                  "reason": reason, "round": current_round,
                                  "model_revision": revision, "model": actual_model,
                                  "previous": previous["stance"] if previous else "",
                                  "changed": bool(previous and previous["stance"].casefold() != stance.casefold())})
        for value in self._values(meta, "itiraz"):
            parts = value.split("|", 1)
            decision = self._reference(self.decisions, parts[0].strip(), "ozet")
            if len(parts) != 2 or not parts[1].strip() or not decision or decision["durum"] == "İPTAL":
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
                parts = value.split("|", 1)
                decision = self._reference(self.decisions, parts[0].strip(), "ozet")
                if len(parts) != 2 or not parts[1].strip() or not decision or decision["durum"] == "İPTAL" or speaker not in names:
                    self.meta_warnings.append(f"{speaker}: destek/karşı görüş eşleştirilemedi: {value}")
                    continue
                self.votes.append({"decision_id": decision["id"], "speaker": speaker, "stance": stance,
                                   "reason": parts[1].strip(), "round": current_round, "model_revision": revision,
                                   "model": actual_model})

    def _model_revision(self, speaker):
        return sum(item["speaker"] == speaker for item in self.model_handoffs)

    def decision_assessments(self):
        assessments = []
        names = {p["name"] for p in self.personas}
        revisions = {name: self._model_revision(name) for name in names}
        evidence_round = self.last_full_round if self.round_extensions else self.rounds
        for decision in self.decisions:
            if decision["durum"] == "İPTAL":
                continue
            votes = [v for v in self.votes if v["decision_id"] == decision["id"]
                     and v.get("model_revision", 0) == revisions.get(v["speaker"])]
            latest = {v["speaker"]: v for v in votes}
            full_round_votes = {v["speaker"]: v["stance"] for v in votes if v["round"] == evidence_round}
            supporters = [n for n in sorted(names) if full_round_votes.get(n) == "support"
                          and latest[n]["stance"] == "support"]
            opponents = [v for v in latest.values() if v["stance"] == "oppose"]
            objections = [o for o in self.objections if o["decision_id"] == decision["id"] and o["status"] == "open"]
            assessments.append({"id": decision["id"], "text": decision["ozet"],
                                "consensus": bool(names and set(supporters) == names and not opponents and not objections),
                                "supporters": supporters, "opponents": opponents, "objections": objections,
                                "missing_final_support": sorted(names - set(supporters))})
        return assessments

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

    def evidence_report(self):
        """Consensus is computed from recorded evidence, never invented by the summary model."""
        assessments = self.decision_assessments()
        agreed = [a for a in assessments if a["consensus"]]
        disputed = [a for a in assessments if a["opponents"] or a["objections"]]
        pending = [a for a in assessments if not (a["consensus"] or a["opponents"] or a["objections"])]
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
        open_issues = [i for i in self.issues if i["durum"] == "AÇIK"]
        if open_issues:
            lines += ["", "## Açık konular", "", *(f"- {i['id']}: {i['baslik']}" for i in open_issues)]
        lines += ["", "## Fikrini değiştiren ajanlar ve gerekçeleri", ""]
        changes = [o for o in self.opinions if o["changed"]]
        lines += [f"- Tur {o['round']}, {o['speaker']} / {o['topic']}: {o['previous']} → {o['stance']}. Gerekçe: {o['reason']}" for o in changes] or ["Kayıtlı görüş değişikliği yok."]
        lines += ["", "## Cevaplanmamış sorular", ""]
        questions = [q for q in self.questions if q["status"] == "open"]
        lines += [f"- {q['id']}: {q['from']} → {q['to']}: {q['text']}" for q in questions] or ["Kayıtlı cevapsız soru yok."]
        if self.user_objections:
            lines += ["", build_user_objection_report(self.user_objections)]
        if self.unresolved_references or self.meta_warnings:
            lines += ["", "### Takip uyarıları", "", "META takibi eksik veya eşleşmeyen işlemler var; insan incelemesi gerekli."]
            lines += [f"- {r['speaker']}, {r['type']}: {r['value']}" for r in self.unresolved_references]
            lines += [f"- {warning}" for warning in self.meta_warnings]
        cancelled = [d for d in self.decisions if d["durum"] == "İPTAL"]
        if cancelled:
            lines += ["", "### İptal edilen öneriler", ""]
            for decision in cancelled:
                details = cancellation_details(decision)
                lines.append(f"- {decision['id']}: {decision['ozet']}" + (f" — {details}" if details else ""))
        if self.round_extensions:
            lines += ["", "## Ek turlar", "", f"Uzlaşı için esas alınan son tam kurul turu: {self.last_full_round}."]
            for item in self.round_extensions:
                label = "Odaklı ek değerlendirme" if item["kind"] == "focused" else "Tam kurul ek turu"
                detail = f" — {item['instruction']}" if item["instruction"] else ""
                lines.append(f"- Tur {item['round']} · {label} · {', '.join(item['participants'])}{detail}")
        return "\n".join(lines)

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

    def _negotiation_context(self, name):
        latest = {}
        for opinion in self.opinions:
            latest[(opinion["speaker"], opinion["topic"], opinion.get("model_revision", 0))] = opinion
        own_questions = [q for q in self.questions if q["status"] == "open" and (q["from"] == "Sen" or q["to"] == name)]
        own_question_ids = {q["id"] for q in own_questions}
        record = {"katilimcilar": [p["name"] for p in self.personas],
                           "son_gorusler": list(latest.values()),
                           "sana_sorulan_acik_sorular": own_questions,
                           "soru_ve_yanitlar": [q for q in self.questions if q["id"] not in own_question_ids],
                           "acik_itirazlar": [o for o in self.objections if o["status"] == "open"],
                           "iptal_edilen_oneriler": [d for d in self.decisions if d["durum"] == "İPTAL"],
                           "kullanici_talimatlari": self.user_instructions,
                           "kullanici_itirazlari": self.user_objections,
                           "model_devirleri": self.model_handoffs,
                           "eslesmeyen_islemler": self.unresolved_references}
        return json.dumps({field: value for field, value in record.items() if value},
                          ensure_ascii=False, separators=(",", ":"))

    def _format_open_issues(self):
        open_issues = [i for i in self.issues if i["durum"] == "AÇIK"]
        if not open_issues:
            return "Şu an açık konu yok."
        return "\n".join(f"- (#{i['id']}, Tur {i['tur']}, {i['acan']}) {i['baslik']}" for i in open_issues)

    def _format_decisions(self):
        active_decisions = [d for d in self.decisions if d["durum"] == "AKTİF"]
        if not active_decisions:
            return "Henüz alınmış bir karar yok."
        return "\n".join(f"- (#{d['id']}, Tur {d['tur']}) {d['ozet']}" for d in active_decisions)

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

    def _response_timeout(self, output_limit):
        timeout = max(30, min(60, float(self.routing_config.get("response_timeout_seconds", 60))))
        if output_limit and output_limit > 5000:
            return max(timeout, min(600, (output_limit + 3999) // 4000 * 60))
        return timeout

    def _raw_call(self, prov, model, prompt, key, system_prompt=None):
        limit = self._output_token_limit(prov, model)
        timeout = self._response_timeout(limit)
        options = {}
        if limit is not None:
            options["max_output_tokens"] = limit
            if model == PAID_PLAN_CRITIC:
                options["reasoning_enabled"] = False
        try:
            result = self._request_runner(provider=prov, model=model or DEFAULT_MODELS[prov], prompt=prompt, key=key,
                system_prompt=system_prompt, mode=self.routing_config["mode"], timeout_seconds=timeout,
                cancel_event=self._stop_event, skip_event=self._skip_event, **options)
        except api_transport.RequestCancelled:
            raise DiscussionStopped() from None
        with self._lock:
            self._check_stop()
            if self._skip_event.is_set():
                raise api_transport.ModelSkipped("Kullanıcı diğer modeli seçti")
            self._network_active = False
            self._save_call_usage(prov, model or DEFAULT_MODELS[prov], result.get("actual_model"),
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
            self.checkpoint()
        self.routing_event.emit(dict(event))
        return event

    def _routing_wait(self, seconds, reason="Bekleme"):
        self._check_stop()
        if seconds > 0:
            self.status.emit(f"{reason}: {seconds:.1f} sn. Durdur ile iptal edebilirsiniz.")
            self._route_event("wait", seconds=round(seconds, 2), reason=reason)
            if self._stop_event.wait(seconds):
                raise DiscussionStopped()

    def _call_provider_with_retry(self, prov, model, prompt, key, system_prompt=None, allow_retry=True):
        cfg = self.routing_config
        interval = max(4, float(cfg["free_interval_seconds"])) if cfg["mode"] == "free" else max(0, float(cfg["paid_interval_seconds"]))
        pace_key = self.pacer.key(prov, key)
        retries = max(0, min(MAX_RETRIES, int(cfg["max_retries"])))
        if (not allow_retry or cfg.get("paid_plan_only")
                or (cfg["mode"] == "free" and not cfg.get("free_retry_same_model", False))):
            retries = 0
        for attempt in range(retries + 1):
            self._active_route.update(provider=prov, model=model, attempt=attempt + 1, attempt_limit=retries + 1)
            self._check_stop()
            if self.pacer.daily_blocked(pace_key):
                raise DailyQuotaExhausted("Sağlayıcının ortak günlük kotası dolu; aynı hesapta model değişimi kotayı yenilemez.")
            self.pacer.acquire(pace_key, interval, lambda delay: self._routing_wait(delay, "Çağrı aralığı / ortak kota beklemesi"))
            self._check_stop()
            self.status.emit(f"{PROVIDER_LABELS.get(prov, prov)} / {model}: yanıt bekleniyor...")
            with self._lock:
                self._skip_event.clear()
                self._request_sequence += 1
                self._current_request_id = f"request-{self._request_sequence}"
                self._network_active = True
                output_limit = self._output_token_limit(prov, model)
                self._active_route.update(request_id=self._current_request_id,
                    timeout_seconds=self._response_timeout(output_limit), output_token_limit=output_limit)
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
            except DiscussionStopped:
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
                if kind in ("rate_limit", "upstream_rate_limit", "account_rate_limit", "temporary") and attempt < retries:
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
        if self.routing_config["mode"] == "free" and not self._quota_checked:
            self._quota_checked = True
            try:
                self.free_quota = self._quota_loader(self.api_keys.get("openrouter", ""))
            except Exception:
                self.status.emit("Ücretsiz kota sorgulanamadı; kalan kota bilinmiyor. API hataları ayrıca takip edilecek.")
            if self.free_quota:
                q = self.free_quota
                self.status.emit(f"OpenRouter günlük ücretsiz kota: kullanılan {q.get('used', '?')} / {q.get('limit', '?')}; kalan {q.get('remaining', '?')}.")
                self.checkpoint()
                if q.get("remaining") == 0:
                    self.pacer.block_daily(self.pacer.key("openrouter", self.api_keys.get("openrouter", "")))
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
                self.status.emit(f"{role_name}: kullanıcı seçimiyle {model} devir için deneniyor.")
            else:
                self.status.emit(f"{role_name}: model sabit — {pinned['actual_model']}. Otomatik model değişimi kapalı.")
        event_start = len(self.routing_events)
        error_start = len(self.api_errors)
        self._route_event("plan", candidates=candidates,
                          automatic_fallback=not pinned and self.routing_config.get("automatic_fallback", True),
                          catalog_fallback=not pinned and self.routing_config.get("mode") == "free" and self.routing_config.get("free_catalog_fallback", True))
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
            if prov in blocked_providers or self.pacer.daily_blocked(self.pacer.key(prov, self.api_keys[prov])):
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
                self.status.emit(f"{model} yanıt veremedi; aynı katmanda {mid} deneniyor.")
                self._route_event("fallback", provider=prov, model=mid, reason="primary_unavailable")
            try:
                candidate_error_start = len(self.api_errors)
                if handoff:
                    text = self._call_provider_with_retry(prov, mid, prompt, self.api_keys[prov],
                                                          system_prompt=system_prompt, allow_retry=False)
                elif system_prompt is None:
                    text = self._call_provider_with_retry(prov, mid, prompt, self.api_keys[prov])
                else:
                    text = self._call_provider_with_retry(prov, mid, prompt, self.api_keys[prov], system_prompt=system_prompt)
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
            except (DiscussionStopped, RoleResponseUnavailable):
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
                if last["reason"] == "provider_blocked" and self.pacer.daily_blocked(self.pacer.key(provider, self.api_keys[provider])):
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
        if role_name and self.routing_config.get("paid_plan_only") and (
                last.get("reason") == "output_limit" or last.get("response_detail") == "meta_only"):
            raise RoleResponseUnavailable(detail, last.get("response_detail"))
        raise RoutesExhausted(detail + " Katman dışına çıkılmadı; eksik oturum raporu kaydedildi.")

    # ------------------------------------------------------------------
    # Persona konuşma turu
    # ------------------------------------------------------------------
    def call_llm(self, persona, round_context, current_round, handoff=None):
        prov = persona["provider"]
        model = persona["model"]
        name = persona["name"]
        role = persona["role"]
        extension = self._round_extension(current_round)
        focused = bool(extension and extension["kind"] == "focused")
        contribution = ("Ek turun sorusuna odaklan ve yanıt için gerekli ayrıntıyı ver."
                        if focused else DETAIL_PROFILES[self.plan_detail]["contribution"])

        sys_prompt = (
            "Uygulama planını tartışan bir uzmansın.\n"
            f"Adın: {name}\n"
            f"Rolün ve Bakış Açın: {role}\n"
            f"Konu/Proje: {self.project}\n"
            f"Oturum çerçevesi: {plan_rules(self.discussion_options)}\n"
            f"{contribution} Kullanıcı madde sınırı koymadıysa gerekli sayıda madde kullan. "
            "Gerekiyorsa kısa başlıklarla düzenle. Selamlama ve kapanış yazma. "
            "Önce kullanıcının açık sorusuna doğrudan yanıt ver ve son notundaki isteği ele al. "
            "Soruyu gerçekten yanıtladıysan aynı Q kimliğiyle YANIT kaydı yaz. "
            "Her maddede yeni öneri, gerekçe, yanıt veya riskten birini kısa yaz. "
            "Teslim edilecek çıktı, gerekli girdi, adım sırası veya sonucun nasıl doğrulanacağı konusunda en önemli boşluğu kapat. "
            "Teslimatı etkiliyorsa kullanılacak araç veya teknolojiyi seç ve ilk sürüme alınmayacak işleri belirt. "
            f"{FLOW_REVIEW} Kendi rolün açısından bulduğun boşluğu ve çözümünü yaz. "
            "Açık soruları yanıtla ve görüşlere isimle karşılık ver. "
            "Önceki görüşleri ve özet tablolarını tekrarlama. Teknik katkıyı yeni karar, somut risk veya değişiklikle sınırla. "
            "Görüşünü değiştirdiysen eski görüşü ve değişikliğin nedenini belirt. Çözülmüş konuları yeniden açma; "
            "iptal edilen önerileri tekrar sunma. Kullanıcının kapsam ve uzunluk sınırlarına uy.\n"
            f"Görünür metni normal cümlelerle yaz. KARAR, GÖRÜŞ, DESTEK, YANIT ve diğer kayıt etiketlerini yalnızca {META_BLOCK_MARKER} altına yaz. "
            "En az bir GÖRÜŞ kaydı yaz. İlgili her kaydı ayrı ve kısa bir satıra koy. "
            "Referans verirken yalnızca bağlamdaki gerçek D, I, Q, O ve U kimliklerini kullan. Kimlik uydurma. "
            "SORU kaydını başka bir katılımcıya yönelt ve adını bağlamdaki gibi yaz.\n"
            "AÇIK: çözülmemiş konu\nÇÖZÜLDÜ: I1\nKARAR: somut öneri (uzlaşı anlamına gelmez)\nİPTAL: D1 | önerini geri çekme gerekçen\n"
            "SORU: Katılımcı adı | soru\nYANIT: Q1 | somut cevap\n"
            "Her soru için ayrı bir YANIT satırı yaz.\n"
            "GÖRÜŞ: sabit konu başlığı | şu anki görüşün | gerekçe (değiştiyse neden)\n"
            "İTİRAZ: D1 | gerekçe\nİTİRAZ_ÇÖZÜLDÜ: O1 | kendi itirazının çözülme gerekçesi\n"
            "DESTEK: D1 | gerekçe\nKARŞI: D1 | gerekçe\n"
            "MÜDAHALE_YANITI: U1 | kullanıcının itirazına somut yanıt\n"
            "Yalnızca kendi önerini iptal et. Başka bir katılımcının önerisine karşıysan KARŞI veya İTİRAZ kaydı yaz. "
            "Aynı öneri için tek bir tutum yaz. Karşı görüşün yoksa KARŞI satırı ekleme. "
            "Kullanıcı itirazını ele aldığında görünür yanıtta neyi değiştirdiğini veya koruduğunu açıkla. "
            "Sana veya kurula yöneltilen soruları yanıtla ve kendi itirazlarını kapat. "
            + ("" if focused else "Son tam kurul turunda önerilere, kendininkiler de dahil, açık destek veya karşı görüş bildir.")
        )
        with self._lock:
            self._drain_user_messages(round_context)
            open_issues_str = self._format_open_issues()
            decisions_str = self._format_decisions()
            common_record = (self._previous_round_snapshot[1]
                             if self._previous_round_snapshot and self._previous_round_snapshot[0] == current_round
                             else self._previous_round_context(current_round))
            round_str = "\n".join(round_context) or "Bu turda henüz yeni mesaj yok."
            negotiation = self._negotiation_context(name)
            self._offered_objection_ids = {item["id"] for item in self.user_objections}
            self._offered_user_question_ids = set(self.unanswered_user_question_ids())
            user_priority = ""
            if self._offered_user_question_ids:
                user_priority = ("Önce yanıtlanacak kullanıcı soruları: "
                                 + ", ".join(sorted(self._offered_user_question_ids)) + ".\n")
            if self.user_instructions:
                user_priority += f"Kullanıcının son müdahalesi: {self.user_instructions[-1]}\n"

        phase = ("Odaklı ek değerlendirme; yalnızca seçilen göreve yanıt ver" if focused else
                 "İlk ve son değerlendirme" if self.rounds == 1 else
                 "Son değerlendirme; önerilere açık destek/karşı görüş bildir" if current_round == self.rounds else
                 "İlk görüşleri sun ve sorular yönelt" if current_round == 1 else
                 "Diğer görüşleri sorgula, soruları yanıtla ve itirazları değerlendir")
        prompt = (
            f"Tur {current_round}/{self.rounds}; görev: {phase}.\n"
            f"{user_priority}"
            f"Açık konular:\n{open_issues_str}\n\n"
            f"Şu ana kadar kaydedilen öneriler (ortak karar değildir):\n{decisions_str}\n\n"
            f"Önceki turun ortak kaydı:\n{common_record}\n\n"
            f"Bu turda ({current_round}. tur) şu ana kadar konuşulanlar:\n{round_str}\n\n"
            f"Müzakere belleği:\n{negotiation}\n\n"
            f"Lütfen {current_round}. tur için görüşünü belirt."
        )
        if extension:
            if extension["instruction"]:
                prompt += f"\nKullanıcının ek tur isteği: {extension['instruction']}"
            if focused:
                prompt += "\nBu görüş yalnızca senin rolüne aittir. Değişen öneriyi veya açtığın itirazı kayda geçir."

        if handoff:
            previous = self.role_models[name]["actual_model"]
            prompt += (f"\nKullanıcı bu turda {name} rolünü önceki model {previous} yerine sana devretmeyi seçti. "
                       "Ortak kayıttaki bu rolün önceki önerisini ve bu turdaki yeni yanıtları değerlendir. "
                       "Önceki öneriyi koruduğunu, değiştirdiğini veya reddettiğini ve nedenini açıkça belirt. "
                       "Önceki modelin cevabını kendi eski görüşün gibi anlatma.")
            prov, model = handoff["provider"], handoff["model"]
        previous_gap = next((gap for gap in reversed(self.round_failures)
                             if gap["round"] == current_round and gap["speaker"] == name and not gap["recovered_by"]), None)
        if previous_gap and (previous_gap.get("response_detail") == "meta_only"
                             or "görünür yanıt metni yok" in previous_gap["reason"]):
            prompt += ("\nÖnce görüşünü ve gerekçeni en az iki doğal cümleyle yaz. "
                       "Kullanıcının sorusu varsa açıkça yanıtla. Takip satırlarını bu düz metinden sonra ekle.")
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
    def synthesize(self, provider=None, model=None):
        if self.completed_rounds != self.rounds:
            raise RuntimeError("Nihai rapor için seçilen tüm turlar tamamlanmalı.")
        if self.require_plan_approval and not self.plan_approved:
            raise RuntimeError("Nihai rapor için Planı Hazırla seçilmeli.")
        evidence = self.evidence_report()
        last_full_round = self.last_full_round or self.completed_rounds
        focused_rounds = {item["round"] for item in self.round_extensions if item["kind"] == "focused"}
        detail = DETAIL_PROFILES[self.plan_detail]
        excerpt_limit = detail["summary_excerpt_chars"]
        supplemental_records = {
            "gorusler": [o for o in self.opinions if not o["changed"]],
            "yanitlanan_sorular": [q for q in self.questions if q["status"] != "open"],
            "kapanan_itirazlar": [o for o in self.objections if o["status"] != "open"],
            "destek_gerekceleri": [v for v in self.votes if v["stance"] == "support"],
            "kullanici_talimatlari": self.user_instructions,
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
        plan_format = (
            "İşi devralacak kişi veya yapay zekâya doğrudan verilecek, kendi başına anlaşılır bir görev yaz. "
            "Emir kipi kullan ve fiili cümlenin sonunda yaz. Örnek cümle: 'Tek dosyalı bir yapı kullanın.' "
            "Uygulanacak seçimi açıkça belirt. Genel gerekçe, sohbet veya seçenek dökümü yazma. "
            "Teslim edilecek somut çıktıyı, hedefini ve mutlaka uyulacak kısıtları başta belirt. "
            "Yalnızca gerekli başlangıç girdilerini ve önkoşulları yaz. "
            "Kullanılacak teknoloji, araç, malzeme veya çalışma yöntemini konuya göre adlandır. "
            "Bir yazılım işi için gereken teknoloji yığınını, temel dosya veya modülleri ve gerekiyorsa veri yapısını belirt. "
            "Kullanıcının seçtiği teknolojilere ve varsa mevcut projeye uyumlu tek bir yapı seç. "
            "İlk sürüme dahil edilmeyecek özellikleri ve bağımlılıkları açıkça kapsam dışı bırak. "
            "Adımları bağımlılık sırasına koy. Her adımda yapılacak eylemi, gerekli girdiyi ve ortaya çıkacak çıktıyı belirt. "
            "Sorumlu kişi veya rolü yalnızca iş devrini etkilediğinde belirt. "
            "Konu etkileşimli bir yazılımsa ekrandaki öğeleri, örnek veriyi, işlem sırasını, başarılı ve başarısız işlem tepkilerini ve bitişi tarif et. "
            f"{FLOW_REVIEW} Tartışmada kalan boşlukları da teslimden önce gider. "
            "Karmaşık teknik işlerde gerekli mimariyi, bileşenlerin veri akışını, hata ve yeniden deneme davranışını "
            "ve kritik bağımlılıkları adımların içinde tanımla. "
            "Çevrimdışı çalışma isteniyorsa bağlantı kapalıyken temel akışın tamamlanmasını doğrulat. "
            "Konu ders, etkinlik, belge veya iş süreciyse teslim edilecek materyali, işlemin sırasını ve işin bitiş koşulunu konuya göre tarif et. "
            "Kabul kontrolünü belirli bir girdi veya durum, uygulanacak kontrol ve gözlemlenebilir beklenen sonuçla yaz. "
            "Zorunlu veri veya izin eksikse gereken hazırlık adımını yaz ve hangi işin buna bağlı olduğunu açıkla. "
            "Varsayılan olarak Kullan, Yap, Yapma ve Doğrula bölümlerini kullan. "
            "Yalnızca Yap bölümünde gerçek uygulama adımlarını numaralandır. Doğrulamaya ayrı adım numarası verme. "
            f"Ayrıntı düzeyi: {detail['plan']} "
            "Kullanıcı adım sayısı belirtmediyse işi tamamlamak için gerekli sayıda adım ve alt adım kullan. "
            "Kullanıcının adım ve risk sınırlarına öncelik ver. Kullanıcı risk istediyse istenen sayıda somut risk yaz. "
            "Bitirmeden önce her kullanıcı şartının ve son müdahalenin görevde bir karşılığı olup olmadığını kontrol et.\n"
        )
        if self.plan_format_note:
            plan_format += ("Kullanıcının biçim ve uzunluk isteğini varsayılan sunuma göre önceliklendir. "
                            "Seçilen biçimde araç, uygulama, kapsam dışı işler ve kabul ölçütlerini koru. "
                            f"Biçim notu: {self.plan_format_note}\n")
        prompt = (
            "Çıktı yalnızca uygulama görevi olsun. Planı orijinal kullanıcı isteğindeki kapsam ve kısıtlara göre yaz. "
            "Son kurul ve odaklı ek değerlendirme kayıtlarından teslimi etkileyen tercihleri kullan. "
            "Üzerinde uzlaşılmamış bir tercih kullanıyorsan varsayım olduğunu belirt. "
            "İptal gerekçesini ve ilişkili aktif önerileri birlikte değerlendir. İptal yalnızca ilgili öneri kimliğini kapsar. "
            "İptal edilen öneriyi uygulama adımı yapma. Bir teknoloji başka aktif öneride yer alıyorsa o teknolojiyi iptal edilmiş sayma. "
            "Temel teknoloji seçimini kullanıcı isteğine ve aktif önerilere dayandır. Bunlar temel bir seçimi belirlemiyorsa kullanıcı kararı olarak belirt. "
            "Açık bir itiraz işi engelliyorsa insan kararını kısaca belirt. "
            "Açık kullanıcı sorusu uygulamayı etkiliyorsa onu gereken önkoşul ya da açık karar olarak belirt. "
            "Yapılacak işi tamamlanmış veya kabul kontrolünü başarıyla geçmiş gibi anlatma. "
            "Raporun başlığını, sistem doğrulamasını, karar kimliklerini, tartışma özetini ve genel kapanışı görev metnine ekleme.\n\n"
            f"{plan_format}"
            f"Oturum çerçevesi: {plan_rules(self.discussion_options)}\n"
            f"Konu: {self.project}\n\n{evidence}"
            + (f"\n\nEk müzakere kayıtları: {records}" if records != "{}" else "")
        )

        prov = provider or self.summary_provider or "openrouter"
        resolved_model = model or self.summary_model or DEFAULT_MODELS[prov]
        try:
            text, used_prov, used_model = self._request_with_fallback(prov, resolved_model, prompt, purpose="summary")
        except DiscussionStopped:
            raise
        except (PolicyError, RoutesExhausted, DailyQuotaExhausted) as exc:
            raise SummaryFailed("Özet oluşturulamadı. " + str(exc)) from None
        self._check_stop()
        if not text or not text.strip():
            raise SummaryFailed("Özet modeli boş yanıt döndürdü.")
        consensus_ids = [a["id"] for a in self.decision_assessments() if a["consensus"]]
        verification = ("Kayıtlardan doğrulanmış uzlaşı: " + ", ".join(consensus_ids) + ".") if consensus_ids else "Kayıtlardan doğrulanmış uzlaşı YOK."
        notice = (f"> **Sistem doğrulaması:** {verification} Aşağıdaki bölüm model önerisidir; "
                  "doğrulanmış karar değildir. Çelişki halinde müzakere kayıtları esas alınmalıdır.\n\n"
                  f"{PLAN_BODY_HEADING}\n\n")
        return evidence + f"\n\n## {PLAN_SECTION_TITLE}\n\n" + notice + text, used_prov, used_model


class SummaryWorker(QThread):
    result = pyqtSignal(str, str)
    error = pyqtSignal(str)

    def __init__(self, discussion, provider=None, model=None):
        super().__init__()
        self.discussion = discussion
        self.provider, self.model = provider, model

    def run(self):
        try:
            text, source = self.discussion.generate_summary_only(self.provider, self.model)
            self.result.emit(text, source)
        except SummaryFailed as exc:
            self.error.emit(str(exc) + " Önceki rapor korundu.")
        except Exception as exc:
            self.error.emit(f"Özet oluşturulamadı ({type(exc).__name__}). Önceki rapor korundu.")
