"""Shared command handlers for the terminal and JSON Lines front ends."""
from copy import deepcopy
from collections import deque
from functools import wraps
import json
import logging
from pathlib import Path
import threading

from . import config, session_service
from .model_catalog import is_valid_model_id
from .orchestrator import (
    DEFAULT_MODELS,
    EXTERNAL_AGENTS,
    ChairSubmissionError,
    DiscussionCallbacks,
    ParticipantSubmissionError,
    is_managed_agent,
    managed_chair_definition,
)
from .plan_options import normalize_plan_options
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


def _route(value, custom_map=None):
    if not isinstance(value, dict):
        raise CommandError("invalid_params", "Model seçimi provider ve model alanlarını içermeli.")
    provider = _text(value.get("provider"), "provider")
    if provider in DEFAULT_MODELS:
        model = _text(value.get("model", ""), "model", empty=True) or DEFAULT_MODELS[provider]
    elif config.is_custom_provider(provider):
        cmap = custom_map if isinstance(custom_map, dict) else {}
        if provider not in cmap:
            raise CommandError("custom_provider_missing", f"Kayıtlı özel sağlayıcı bulunamadı: {provider}")
        model = _text(value.get("model", ""), "model", empty=True) or str(cmap[provider].get("default_model") or "").strip()
        if not model:
            raise CommandError("custom_model_missing", f"{cmap[provider]['name']} için bir model kimliği belirtilmelidir.")
    else:
        raise CommandError("invalid_params", "Geçersiz model sağlayıcısı.")
    if not is_valid_model_id(model):
        raise CommandError("invalid_params", "Geçersiz model kimliği.")
    return {"provider": provider, "model": model}


def _is_external_chair(value):
    return is_managed_agent(value)


def _chair(value, custom_map=None):
    if not isinstance(value, dict):
        raise CommandError("invalid_params", "Başkan seçimi API modeli veya harici başkan nesnesi olmalı.")
    if ("kind" in value and value.get("kind") != "api") or "agent" in value:
        try:
            return managed_chair_definition(value)
        except ValueError as exc:
            raise CommandError("invalid_params", str(exc)) from None
    return _route(value, custom_map=custom_map)


def _participants(values, custom_map=None):
    if not isinstance(values, list):
        raise CommandError("invalid_params", "participants bir liste olmalı.")
    people = []
    for value in values:
        if not isinstance(value, dict):
            raise CommandError("invalid_params", "Her katılımcı bir nesne olmalı.")
        if ("kind" in value and value.get("kind") != "api") or "agent" in value:
            if not is_managed_agent(value):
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
            if value["kind"] == "cli_agent":
                if agent not in EXTERNAL_AGENTS and not config.is_custom_cli_agent(agent):
                    raise CommandError("invalid_params", "CLI katılımcı agent alanı geçerli değil.")
            elif agent not in EXTERNAL_AGENTS:
                raise CommandError("invalid_params", "Harici katılımcı agent alanı codex veya antigravity olmalı.")
            person = {
                "name": _text(value.get("name"), "name"),
                "role": _text(value.get("role"), "role"),
                "kind": value["kind"],
                "agent": agent,
            }
            for field, limit in (("model", 160), ("reasoning_effort", 64)):
                if value["kind"] == "cli_agent" and value.get(field) is None:
                    raise CommandError("invalid_params", f"{field} alanı zorunlu.")
                if value.get(field) is not None:
                    cleaned = _text(value.get(field), field)
                    if len(cleaned) > limit:
                        raise CommandError("invalid_params", f"{field} alanı çok uzun.")
                    person[field] = cleaned
            people.append(person)
            continue
        route = _route(value, custom_map=custom_map)
        people.append({"name": _text(value.get("name"), "name"),
                       "role": _text(value.get("role"), "role"), **route})
    return people


def _validate(issue):
    if issue is not None:
        raise CommandError(issue.code, issue.message)


def _serialized(method):
    @wraps(method)
    def invoke(self, *args, **kwargs):
        with self._command_lock:
            return method(self, *args, **kwargs)
    return invoke


