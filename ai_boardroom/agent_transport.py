"""Subprocess transport for local subscription CLI agents (Codex and Antigravity).

Enforces:
- Stripped external API credentials so only official CLI subscription auth is used.
- Nested MCP recursion guard (AI_BOARDROOM_NO_NESTED_MCP=1 + disabled MCP loading).
- Fail-closed read-only verification before launching any discussion turn.
- Verified process-tree termination (Win32 Job Object on Windows, killpg on POSIX).
"""
from __future__ import annotations

import ctypes
import json
import logging
import os
from pathlib import Path
import re
import signal
import subprocess
import tempfile
import threading
import time
import uuid

from .process_console import DEFAULT_CONSOLE, format_safe_command
from .session_log import sanitize_state_for_export


logger = logging.getLogger(__name__)
NESTED_MCP_ENV = "AI_BOARDROOM_NO_NESTED_MCP"
_SECRET_ENV_RE = re.compile(
    r"(?:API_KEY|API_TOKEN|AUTH_TOKEN|ACCESS_TOKEN|REFRESH_TOKEN|GH_TOKEN|GITHUB_TOKEN|NPM_TOKEN|PYPI_TOKEN|"
    r"SECRET|PASSWORD|PASSWD|PRIVATE_KEY|CREDENTIAL|GOOGLE_APPLICATION_CREDENTIALS|GOOGLE_GENAI_USE_|"
    r"^AWS_|^AZURE_|^OPENAI_|^ANTHROPIC_|^OPENROUTER_|^GEMINI_|^GROQ_)",
    re.I,
)
_DEFAULT_TIMEOUT_SECONDS = 300.0
_EFFORT_TIMEOUT_SECONDS = {
    "low": 240.0,
    "medium": 300.0,
    "high": 420.0,
    "xhigh": 600.0,
    "max": 600.0,
    "ultra": 600.0,
    "persistent": 600.0,
}
_LIVE_ACTIVITY_GRACE_SECONDS = 120.0
_LIVE_ACTIVITY_WINDOW_SECONDS = 60.0
_CLEANUP_WAIT_SECONDS = 5.0


def recommended_timeout_for_effort(
    reasoning_effort: str | None,
    base_timeout: float = _DEFAULT_TIMEOUT_SECONDS,
) -> float:
    """Return an effort-scaled timeout when using the default base timeout.

    Explicit caller-supplied custom timeouts (e.g., short test timeouts or user overrides)
    are preserved unchanged.
    """
    base = max(1.0, float(base_timeout))
    if abs(base - _DEFAULT_TIMEOUT_SECONDS) > 1e-6:
        return base
    key = str(reasoning_effort or "").strip().lower()
    return _EFFORT_TIMEOUT_SECONDS.get(key, base)

ANTIGRAVITY_READONLY_DENY_TOOLS = (
    "command(*)",
    "write_file(*)",
    "execute_url(*)",
    "read_url(*)",
    "mcp(*)",
)


class AgentTransportError(RuntimeError):
    """Structured error from a local subscription CLI transport."""

    def __init__(self, code: str, message: str, *, retryable: bool = True):
        super().__init__(message)
        self.code = code
        self.retryable = retryable


class AgentCancelled(AgentTransportError):
    def __init__(self, message: str = "Ajan çağrısı durduruldu."):
        super().__init__("cancelled", message, retryable=False)


class AgentCleanupError(AgentTransportError):
    def __init__(self, message: str = "Önceki ajan süreç ağacı sonlandırılamadı; yeni çağrı engellendi."):
        super().__init__("cleanup_failed", message, retryable=False)


def sanitized_agent_env(base_env: dict[str, str] | None = None) -> dict[str, str]:
    """Strip API keys/tokens and mark subprocesses to block nested Boardroom MCP."""
    source = os.environ if base_env is None else base_env
    cleaned = {key: value for key, value in source.items() if not _SECRET_ENV_RE.search(key)}
    cleaned[NESTED_MCP_ENV] = "1"
    cleaned.setdefault("PYTHONUTF8", "1")
    return cleaned


_UUID_LOG_RE = re.compile(
    r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b",
    re.I,
)


def _redact_log_detail(text: str, extra_secrets: tuple[str, ...] = ()) -> str:
    cleaned = sanitize_state_for_export(str(text or "")[:400], secrets=extra_secrets)
    return _UUID_LOG_RE.sub("[gizli-oturum-kimligi]", cleaned)


