"""Qt-independent coding agent handoff launcher shared by Desktop (PyQt6) and Web UI."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess
from typing import Any

from .agent_catalog import find_agent_executable
from .agent_transport import sanitized_agent_env


_MODEL_RE = re.compile(r"[A-Za-z0-9_.:/+-]{1,160}")
_EFFORT_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")
_UNSAFE_PATH_RE = re.compile(r'[\x00-\x1f&|^<>%!`";]')


def launch_coding_handoff(
    handoff: dict[str, Any],
    selection: dict[str, Any],
    *,
    session_dir: Path | None = None,
    executable_finder=find_agent_executable,
    popen=subprocess.Popen,
) -> dict[str, Any]:
    """Validate explicit approval and launch the chosen coding CLI agent in a dedicated console."""
    if not selection.get("confirmed_by_user"):
        raise ValueError("Kodlama ajanı açık kullanıcı onayı olmadan başlatılamaz.")
    agent = str(selection.get("agent") or "").strip().lower()
    if agent not in ("codex", "antigravity"):
        raise ValueError("Geçersiz kodlama ajanı.")
    model = str(selection.get("model") or "").strip()
    effort = str(selection.get("reasoning_effort") or "").strip()
    if not _MODEL_RE.fullmatch(model) or not _EFFORT_RE.fullmatch(effort):
        raise ValueError("Model veya düşünme seviyesi geçersiz karakter içeriyor.")
    raw_workspace = str(selection.get("workspace_path") or "").strip()
    if not raw_workspace:
        raise ValueError("Hedef çalışma klasörü seçilmelidir.")
    workspace = Path(raw_workspace).resolve()
    if not workspace.is_dir():
        raise ValueError("Seçilen hedef çalışma klasörü bulunamadı.")
    executable = executable_finder(agent)
    if not executable:
        raise ValueError(f"{agent.capitalize()} CLI bulunamadı.")

    plan_version = int(handoff.get("plan_version") or 1)
    plan_digest = str(handoff.get("plan_digest") or "")
    application_task = str(handoff.get("application_task") or "")
    target_dir = Path(session_dir).resolve() if session_dir is not None else workspace
    handoff_file = (target_dir / f"coding_handoff_v{plan_version}.md").resolve()

    if _UNSAFE_PATH_RE.search(str(workspace)) or _UNSAFE_PATH_RE.search(str(handoff_file)):
        raise ValueError("Çalışma veya devir dosya yolu güvenli olmayan kabuk karakterleri içeriyor.")

    handoff_file.write_text(
        f"# Onaylı Uygulama Planı (v{plan_version} · {plan_digest})\n\n"
        f"{application_task}\n",
        encoding="utf-8",
    )

    short_prompt = (
        f"Onayli uygulama planini (v{plan_version}, ozet {plan_digest[:12]}) "
        f"su dosyadan okuyup hedef calisma alaninda uygula: {handoff_file}"
    )
    if agent == "codex":
        cmd = [
            executable, "--model", model,
            "-c", f"model_reasoning_effort={json.dumps(effort)}",
            "-c", 'model_provider="openai"',
            "-C", str(workspace),
            short_prompt,
        ]
    else:
        cmd = [
            executable, "--model", model,
            "--effort", effort,
            "--prompt-interactive", short_prompt,
        ]

    popen_kwargs: dict[str, Any] = {"cwd": str(workspace), "env": sanitized_agent_env()}
    if os.name == "nt":
        popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
    popen(cmd, **popen_kwargs)
    return {
        "launched": True,
        "agent": agent,
        "model": model,
        "reasoning_effort": effort,
        "plan_version": plan_version,
        "plan_digest": plan_digest,
        "handoff_file": handoff_file.name,
    }