class CliSession:
    """Owns at most one running engine; commands are processed by the input thread."""

    COMMANDS = {
        "help": (),
        "participants": ("participants", "chair"),
        "start": ("project", "participants", "chair", "rounds", "mode", "allow_paid", "discussion_options", "allow_fallback", "allow_custom_remote"),
        "resume": ("source", "allow_paid", "allow_fallback", "allow_cli_agents", "allow_custom_remote"),
        "plan_decision": ("action", "session_id", "format", "revision_note", "participants", "target_agent", "workspace_path", "allow_paid", "allow_custom_remote"),
        "status": (),
        "message": ("text", "kind"),
        "continue": (),
        "approve": ("format_note", "allow_unanswered_questions"),
        "submit_chair_plan": ("session_id", "chair_request_id", "text", "prompt_digest", "model", "reasoning_effort"),
        "submit_participant_response": (
            "session_id", "participant_request_id", "text", "prompt_digest", "model", "reasoning_effort",
        ),
        "extra_round": ("participants", "instruction"),
        "stop": (),
        "export": ("format", "session_id"),
        "history": (),
        "shutdown": (),
    }

    def __init__(self, emit, *, config_loader=config.load_config, sessions_dir=None, engine_kwargs=None,
                 agent_bridge=None):
        self.emit = emit
        self.config_loader = config_loader
        self.sessions_dir = config.SESSIONS_DIR if sessions_dir is None else Path(sessions_dir)
        self.engine_kwargs = dict(engine_kwargs or {})
        self.agent_bridge = agent_bridge
        self.settings = None
        self.engine = None
        self.worker = None
        self.session_id = None
        self._events = deque(maxlen=1024)
        self._event_condition = threading.Condition()
        self._emit_lock = threading.Lock()
        self.dropped_before_seq = 0
        self._sequence = 0
        self._command_lock = threading.RLock()
        self._deliveries = {}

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
            "resume": self.resume, "plan_decision": self.plan_decision,
            "extra_round": self.extra_round, "stop": self.stop,
            "export": self.export, "history": self.history, "shutdown": self.shutdown,
        }
        with self._command_lock:
            # The v2.1 terminal/JSONL protocol delegates repeated external requests
            # directly to the engine so protocol error codes stay exact.
            if command in ("submit_chair_plan", "submit_participant_response"):
                return handlers[command](**params, _allow_replay=False)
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
            return managed_chair_definition(external)
        return {"provider": settings["summary_provider"], "model": settings["summary_model"]}

    def _busy(self):
        return bool(
            (self.engine and (self.engine.is_running or self.engine.has_pending_events()
                              or (self.worker and self.worker.is_alive())))
            or (self.agent_bridge is not None and self.agent_bridge.is_busy())
        )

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
        custom_map = config.custom_providers_map(settings)
        people = _participants(settings["personas"] if participants is None else participants, custom_map=custom_map)
        moderator = _chair(self._configured_chair(settings) if chair is None else chair, custom_map=custom_map)
        _validate(session_service.validate_participants(people))
        if participants is not None or chair is not None:
            settings["personas"] = people
            if _is_external_chair(moderator):
                settings["external_chair"] = moderator
            else:
                settings.pop("external_chair", None)
                settings.update(summary_provider=moderator["provider"], summary_model=moderator["model"])
        return {"participants": people, "chair": moderator}

    @_serialized
    def start(self, project=None, participants=None, chair=None, rounds=None, mode=None, allow_paid=False,
              discussion_options=None, allow_fallback=False, allow_custom_remote=False):
        self._ensure_idle()
        project = _text(project, "project")
        _validate(session_service.validate_project(project))
        settings = deepcopy(self._settings())
        custom_map = config.custom_providers_map(settings)
        people = _participants(settings["personas"] if participants is None else participants, custom_map=custom_map)
        moderator = _chair(self._configured_chair(settings) if chair is None else chair, custom_map=custom_map)
        _validate(session_service.validate_participants(people))
        rounds = settings["rounds"] if rounds is None else rounds
        if type(rounds) is not int or not 1 <= rounds <= 10:
            raise CommandError("invalid_params", "Tur sayısı 1 ile 10 arasında olmalı.")
        mode = settings["routing"]["mode"] if mode is None else mode
        if mode not in ("free", "paid"):
            raise CommandError("invalid_params", "mode free veya paid olmalı.")
        _boolean(allow_paid, "allow_paid")
        _boolean(allow_fallback, "allow_fallback")
        _boolean(allow_custom_remote, "allow_custom_remote")
        settings["routing"].update(mode=mode, paid_enabled=(mode == "paid" and allow_paid),
                                   automatic_fallback=allow_fallback, free_catalog_fallback=allow_fallback)
        if discussion_options is not None:
            if not isinstance(discussion_options, dict):
                raise CommandError("invalid_params", "discussion_options nesne olmalı.")
            settings["discussion_options"] = normalize_plan_options(discussion_options)
        if mode == "free":
            settings["routing"]["paid_plan_only"] = False
        external_chair = moderator if _is_external_chair(moderator) else None
        settings.pop("external_chair", None)
        settings.update(personas=people, rounds=rounds)
        api_people = [p for p in people if not is_managed_agent(p)]
        if external_chair is None:
            settings.update(summary_provider=moderator["provider"], summary_model=moderator["model"])
            routes = [*people, moderator]
        else:
            routes = [*people, external_chair]
        _validate(session_service.validate_session_routes(settings, routes, allow_custom_remote=allow_custom_remote))

        engine = session_service.create_discussion_engine(
            project, people, rounds, settings, sessions_dir=self.sessions_dir,
            require_plan_approval=True, external_chair=external_chair, **self.engine_kwargs,
        )
        session_id = self._launch_engine(engine)
        return {"session_id": session_id, "mode": mode, "rounds": rounds,
                "participants": people, "chair": moderator}

    def _launch_engine(self, engine):
        session_id = engine.session_path.name
        try:
            locks = engine.acquire_session_locks()
        except session_service.SessionLockError as exc:
            raise CommandError("session_locked", str(exc)) from None
        publish = self._publisher(session_id)

        def on_chair_requested(payload):
            publish("chair_requested", payload)
            if self.agent_bridge is not None:
                self.agent_bridge.handle_chair_request(engine, payload, controller=self)

        def on_participant_requested(payload):
            publish("participant_requested", payload)
            if self.agent_bridge is not None:
                self.agent_bridge.handle_participant_request(engine, payload, controller=self)

        engine.set_callbacks(DiscussionCallbacks(
            on_message=lambda entry: publish("message", entry),
            on_status=lambda text: publish("status", {"message": text}),
            on_round_paused=lambda number: publish("round_paused", {"round": number}),
            on_chair_requested=on_chair_requested,
            on_participant_requested=on_participant_requested,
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
        self._deliveries.clear()
        self.worker = threading.Thread(target=self._run, args=(engine, publish, locks), name="boardroom-session")
        try:
            self.worker.start()
        except BaseException:
            locks.close()
            raise
        return session_id

    def _source_settings(self, source, allow_paid, allow_fallback):
        _boolean(allow_paid, "allow_paid")
        _boolean(allow_fallback, "allow_fallback")
        entry = next((item for item in session_service.list_sessions(self.sessions_dir)
                      if item["name"] == source), None)
        if entry is None:
            raise CommandError("session_not_found", "Oturum kaydı bulunamadı.")
        settings = deepcopy(self._settings())
        mode = entry["state"].get("usage_mode", settings["routing"]["mode"])
        settings["routing"].update(mode=mode, paid_enabled=(mode == "paid" and allow_paid),
                                   automatic_fallback=allow_fallback, free_catalog_fallback=allow_fallback)
        if mode == "free":
            settings["routing"]["paid_plan_only"] = False
        return settings, entry["state"]

    @_serialized
    def resume(self, source=None, allow_paid=False, allow_fallback=False, allow_cli_agents=True,
               allow_custom_remote=False):
        self._ensure_idle()
        source = _text(source, "source")
        _boolean(allow_cli_agents, "allow_cli_agents")
        _boolean(allow_custom_remote, "allow_custom_remote")
        settings, _ = self._source_settings(source, allow_paid, allow_fallback)
        try:
            engine, _, issue = session_service.prepare_resumed_engine(
                source, settings, sessions_dir=self.sessions_dir, allow_external_chair=True,
                allow_external_participants=True, allow_cli_agents=allow_cli_agents,
                allow_custom_remote=allow_custom_remote, **self.engine_kwargs)
        except session_service.SessionLockError as exc:
            raise CommandError("session_locked", str(exc)) from None
        except ValueError as exc:
            raise CommandError("invalid_state", str(exc)) from None
        _validate(issue)
        return {"session_id": self._launch_engine(engine), "resumed_from": source}

    @_serialized
    def plan_decision(self, action=None, session_id=None, format="json", revision_note="", participants=None,
                      target_agent=None, workspace_path=None, allow_paid=False, allow_custom_remote=False):
        self._ensure_idle()
        if action not in ("save", "revise", "handoff"):
            raise CommandError("invalid_params", "action save, revise veya handoff olmalı.")
        _boolean(allow_paid, "allow_paid")
        _boolean(allow_custom_remote, "allow_custom_remote")
        source = _text(self.session_id if session_id is None else session_id, "session_id")
        # A paid revision requires explicit allow_paid or an active explicitly authorized session.
        current = self.engine if source == self.session_id else None
        effective_paid = bool(allow_paid or (current and current.routing_config.get("paid_enabled")))
        settings, state = self._source_settings(source, effective_paid, False)
        if state.get("status") != "completed" or not state.get("summary"):
            raise CommandError("invalid_state", "Tamamlanmış bir plan gerekli.")
        if action == "save":
            return {"action": action, **self.export(format=format, session_id=source)}
        try:
            if action == "handoff":
                return {"action": action, **session_service.build_coding_handoff(
                    state, session_id=source, target_agent=target_agent, workspace_path=workspace_path)}
            engine, _, issue = session_service.prepare_revision_engine(
                source, settings, sessions_dir=self.sessions_dir, revision_note=revision_note,
                participants=participants, allow_external_chair=True, allow_external_participants=True,
                allow_cli_agents=True, allow_custom_remote=allow_custom_remote, **self.engine_kwargs)
        except session_service.SessionLockError as exc:
            raise CommandError("session_locked", str(exc)) from None
        except ValueError as exc:
            raise CommandError("invalid_state", str(exc)) from None
        _validate(issue)
        return {"action": action, "session_id": self._launch_engine(engine), "revised_from": source,
                "plan_version": engine.plan_version}

    def _publisher(self, session_id):
        sequence = 0

        def publish(event, data):
            nonlocal sequence
            with self._emit_lock:
                with self._event_condition:
                    sequence += 1
                    self._sequence += 1
                    event_record = session_service.sanitize_state_for_export(
                        {"type": "event", "session_id": session_id, "sequence": sequence,
                         "event": event, "data": data}, secrets=self.engine.export_secrets() if self.engine else ())
                    if len(self._events) == self._events.maxlen:
                        self.dropped_before_seq = self._events[0]["seq"]
                    self._events.append({**deepcopy(event_record), "seq": self._sequence})
                    self._event_condition.notify_all()
                self.emit(event_record)

        return publish

    def events_since(self, since_seq=0):
        with self._event_condition:
            return {"events": [deepcopy(event) for event in self._events if event["seq"] > since_seq],
                    "dropped_before_seq": self.dropped_before_seq, "latest_seq": self._sequence}

    def wait_events(self, since_seq=0, timeout=15.0):
        with self._event_condition:
            self._event_condition.wait_for(lambda: self._sequence > since_seq, timeout=max(0, timeout))
            return self.events_since(since_seq)

    @staticmethod
    def _run(engine, publish, locks):
        try:
            engine.run(session_locks=locks)
        except BaseException as exc:
            logger.warning("CLI tartışma işçisi sonlandırıldı (%s).", type(exc).__name__)
            publish("error", {"message": "Tartışma işçisi beklenmedik biçimde sonlandı."})
        finally:
            locks.close()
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

    @_serialized
    def submit_chair_plan(self, session_id=None, chair_request_id=None, text=None, prompt_digest=None,
                          model=None, reasoning_effort=None, *, _allow_replay=True):
        engine = self._get_engine()
        session_id = _text(session_id, "session_id")
        if session_id != self.session_id:
            raise CommandError("session_mismatch", "Oturum kimliği aktif oturumla eşleşmiyor.")
        chair_request_id = _text(chair_request_id, "chair_request_id")
        if not isinstance(text, str):
            raise CommandError("invalid_params", "text metin olmalı.")
        if prompt_digest is not None:
            prompt_digest = _text(prompt_digest, "prompt_digest")
        if _allow_replay:
            result = self._repeat_delivery("chair", chair_request_id, text, prompt_digest, model, reasoning_effort)
            if result is not None:
                return result
        engine = self._active_engine()
        try:
            accepted = engine.submit_chair_plan(chair_request_id, text, prompt_digest=prompt_digest,
                                                model=model, reasoning_effort=reasoning_effort)
        except ChairSubmissionError as exc:
            raise CommandError(exc.code, str(exc)) from None
        if not accepted:
            raise CommandError("invalid_state", "Harici başkan planı kabul edilmedi.")
        result = {"session_id": self.session_id, "chair_request_id": chair_request_id, "accepted": True}
        self._remember_delivery("chair", chair_request_id, text, prompt_digest, model, reasoning_effort, result,
                                engine.chair["kind"])
        return result

    @_serialized
    def submit_participant_response(self, session_id=None, participant_request_id=None, text=None,
                                    prompt_digest=None, model=None, reasoning_effort=None, *, _allow_replay=True):
        self._get_engine()
        session_id = _text(session_id, "session_id")
        if session_id != self.session_id:
            raise CommandError("session_mismatch", "Oturum kimliği aktif oturumla eşleşmiyor.")
        participant_request_id = _text(participant_request_id, "participant_request_id")
        if prompt_digest is not None:
            prompt_digest = _text(prompt_digest, "prompt_digest")
        if _allow_replay:
            result = self._repeat_delivery("participant", participant_request_id, text, prompt_digest, model, reasoning_effort)
            if result is not None:
                return result
        engine = self._active_engine()
        request = engine.controller_snapshot()["pending_participant_request"]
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
        result = {"session_id": self.session_id, "participant_request_id": participant_request_id, "accepted": True}
        self._remember_delivery("participant", participant_request_id, text, prompt_digest, model, reasoning_effort, result,
                                request["kind"])
        return result

    def _remember_delivery(self, role, request_id, text, digest, model, effort, result, kind):
        self._deliveries[(role, request_id)] = ((text, digest, model, effort), deepcopy(result), kind)

    def _repeat_delivery(self, role, request_id, text, digest, model, effort):
        previous = self._deliveries.get((role, request_id))
        if previous is None:
            return None
        if previous[0] != (text, digest, model, effort):
            raise CommandError("invalid_state", "Bu istek daha önce teslim edildi.")
        return deepcopy(previous[1])

    def fail_participant_request(self, participant_request_id, code, message, *, prompt_digest=None, retryable=True,
                                 session_id=None):
        with self._command_lock:
            if session_id is not None and session_id != self.session_id:
                raise CommandError("session_mismatch", "Oturum kimliği aktif oturumla eşleşmiyor.")
            try:
                accepted = self._active_engine().fail_participant_request(
                    participant_request_id, _text(code, "code"), _text(message, "message"),
                    prompt_digest=prompt_digest, retryable=_boolean(retryable, "retryable"))
            except ParticipantSubmissionError as exc:
                raise CommandError(exc.code, str(exc)) from None
            return {"session_id": self.session_id, "accepted": accepted}

    def fail_chair_request(self, chair_request_id, code, message, *, prompt_digest=None, session_id=None):
        with self._command_lock:
            if session_id is not None and session_id != self.session_id:
                raise CommandError("session_mismatch", "Oturum kimliği aktif oturumla eşleşmiyor.")
            try:
                accepted = self._active_engine().fail_chair_request(
                    chair_request_id, _text(code, "code"), _text(message, "message"), prompt_digest=prompt_digest)
            except ChairSubmissionError as exc:
                raise CommandError(exc.code, str(exc)) from None
            return {"session_id": self.session_id, "accepted": accepted}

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
        if self.agent_bridge is not None:
            self.agent_bridge.request_cancel()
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
        if self.agent_bridge is not None:
            self.agent_bridge.cancel()
        if self.worker and self.worker.is_alive():
            if self.engine.is_running or self.engine.session_status in (
                "running", "awaiting_external_chair", "awaiting_external_participant",
            ):
                self.engine.stop()
            self.worker.join()

    def shutdown(self):
        self.close()
        return {"closed": True}