def _valid_uuid(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    try:
        return str(uuid.UUID(value.strip()))
    except (ValueError, TypeError, AttributeError):
        return None


def classify_cli_error(text: str) -> tuple[str, str, bool]:
    lower = (text or "").lower()
    if re.search(r"quota|rate.limit|resource.exhausted|usage.limit|429|credit|kota", lower):
        return "quota_exceeded", "Abonelik kotası veya hız sınırı aşıldı.", False
    if re.search(r"unauth|forbidden|authentication|credential|login|not logged in|401|403|kimlik", lower):
        return "auth_error", "Abonelik CLI oturumu doğrulanamadı; yeniden giriş gerekli.", False
    if re.search(r"readonly|read-only|permission denied|sandbox", lower):
        return "readonly_not_guaranteed", "Salt okunur yürütme sınırı doğrulanamadı.", False
    return "execution_failed", "Abonelik CLI çağrısı tamamlanamadı.", True


class _Win32JobObject:
    """Windows Job Object configured with KILL_ON_JOB_CLOSE for deterministic tree kill."""

    _JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9
    _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000

    def __init__(self):
        self.handle = None
        if os.name != "nt":
            return
        try:
            kernel32 = ctypes.windll.kernel32
            kernel32.CreateJobObjectW.restype = ctypes.c_void_p
            kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p]
            handle = kernel32.CreateJobObjectW(None, None)
            if not handle:
                return
            info = self._extended_limit_info()
            info.BasicLimitInformation.LimitFlags = self._JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            kernel32.SetInformationJobObject.restype = ctypes.c_int
            kernel32.SetInformationJobObject.argtypes = [
                ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32,
            ]
            ok = kernel32.SetInformationJobObject(
                handle,
                self._JOB_OBJECT_EXTENDED_LIMIT_INFORMATION,
                ctypes.byref(info),
                ctypes.sizeof(info),
            )
            if ok:
                self.handle = handle
            else:
                kernel32.CloseHandle(ctypes.c_void_p(handle))
        except Exception:
            self.handle = None

    @staticmethod
    def _extended_limit_info():
        class IO_COUNTERS(ctypes.Structure):
            _fields_ = [(name, ctypes.c_uint64) for name in (
                "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
                "ReadTransferCount", "WriteTransferCount", "OtherTransferCount",
            )]

        class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_int64),
                ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", ctypes.c_uint32),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", ctypes.c_uint32),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", ctypes.c_uint32),
                ("SchedulingClass", ctypes.c_uint32),
            ]

        class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION),
                ("IoInfo", IO_COUNTERS),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        return JOBOBJECT_EXTENDED_LIMIT_INFORMATION()

    def assign(self, proc: subprocess.Popen) -> bool:
        if not self.handle or os.name != "nt":
            return False
        proc_handle = getattr(proc, "_handle", None)
        if not proc_handle:
            return False
        try:
            kernel32 = ctypes.windll.kernel32
            kernel32.AssignProcessToJobObject.restype = ctypes.c_int
            kernel32.AssignProcessToJobObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
            return bool(kernel32.AssignProcessToJobObject(ctypes.c_void_p(self.handle), ctypes.c_void_p(int(proc_handle))))
        except Exception:
            return False

    def terminate(self) -> bool:
        if not self.handle or os.name != "nt":
            return False
        try:
            kernel32 = ctypes.windll.kernel32
            kernel32.TerminateJobObject.restype = ctypes.c_int
            kernel32.TerminateJobObject.argtypes = [ctypes.c_void_p, ctypes.c_uint]
            return bool(kernel32.TerminateJobObject(ctypes.c_void_p(self.handle), 1))
        except Exception:
            return False

    def close(self) -> None:
        handle, self.handle = self.handle, None
        if handle and os.name == "nt":
            try:
                kernel32 = ctypes.windll.kernel32
                kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
                kernel32.CloseHandle(ctypes.c_void_p(handle))
            except Exception:
                pass


