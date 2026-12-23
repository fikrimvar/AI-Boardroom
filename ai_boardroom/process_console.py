"""Privacy-sanitized read-only process console ring buffer for local UI visibility."""
from __future__ import annotations

from collections import deque
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
import re
import threading
from typing import Any, Callable

from .session_log import sanitize_state_for_export


_UUID_RE = re.compile(
    r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b",
    re.I,
)
_SECRET_TOKEN_RE = re.compile(
    r"(?:sk-[A-Za-z0-9_-]{12,}|AIza[0-9A-Za-z_-]{20,}|gh[pousr]_[A-Za-z0-9]{16,}|Bearer\s+[A-Za-z0-9._~+/=-]{12,})",
    re.I,
)
_USER_PATH_SPACED_RE = re.compile(
    r"(?i)(?:[a-z]:[\\/]+users[\\/]+|/Users/|/home/)[^\r\n\"'<>|]+",
)
_DRIVE_PATH_RE = re.compile(r"^[A-Za-z]:[\\/]")
_SENSITIVE_VALUE_FLAGS = frozenset({"--conversation", "--resume", "-r", "--settings", "-o", "-C", "resume"})


def _redact_text(text: str, extra_secrets: tuple[str, ...] = ()) -> str:
    cleaned = sanitize_state_for_export(str(text or ""), secrets=extra_secrets)
    cleaned = _USER_PATH_SPACED_RE.sub("[gizli-yol]", cleaned)
    cleaned = _SECRET_TOKEN_RE.sub("[gizli-anahtar]", cleaned)
    return _UUID_RE.sub("[gizli-kimlik]", cleaned)


def format_safe_command(args: list[str] | tuple[str, ...]) -> str:
    """Render a subprocess argument vector safely without leaking user paths or session IDs."""
    if not args:
        return ""
    safe_parts: list[str] = []
    redact_next = False
    for idx, raw in enumerate(args):
        part = str(raw)
        if idx == 0:
            safe_parts.append(Path(part).name or "cli")
            continue
        if redact_next:
            redact_next = False
            if _DRIVE_PATH_RE.match(part) or "/" in part or "\\" in part:
                safe_parts.append(f"<yol:{Path(part).name}>")
            else:
                safe_parts.append("[gizli-kimlik]")
            continue
        if "=" in part and part.startswith("-"):
            flag, _, val = part.partition("=")
            if flag in _SENSITIVE_VALUE_FLAGS:
                safe_parts.append(f"{flag}=[gizli]")
                continue
            part = f"{flag}={_redact_text(val)}"
        if part in _SENSITIVE_VALUE_FLAGS:
            safe_parts.append(part)
            # In `codex exec ... resume --json ... <id> -`, the session id comes later (not immediately if flags follow).
            if part != "resume":
                redact_next = True
            continue
        if _DRIVE_PATH_RE.match(part) or part.startswith(("/Users/", "/home/")):
            safe_parts.append(f"<yol:{Path(part).name}>")
            continue
        if _UUID_RE.fullmatch(part.strip()):
            safe_parts.append("[gizli-kimlik]")
            continue
        if "\n" in part or "\r" in part or len(part) > 120:
            safe_parts.append("[prompt]")
            continue
        part = _redact_text(part)
        safe_parts.append(part)
    return " ".join(safe_parts)


class ProcessConsole:
    """Thread-safe bounded ring buffer for sanitized read-only process/server logs."""

    def __init__(self, maxlen: int = 400):
        self._entries: deque[dict[str, Any]] = deque(maxlen=maxlen)
        self._lock = threading.Lock()
        self._seq = 0
        self._listeners: list[Callable[[dict[str, Any]], None]] = []

    def add_listener(self, fn: Callable[[dict[str, Any]], None]) -> Callable[[], None]:
        with self._lock:
            self._listeners.append(fn)

        def remove():
            with self._lock:
                try:
                    self._listeners.remove(fn)
                except ValueError:
                    pass

        return remove

    def record(
        self,
        level: str,
        source: str,
        message: str,
        *,
        command: str | None = None,
        exit_code: int | None = None,
        duration_ms: int | None = None,
        secrets: tuple[str, ...] = (),
    ) -> dict[str, Any]:
        entry = {
            "id": 0,
            "time": datetime.now(timezone.utc).isoformat(),
            "level": str(level or "info").lower(),
            "source": _redact_text(source, secrets)[:64],
            "message": _redact_text(message, secrets)[:600],
            "command": _redact_text(command, secrets)[:400] if command else None,
            "exit_code": exit_code,
            "duration_ms": duration_ms,
        }
        with self._lock:
            self._seq += 1
            entry["id"] = self._seq
            self._entries.append(entry)
            listeners = list(self._listeners)
        for listener in listeners:
            try:
                listener(deepcopy(entry))
            except Exception:
                pass
        return deepcopy(entry)

    def entries(self, limit: int = 300) -> list[dict[str, Any]]:
        with self._lock:
            items = list(self._entries)[-max(1, limit):]
            return deepcopy(items)

    def clear(self) -> int:
        with self._lock:
            self._entries.clear()
            return self._seq


DEFAULT_CONSOLE = ProcessConsole()
