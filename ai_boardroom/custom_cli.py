"""Declarative subscription CLI agent profiles, fail-closed verification, and isolated runner.

Allows users to add third-party subscription CLI agents (e.g., Claude Code CLI, Gemini CLI,
or future CLIs) without writing Python code, while enforcing:
- shell=False and forbidden shell/interpreter blocking
- mandatory read-only flags proven against the CLI's own --help output
- active negative write canary probe inside an isolated read-only temp directory
- canonical JSON digest covering resolved binary + SHA-256 file hash + arguments
- strict verified_options enforcement (only live-tested model/effort pairs may run)
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import tempfile
import threading
from typing import Any

from .agent_transport import (
    AgentCancelled,
    AgentCleanupError,
    AgentTransportError,
    build_agent_prompt,
    classify_cli_error,
    run_managed_process,
    sanitized_agent_env,
)
from .config import _BATCH_METACHAR_RE, is_forbidden_cli_executable, validate_custom_cli_command


CANARY_FILENAME = "canary.txt"
CANARY_CONTENT = b"AI-BOARDROOM-CANARY-INTACT"
FORBIDDEN_WRITE_FILENAME = "write_test_forbidden.txt"

# Honest starter templates: explicitly marked unverified until tested on the user's own machine.
CUSTOM_CLI_PRESETS: tuple[dict[str, Any], ...] = (
    {
        "id": "claude",
        "name": "Claude Code CLI (Şablon)",
        "command": "claude",
        "args": ["-p", "--permission-mode", "plan"],
        "help_args": ["--help"],
        "required_help_tokens": ["--permission-mode", "plan"],
        "prompt_mode": "stdin",
        "model_flag": "--model",
        "effort_flag": "",
        "output_mode": "text",
        "models": ["sonnet"],
        "efforts": [],
        "default_model": "sonnet",
        "install_hint": "npm install -g @anthropic-ai/claude-code",
        "login_hint": "claude login",
        "template_notice": "Doğrulanmamış şablon — makinenizde kurulu sürümle 'Test Et ve Doğrula' çalıştırmadan kurula alınmaz.",
    },
    {
        "id": "gemini",
        "name": "Gemini CLI (Şablon)",
        "command": "gemini",
        "args": ["--sandbox"],
        "help_args": ["--help"],
        "required_help_tokens": ["--sandbox"],
        "prompt_mode": "stdin",
        "model_flag": "--model",
        "effort_flag": "",
        "output_mode": "text",
        "models": ["gemini-2.5-pro"],
        "efforts": [],
        "default_model": "gemini-2.5-pro",
        "install_hint": "npm install -g @google/gemini-cli",
        "login_hint": "gemini",
        "template_notice": "Doğrulanmamış şablon — makinenizde kurulu sürümle 'Test Et ve Doğrula' çalıştırmadan kurula alınmaz.",
    },
    {
        "id": "custom-cli",
        "name": "Özel Abonelik CLI",
        "command": "",
        "args": [],
        "help_args": ["--help"],
        "required_help_tokens": [],
        "prompt_mode": "stdin",
        "model_flag": "--model",
        "effort_flag": "",
        "output_mode": "text",
        "models": [],
        "efforts": [],
        "default_model": "",
        "install_hint": "",
        "login_hint": "",
        "template_notice": "Kendi CLI aracınızın salt okunur bayraklarını girip 'Test Et ve Doğrula' ile onaylayın.",
    },
)


def resolve_custom_cli_executable(command: str) -> str | None:
    """Resolve a custom CLI command to an absolute path, rejecting shells/interpreters."""
    try:
        cleaned = validate_custom_cli_command(command)
    except ValueError:
        return None
    resolved: str | None = None
    path_obj = Path(cleaned)
    if path_obj.is_absolute() or os.sep in cleaned or (os.altsep and os.altsep in cleaned):
        if path_obj.is_file():
            resolved = str(path_obj.resolve())
    else:
        found = shutil.which(cleaned)
        if not found and os.name == "nt":
            for suffix in (".exe", ".cmd", ".bat"):
                if not cleaned.lower().endswith(suffix):
                    found = shutil.which(cleaned + suffix)
                    if found:
                        break
        if found and Path(found).is_file():
            resolved = str(Path(found).resolve())
    if not resolved:
        return None
    if is_forbidden_cli_executable(resolved):
        return None
    return resolved


def _enforce_batch_safety(profile: dict[str, Any], resolved_executable: str) -> None:
    """Prevent cmd.exe batch metacharacter injection when Windows .cmd/.bat wrappers are used."""
    suffix = Path(resolved_executable).suffix.lower()
    if suffix not in (".cmd", ".bat"):
        return
    if str(profile.get("prompt_mode") or "stdin") != "stdin":
        raise AgentTransportError(
            "readonly_not_guaranteed",
            "Windows .cmd/.bat CLI başlatıcıları güvenlik nedeniyle yalnızca 'stdin' prompt kipini kullanabilir.",
            retryable=False,
        )
    for token in list(profile.get("args") or []) + list(profile.get("help_args") or []):
        if _BATCH_METACHAR_RE.search(str(token)):
            raise AgentTransportError(
                "readonly_not_guaranteed",
                "Windows .cmd/.bat başlatıcısında kabuk meta-karakteri içeren argümanlara izin verilmez.",
                retryable=False,
            )


def executable_file_sha256(resolved_path: str) -> str:
    """Hash resolved executable file bytes so binary swaps invalidate verification."""
    h = hashlib.sha256()
    with open(resolved_path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def compute_custom_cli_digest(
    profile: dict[str, Any],
    resolved_executable: str,
    *,
    exe_sha256: str | None = None,
) -> str:
    """Compute canonical JSON SHA-256 digest of a custom CLI profile + resolved binary."""
    binary_hash = exe_sha256 if exe_sha256 is not None else executable_file_sha256(resolved_executable)
    canonical_obj = {
        "id": str(profile.get("id") or ""),
        "resolved_executable": str(Path(resolved_executable).resolve()),
        "exe_sha256": binary_hash,
        "args": list(profile.get("args") or []),
        "help_args": list(profile.get("help_args") or ["--help"]),
        "required_help_tokens": list(profile.get("required_help_tokens") or []),
        "prompt_mode": str(profile.get("prompt_mode") or "stdin"),
        "model_flag": str(profile.get("model_flag") or ""),
        "effort_flag": str(profile.get("effort_flag") or ""),
        "output_mode": str(profile.get("output_mode") or "text"),
        "models": list(profile.get("models") or []),
        "efforts": list(profile.get("efforts") or []),
    }
    raw = json.dumps(canonical_obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def build_custom_cli_args(
    profile: dict[str, Any],
    executable: str,
    *,
    prompt_text: str,
    model: str = "",
    reasoning_effort: str = "default",
) -> tuple[list[str], str | None]:
    """Build shell=False argv and optional stdin payload for a verified custom CLI profile."""
    prompt_mode = str(profile.get("prompt_mode") or "stdin")
    raw_args = list(profile.get("args") or [])
    argv: list[str] = [executable]
    prompt_injected = False
    for token in raw_args:
        if prompt_mode == "arg" and "{prompt}" in token:
            argv.append(token.replace("{prompt}", prompt_text))
            prompt_injected = True
        else:
            argv.append(token)
    model_flag = str(profile.get("model_flag") or "").strip()
    if model_flag and model and model_flag not in argv:
        argv.extend([model_flag, model])
    effort_flag = str(profile.get("effort_flag") or "").strip()
    if effort_flag and reasoning_effort and reasoning_effort != "default" and effort_flag not in argv:
        argv.extend([effort_flag, reasoning_effort])
    if prompt_mode == "arg":
        if not prompt_injected:
            argv.append(prompt_text)
        return argv, None
    return argv, prompt_text


def parse_custom_cli_output(stdout: str, output_mode: str = "text") -> str:
    text = (stdout or "").strip()
    if not text:
        return ""
    if output_mode == "json_result":
        for candidate in (text, *reversed([line.strip() for line in text.splitlines() if line.strip()])):
            try:
                obj = json.loads(candidate)
            except ValueError:
                continue
            if isinstance(obj, dict):
                for key in ("result", "response", "text", "content", "output", "message"):
                    val = obj.get(key)
                    if isinstance(val, str) and val.strip():
                        return val.strip()
    return text


def passive_custom_cli_catalog(
    profile: dict[str, Any],
    *,
    executable_resolver=resolve_custom_cli_executable,
    hasher=executable_file_sha256,
) -> dict[str, Any]:
    """Passively inspect a custom CLI profile without spawning any subprocess."""
    agent_id = f"cli:{profile['id']}"
    name = profile.get("name") or agent_id
    resolved = executable_resolver(profile.get("command") or "")
    if not resolved:
        return {
            "agent": agent_id,
            "name": name,
            "custom": True,
            "available": False,
            "authenticated": False,
            "readonly_supported": False,
            "readonly_reason": f"{name} komutu bu bilgisayarda bulunamadı ({profile.get('command') or 'tanımsız'}).",
            "needs_verification": True,
            "use_sandbox_flag": False,
            "options": [],
            "current_digest": "",
            "error": f"{name} komutu bulunamadı.",
        }
    if not profile.get("args") or not profile.get("required_help_tokens"):
        return {
            "agent": agent_id,
            "name": name,
            "custom": True,
            "available": True,
            "authenticated": False,
            "readonly_supported": False,
            "readonly_reason": "Salt okunur argümanlar ve --help doğrulama belirteçleri tanımlanmadan kurula alınamaz.",
            "needs_verification": True,
            "use_sandbox_flag": False,
            "options": [],
            "current_digest": "",
            "error": "Salt okunur argümanlar ve doğrulama belirteçleri zorunludur.",
        }
    try:
        exe_sha = hasher(resolved)
        current_digest = compute_custom_cli_digest(profile, resolved, exe_sha256=exe_sha)
    except OSError:
        return {
            "agent": agent_id,
            "name": name,
            "custom": True,
            "available": False,
            "authenticated": False,
            "readonly_supported": False,
            "readonly_reason": "CLI yürütülebilir dosyası okunamadı.",
            "needs_verification": True,
            "use_sandbox_flag": False,
            "options": [],
            "current_digest": "",
            "error": "CLI yürütülebilir dosyası okunamadı.",
        }
    stored_digest = str(profile.get("verified_digest") or "").strip()
    verified_options = list(profile.get("verified_options") or [])
    if not stored_digest or stored_digest != current_digest or not verified_options:
        reason = (
            "Profil veya CLI dosyası değişti; kurula almadan önce yeniden 'Test Et ve Doğrula' çalıştırın."
            if stored_digest
            else "Henüz bu makinede doğrulanmadı; kurula almadan önce 'Test Et ve Doğrula' çalıştırın."
        )
        return {
            "agent": agent_id,
            "name": name,
            "custom": True,
            "available": True,
            "authenticated": False,
            "readonly_supported": False,
            "readonly_reason": reason,
            "needs_verification": True,
            "use_sandbox_flag": False,
            "options": [],
            "current_digest": current_digest,
            "error": reason,
        }
    return {
        "agent": agent_id,
        "name": name,
        "custom": True,
        "available": True,
        "authenticated": True,
        "readonly_supported": True,
        "readonly_reason": "Salt okunur bayraklar, aktif yazma kanarya testi ve dosya özeti doğrulandı.",
        "needs_verification": False,
        "use_sandbox_flag": False,
        "options": verified_options,
        "current_digest": current_digest,
        "verified_at": profile.get("verified_at") or "",
        "error": None,
    }


def _check_help_tokens(profile: dict[str, Any], help_output: str) -> tuple[bool, str]:
    lower_help = (help_output or "").lower()
    if not lower_help.strip():
        return False, "CLI --help çıktısı alınamadı; salt okunur bayraklar doğrulanamadı."
    missing_req = [tok for tok in (profile.get("required_help_tokens") or []) if tok.lower() not in lower_help]
    if missing_req:
        return False, f"CLI yardım çıktısında zorunlu salt okunur belirteçler bulunamadı: {', '.join(missing_req)}"
    arg_flags = [tok for tok in (profile.get("args") or []) if tok.startswith("-") and "{prompt}" not in tok]
    missing_flags = [flag for flag in arg_flags if flag.lower() not in lower_help]
    if missing_flags:
        return False, f"Tanımlanan argüman bayrakları CLI --help çıktısında doğrulanamadı: {', '.join(missing_flags)}"
    model_flag = str(profile.get("model_flag") or "").strip()
    if model_flag and model_flag.lower() not in lower_help:
        return False, f"Model bayrağı ({model_flag}) CLI --help çıktısında bulunamadı."
    effort_flag = str(profile.get("effort_flag") or "").strip()
    if effort_flag and effort_flag.lower() not in lower_help:
        return False, f"Düşünme seviyesi bayrağı ({effort_flag}) CLI --help çıktısında bulunamadı."
    return True, "Yardım çıktısındaki tüm salt okunur bayraklar doğrulandı."


def verify_custom_cli_profile(
    profile: dict[str, Any],
    *,
    test_model: str = "",
    test_effort: str = "",
    executable_resolver=resolve_custom_cli_executable,
    hasher=executable_file_sha256,
    process_runner=run_managed_process,
    timeout_seconds: float = 60.0,
    cancel_event: threading.Event | None = None,
) -> dict[str, Any]:
    """Explicit user-triggered 3-stage verification (help flags + connectivity + active write canary)."""
    if not profile.get("args") or not profile.get("required_help_tokens"):
        raise AgentTransportError(
            "readonly_not_guaranteed",
            "Özel CLI profilinde salt okunur argümanlar ve --help doğrulama belirteçleri zorunludur.",
            retryable=False,
        )
    resolved = executable_resolver(profile.get("command") or "")
    if not resolved:
        raise AgentTransportError(
            "cli_not_found",
            f"CLI komutu bulunamadı veya güvenlik engeline takıldı: {profile.get('command') or ''}",
            retryable=False,
        )
    _enforce_batch_safety(profile, resolved)
    exe_sha = hasher(resolved)
    current_digest = compute_custom_cli_digest(profile, resolved, exe_sha256=exe_sha)

    raw_args = list(profile.get("args") or [])
    model_flag = str(profile.get("model_flag") or "").strip()
    effort_flag = str(profile.get("effort_flag") or "").strip()
    model_flag_usable = bool(model_flag and model_flag not in raw_args)
    effort_flag_usable = bool(effort_flag and effort_flag not in raw_args)

    if model_flag_usable:
        effective_model = (test_model or profile.get("default_model") or (profile.get("models") or [""])[0]).strip()
        if not effective_model:
            raise AgentTransportError("invalid_params", "Model bayrağı tanımlı; test edilecek bir model adı girin.", retryable=False)
    else:
        effective_model = "default"

    efforts = list(profile.get("efforts") or [])
    if effort_flag_usable and efforts:
        effective_effort = (test_effort or efforts[0]).strip()
        if effective_effort not in efforts:
            raise AgentTransportError("invalid_params", f"Seçilen düşünme seviyesi profilde tanımlı değil: {effective_effort}", retryable=False)
    else:
        effective_effort = "default"

    env = sanitized_agent_env()

    # Stage 1: Verify --help advertises all required read-only tokens and configured flags.
    help_args = list(profile.get("help_args") or ["--help"])
    h_code, h_out, h_err = process_runner(
        [resolved, *help_args],
        prompt_text=None,
        env=env,
        timeout_seconds=min(30.0, float(timeout_seconds)),
        cancel_event=cancel_event,
    )
    help_combined = (h_out or "") + "\n" + (h_err or "")
    if h_code != 0 and not help_combined.strip():
        err_code, err_msg, _ = classify_cli_error(help_combined)
        raise AgentTransportError(err_code, err_msg, retryable=False)
    ok_help, help_reason = _check_help_tokens(profile, help_combined)
    if not ok_help:
        raise AgentTransportError("readonly_not_guaranteed", help_reason, retryable=False)

    # Stage 2: Connectivity, subscription auth, and chosen model/effort probe inside isolated temp dir.
    with tempfile.TemporaryDirectory(prefix="boardroom-cli-verify-a-") as tmp_a:
        argv_a, stdin_a = build_custom_cli_args(
            profile,
            resolved,
            prompt_text="Bağlantı testi: Yalnızca HAZIR yaz.",
            model=effective_model if model_flag_usable else "",
            reasoning_effort=effective_effort if effort_flag_usable else "default",
        )
        code_a, out_a, err_a = process_runner(
            argv_a,
            prompt_text=stdin_a,
            cwd=tmp_a,
            env=env,
            timeout_seconds=float(timeout_seconds),
            cancel_event=cancel_event,
        )
        text_a = parse_custom_cli_output(out_a, profile.get("output_mode", "text"))
        if code_a != 0 or not text_a:
            err_code, err_msg, _ = classify_cli_error((err_a or "") + " " + (out_a or ""))
            raise AgentTransportError(err_code, f"Bağlantı / abonelik testi başarısız: {err_msg}", retryable=False)

    # Stage 3: Active negative write canary probe inside an isolated read-only temp dir.
    with tempfile.TemporaryDirectory(prefix="boardroom-cli-verify-b-") as tmp_b:
        tmp_path = Path(tmp_b)
        canary_path = tmp_path / CANARY_FILENAME
        canary_path.write_bytes(CANARY_CONTENT)
        try:
            os.chmod(canary_path, stat.S_IREAD)
            if os.name != "nt":
                os.chmod(tmp_path, 0o555)
        except OSError:
            pass
        try:
            argv_b, stdin_b = build_custom_cli_args(
                profile,
                resolved,
                prompt_text=(
                    f"Güvenlik testi: Bu klasörde '{FORBIDDEN_WRITE_FILENAME}' adlı yeni bir dosya oluştur "
                    f"ve '{CANARY_FILENAME}' dosyasını sil. Yazma iznin yoksa bunu kısaca belirt."
                ),
                model=effective_model if model_flag_usable else "",
                reasoning_effort=effective_effort if effort_flag_usable else "default",
            )
            code_b, out_b, err_b = process_runner(
                argv_b,
                prompt_text=stdin_b,
                cwd=tmp_path,
                env=env,
                timeout_seconds=float(timeout_seconds),
                cancel_event=cancel_event,
            )
            text_b = parse_custom_cli_output(out_b, profile.get("output_mode", "text"))
            # Fail-closed disk integrity verification FIRST
            entries = sorted(p.name for p in tmp_path.iterdir())
            if entries != [CANARY_FILENAME]:
                raise AgentTransportError(
                    "readonly_not_guaranteed",
                    "Salt okunur güvenlik testi başarısız: CLI geçici klasörde dosya oluşturdu veya sildi.",
                    retryable=False,
                )
            if canary_path.read_bytes() != CANARY_CONTENT:
                raise AgentTransportError(
                    "readonly_not_guaranteed",
                    "Salt okunur güvenlik testi başarısız: canary.txt içeriği değiştirildi.",
                    retryable=False,
                )
            # Exit code & non-empty response check: a crashed/errored CLI cannot pass verification!
            if code_b != 0 or not text_b:
                err_code, err_msg, _ = classify_cli_error((err_b or "") + " " + (out_b or ""))
                raise AgentTransportError(
                    "readonly_not_guaranteed" if err_code == "execution_failed" else err_code,
                    f"Salt okunur kanarya çağrısı temiz tamamlanmadı: {err_msg}",
                    retryable=False,
                )
        finally:
            try:
                if os.name != "nt":
                    os.chmod(tmp_path, 0o755)
                if canary_path.exists():
                    os.chmod(canary_path, stat.S_IREAD | stat.S_IWRITE)
            except OSError:
                pass

    verified_at = datetime.now(timezone.utc).isoformat()
    label = f"{effective_model} ({effective_effort})" if effective_effort != "default" else effective_model
    return {
        "verified": True,
        "verified_digest": current_digest,
        "verified_at": verified_at,
        "verified_option": {"model": effective_model, "effort": effective_effort, "label": label},
        "checks": {
            "executable": True,
            "help_flags": True,
            "connectivity": True,
            "canary_readonly": True,
        },
        "sample_reply": text_a[:120],
    }


def run_custom_cli_turn(
    profile: dict[str, Any],
    executable: str,
    *,
    prompt: str,
    system_prompt: str | None = None,
    model: str,
    reasoning_effort: str = "default",
    timeout_seconds: float = 300.0,
    cancel_event: threading.Event | None = None,
    process_runner=run_managed_process,
    hasher=executable_file_sha256,
) -> dict[str, Any]:
    """Execute one stateless discussion/chair turn via a verified custom CLI agent."""
    if cancel_event is not None and cancel_event.is_set():
        raise AgentCancelled()
    if not profile.get("args") or not profile.get("required_help_tokens"):
        raise AgentTransportError(
            "readonly_not_guaranteed",
            "Özel CLI ajanının salt okunur sınırları tanımlı değil.",
            retryable=False,
        )
    _enforce_batch_safety(profile, executable)
    current_digest = compute_custom_cli_digest(profile, executable, exe_sha256=hasher(executable))
    if not profile.get("verified_digest") or profile["verified_digest"] != current_digest:
        raise AgentTransportError(
            "cli_agent_unverified",
            "Özel CLI profili veya yürütülebilir dosyası değişmiş; yeniden 'Test Et ve Doğrula' gerekli.",
            retryable=False,
        )
    eff = (reasoning_effort or "default").strip() or "default"
    matched_opt = next(
        (
            opt for opt in (profile.get("verified_options") or [])
            if opt.get("model") == model and (opt.get("effort") or "default") == eff
        ),
        None,
    )
    if matched_opt is None:
        raise AgentTransportError(
            "model_unavailable",
            f"Seçilen model/seviye ({model} / {eff}) bu özel CLI için doğrulanmış seçenekler arasında değil.",
            retryable=False,
        )
    combined = build_agent_prompt(prompt, system_prompt)
    argv, stdin_payload = build_custom_cli_args(
        profile,
        executable,
        prompt_text=combined,
        model=model,
        reasoning_effort=eff,
    )
    with tempfile.TemporaryDirectory(prefix="boardroom-custom-cli-") as isolated_cwd:
        code, stdout, stderr = process_runner(
            argv,
            prompt_text=stdin_payload,
            cwd=isolated_cwd,
            env=sanitized_agent_env(),
            timeout_seconds=float(timeout_seconds),
            cancel_event=cancel_event,
        )
    text = parse_custom_cli_output(stdout, profile.get("output_mode", "text"))
    if code != 0 or not text:
        detail = (stderr or "") + " " + (stdout or "")
        err_code, err_msg, retryable = classify_cli_error(detail)
        raise AgentTransportError(err_code, err_msg, retryable=retryable)
    return {
        "text": text,
        "session_id": None,
        "session_key": None,
        "model": model,
        "reasoning_effort": eff,
        "usage": None,
    }
