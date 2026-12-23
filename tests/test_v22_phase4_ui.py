"""Offline PyQt6 UI tests for Phase 4: hybrid CLI/API roster, AgentBridge, and 3-option post-plan flow."""
from __future__ import annotations

from copy import deepcopy
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PyQt6.QtWidgets import QApplication, QDialog, QMessageBox

from ai_boardroom import config, orchestrator, routing, session_log
from ai_boardroom.agent_bridge import AgentBridge
from ai_boardroom.ui import main_window as ui
from ai_boardroom.ui import model_ui
from ai_boardroom.ui.summary_ui import CodingHandoffDialog


PLAN_TEXT = (
    "## Kullan\nYerel SQLite kullanin.\n"
    "## Yap\n1. Tek dosyada kayit tutun.\n"
    "## Yapma\nSunucu eklemeyin.\n"
    "## Doğrula\nKaydi okuyun.\n"
    "---PLAN-KONTROL---\n"
    "KAPSAM: K0 | KARŞILANDI | Kullan | Yerel SQLite kullanin."
)


def _fake_catalogs():
    return {
        "codex": {
            "agent": "codex",
            "available": True,
            "authenticated": True,
            "readonly_supported": True,
            "readonly_reason": "ok",
            "use_sandbox_flag": False,
            "options": [{"model": "gpt-6.2-sol", "effort": "high", "label": "GPT-6.2-Sol (high)"}],
            "error": None,
        },
        "antigravity": {
            "agent": "antigravity",
            "available": True,
            "authenticated": True,
            "readonly_supported": True,
            "readonly_reason": "ok",
            "use_sandbox_flag": True,
            "options": [{"model": "gemini-4-neon-high", "effort": "high", "label": "Gemini Neon (High)"}],
            "error": None,
        },
    }


class PhaseFourDesktopUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _spin_until(self, predicate, timeout=5.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.app.processEvents()
            if predicate():
                return True
            time.sleep(0.01)
        return False

    def test_hybrid_cli_agent_session_and_three_post_plan_options(self):
        with tempfile.TemporaryDirectory(prefix="boardroom-ui-p4-") as tmp:
            root = Path(tmp)
            sessions = root / "sessions"
            sessions.mkdir()
            cfg = deepcopy(config.DEFAULT_CONFIG)
            cfg["rounds"] = 1
            cfg["routing"] = {**deepcopy(config.DEFAULT_ROUTING)}
            cfg["personas"] = [
                {
                    "name": "Mimar",
                    "role": "Mimari",
                    "kind": "cli_agent",
                    "agent": "codex",
                    "model": "gpt-6.2-sol",
                    "reasoning_effort": "high",
                }
            ]
            cfg["chair"] = {
                "kind": "cli_agent",
                "agent": "antigravity",
                "model": "gemini-4-neon-high",
                "reasoning_effort": "high",
            }
            fake_catalogs = _fake_catalogs()
            calls = []

            def fake_turn(agent, executable, **kwargs):
                calls.append((agent, kwargs["model"], kwargs["reasoning_effort"]))
                if kwargs["system_prompt"] is None:
                    text = PLAN_TEXT
                else:
                    text = "Yerel SQLite uygun.\n---META---\nKARAR: SQLite\nGÖRÜŞ: Kayit | SQLite | Sade"
                return {
                    "text": text,
                    "session_id": f"ui-secret-{agent}-1",
                    "session_key": "thread_id" if agent == "codex" else "conversation_id",
                    "model": kwargs["model"],
                    "reasoning_effort": kwargs["reasoning_effort"],
                    "usage": None,
                }

            def bridge_factory():
                return AgentBridge(
                    workspace_dir=root,
                    discoverer=lambda agent, executable=None, cancel_event=None: fake_catalogs[agent],
                    executable_finder=lambda agent: f"/fake/{agent}",
                    turn_runner=fake_turn,
                )

            with (
                patch.object(ui, "SESSIONS_DIR", sessions),
                patch.object(config, "SESSIONS_DIR", sessions),
                patch.object(session_log, "SESSIONS_DIR", sessions),
                patch.object(ui, "load_config", return_value=cfg),
                patch.object(ui, "save_config", return_value=None),
                patch.object(model_ui, "cached_catalog", return_value={"checked_at": "", "models": []}),
                patch.object(orchestrator.DiscussionEngine, "_raw_call", side_effect=AssertionError("API forbidden")),
                patch.object(QMessageBox, "warning", return_value=QMessageBox.StandardButton.Ok),
                patch.object(QMessageBox, "information", return_value=QMessageBox.StandardButton.Ok),
            ):
                window = ui.MainWindow()
                try:
                    window._agent_bridge_factory = bridge_factory
                    window.settings_panel.set_agent_catalogs(fake_catalogs)
                    self.assertIn("API anahtarı gerekmez", window.settings_panel.readiness_text())
                    self.assertEqual(window.settings_panel.chair_config()["kind"], "cli_agent")
                    self.assertEqual(window.settings_panel.persona_rows[0].to_dict()["kind"], "cli_agent")

                    window.boardroom_panel.project_input.setPlainText("Masaüstü hibrit CLI ajan testi")
                    window.on_start()
                    self.assertTrue(
                        self._spin_until(lambda: window.worker and window.worker.session_status == "awaiting_plan" and window.worker.is_paused),
                        "Session did not reach awaiting_plan",
                    )
                    window.on_prepare_plan()
                    self.assertTrue(
                        self._spin_until(lambda: window.worker and not window._discussion_active and window.worker.session_status == "completed"),
                        "Session did not finish completed",
                    )
                    self.assertEqual(calls, [
                        ("codex", "gpt-6.2-sol", "high"),
                        ("antigravity", "gemini-4-neon-high", "high"),
                    ])

                    # All 3 post-plan buttons must be visible and enabled!
                    sp = window.summary_panel
                    self.assertTrue(sp.save_plan_btn.isEnabled())
                    self.assertTrue(sp.revise_plan_btn.isEnabled())
                    self.assertTrue(sp.handoff_agent_btn.isEnabled())

                    # CodingHandoffDialog enforces explicit checkbox confirmation before OK activates.
                    handoff_dialog = CodingHandoffDialog(
                        {"plan_version": 1, "plan_digest": "abcdef1234567890", "application_task": "Yap"},
                        agent_catalogs=fake_catalogs,
                        default_workspace=str(root),
                        parent=window,
                    )
                    self.assertFalse(handoff_dialog.ok_btn.isEnabled())
                    handoff_dialog.confirm_check.setChecked(True)
                    self.assertTrue(handoff_dialog.ok_btn.isEnabled())
                    self.assertTrue(handoff_dialog.selection()["confirmed_by_user"])
                    handoff_dialog.close()

                    # Handoff launcher is NOT called if dialog rejected, IS called once if accepted+confirmed.
                    launched = []
                    window._coding_handoff_launcher = lambda h, s: launched.append((h, s))
                    with patch.object(CodingHandoffDialog, "exec", return_value=QDialog.DialogCode.Rejected):
                        window.on_handoff_to_coding_agent()
                    self.assertEqual(launched, [])

                    with (
                        patch.object(CodingHandoffDialog, "exec", return_value=QDialog.DialogCode.Accepted),
                        patch.object(CodingHandoffDialog, "selection", return_value={
                            "agent": "codex", "model": "gpt-6.2-sol", "reasoning_effort": "high",
                            "workspace_path": str(root), "confirmed_by_user": True,
                        }),
                    ):
                        window.on_handoff_to_coding_agent()
                    self.assertEqual(len(launched), 1)
                    self.assertEqual(launched[0][1]["agent"], "codex")

                    # Verify default launcher uses short single-line args, rejects unsafe model/path chars, and opens console on Windows.
                    spawned = []
                    unsafe_dir = root / "bad&dir"
                    unsafe_dir.mkdir()
                    with (
                        patch.object(ui, "find_agent_executable", return_value="codex.cmd"),
                        patch.object(ui.subprocess, "Popen", side_effect=lambda cmd, **kw: spawned.append((cmd, kw))),
                    ):
                        with self.assertRaises(ValueError):
                            window._default_coding_handoff_launcher(
                                launched[0][0],
                                {"agent": "codex", "model": "--bad flag", "reasoning_effort": "high",
                                 "workspace_path": str(root)},
                            )
                        with self.assertRaises(ValueError):
                            window._default_coding_handoff_launcher(
                                launched[0][0],
                                {"agent": "codex", "model": "gpt-6.2-sol", "reasoning_effort": "high",
                                 "workspace_path": str(unsafe_dir)},
                            )
                        window._default_coding_handoff_launcher(
                            launched[0][0],
                            {"agent": "codex", "model": "gpt-6.2-sol", "reasoning_effort": "high",
                             "workspace_path": str(root)},
                        )
                    self.assertEqual(len(spawned), 1)
                    self.assertNotIn("\n", spawned[0][0][-1])
                    self.assertIn("coding_handoff_v1.md", spawned[0][0][-1])
                    if os.name == "nt":
                        self.assertEqual(spawned[0][1].get("creationflags"), getattr(ui.subprocess, "CREATE_NEW_CONSOLE", 0))
                    self.assertTrue((window.session_dir / "coding_handoff_v1.md").is_file())

                    # Verify catalog refresh never silently replaces an unavailable model/effort selection.
                    window.settings_panel.set_agent_catalogs({
                        "codex": {
                            **fake_catalogs["codex"],
                            "options": [{"model": "other-model", "effort": "low", "label": "Other (low)"}],
                        },
                        "antigravity": {
                            **fake_catalogs["antigravity"],
                            "options": [{"model": "other-agy", "effort": "low", "label": "Other AGY (low)"}],
                        },
                    })
                    self.assertEqual(window.settings_panel.persona_rows[0].to_dict()["model"], "gpt-6.2-sol")
                    self.assertEqual(window.settings_panel.persona_rows[0].to_dict()["reasoning_effort"], "high")
                    self.assertEqual(window.settings_panel.chair_config()["model"], "gemini-4-neon-high")
                    self.assertEqual(window.settings_panel.chair_config()["reasoning_effort"], "high")
                    window.settings_panel.set_agent_catalogs(fake_catalogs)

                    # Verify retry_summary_btn is disabled for completed CLI-agent chair.
                    self.assertFalse(sp.retry_summary_btn.isEnabled())

                    # Option 2: Planı Revize Et opens a new revision session without mutating original!
                    original_session_id = window.session_dir.name
                    with patch.object(ui.QInputDialog, "getMultiLineText", return_value=("Test kapsamını ekle.", True)):
                        window.on_revise_plan()
                    self.assertTrue(
                        self._spin_until(lambda: window.worker and window.worker.session_status == "awaiting_plan" and window.worker.is_paused),
                        "Revision session did not reach awaiting_plan",
                    )
                    self.assertNotEqual(window.session_dir.name, original_session_id)
                    self.assertEqual(window.worker.engine.revised_from, original_session_id)
                    window.on_stop()
                    self.assertTrue(self._spin_until(lambda: not window._discussion_active))
                finally:
                    window.close()


if __name__ == "__main__":
    unittest.main()
