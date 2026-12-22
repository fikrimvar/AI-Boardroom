"""Shared command handlers for the terminal and JSON Lines front ends."""
from copy import deepcopy
import json
import logging
from pathlib import Path
import threading

from . import config, session_service
from .model_catalog import is_valid_model_id
from .orchestrator import (
    DEFAULT_MODELS,
    EXTERNAL_AGENTS,
    EXTERNAL_CHAIR_AGENTS,
    ChairSubmissionError,
    DiscussionCallbacks,
    ParticipantSubmissionError,
    is_external_participant,
)
from .session_log import load_session_report


logger = logging.getLogger(__name__)


class CommandError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def _text(value, field, *, empty=False):
    if not isinstance(value, str):
        raise CommandError("invalid_params", f"{field} metin olmalı.")
    if not empty and not value.strip():
        raise CommandError("invalid_params", f"{field} metin olmalı ve boş bırakılamaz.")
    return value.strip()


def _boolean(value, field):
    if not isinstance(value, bool):
        raise CommandError("invalid_params", f"{field} true veya false olmalı.")
    return value


def _route(value):
    if not isinstance(value, dict):
        raise CommandError("invalid_params", "Model seçimi provider ve model alanlarını içermeli.")
    provider = _text(value.get("provider"), "provider")
    if provider not in DEFAULT_MODELS:
        raise CommandError("invalid_params", "Geçersiz model sağlayıcısı.")
    model = _text(value.get("model", ""), "model", empty=True) or DEFAULT_MODELS[provider]
    if not is_valid_model_id(model):
        raise CommandError("invalid_params", "Geçersiz model kimliği.")
    return {"provider": provider, "model": model}


def _is_external_chair(value):
    return isinstance(value, dict) and value.get("kind") == "external"


def _chair(value):
    if not isinstance(value, dict):
        raise CommandError("invalid_params", "Başkan seçimi API modeli veya harici başkan nesnesi olmalı.")
    if "kind" in value or "agent" in value:
        if value.get("kind") != "external" or set(value) != {"kind", "agent"}:
            raise CommandError(
                "invalid_params",
                "Harici başkan yalnızca kind='external' ve agent='codex'|'antigravity' alanlarını içermeli.",
            )
        agent = _text(value.get("agent"), "agent")
        if agent not in EXTERNAL_CHAIR_AGENTS:
            raise CommandError("invalid_params", "Harici başkan agent alanı codex veya antigravity olmalı.")
        return {"kind": "external", "agent": agent}
    return _route(value)


def _participants(values):
    if not isinstance(values, list):
        raise CommandError("invalid_params", "participants bir liste olmalı.")
    people = []
    for value in values:
        if not isinstance(value, dict):
            raise CommandError("invalid_params", "Her katılımcı bir nesne olmalı.")
        if ("kind" in value and value.get("kind") != "api") or "agent" in value:
            if value.get("kind") != "external":
                raise CommandError(
                    "invalid_params",
                    "Harici katılımcı kind='external' ve agent='codex'|'antigravity' alanlarını içermeli.",
                )
            allowed = {"name", "role", "kind", "agent", "model", "reasoning_effort"}
            if set(value) - allowed:
                raise CommandError(
                    "invalid_params",
                    "Harici katılımcı yalnızca name, role, kind, agent ve isteğe bağlı model, reasoning_effort alanlarını içerebilir.",
                )
            agent = _text(value.get("agent"), "agent")
            if agent not in EXTERNAL_AGENTS:
                raise CommandError("invalid_params", "Harici katılımcı agent alanı codex veya antigravity olmalı.")
            person = {
                "name": _text(value.get("name"), "name"),
                "role": _text(value.get("role"), "role"),
                "kind": "external",
                "agent": agent,
            }
            for field, limit in (("model", 160), ("reasoning_effort", 64)):
                if value.get(field) is not None:
                    cleaned = _text(value.get(field), field)
                    if len(cleaned) > limit:
                        raise CommandError("invalid_params", f"{field} alanı çok uzun.")
                    person[field] = cleaned
            people.append(person)
            continue
        route = _route(value)
        people.append({"name": _text(value.get("name"), "name"),
                       "role": _text(value.get("role"), "role"), **route})
    return people


