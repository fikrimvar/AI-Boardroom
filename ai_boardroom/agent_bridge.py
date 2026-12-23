"""AgentBridge: executes kind='cli_agent' engine requests via local subscription CLIs.

Leaves kind='external' requests untouched for connected MCP/CLI hosts.
Never switches model or provider on failure; reports structured errors back to the engine.
"""
from __future__ import annotations

from copy import deepcopy
import inspect
import logging
from pathlib import Path
import queue
import threading
import time

from .agent_catalog import (
    AgentCatalogError,
    discover_agent_catalog,
    find_agent_executable,
    validate_agent_selection,
)
from .agent_transport import (
    AgentCancelled,
    AgentCleanupError,
    AgentTransportError,
    recommended_timeout_for_effort,
    run_agent_turn,
)
from .cli_session import CommandError
from .config import is_custom_cli_agent
from .custom_cli import passive_custom_cli_catalog, resolve_custom_cli_executable, run_custom_cli_turn
from .orchestrator import ChairSubmissionError, ParticipantSubmissionError
from .session_log import sanitize_state_for_export
from .session_service import load_local_agent_sessions, save_local_agent_session


logger = logging.getLogger(__name__)


class AgentBridge:
    """Bridges DiscussionEngine / CliSession cli_agent requests to local CLI adapters.

    Uses a single serialized dispatcher thread so consecutive role requests from the
    engine never race with the prior delivery's thread teardown.
    """

    def __init__(
        self,
        *,
        workspace_dir: str | Path | None = None,
        timeout_seconds: float = 300.0,
        discoverer=discover_agent_catalog,
        executable_finder=find_agent_executable,
        turn_runner=run_agent_turn,
        custom_cli_loader=None,
        custom_cli_runner=run_custom_cli_turn,
        custom_cli_resolver=resolve_custom_cli_executable,
        on_activity=None,
    ):
        self.workspace_dir = Path(workspace_dir) if workspace_dir is not None else Path.cwd()
        self.timeout_seconds = float(timeout_seconds)
        self._discoverer = discoverer
        self._executable_finder = executable_finder
        self._turn_runner = turn_runner
        self._custom_cli_loader = custom_cli_loader
        self._custom_cli_runner = custom_cli_runner
        self._custom_cli_resolver = custom_cli_resolver
        self._on_activity = on_activity
        self._lock = threading.Lock()
        self._cancel_event = threading.Event()
        self._queue: queue.Queue = queue.Queue()
        self._worker_thread: threading.Thread | None = None
        self._in_flight = False
        self._cleanup_blocked = False
        self._catalog_cache: dict[str, dict] = {}
        self._last_report_error: str | None = None

    def _custom_profiles(self) -> dict[str, dict]:
        if callable(self._custom_cli_loader):
            loaded = self._custom_cli_loader()
            return loaded if isinstance(loaded, dict) else {}
        return {}

    def clear_catalog_cache(self) -> None:
        with self._lock:
            self._catalog_cache.clear()

    def discover_catalog(self, agent: str, *, refresh: bool = True, cancel_event: threading.Event | None = None) -> dict:
        """Run CLI catalog discovery while enforcing cleanup-block propagation."""
        with self._lock:
            if self._cleanup_blocked:
                raise AgentCleanupError()
            if not refresh and agent in self._catalog_cache:
                return deepcopy(self._catalog_cache[agent])
        if is_custom_cli_agent(agent):
            profiles = self._custom_profiles()
            profile = profiles.get(agent)
            if not isinstance(profile, dict):
                raise AgentCatalogError("custom_cli_missing", f"Kayıtlı özel CLI ajanı bulunamadı: {agent}")
            info = passive_custom_cli_catalog(profile, executable_resolver=self._custom_cli_resolver)
            with self._lock:
                self._catalog_cache[agent] = info
            return deepcopy(info)
        executable = self._executable_finder(agent)
        try:
            kwargs = {}
            if executable:
                kwargs["executable"] = executable
            try:
                sig = inspect.signature(self._discoverer)
                if "cancel_event" in sig.parameters or any(
                    p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
                ):
                    kwargs["cancel_event"] = cancel_event
            except (TypeError, ValueError):
                pass
            info = self._discoverer(agent, **kwargs)
        except AgentCleanupError:
            with self._lock:
                self._cleanup_blocked = True
            raise
        with self._lock:
            self._catalog_cache[agent] = info
        return deepcopy(info)

    def _emit_activity(self, event_kind: str, **details) -> None:
        if callable(self._on_activity):
            try:
                self._on_activity({"event": event_kind, **details})
            except Exception:
                pass

    def is_busy(self) -> bool:
        with self._lock:
            return bool(self._in_flight or not self._queue.empty()
                        or (self._worker_thread and self._worker_thread.is_alive()))

    def is_cleanup_blocked(self) -> bool:
        with self._lock:
            return bool(self._cleanup_blocked)

    def request_cancel(self) -> None:
        """Signal immediate non-blocking cancellation of any in-flight CLI subprocess."""
        self._cancel_event.set()
        while True:
            try:
                self._queue.get_nowait()
                self._queue.task_done()
            except queue.Empty:
                break

    def cancel(self, *, join_timeout: float = 10.0) -> bool:
        self.request_cancel()
        with self._lock:
            thread = self._worker_thread
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=join_timeout)
            if thread.is_alive():
                with self._lock:
                    self._cleanup_blocked = True
                logger.warning("AgentBridge worker thread did not exit within %.1fs; blocking further runs.", join_timeout)
                return False
        return not self.is_cleanup_blocked()

    def reset(self) -> None:
        self.cancel()
        with self._lock:
            self._cancel_event.clear()

    def _get_catalog(self, agent: str, executable: str | None, cancel_event: threading.Event | None) -> dict:
        with self._lock:
            cached = self._catalog_cache.get(agent)
        if cached is not None:
            return cached
        kwargs = {}
        if executable:
            kwargs["executable"] = executable
        try:
            sig = inspect.signature(self._discoverer)
            if "cancel_event" in sig.parameters or any(
                p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
            ):
                kwargs["cancel_event"] = cancel_event
        except (TypeError, ValueError):
            pass
        info = self._discoverer(agent, **kwargs)
        with self._lock:
            self._catalog_cache[agent] = info
        return info

    def handle_participant_request(self, engine, request: dict, *, controller=None) -> bool:
        """Dispatch a cli_agent participant request asynchronously. Returns True if handled."""
        if not isinstance(request, dict) or request.get("kind") != "cli_agent":
            return False
        return self._dispatch(engine, request, is_chair=False, controller=controller)

    def handle_chair_request(self, engine, request: dict, *, controller=None) -> bool:
        """Dispatch a cli_agent chair request asynchronously. Returns True if handled."""
        if not isinstance(request, dict) or request.get("kind") != "cli_agent":
            return False
        return self._dispatch(engine, request, is_chair=True, controller=controller)

    def _dispatch(self, engine, request: dict, *, is_chair: bool, controller=None) -> bool:
        payload = deepcopy(request)
        with self._lock:
            if self._cleanup_blocked:
                self._report_failure(
                    engine, payload, is_chair=is_chair, controller=controller,
                    code="cleanup_failed",
                    message="Önceki ajan süreç ağacı sonlandırılamadığı için yeni çağrı engellendi.",
                    retryable=False,
                )
                return True
            self._cancel_event.clear()
            self._queue.put((engine, payload, is_chair, controller))
            if self._worker_thread is None or not self._worker_thread.is_alive():
                thread = threading.Thread(
                    target=self._worker_loop,
                    name="boardroom-agent-bridge",
                    daemon=True,
                )
                self._worker_thread = thread
                thread.start()
            return True

    def _worker_loop(self) -> None:
        while True:
            try:
                engine, payload, is_chair, controller = self._queue.get_nowait()
            except queue.Empty:
                with self._lock:
                    if self._queue.empty():
                        if self._worker_thread is threading.current_thread():
                            self._worker_thread = None
                        self._in_flight = False
                        return
                continue
            with self._lock:
                self._in_flight = True
            try:
                if self._cleanup_blocked:
                    self._report_failure(
                        engine, payload, is_chair=is_chair, controller=controller,
                        code="cleanup_failed",
                        message="Önceki ajan süreç ağacı sonlandırılamadığı için yeni çağrı engellendi.",
                        retryable=False,
                    )
                else:
                    self._execute_request(engine, payload, is_chair, controller)
            finally:
                with self._lock:
                    self._in_flight = False
                self._queue.task_done()

    def _combined_cancel_event(self, engine) -> tuple[threading.Event, threading.Thread | None, threading.Event]:
        merged = threading.Event()
        done = threading.Event()
        engine_stop = getattr(engine, "_stop_event", None)

        def watch():
            while not done.is_set():
                if self._cancel_event.is_set() or (engine_stop is not None and engine_stop.is_set()):
                    merged.set()
                    return
                done.wait(0.05)

        watcher = threading.Thread(target=watch, daemon=True)
        watcher.start()
        return merged, watcher, done

    def _execute_request(self, engine, request: dict, is_chair: bool, controller=None) -> None:
        agent = request["agent"]
        provider_tag = agent if is_custom_cli_agent(agent) else f"cli:{agent}"
        model = request.get("declared_model")
        effort = request.get("declared_reasoning_effort")
        role_ref = request["role_session_ref"]
        speaker = "Başkan" if is_chair else request.get("speaker", role_ref)
        purpose = "summary" if is_chair else f"Tur {request.get('round', '?')} / {speaker}"
        session_path = getattr(engine, "session_path", None)

        merged_cancel, watcher, watch_done = self._combined_cancel_event(engine)
        started = time.monotonic()
        effective_timeout = recommended_timeout_for_effort(effort, self.timeout_seconds)
        self._emit_activity(
            "attempt",
            provider=provider_tag,
            model=f"{model} ({effort})",
            purpose=purpose,
            role_name=None if is_chair else speaker,
            attempt=1,
            attempt_limit=1,
            candidate_index=1,
            candidate_count=1,
            timeout_seconds=effective_timeout,
        )
        try:
            if is_custom_cli_agent(agent):
                profiles = self._custom_profiles()
                profile = profiles.get(agent)
                if not isinstance(profile, dict):
                    raise AgentCatalogError("custom_cli_missing", f"Kayıtlı özel CLI ajanı bulunamadı: {agent}")
                executable = self._custom_cli_resolver(profile.get("command") or "")
                if not executable:
                    raise AgentCatalogError("cli_not_found", f"{profile.get('name', agent)} komutu bulunamadı.")
                catalog = passive_custom_cli_catalog(profile, executable_resolver=self._custom_cli_resolver)
                validate_agent_selection(agent, model, effort, catalog=catalog)
                pinned_cli = (getattr(engine, "custom_cli_agents", None) or {}).get(agent)
                if isinstance(pinned_cli, dict) and pinned_cli.get("verified_digest"):
                    if catalog.get("current_digest") != pinned_cli["verified_digest"]:
                        raise AgentCatalogError(
                            "custom_cli_changed",
                            "Özel CLI profili oturum başlatıldıktan sonra değişti; çağrı engellendi.",
                        )
                result = self._custom_cli_runner(
                    profile,
                    executable,
                    prompt=request["prompt"],
                    system_prompt=None if is_chair else request.get("system_prompt"),
                    model=model,
                    reasoning_effort=effort,
                    timeout_seconds=effective_timeout,
                    cancel_event=merged_cancel,
                )
                session_key = None
            else:
                executable = self._executable_finder(agent)
                if not executable:
                    raise AgentCatalogError("cli_not_found", f"{agent.capitalize()} CLI bulunamadı.")
                catalog = self._get_catalog(agent, executable, merged_cancel)
                info = validate_agent_selection(agent, model, effort, catalog=catalog)

                saved_session_id = None
                session_key = "thread_id" if agent == "codex" else "conversation_id"
                if session_path is not None:
                    local_sessions = load_local_agent_sessions(session_path)
                    role_entry = local_sessions.get(role_ref)
                    if isinstance(role_entry, dict):
                        candidate_id = role_entry.get(session_key)
                        if isinstance(candidate_id, str) and candidate_id.strip():
                            saved_session_id = candidate_id.strip()

                result = self._turn_runner(
                    agent,
                    executable,
                    prompt=request["prompt"],
                    system_prompt=None if is_chair else request.get("system_prompt"),
                    model=model,
                    reasoning_effort=effort,
                    cwd=self.workspace_dir,
                    session_id=saved_session_id,
                    timeout_seconds=effective_timeout,
                    cancel_event=merged_cancel,
                    readonly_verified=bool(info.get("readonly_supported")),
                    use_sandbox_flag=bool(info.get("use_sandbox_flag")),
                )

            if merged_cancel.is_set() or engine.is_stopping():
                return

            returned_id = result.get("session_id")
            if isinstance(returned_id, str) and returned_id.strip():
                result = {
                    **result,
                    "text": sanitize_state_for_export(result["text"], secrets=(returned_id.strip(),)),
                }

            # Deliver to engine FIRST; persist raw CLI session ID ONLY after acceptance.
            self._deliver_success(engine, request, result, is_chair=is_chair, controller=controller)

            if session_path is not None and session_key and isinstance(returned_id, str) and returned_id.strip():
                try:
                    save_local_agent_session(
                        session_path,
                        role_ref,
                        {
                            "agent": agent,
                            "model": model,
                            "reasoning_effort": effort,
                            session_key: returned_id.strip(),
                        },
                    )
                except Exception as save_exc:
                    logger.warning("Local agent session persist failed after delivery (%s).", type(save_exc).__name__)

            self._emit_activity(
                "success",
                provider=provider_tag,
                model=f"{model} ({effort})",
                purpose=purpose,
                elapsed_seconds=round(time.monotonic() - started, 2),
            )
        except AgentCancelled:
            self._emit_activity("stopped", provider=provider_tag, model=f"{model} ({effort})", purpose=purpose)
        except AgentCleanupError as exc:
            with self._lock:
                self._cleanup_blocked = True
            self._emit_activity(
                "failure",
                provider=provider_tag,
                model=f"{model} ({effort})",
                purpose=purpose,
                reason=exc.code,
            )
            self._report_failure(
                engine, request, is_chair=is_chair, controller=controller,
                code=exc.code, message=str(exc), retryable=False,
            )
        except (AgentTransportError, ChairSubmissionError, ParticipantSubmissionError, CommandError) as exc:
            code = getattr(exc, "code", "execution_failed")
            retryable = getattr(exc, "retryable", True)
            self._emit_activity(
                "failure",
                provider=provider_tag,
                model=f"{model} ({effort})",
                purpose=purpose,
                reason=code,
            )
            self._report_failure(
                engine, request, is_chair=is_chair, controller=controller,
                code=code, message=str(exc), retryable=retryable,
            )
        except Exception as exc:
            self._emit_activity(
                "failure",
                provider=provider_tag,
                model=f"{model} ({effort})",
                purpose=purpose,
                reason="execution_failed",
            )
            self._report_failure(
                engine, request, is_chair=is_chair, controller=controller,
                code="execution_failed",
                message=f"Yerel ajan yürütmesi başarısız ({type(exc).__name__}).",
                retryable=True,
            )
        finally:
            watch_done.set()
            if watcher is not None:
                watcher.join(timeout=1.0)

    @staticmethod
    def _deliver_success(engine, request: dict, result: dict, *, is_chair: bool, controller=None) -> None:
        if engine.is_stopping():
            return
        if is_chair:
            if controller is not None:
                controller.submit_chair_plan(
                    controller.session_id,
                    request["chair_request_id"],
                    result["text"],
                    prompt_digest=request["prompt_digest"],
                    model=result.get("model", request.get("declared_model")),
                    reasoning_effort=result.get("reasoning_effort", request.get("declared_reasoning_effort")),
                )
            else:
                engine.submit_chair_plan(
                    request["chair_request_id"],
                    result["text"],
                    prompt_digest=request["prompt_digest"],
                    model=result.get("model", request.get("declared_model")),
                    reasoning_effort=result.get("reasoning_effort", request.get("declared_reasoning_effort")),
                )
            return
        if controller is not None:
            controller.submit_participant_response(
                controller.session_id,
                request["participant_request_id"],
                result["text"],
                prompt_digest=request["prompt_digest"],
                model=result.get("model", request.get("declared_model")),
                reasoning_effort=result.get("reasoning_effort", request.get("declared_reasoning_effort")),
            )
        else:
            engine.submit_participant_response(
                request["participant_request_id"],
                result["text"],
                prompt_digest=request["prompt_digest"],
                model=result.get("model", request.get("declared_model")),
                reasoning_effort=result.get("reasoning_effort", request.get("declared_reasoning_effort")),
            )

    def _report_failure(self, engine, request: dict, *, is_chair: bool, controller=None,
                        code: str, message: str, retryable: bool) -> None:
        if engine.is_stopping():
            return
        try:
            if is_chair:
                if controller is not None:
                    controller.fail_chair_request(
                        request["chair_request_id"], code, message,
                        prompt_digest=request.get("prompt_digest"),
                        session_id=controller.session_id,
                    )
                else:
                    engine.fail_chair_request(
                        request["chair_request_id"], code, message,
                        prompt_digest=request.get("prompt_digest"),
                    )
            else:
                if controller is not None:
                    controller.fail_participant_request(
                        request["participant_request_id"], code, message,
                        prompt_digest=request.get("prompt_digest"),
                        retryable=retryable,
                        session_id=controller.session_id,
                    )
                else:
                    engine.fail_participant_request(
                        request["participant_request_id"], code, message,
                        prompt_digest=request.get("prompt_digest"),
                        retryable=retryable,
                    )
        except Exception as exc:
            self._last_report_error = f"{type(exc).__name__}: {code}"
            logger.warning("AgentBridge failure delivery failed (%s).", type(exc).__name__)
