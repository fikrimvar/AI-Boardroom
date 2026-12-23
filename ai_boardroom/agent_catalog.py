"""Live model, reasoning-effort, auth, and read-only capability discovery for CLI agents.

Never guesses model lists; queries official local CLI metadata (`codex app-server`, `agy models`).
Fail-closed whenever read-only execution cannot be verified.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import queue
import re
import shutil
import subprocess
import threading
import time

from .agent_transport import (
    AgentCancelled,
    AgentCleanupError,
    AgentTransportError,
    classify_cli_error,
    run_managed_process,
    sanitized_agent_env,
    terminate_process_tree,
    _Win32JobObject,
)
from .config import is_custom_cli_agent
from .custom_cli import passive_custom_cli_catalog, resolve_custom_cli_executable


SUPPORTED_CLI_AGENTS = ("codex", "antigravity")


class AgentCatalogError(AgentTransportError):
    def __init__(self, code: str, message: str):
        super().__init__(code, message, retryable=False)


def find_agent_executable(agent: str, *, custom_cli_profiles: dict | None = None) -> str | None:
    if agent == "codex":
        found = shutil.which("codex.exe") or shutil.which("codex.cmd") or shutil.which("codex")
        if not found and os.environ.get("APPDATA"):
            candidate = Path(os.environ["APPDATA"]) / "npm" / "codex.cmd"
            if candidate.is_file():
                found = str(candidate)
        return found
    if agent == "antigravity":
        found = shutil.which("agy.exe") or shutil.which("agy.cmd") or shutil.which("agy")
        if not found and os.environ.get("LOCALAPPDATA"):
            candidate = Path(os.environ["LOCALAPPDATA"]) / "agy" / "bin" / "agy.exe"
            if candidate.is_file():
                found = str(candidate)
        return found
    if is_custom_cli_agent(agent) and isinstance(custom_cli_profiles, dict):
        profile = custom_cli_profiles.get(agent)
        if isinstance(profile, dict):
            return resolve_custom_cli_executable(profile.get("command") or "")
    return None


def _run_probe(executable: str, *args: str, timeout: float = 30.0, cancel_event: threading.Event | None = None) -> str:
    code, stdout, stderr = run_managed_process(
        [executable, *args],
        prompt_text=None,
        env=sanitized_agent_env(),
        timeout_seconds=timeout,
        cancel_event=cancel_event,
    )
    combined = (stdout or "") + "\n" + (stderr or "")
    if code != 0:
        err_code, err_msg, _ = classify_cli_error(combined)
        raise AgentCatalogError(err_code, err_msg)
    return combined


def parse_codex_models(entries: list[dict]) -> list[dict]:
    result = []
    for item in entries:
        if not isinstance(item, dict) or item.get("hidden"):
            continue
        if "text" not in (item.get("inputModalities") or ["text"]):
            continue
        model = item.get("model")
        if not isinstance(model, str) or not re.fullmatch(r"[A-Za-z0-9_.:/+-]+", model):
            continue
        for entry in item.get("supportedReasoningEfforts") or []:
            effort = entry.get("reasoningEffort") if isinstance(entry, dict) else None
            if isinstance(effort, str) and re.fullmatch(r"[A-Za-z0-9_-]+", effort):
                result.append({
                    "model": model,
                    "effort": effort,
                    "label": f"{item.get('displayName') or model} ({effort})",
                })
    if not result:
        raise AgentCatalogError("catalog_empty", "Codex kataloğunda doğrulanmış model/düşünme çifti bulunamadı.")
    return result


def parse_agy_models(models_text: str, help_text: str) -> list[dict]:
    effort_help = re.search(r"^\s*--effort[^\r\n]*\(([\w|-]+)\)", help_text or "", re.M)
    if not effort_help or "--model" not in (help_text or ""):
        raise AgentCatalogError("catalog_invalid", "Antigravity CLI model/düşünme bayrakları doğrulanamadı.")
    allowed = set(effort_help.group(1).lower().split("|"))
    result = []
    for row in (models_text or "").splitlines():
        match = re.fullmatch(r"\s*([A-Za-z0-9_.:/+-]+)\s+(.+?)\s*\((\w+)\)\s*", row)
        if not match:
            continue
        model, title, level = match.groups()
        effort = level.lower()
        if effort in allowed and model.lower().endswith("-" + effort):
            result.append({"model": model, "effort": effort, "label": f"{title} ({level})"})
    if not result:
        raise AgentCatalogError("catalog_empty", "Antigravity kataloğunda doğrulanmış model/düşünme çifti bulunamadı.")
    return result


def check_codex_readonly_support(exec_help: str, resume_help: str) -> tuple[bool, str]:
    exec_text = exec_help or ""
    resume_text = resume_help or ""
    required_exec = ("--sandbox", "read-only", "--ignore-user-config", "--model", "--config")
    missing_exec = [flag for flag in required_exec if flag not in exec_text]
    required_resume = ("--ignore-user-config", "--model", "--config")
    missing_resume = [flag for flag in required_resume if flag not in resume_text]
    if missing_exec or missing_resume:
        return False, "Codex CLI salt okunur sandbox veya yapılandırma izolasyon bayraklarını desteklemiyor."
    return True, "Codex --sandbox read-only + --ignore-user-config doğrulandı."


def check_antigravity_readonly_support(help_text: str) -> tuple[bool, str, bool]:
    """Verify Antigravity CLI supports fail-closed plan mode + sandbox + settings deny boundary.

    Returns (readonly_supported, reason, use_sandbox_flag).
    """
    text = help_text or ""
    required = (
        "--input-format", "--output-format", "--mode", "--settings", "--sandbox",
        "--model", "--effort", "--conversation",
    )
    missing = [flag for flag in required if flag not in text]
    if missing:
        return False, "Antigravity CLI gerekli salt okunur ve sandbox bayraklarını desteklemiyor.", False
    if "stream-json" not in text:
        return False, "Antigravity CLI stream-json başsız giriş/çıkış protokolünü desteklemiyor.", False
    mode_line = re.search(r"^\s*--mode[^\r\n]*\(([^)]+)\)", text, re.M)
    if not mode_line or "plan" not in mode_line.group(1).lower():
        return False, "Antigravity CLI plan (salt okunur) kipi doğrulanamadı.", False
    return (
        True,
        "Antigravity --mode plan + --sandbox + --settings araç reddi + stream-json doğrulandı.",
        True,
    )


def _fetch_codex_app_server_models(executable: str, timeout: float = 30.0) -> list[dict]:
    popen_kwargs: dict[str, object] = {
        "stdin": subprocess.PIPE,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.DEVNULL,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "env": sanitized_agent_env(),
    }
    if os.name == "nt":
        popen_kwargs["creationflags"] = (
            getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            | getattr(subprocess, "CREATE_NO_WINDOW", 0)
        )
    else:
        popen_kwargs["start_new_session"] = True

    job = _Win32JobObject() if os.name == "nt" else None
    try:
        process = subprocess.Popen([executable, "app-server", "-c", 'model_provider="openai"'], **popen_kwargs)
    except OSError as exc:
        if job is not None:
            job.close()
        raise AgentCatalogError("cli_not_found", "Codex model keşif süreci başlatılamadı.") from exc
    if job is not None:
        job.assign(process)

    responses: queue.Queue = queue.Queue()

    def read_output():
        for line in process.stdout:
            try:
                responses.put(json.loads(line))
            except ValueError:
                continue
        responses.put(None)

    reader = threading.Thread(target=read_output, daemon=True)
    reader.start()

    def send(message):
        process.stdin.write(json.dumps(message) + "\n")
        process.stdin.flush()

    deadline = time.monotonic() + timeout

    def request(request_id, method, params):
        send({"id": request_id, "method": method, "params": params})
        while time.monotonic() < deadline:
            try:
                message = responses.get(timeout=max(0.0, deadline - time.monotonic()))
            except queue.Empty:
                break
            if message is None:
                break
            if not isinstance(message, dict) or message.get("id") != request_id:
                continue
            if "error" in message:
                err_code, err_msg, _ = classify_cli_error(json.dumps(message["error"]))
                raise AgentCatalogError(err_code, err_msg)
            if not isinstance(message.get("result"), dict):
                raise AgentCatalogError("catalog_invalid", "Codex model keşif yanıtı geçersiz.")
            return message["result"]
        raise AgentCatalogError("timeout", "Codex model keşif yanıtı zaman aşımına uğradı.")

    try:
        request(1, "initialize", {"clientInfo": {"name": "ai-boardroom", "version": "2.2.0"}})
        send({"method": "initialized"})
        entries, cursor, seen_cursors, request_id = [], None, set(), 2
        while True:
            params = {"limit": 100, "includeHidden": False}
            if cursor is not None:
                params["cursor"] = cursor
            result = request(request_id, "model/list", params)
            if not isinstance(result.get("data"), list):
                raise AgentCatalogError("catalog_invalid", "Codex model listesi yanıtı geçersiz.")
            entries.extend(result["data"])
            cursor = result.get("nextCursor")
            if not cursor:
                return entries
            if not isinstance(cursor, str) or cursor in seen_cursors:
                raise AgentCatalogError("catalog_invalid", "Codex model listesi sayfalaması geçersiz.")
            seen_cursors.add(cursor)
            request_id += 1
    except (OSError, ValueError) as exc:
        if isinstance(exc, AgentCatalogError):
            raise
        raise AgentCatalogError("execution_failed", "Codex model keşif bağlantısı kesildi.") from exc
    finally:
        try:
            process.stdin.close()
        except OSError:
            pass
        try:
            process.wait(timeout=3.0)
        except subprocess.TimeoutExpired:
            terminate_process_tree(process, job)
        else:
            if job is not None:
                job.close()
        reader.join(timeout=1.0)
        if process.stdout is not None:
            try:
                process.stdout.close()
            except OSError:
                pass


def discover_agent_catalog(
    agent: str,
    *,
    executable: str | None = None,
    command_runner=_run_probe,
    codex_loader=_fetch_codex_app_server_models,
    cancel_event: threading.Event | None = None,
    custom_cli_profiles: dict | None = None,
) -> dict:
    """Discover live CLI availability, auth, read-only boundary, and model/effort options."""
    if is_custom_cli_agent(agent):
        profiles = custom_cli_profiles if isinstance(custom_cli_profiles, dict) else {}
        profile = profiles.get(agent)
        if not isinstance(profile, dict):
            raise AgentCatalogError("custom_cli_missing", f"Kayıtlı özel CLI ajanı bulunamadı: {agent}")
        return passive_custom_cli_catalog(profile)
    if agent not in SUPPORTED_CLI_AGENTS:
        raise AgentCatalogError("invalid_agent", "Desteklenmeyen abonelik ajanı.")
    if cancel_event is not None and cancel_event.is_set():
        raise AgentCancelled()
    exe = executable or find_agent_executable(agent)
    if not exe:
        return {
            "agent": agent,
            "available": False,
            "authenticated": False,
            "readonly_supported": False,
            "readonly_reason": f"{agent.capitalize()} CLI bu bilgisayarda bulunamadı.",
            "use_sandbox_flag": False,
            "options": [],
            "error": f"{agent.capitalize()} CLI bulunamadı.",
        }

    def run_cmd(*args: str) -> str:
        if cancel_event is not None and cancel_event.is_set():
            raise AgentCancelled()
        if command_runner is _run_probe:
            return command_runner(exe, *args, cancel_event=cancel_event)
        return command_runner(exe, *args)

    try:
        if agent == "codex":
            login_out = run_cmd("login", "status")
            if "logged in using chatgpt" not in login_out.lower():
                return {
                    "agent": agent,
                    "available": True,
                    "authenticated": False,
                    "readonly_supported": False,
                    "readonly_reason": "Codex için etkin ChatGPT abonelik oturumu gerekli.",
                    "use_sandbox_flag": False,
                    "options": [],
                    "error": "Codex için etkin ChatGPT abonelik oturumu gerekli.",
                }
            exec_help = run_cmd("exec", "--help")
            resume_help = run_cmd("exec", "resume", "--help")
            ro_ok, ro_reason = check_codex_readonly_support(exec_help, resume_help)
            if cancel_event is not None and cancel_event.is_set():
                raise AgentCancelled()
            options = parse_codex_models(codex_loader(exe))
            return {
                "agent": agent,
                "available": True,
                "authenticated": True,
                "readonly_supported": ro_ok,
                "readonly_reason": ro_reason,
                "use_sandbox_flag": False,
                "options": options,
                "error": None if ro_ok else ro_reason,
            }
        help_text = run_cmd("--help")
        ro_ok, ro_reason, use_sandbox = check_antigravity_readonly_support(help_text)
        models_text = run_cmd("models")
        options = parse_agy_models(models_text, help_text)
        return {
            "agent": agent,
            "available": True,
            "authenticated": True,
            "readonly_supported": ro_ok,
            "readonly_reason": ro_reason,
            "use_sandbox_flag": use_sandbox,
            "options": options,
            "error": None if ro_ok else ro_reason,
        }
    except (AgentCleanupError, AgentCancelled):
        raise
    except AgentTransportError as exc:
        return {
            "agent": agent,
            "available": True,
            "authenticated": exc.code != "auth_error",
            "readonly_supported": False,
            "readonly_reason": str(exc),
            "use_sandbox_flag": False,
            "options": [],
            "error": str(exc),
        }


def validate_agent_selection(
    agent: str,
    model: str,
    effort: str,
    *,
    catalog: dict | None = None,
    discoverer=discover_agent_catalog,
    custom_cli_profiles: dict | None = None,
) -> dict:
    """Validate that (agent, model, effort) is authenticated, read-only verified, and in live catalog."""
    if agent not in SUPPORTED_CLI_AGENTS and not is_custom_cli_agent(agent):
        raise AgentCatalogError("invalid_agent", "Desteklenmeyen abonelik ajanı.")
    if not isinstance(model, str) or not model.strip() or not isinstance(effort, str) or not effort.strip():
        raise AgentCatalogError("invalid_params", "Abonelik ajanı için model ve düşünme seviyesi zorunludur.")
    if catalog is not None:
        info = catalog
    elif is_custom_cli_agent(agent):
        info = discoverer(agent, custom_cli_profiles=custom_cli_profiles)
    else:
        info = discoverer(agent)
    if not info.get("available"):
        raise AgentCatalogError("cli_not_found", info.get("error") or f"{agent.capitalize()} CLI bulunamadı.")
    if info.get("needs_verification"):
        raise AgentCatalogError(
            "cli_agent_unverified",
            info.get("readonly_reason") or "Özel CLI profili henüz doğrulanmadı; 'Test Et ve Doğrula' çalıştırın.",
        )
    if not info.get("authenticated"):
        raise AgentCatalogError("auth_error", info.get("error") or f"{agent.capitalize()} oturumu doğrulanamadı.")
    if not info.get("readonly_supported"):
        raise AgentCatalogError(
            "readonly_not_guaranteed",
            info.get("readonly_reason") or "Salt okunur çalışma garanti edilemedi; ajan çalıştırılmadı.",
        )
    match = next(
        (opt for opt in info.get("options") or [] if opt.get("model") == model and opt.get("effort") == effort),
        None,
    )
    if match is None:
        raise AgentCatalogError(
            "model_unavailable",
            f"Seçilen {agent} modeli/düşünme seviyesi ({model} / {effort}) güncel CLI kataloğunda doğrulanamadı.",
        )
    return info