def _validate(issue):
    if issue is not None:
        raise CommandError(issue.code, issue.message)


class CliSession:
    """Owns at most one running engine; commands are processed by the input thread."""

    COMMANDS = {
        "help": (),
        "participants": ("participants", "chair"),
        "start": ("project", "participants", "chair", "rounds", "mode", "allow_paid"),
        "status": (),
        "message": ("text", "kind"),
        "continue": (),
        "approve": ("format_note", "allow_unanswered_questions"),
        "submit_chair_plan": ("session_id", "chair_request_id", "text", "prompt_digest"),
        "submit_participant_response": (
            "session_id", "participant_request_id", "text", "prompt_digest", "model", "reasoning_effort",
        ),
        "extra_round": ("participants", "instruction"),
        "stop": (),
        "export": ("format", "session_id"),
        "history": (),
        "shutdown": (),
    }

    def __init__(self, emit, *, config_loader=config.load_config, sessions_dir=None, engine_kwargs=None):
        self.emit = emit
        self.config_loader = config_loader
        self.sessions_dir = config.SESSIONS_DIR if sessions_dir is None else Path(sessions_dir)
        self.engine_kwargs = dict(engine_kwargs or {})
        self.settings = None
        self.engine = None
        self.worker = None
        self.session_id = None

    def execute(self, command, params):
        if not isinstance(command, str) or command not in self.COMMANDS:
            raise CommandError("unknown_command", "Bilinmeyen komut.")
        if not isinstance(params, dict) or set(params) - set(self.COMMANDS[command]):
            raise CommandError("invalid_params", "Komutun parametreleri geçersiz.")
        handlers = {
            "help": self.help, "participants": self.participants, "start": self.start, "status": self.status,
            "message": self.message, "continue": self.continue_round, "approve": self.approve,
            "submit_chair_plan": self.submit_chair_plan,
            "submit_participant_response": self.submit_participant_response,
            "extra_round": self.extra_round, "stop": self.stop,
            "export": self.export, "history": self.history, "shutdown": self.shutdown,
        }
        return handlers[command](**params)

    def help(self):
        return {"commands": list(self.COMMANDS)}

    def _settings(self):
        if self.settings is None:
            self.settings = deepcopy(self.config_loader())
            self.settings.pop("external_chair", None)
        return self.settings

    @staticmethod
    def _configured_chair(settings):
        external = settings.get("external_chair")
        if external is not None:
            return {"kind": "external", "agent": external}
        return {"provider": settings["summary_provider"], "model": settings["summary_model"]}

    def _busy(self):
        return bool(self.engine and (self.engine.is_running or self.engine.has_pending_events()
                                    or (self.worker and self.worker.is_alive())))

    def _ensure_idle(self):
        if self._busy():
            raise CommandError("session_busy", "Mevcut oturum ve bildirimleri tamamlanmadan yeni işlem başlatılamaz.")

    def _get_engine(self):
        if self.engine is None:
            raise CommandError("no_session", "Henüz bir tartışma başlatılmadı.")
        return self.engine

    def _active_engine(self):
        engine = self._get_engine()
        if not self.worker or not self.worker.is_alive() or not engine.is_running or engine.is_stopping():
            raise CommandError("invalid_state", "Oturum şu anda aktif değil veya durduruluyor.")
        return engine

    def participants(self, participants=None, chair=None):
        if participants is not None or chair is not None:
            self._ensure_idle()
        elif self._busy():
            state = self.engine.snapshot()
            chair_state = (state["chair"] if "chair" in state else
                           {"provider": state["summary_provider"], "model": state["summary_model"]})
            return {"participants": state["participants"], "chair": chair_state}
        settings = self._settings()
        people = _participants(settings["personas"] if participants is None else participants)
        moderator = _chair(self._configured_chair(settings) if chair is None else chair)
        _validate(session_service.validate_participants(people))
        if participants is not None or chair is not None:
            settings["personas"] = people
            if _is_external_chair(moderator):
                settings["external_chair"] = moderator["agent"]
            else:
                settings.pop("external_chair", None)
                settings.update(summary_provider=moderator["provider"], summary_model=moderator["model"])
        return {"participants": people, "chair": moderator}

    def start(self, project=None, participants=None, chair=None, rounds=None, mode=None, allow_paid=False):
        self._ensure_idle()
        project = _text(project, "project")
        _validate(session_service.validate_project(project))
        settings = deepcopy(self._settings())
        people = _participants(settings["personas"] if participants is None else participants)
        moderator = _chair(self._configured_chair(settings) if chair is None else chair)
        _validate(session_service.validate_participants(people))
        rounds = settings["rounds"] if rounds is None else rounds
        if type(rounds) is not int or not 1 <= rounds <= 10:
            raise CommandError("invalid_params", "Tur sayısı 1 ile 10 arasında olmalı.")
        mode = settings["routing"]["mode"] if mode is None else mode
        if mode not in ("free", "paid"):
            raise CommandError("invalid_params", "mode free veya paid olmalı.")
        _boolean(allow_paid, "allow_paid")
        settings["routing"].update(mode=mode, paid_enabled=(mode == "paid" and allow_paid))
        if mode == "free":
            settings["routing"]["paid_plan_only"] = False
        external_chair = moderator["agent"] if _is_external_chair(moderator) else None
        settings.pop("external_chair", None)
        settings.update(personas=people, rounds=rounds)
        api_people = [p for p in people if not is_external_participant(p)]
        if external_chair is None:
            settings.update(summary_provider=moderator["provider"], summary_model=moderator["model"])
            routes = [*api_people, moderator]
        else:
            routes = api_people
        _validate(session_service.validate_session_routes(settings, routes))

        engine = session_service.create_discussion_engine(
            project, people, rounds, settings, sessions_dir=self.sessions_dir,
            require_plan_approval=True, external_chair=external_chair, **self.engine_kwargs,
        )
        session_id = engine.session_path.name
        publish = self._publisher(session_id)
        engine.set_callbacks(DiscussionCallbacks(
            on_message=lambda entry: publish("message", entry),
            on_status=lambda text: publish("status", {"message": text}),
            on_round_paused=lambda number: publish("round_paused", {"round": number}),
            on_chair_requested=lambda payload: publish("chair_requested", payload),
            on_participant_requested=lambda payload: publish("participant_requested", payload),
            on_finished=lambda summary, transcript, source: publish(
                "finished", {"summary": summary, "source": source}),
            on_error=lambda message: publish("error", {"message": message}),
            on_session_ended=lambda status: publish("session_ended", {"status": status}),
            on_state_changed=lambda state: publish("state_changed", {
                key: state[key] for key in ("status", "rounds", "completed_rounds", "plan_approved",
                                            "pending_user_message_ids")
            }),
            on_routing_event=lambda event: publish("routing", event),
            on_callback_error=lambda name, exc: publish("callback_error", {
                "callback": name, "error_type": type(exc).__name__
            }),
        ))
        self.engine = engine
        self.session_id = session_id
        self.worker = threading.Thread(target=self._run, args=(engine, publish), name="boardroom-session")
        self.worker.start()
        return {"session_id": session_id, "mode": mode, "rounds": rounds,
                "participants": people, "chair": moderator}

    def _publisher(self, session_id):
        sequence = 0
        lock = threading.Lock()

        def publish(event, data):
            nonlocal sequence
            with lock:
                sequence += 1
                self.emit({"type": "event", "session_id": session_id, "sequence": sequence,
                           "event": event, "data": deepcopy(data)})

        return publish

    @staticmethod
    def _run(engine, publish):
        try:
            engine.run()
        except BaseException as exc:
            logger.warning("CLI tartışma işçisi sonlandırıldı (%s).", type(exc).__name__)
            publish("error", {"message": "Tartışma işçisi beklenmedik biçimde sonlandı."})
        finally:
            publish("worker_finished", {"status": engine.session_status})

    def status(self):
        if self.engine is None:
            return {"session_id": None, "active": False, "pending_chair_request": None,
                    "pending_participant_request": None, "state": None}
        engine = self.engine
        snapshot = engine.controller_snapshot()
        return {"session_id": self.session_id, "active": self._busy(), "is_running": engine.is_running,
                "is_paused": engine.is_paused, "is_stopping": engine.is_stopping(),
                "events_pending": engine.has_pending_events(),
                "pending_chair_request": snapshot["pending_chair_request"],
                "pending_participant_request": snapshot["pending_participant_request"],
                "state": snapshot["state"]}

    def message(self, text=None, kind="message"):
        engine = self._active_engine()
        text = _text(text, "text")
        if kind not in ("message", "question", "objection"):
            raise CommandError("invalid_params", "kind message, question veya objection olmalı.")
        try:
            accepted = engine.submit_user_message(text, question=kind == "question", objection=kind == "objection")
        except Exception as exc:
            engine.stop()
            logger.warning("CLI müdahale kaydı başarısız (%s).", type(exc).__name__)
            raise CommandError("save_failed", "Mesaj işlenemedi. Tartışmayı güvenli biçimde durdurma istendi.") from None
        if not accepted:
            raise CommandError("invalid_state", "Bu aşamada kullanıcı müdahalesi kabul edilmiyor.")
        return {"session_id": self.session_id, "accepted": True}

    def continue_round(self):
        engine = self._active_engine()
        if not engine.is_paused or engine.session_status not in ("paused", "round_incomplete"):
            raise CommandError("invalid_state", "Devam etmek için bir turun duraklatılmış olması gerekir.")
        engine.resume()
        return {"session_id": self.session_id, "accepted": True}

    def approve(self, format_note="", allow_unanswered_questions=False):
        engine = self._active_engine()
        note = _text(format_note, "format_note", empty=True)
        _boolean(allow_unanswered_questions, "allow_unanswered_questions")
        if engine.session_status != "awaiting_plan" or not engine.is_paused:
            raise CommandError("invalid_state", "Plan şu anda onaylanamaz.")
        if not engine.request_plan(note, allow_unanswered_questions=allow_unanswered_questions):
            if engine.session_status == "awaiting_plan" and engine.has_pending_user_messages():
                raise CommandError("pending_messages", "Bekleyen müdahaleler için ek tur açın.")
            if not allow_unanswered_questions and engine.unanswered_user_question_ids():
                raise CommandError("unanswered_questions", "Yanıtsız sorular var. Ek tur açın veya açıkça izin verin.")
            raise CommandError("invalid_state", "Plan şu anda onaylanamaz.")
        return {"session_id": self.session_id, "accepted": True}

    def submit_chair_plan(self, session_id=None, chair_request_id=None, text=None, prompt_digest=None):
        engine = self._active_engine()
        session_id = _text(session_id, "session_id")
        if session_id != self.session_id:
            raise CommandError("session_mismatch", "Oturum kimliği aktif oturumla eşleşmiyor.")
        chair_request_id = _text(chair_request_id, "chair_request_id")
        if not isinstance(text, str):
            raise CommandError("invalid_params", "text metin olmalı.")
        if prompt_digest is not None:
            prompt_digest = _text(prompt_digest, "prompt_digest")
        try:
            accepted = engine.submit_chair_plan(chair_request_id, text, prompt_digest=prompt_digest)
        except ChairSubmissionError as exc:
            raise CommandError(exc.code, str(exc)) from None
        if not accepted:
            raise CommandError("invalid_state", "Harici başkan planı kabul edilmedi.")
        return {"session_id": self.session_id, "chair_request_id": chair_request_id, "accepted": True}

    def submit_participant_response(self, session_id=None, participant_request_id=None, text=None,
                                    prompt_digest=None, model=None, reasoning_effort=None):
        self._get_engine()
        session_id = _text(session_id, "session_id")
        if session_id != self.session_id:
            raise CommandError("session_mismatch", "Oturum kimliği aktif oturumla eşleşmiyor.")
        engine = self._active_engine()
        participant_request_id = _text(participant_request_id, "participant_request_id")
        if prompt_digest is not None:
            prompt_digest = _text(prompt_digest, "prompt_digest")
        try:
            accepted = engine.submit_participant_response(
                participant_request_id,
                text,
                prompt_digest=prompt_digest,
                model=model,
                reasoning_effort=reasoning_effort,
            )
        except ParticipantSubmissionError as exc:
            raise CommandError(exc.code, str(exc)) from None
        if not accepted:
            raise CommandError("invalid_state", "Harici katılımcı yanıtı kabul edilmedi.")
        return {"session_id": self.session_id, "participant_request_id": participant_request_id, "accepted": True}

    def extra_round(self, participants=None, instruction=""):
        engine = self._active_engine()
        if not isinstance(participants, list) or not all(isinstance(name, str) for name in participants):
            raise CommandError("invalid_params", "participants katılımcı adlarının listesi olmalı.")
        instruction = _text(instruction, "instruction", empty=True)
        if not engine.request_extra_round(participants, instruction):
            raise CommandError("invalid_state", "Ek tur şu anda açılamıyor veya katılımcılar geçersiz.")
        return {"session_id": self.session_id, "accepted": True}

    def stop(self):
        engine = self._get_engine()
        if (not self.worker or not self.worker.is_alive() or engine.is_stopping()
                or engine.session_status not in (
                    "running", "paused", "round_incomplete", "awaiting_plan",
                    "awaiting_external_chair", "awaiting_external_participant", "summarizing",
                )):
            raise CommandError("invalid_state", "Oturum aktif değil, sona erdi veya durduruluyor.")
        if engine.stop() is False:
            raise CommandError("invalid_state", "Oturum tamamlandı.")
        return {"session_id": self.session_id, "accepted": True}

    def export(self, format="json", session_id=None):
        if format not in ("json", "md"):
            raise CommandError("invalid_params", "format json veya md olmalı.")
        if session_id is None or session_id == self.session_id:
            engine = self._get_engine()
            session_id = self.session_id
            content = session_service.render_session_export(engine, fmt=format)
            if format == "json":
                content = json.loads(content)
        else:
            session_id = _text(session_id, "session_id")
            entry = next((item for item in session_service.list_sessions(self.sessions_dir)
                          if item["name"] == session_id), None)
            if entry is None:
                raise CommandError("session_not_found", "Oturum kaydı bulunamadı.")
            report, state = load_session_report(entry["path"])
            if format == "json" and not state:
                raise CommandError("format_unavailable", "Bu eski kayıt yalnız Markdown olarak kullanılabilir.")
            content = state if format == "json" else report
        return {"session_id": session_id, "format": format, "content": content}

    def history(self):
        return {"sessions": [{"session_id": item["name"], "topic": item["topic"], "date": item["date"],
                              "status": item["state"].get("status", "legacy"), "resumable": item["resumable"]}
                             for item in session_service.list_sessions(self.sessions_dir)]}

    def close(self):
        if self.worker and self.worker.is_alive():
            if self.engine.is_running or self.engine.session_status in (
                "running", "awaiting_external_chair", "awaiting_external_participant",
            ):
                self.engine.stop()
            self.worker.join()

    def shutdown(self):
        self.close()
        return {"closed": True}
