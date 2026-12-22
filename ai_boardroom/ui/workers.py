"""Thin QThread adapters bridging DiscussionEngine callbacks to PyQt6 signals."""
from PyQt6.QtCore import QThread, pyqtSignal

from ..orchestrator import DiscussionCallbacks, DiscussionEngine, SummaryFailed


class DiscussionWorker(QThread):
    message_ready = pyqtSignal(dict)
    status = pyqtSignal(str)
    round_paused = pyqtSignal(int)
    finished_all = pyqtSignal(str, list, str)
    error = pyqtSignal(str)
    session_ended = pyqtSignal(str)
    state_changed = pyqtSignal(dict)
    routing_event = pyqtSignal(dict)

    can_resume_round = staticmethod(DiscussionEngine.can_resume_round)

    def __init__(self, *args, engine=None, **kwargs):
        super().__init__()
        self.engine = engine if engine is not None else DiscussionEngine(*args, **kwargs)
        self.engine.set_callbacks(DiscussionCallbacks(
            on_message=self.message_ready.emit,
            on_status=self.status.emit,
            on_round_paused=self.round_paused.emit,
            on_finished=self.finished_all.emit,
            on_error=self.error.emit,
            on_session_ended=self.session_ended.emit,
            on_state_changed=self.state_changed.emit,
            on_routing_event=self.routing_event.emit,
        ))

    def run(self):
        self.engine.run()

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