def terminate_process_tree(
    proc: subprocess.Popen,
    job: _Win32JobObject | None = None,
    *,
    job_assigned: bool = False,
) -> None:
    """Terminate a process and all descendants, verifying exit or raising AgentCleanupError."""
    if os.name != "nt":
        # Even if the leader exited early, kill the entire session/process group.
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except OSError:
            if proc.poll() is None:
                try:
                    proc.terminate()
                except OSError:
                    pass
        try:
            proc.wait(timeout=_CLEANUP_WAIT_SECONDS)
        except subprocess.TimeoutExpired:
            pass
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            if proc.poll() is None:
                try:
                    proc.kill()
                except OSError:
                    pass
        if proc.poll() is None:
            try:
                proc.wait(timeout=_CLEANUP_WAIT_SECONDS)
            except subprocess.TimeoutExpired:
                pass
        if job is not None:
            job.close()
        if proc.poll() is None:
            raise AgentCleanupError()
        return

    try:
        terminated = bool(job and job_assigned and job.terminate())
        if not terminated:
            try:
                subprocess.run(
                    ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=_CLEANUP_WAIT_SECONDS,
                    check=False,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            except (OSError, subprocess.TimeoutExpired):
                pass
        if proc.poll() is None:
            try:
                proc.terminate()
            except OSError:
                pass
        try:
            proc.wait(timeout=_CLEANUP_WAIT_SECONDS)
        except subprocess.TimeoutExpired:
            try:
                proc.kill()
            except OSError:
                pass
            try:
                proc.wait(timeout=_CLEANUP_WAIT_SECONDS)
            except subprocess.TimeoutExpired:
                pass
    finally:
        if job is not None:
            job.close()
    if proc.poll() is None:
        raise AgentCleanupError()


def run_managed_process(
    args: list[str],
    *,
    prompt_text: str | None = None,
    cwd: str | Path | None = None,
    env: dict[str, str] | None = None,
    timeout_seconds: float = _DEFAULT_TIMEOUT_SECONDS,
    cancel_event: threading.Event | None = None,
) -> tuple[int, str, str]:
    """Run a subprocess in an isolated process tree with strict cancel/timeout cleanup."""
    if cancel_event is not None and cancel_event.is_set():
        raise AgentCancelled()
    popen_kwargs: dict[str, object] = {
        "cwd": str(cwd) if cwd is not None else None,
        "env": sanitized_agent_env() if env is None else env,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
    }
    if os.name == "nt":
        popen_kwargs["creationflags"] = (
            getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            | getattr(subprocess, "CREATE_NO_WINDOW", 0)
        )
    else:
        popen_kwargs["start_new_session"] = True

    safe_cmd = format_safe_command(args)
    started_at = time.monotonic()
    DEFAULT_CONSOLE.record("command", "subprocess", "Alt süreç başlatıldı.", command=safe_cmd)

    job = _Win32JobObject() if os.name == "nt" else None
    stdout_chunks: list[str] = []
    stderr_chunks: list[str] = []
    activity_lock = threading.Lock()
    activity_state = {"last": started_at}

    def _drain(stream, sink):
        try:
            if stream is None:
                return
            for chunk in iter(stream.readline, ""):
                sink.append(chunk)
                with activity_lock:
                    activity_state["last"] = time.monotonic()
        except OSError:
            pass

    temp_stdin = None
    proc = None
    try:
        if prompt_text is not None:
            temp_stdin = tempfile.TemporaryFile(mode="w+b")
            temp_stdin.write(prompt_text.encode("utf-8"))
            temp_stdin.flush()
            temp_stdin.seek(0)
            popen_kwargs["stdin"] = temp_stdin
        else:
            popen_kwargs["stdin"] = subprocess.DEVNULL
        try:
            proc = subprocess.Popen(args, **popen_kwargs)
        except FileNotFoundError as exc:
            raise AgentTransportError("cli_not_found", "Seçilen abonelik CLI yürütülebilir dosyası bulunamadı.", retryable=False) from exc
        except OSError as exc:
            raise AgentTransportError("execution_failed", f"Abonelik CLI başlatılamadı ({type(exc).__name__}).") from exc
        job_assigned = bool(job and job.assign(proc))
        out_reader = threading.Thread(target=_drain, args=(proc.stdout, stdout_chunks), daemon=True)
        err_reader = threading.Thread(target=_drain, args=(proc.stderr, stderr_chunks), daemon=True)
        out_reader.start()
        err_reader.start()
        base_timeout = max(1.0, float(timeout_seconds))
        base_deadline = time.monotonic() + base_timeout
        max_deadline = base_deadline + (_LIVE_ACTIVITY_GRACE_SECONDS if base_timeout >= 60.0 else 0.0)
        while proc.poll() is None:
            if cancel_event is not None and cancel_event.is_set():
                terminate_process_tree(proc, job, job_assigned=job_assigned)
                raise AgentCancelled()
            now_ts = time.monotonic()
            with activity_lock:
                last_act = activity_state["last"]
            timed_out = (now_ts >= max_deadline) or (
                now_ts >= base_deadline and (now_ts - last_act) >= _LIVE_ACTIVITY_WINDOW_SECONDS
            )
            if timed_out:
                terminate_process_tree(proc, job, job_assigned=job_assigned)
                raise AgentTransportError(
                    "timeout",
                    "Abonelik ajanının yanıt süresi doldu. Aynı modelle yeniden deneyebilir veya "
                    "Ayarlar'dan düşünme seviyesini (ör. high → medium) ya da daha hızlı bir modeli seçebilirsiniz.",
                    retryable=True,
                )
            time.sleep(0.05)
        out_reader.join(timeout=2.0)
        err_reader.join(timeout=2.0)
        stdout_text = "".join(stdout_chunks)
        stderr_text = "".join(stderr_chunks)
        elapsed_ms = int((time.monotonic() - started_at) * 1000)
        if proc.returncode == 0:
            DEFAULT_CONSOLE.record(
                "success", "subprocess", "Alt süreç tamamlandı.",
                command=safe_cmd, exit_code=0, duration_ms=elapsed_ms,
            )
        else:
            err_code, err_msg, _ = classify_cli_error(stderr_text)
            DEFAULT_CONSOLE.record(
                "error", "subprocess", f"Alt süreç hata ile çıktı ({err_code}): {err_msg}",
                command=safe_cmd, exit_code=proc.returncode, duration_ms=elapsed_ms,
            )
        return proc.returncode, stdout_text, stderr_text
    except AgentCancelled:
        elapsed_ms = int((time.monotonic() - started_at) * 1000)
        DEFAULT_CONSOLE.record("warning", "subprocess", "Alt süreç kullanıcı/durdurma ile iptal edildi.", command=safe_cmd, duration_ms=elapsed_ms)
        if proc is not None and (proc.poll() is None or os.name != "nt"):
            terminate_process_tree(proc, job, job_assigned=locals().get("job_assigned", False))
        elif job is not None:
            job.close()
        raise
    except BaseException as exc:
        elapsed_ms = int((time.monotonic() - started_at) * 1000)
        DEFAULT_CONSOLE.record("error", "subprocess", f"Alt süreç kesildi ({type(exc).__name__}).", command=safe_cmd, duration_ms=elapsed_ms)
        if proc is not None and (proc.poll() is None or os.name != "nt"):
            terminate_process_tree(proc, job, job_assigned=locals().get("job_assigned", False))
        elif job is not None:
            job.close()
        raise
    finally:
        if job is not None:
            job.close()
        if proc is not None:
            for stream in (proc.stdout, proc.stderr):
                if stream is not None:
                    try:
                        stream.close()
                    except OSError:
                        pass
        if temp_stdin is not None:
            try:
                temp_stdin.close()
            except OSError:
                pass


def build_agent_prompt(prompt: str, system_prompt: str | None = None) -> str:
    if not system_prompt:
        return prompt
    return (
        "Aşağıdaki rol yönergesine ve yalnızca salt okunur inceleme sınırına uyarak yanıt ver.\n\n"
        f"[SİSTEM YÖNERGESİ]\n{system_prompt.strip()}\n\n"
        f"[GÖREV]\n{prompt.strip()}"
    )


def build_codex_args(
    executable: str,
    *,
    model: str,
    reasoning_effort: str,
    output_file: Path,
    cwd: str | Path,
    session_id: str | None = None,
) -> list[str]:
    pin = [
        "--model", model,
        "-c", f"model_reasoning_effort={json.dumps(reasoning_effort)}",
        "-c", 'model_provider="openai"',
        "-c", 'approval_policy="never"',
        "-c", "features.multi_agent=false",
    ]
    if session_id:
        return [
            executable, "exec", "--sandbox", "read-only", "resume",
            "--json", "--skip-git-repo-check", "--ignore-user-config",
            *pin, "-o", str(output_file), session_id, "-",
        ]
    return [
        executable, "exec", "--json", "--sandbox", "read-only",
        "--skip-git-repo-check", "--ignore-user-config", "--no-subagents",
        *pin, "-C", str(cwd), "-o", str(output_file), "-",
    ]


def parse_codex_jsonl(stdout: str, output_file: Path | None = None) -> dict:
    thread_id = None
    messages: list[str] = []
    errors: list[str] = []
    usage = None
    for raw_line in (stdout or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if not isinstance(obj, dict):
            continue
        ev_type = obj.get("type")
        if ev_type == "thread.started":
            cid = _valid_uuid(obj.get("thread_id") or obj.get("session_id"))
            if cid:
                thread_id = cid
        elif ev_type == "item.completed":
            item = obj.get("item")
            if isinstance(item, dict) and item.get("type") == "agent_message":
                text = item.get("text")
                if isinstance(text, str) and text.strip():
                    messages.append(text)
        elif ev_type == "turn.completed":
            if isinstance(obj.get("usage"), dict):
                usage = obj["usage"]
        elif ev_type in ("turn.failed", "error"):
            err = obj.get("error")
            if isinstance(err, dict):
                err = err.get("message") or json.dumps(err, ensure_ascii=False)
            elif err is None:
                err = obj.get("message")
            if err:
                errors.append(str(err))
    response = messages[-1] if messages else None
    if (not response or not response.strip()) and output_file is not None and output_file.is_file():
        file_text = output_file.read_text(encoding="utf-8", errors="replace").strip()
        if file_text:
            response = file_text
    return {"session_id": thread_id, "text": response, "errors": errors, "usage": usage}


def antigravity_readonly_settings() -> dict:
    """Explicit fail-closed settings.json schema denying shell, write, URL, and MCP tools."""
    return {
        "agentMode": "plan",
        "permissions": {
            "deny": list(ANTIGRAVITY_READONLY_DENY_TOOLS),
        },
    }


def build_antigravity_args(
    executable: str,
    *,
    model: str,
    reasoning_effort: str,
    settings_file: Path,
    session_id: str | None = None,
    use_sandbox_flag: bool = True,
) -> list[str]:
    if not use_sandbox_flag:
        raise AgentTransportError(
            "readonly_not_guaranteed",
            "Antigravity CLI salt okunur çalışması için --sandbox bayrağı zorunludur.",
            retryable=False,
        )
    args = [
        executable,
        "--input-format", "stream-json",
        "--output-format", "stream-json",
        "--mode", "plan",
        "--model", model,
        "--effort", reasoning_effort,
        "--settings", str(settings_file),
        "--sandbox",
    ]
    if session_id:
        args.extend(["--conversation", session_id])
    return args


def build_antigravity_stream_input(prompt: str) -> str:
    """Encode a single user turn as an NDJSON line for `agy --input-format stream-json`."""
    return json.dumps({"event": "user", "message": {"content": prompt}}, ensure_ascii=False) + "\n"


def parse_antigravity_json(stdout: str) -> dict:
    """Parse Antigravity CLI --output-format json or stream-json NDJSON output."""
    raw = (stdout or "").strip()
    if not raw:
        return {"session_id": None, "text": None, "errors": ["Boş çıktı"], "usage": None}
    objects: list[dict] = []
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            objects.append(parsed)
        elif isinstance(parsed, list):
            objects.extend(item for item in parsed if isinstance(item, dict))
    except ValueError:
        for line in raw.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            if isinstance(obj, dict):
                objects.append(obj)
    if not objects:
        return {"session_id": None, "text": None, "errors": ["JSON yanıt ayrıştırılamadı"], "usage": None}

    conversation_id = None
    messages: list[str] = []
    delta_chunks: list[str] = []
    errors: list[str] = []
    usage = None
    saw_stream_event = False
    saw_result_event = False
    saw_result_success = False

    def _extract_conv_id(mapping: dict) -> str | None:
        for key in ("conversation_id", "conversationId", "session_id", "sessionId", "thread_id"):
            val = mapping.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
        return None

    for obj in objects:
        cid = _extract_conv_id(obj)
        if cid:
            conversation_id = cid

        ev_name = obj.get("event")
        if ev_name in ("init", "step_update", "result"):
            saw_stream_event = True

        # Unwrap stream-json event envelopes (`result`, `step_update`, `init`).
        result_payload = obj.get("result") if isinstance(obj.get("result"), dict) else None
        step_payload = obj.get("step_update") if isinstance(obj.get("step_update"), dict) else None
        if step_payload:
            step_cid = _extract_conv_id(step_payload)
            if step_cid:
                conversation_id = step_cid
            if step_payload.get("step_type") == "agent_response" and isinstance(step_payload.get("text_delta"), str):
                delta_chunks.append(step_payload["text_delta"])

        target = result_payload if result_payload is not None else obj
        target_cid = _extract_conv_id(target)
        if target_cid:
            conversation_id = target_cid

        status_val = str(target.get("status") or "").upper()
        is_err_obj = bool(target.get("is_error") or target.get("error") or status_val == "ERROR")
        if is_err_obj:
            err = target.get("error")
            if isinstance(err, dict):
                errors.append(str(err.get("message") or err))
            elif err:
                errors.append(str(err))
            else:
                errors.append("Antigravity CLI hata döndürdü.")

        if result_payload is not None:
            saw_result_event = True
            if not is_err_obj and status_val in ("", "SUCCESS", "OK"):
                saw_result_success = True
                for key in ("response", "text", "output", "content"):
                    val = result_payload.get(key)
                    if isinstance(val, str) and val.strip():
                        messages.append(val)
                        break
        elif not saw_stream_event:
            for key in ("result", "response", "text", "output", "content"):
                val = obj.get(key)
                if isinstance(val, str) and val.strip():
                    messages.append(val)
                    break
                if isinstance(val, dict):
                    for inner_key in ("response", "text", "output", "content"):
                        inner = val.get(inner_key)
                        if isinstance(inner, str) and inner.strip():
                            messages.append(inner)
                            break
                    if messages:
                        break

        if isinstance(target.get("usage"), dict):
            usage = target["usage"]

    if saw_stream_event:
        if not saw_result_event:
            errors.append("Antigravity akışı tamamlanmadan kesildi (result olayı eksik).")
            final_text = None
        elif not saw_result_success:
            final_text = None
        else:
            final_text = messages[-1] if messages else ("".join(delta_chunks) if delta_chunks else None)
    else:
        final_text = messages[-1] if messages else None
    if isinstance(final_text, str) and not final_text.strip():
        final_text = None
    return {
        "session_id": conversation_id,
        "text": final_text,
        "errors": errors,
        "usage": usage,
    }


def run_codex_turn(
    executable: str,
    *,
    prompt: str,
    system_prompt: str | None = None,
    model: str,
    reasoning_effort: str,
    cwd: str | Path,
    session_id: str | None = None,
    timeout_seconds: float = _DEFAULT_TIMEOUT_SECONDS,
    cancel_event: threading.Event | None = None,
    process_runner=run_managed_process,
) -> dict:
    combined = build_agent_prompt(prompt, system_prompt)
    with tempfile.TemporaryDirectory(prefix="boardroom-codex-") as tmp:
        output_file = Path(tmp) / "last_message.txt"
        args = build_codex_args(
            executable,
            model=model,
            reasoning_effort=reasoning_effort,
            output_file=output_file,
            cwd=cwd,
            session_id=session_id,
        )
        code, stdout, stderr = process_runner(
            args,
            prompt_text=combined,
            cwd=cwd,
            env=sanitized_agent_env(),
            timeout_seconds=timeout_seconds,
            cancel_event=cancel_event,
        )
        parsed = parse_codex_jsonl(stdout, output_file)
    if code != 0 or parsed["errors"] or not parsed["text"]:
        detail = " ".join(parsed["errors"]) + " " + (stderr or "")
        extra = tuple(s for s in (session_id, parsed.get("session_id")) if s)
        logger.warning("Codex CLI turn failed (code=%s): %s", code, _redact_log_detail(detail, extra))
        err_code, err_msg, retryable = classify_cli_error(detail)
        raise AgentTransportError(err_code, err_msg, retryable=retryable)
    effective_id = parsed["session_id"] or session_id
    if session_id and parsed["session_id"] and parsed["session_id"] != session_id:
        raise AgentTransportError("session_mismatch", "Codex oturum kimliği önceki turla uyuşmadı.", retryable=False)
    return {
        "text": parsed["text"],
        "session_id": effective_id,
        "session_key": "thread_id",
        "model": model,
        "reasoning_effort": reasoning_effort,
        "usage": sanitize_state_for_export(parsed["usage"]) if parsed["usage"] else None,
    }


def run_antigravity_turn(
    executable: str,
    *,
    prompt: str,
    system_prompt: str | None = None,
    model: str,
    reasoning_effort: str,
    cwd: str | Path,
    session_id: str | None = None,
    timeout_seconds: float = _DEFAULT_TIMEOUT_SECONDS,
    cancel_event: threading.Event | None = None,
    readonly_verified: bool = False,
    use_sandbox_flag: bool = False,
    process_runner=run_managed_process,
) -> dict:
    if not readonly_verified or not use_sandbox_flag:
        raise AgentTransportError(
            "readonly_not_guaranteed",
            "Antigravity CLI salt okunur plan kipi ve --sandbox sınırı doğrulanmadan çalıştırılamaz.",
            retryable=False,
        )
    combined = build_agent_prompt(prompt, system_prompt)
    with tempfile.TemporaryDirectory(prefix="boardroom-agy-") as tmp:
        settings_file = Path(tmp) / "readonly_settings.json"
        settings_file.write_text(
            json.dumps(antigravity_readonly_settings(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        args = build_antigravity_args(
            executable,
            model=model,
            reasoning_effort=reasoning_effort,
            settings_file=settings_file,
            session_id=session_id,
            use_sandbox_flag=True,
        )
        code, stdout, stderr = process_runner(
            args,
            prompt_text=build_antigravity_stream_input(combined),
            cwd=cwd,
            env=sanitized_agent_env(),
            timeout_seconds=timeout_seconds,
            cancel_event=cancel_event,
        )
        parsed = parse_antigravity_json(stdout)
    if code != 0 or parsed["errors"] or not parsed["text"]:
        detail = " ".join(parsed["errors"]) + " " + (stderr or "")
        extra = tuple(s for s in (session_id, parsed.get("session_id")) if s)
        logger.warning("Antigravity CLI turn failed (code=%s): %s", code, _redact_log_detail(detail, extra))
        err_code, err_msg, retryable = classify_cli_error(detail)
        raise AgentTransportError(err_code, err_msg, retryable=retryable)
    effective_id = parsed["session_id"] or session_id
    if session_id and parsed["session_id"] and parsed["session_id"] != session_id:
        raise AgentTransportError("session_mismatch", "Antigravity oturum kimliği önceki turla uyuşmadı.", retryable=False)
    return {
        "text": parsed["text"],
        "session_id": effective_id,
        "session_key": "conversation_id",
        "model": model,
        "reasoning_effort": reasoning_effort,
        "usage": sanitize_state_for_export(parsed["usage"]) if parsed["usage"] else None,
    }


def run_agent_turn(
    agent: str,
    executable: str,
    *,
    prompt: str,
    system_prompt: str | None = None,
    model: str,
    reasoning_effort: str,
    cwd: str | Path,
    session_id: str | None = None,
    timeout_seconds: float = _DEFAULT_TIMEOUT_SECONDS,
    cancel_event: threading.Event | None = None,
    readonly_verified: bool = False,
    use_sandbox_flag: bool = False,
    process_runner=run_managed_process,
) -> dict:
    if agent == "codex":
        return run_codex_turn(
            executable,
            prompt=prompt,
            system_prompt=system_prompt,
            model=model,
            reasoning_effort=reasoning_effort,
            cwd=cwd,
            session_id=session_id,
            timeout_seconds=timeout_seconds,
            cancel_event=cancel_event,
            process_runner=process_runner,
        )
    if agent == "antigravity":
        return run_antigravity_turn(
            executable,
            prompt=prompt,
            system_prompt=system_prompt,
            model=model,
            reasoning_effort=reasoning_effort,
            cwd=cwd,
            session_id=session_id,
            timeout_seconds=timeout_seconds,
            cancel_event=cancel_event,
            readonly_verified=readonly_verified,
            use_sandbox_flag=use_sandbox_flag,
            process_runner=process_runner,
        )
    raise AgentTransportError("invalid_agent", "Desteklenmeyen abonelik ajanı.", retryable=False)
