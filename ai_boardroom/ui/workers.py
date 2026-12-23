"""Thin QThread adapters bridging DiscussionEngine callbacks and AgentBridge to PyQt6 signals."""
import inspect
import threading

from PyQt6.QtCore import QThread, pyqtSignal

from ..agent_catalog import SUPPORTED_CLI_AGENTS, discover_agent_catalog
from ..agent_transport import AgentCancelled
from ..orchestrator import DiscussionCallbacks, DiscussionEngine, SummaryFailed


class AgentCatalogWorker(QThread):
    """Discover live Codex and Antigravity CLI catalogs without blocking the Qt UI."""

    result = pyqtSignal(dict)
    error = pyqtSignal(str)

    def __init__(self, discoverer=discover_agent_catalog, parent=None):
        super().__init__(parent)
        self._discoverer = discoverer
        self._cancel_event = threading.Event()

    def cancel(self):
        self._cancel_event.set()

    def run(self):
        try:
            catalogs = {}
            supports_cancel = False
            try:
                sig = inspect.signature(self._discoverer)
                supports_cancel = "cancel_event" in sig.parameters or any(
                    p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
                )
            except (TypeError, ValueError):
                pass
            for agent in SUPPORTED_CLI_AGENTS:
                if self._cancel_event.is_set():
                    return
                if supports_cancel:
                    catalogs[agent] = self._discoverer(agent, cancel_event=self._cancel_event)
                else:
                    catalogs[agent] = self._discoverer(agent)
            if not self._cancel_event.is_set():
                self.result.emit(catalogs)
        except AgentCancelled:
            return
        except Exception as exc:
            if not self._cancel_event.is_set():
                self.error.emit(f"CLI ajan kataloğu yenilenemedi ({type(exc).__name__}).")


class DiscussionWorker(QThread):
    message_ready = pyqtSignal(dict)
    status = pyqtSignal(str)
    round_paused = pyqtSignal(int)
    finished_all = pyqtSignal(str, list, str)
    error = pyqtSignal(str)
    session_ended = pyqtSignal(str)
    state_changed = pyqtSignal(dict)
    routing_event = pyqtSignal(dict)
    participant_requested = pyqtSignal(dict)
    chair_requested = pyqtSignal(dict)

    can_resume_round = staticmethod(DiscussionEngine.can_resume_round)

    def __init__(self, *args, engine=None, agent_bridge=None, **kwargs):
        super().__init__()
        self.engine = engine if engine is not None else DiscussionEngine(*args, **kwargs)
        self.agent_bridge = agent_bridge
        if self.agent_bridge is not None and self.agent_bridge._on_activity is None:
            self.agent_bridge._on_activity = self.routing_event.emit

        def on_participant_requested(payload):
            self.participant_requested.emit(payload)
            if self.agent_bridge is not None:
                self.agent_bridge.handle_participant_request(self.engine, payload)

        def on_chair_requested(payload):
            self.chair_requested.emit(payload)
            if self.agent_bridge is not None:
                self.agent_bridge.handle_chair_request(self.engine, payload)

        self.engine.set_callbacks(DiscussionCallbacks(
            on_message=self.message_ready.emit,
            on_status=self.status.emit,
            on_round_paused=self.round_paused.emit,
            on_finished=self.finished_all.emit,
            on_error=self.error.emit,
            on_session_ended=self.session_ended.emit,
            on_state_changed=self.state_changed.emit,
            on_routing_event=self.routing_event.emit,
            on_participant_requested=on_participant_requested,
            on_chair_requested=on_chair_requested,
        ))

    def run(self):
        try:
            self.engine.run()
        finally:
            if self.agent_bridge is not None:
                self.agent_bridge.cancel()

    @property
    def session_path(self):
        return self.engine.session_path

    @session_path.setter
    def session_path(self, value):
        self.engine.session_path = value

    def restore_round(self, state, source):
        return self.engine.restore_round(state, source)

    def snapshot(self):
        return self.engine.snapshot()

    def export_snapshot(self):
        return self.engine.export_snapshot()

    def is_stopping(self):
        return self.engine.is_stopping()

    def has_pending_user_messages(self):
        return self.engine.has_pending_user_messages()

    def set_output_limit(self, limit):
        return self.engine.set_output_limit(limit)

    def prepare_summary_retry(self, api_keys, routing_config, output_limit=None, catalog_loader=None):
        return self.engine.prepare_summary_retry(
            api_keys, routing_config, output_limit=output_limit, catalog_loader=catalog_loader
        )

    def submit_user_message(self, text, *, objection=False, question=False):
        return self.engine.submit_user_message(text, objection=objection, question=question)

    def resume(self):
        return self.engine.resume()

    def unanswered_user_question_ids(self):
        return self.engine.unanswered_user_question_ids()

    def request_plan(self, format_note="", *, allow_unanswered_questions=False):
        return self.engine.request_plan(format_note, allow_unanswered_questions=allow_unanswered_questions)

    def request_extra_round(self, participants, instruction=""):
        return self.engine.request_extra_round(participants, instruction)

    def missing_round_roles(self):
        return self.engine.missing_round_roles()

    def handoff_targets(self):
        return self.engine.handoff_targets()

    def handoff_options(self, speaker, entries):
        return self.engine.handoff_options(speaker, entries)

    def request_handoff(self, speaker, entry):
        return self.engine.request_handoff(speaker, entry)

    def stop(self):
        if self.agent_bridge is not None:
            self.agent_bridge.request_cancel()
        return self.engine.stop()

    def save_summary_result(self, summary, source):
        return self.engine.save_summary_result(summary, source)

    def generate_summary_only(self, provider=None, model=None):
        return self.engine.generate_summary_only(provider, model)

    def request_skip_current_model(self, expected_request_id=None):
        return self.engine.request_skip_current_model(expected_request_id)

    def retry_output_increase(self, provider, model, purpose, selected_limit):
        return self.engine.retry_output_increase(provider, model, purpose, selected_limit)

    def decision_assessments(self):
        return self.engine.decision_assessments()

    def evidence_report(self, *, include_technical_warnings=True):
        return self.engine.evidence_report(include_technical_warnings=include_technical_warnings)

    def __getattr__(self, name):
        return getattr(self.engine, name)


class SummaryWorker(QThread):
    result = pyqtSignal(str, str)
    error = pyqtSignal(str)

    def __init__(self, discussion, provider=None, model=None):
        super().__init__()
        self.engine = discussion.engine if isinstance(discussion, DiscussionWorker) else discussion
        self.discussion = discussion
        self.provider, self.model = provider, model

    def run(self):
        try:
            text, source = self.engine.generate_summary_only(self.provider, self.model)
            self.result.emit(text, source)
        except SummaryFailed as exc:
            self.error.emit(str(exc) + " Önceki rapor korundu.")
        except Exception as exc:
            self.error.emit(f"Özet oluşturulamadı ({type(exc).__name__}). Önceki rapor korundu.")
