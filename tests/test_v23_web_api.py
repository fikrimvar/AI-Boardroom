"""Offline FastAPI TestClient tests for AI-Boardroom v2.3 local Web API & SSE."""
from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from ai_boardroom import config, orchestrator
from ai_boardroom.agent_bridge import AgentBridge
from ai_boardroom.process_console import ProcessConsole, format_safe_command
from ai_boardroom.web.app import create_app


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


class WebApiOfflineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="boardroom-web-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.sessions = self.root / "sessions"
        self.sessions.mkdir()
        self.static = self.root / "static"
        self.static.mkdir()
        (self.static / "index.html").write_text(
            "<!doctype html><html><head><title>Test</title></head><body>OK</body></html>",
            encoding="utf-8",
        )
        self.cfg = deepcopy(config.DEFAULT_CONFIG)
        self.cfg["api_keys"]["openrouter"] = "sk-or-v1-secret-test-key-12345"
        self.cfg["rounds"] = 1
        self.cfg["routing"] = {**deepcopy(config.DEFAULT_ROUTING)}
        self.cfg["personas"] = [
            {
                "name": "Mimar",
                "role": "Mimari",
                "kind": "cli_agent",
                "agent": "codex",
                "model": "gpt-6.2-sol",
                "reasoning_effort": "high",
            }
        ]
        self.cfg["chair"] = {
            "kind": "cli_agent",
            "agent": "antigravity",
            "model": "gemini-4-neon-high",
            "reasoning_effort": "high",
        }
        self.catalogs = _fake_catalogs()
        self.launched = []

        def fake_turn(agent, executable, **kwargs):
            text = PLAN_TEXT if kwargs["system_prompt"] is None else (
                "Yerel SQLite uygun.\n---META---\nKARAR: SQLite\nGÖRÜŞ: Kayit | SQLite | Sade"
            )
            return {
                "text": text,
                "session_id": f"web-secret-{agent}-9999",
                "session_key": "thread_id" if agent == "codex" else "conversation_id",
                "model": kwargs["model"],
                "reasoning_effort": kwargs["reasoning_effort"],
                "usage": None,
            }

        def fake_launcher(handoff, selection, *, session_dir=None):
            if not selection.get("confirmed_by_user"):
                raise ValueError("Explicit approval required")
            self.launched.append((handoff, selection, session_dir))
            return {"launched": True, "agent": selection["agent"], "handoff_file": "coding_handoff_v1.md"}

        self.bridge = AgentBridge(
            workspace_dir=self.root,
            discoverer=lambda agent, executable=None, cancel_event=None: self.catalogs[agent],
            executable_finder=lambda agent: f"/fake/{agent}",
            turn_runner=fake_turn,
        )
        self.api_guard = patch.object(
            orchestrator.DiscussionEngine, "_raw_call", side_effect=AssertionError("Network API forbidden")
        )
        self.api_guard.start()
        self.addCleanup(self.api_guard.stop)

        self.console = ProcessConsole()
        app, wrapper = create_app(
            token="test-boardroom-token",
            config_loader=lambda: deepcopy(self.cfg),
            config_saver=self._save_cfg,
            sessions_dir=self.sessions,
            workspace_dir=self.root,
            agent_bridge=self.bridge,
            agent_discoverer=lambda agent, executable=None, cancel_event=None: self.catalogs[agent],
            catalog_reader=lambda: {"checked_at": "2026-12-23T00:00:00Z", "models": []},
            handoff_launcher=fake_launcher,
            static_dir=self.static,
            process_console=self.console,
            prefs_file=self.root / "web_prefs.json",
        )
        self.wrapper = wrapper
        self.client = TestClient(app, base_url="http://127.0.0.1:8765")
        self.headers = {"X-Boardroom-Token": "test-boardroom-token"}
        self.addCleanup(self.client.close)
        self.addCleanup(self.wrapper.close)

    def _save_cfg(self, new_cfg):
        self.cfg = deepcopy(new_cfg)

    def _wait_status(self, wanted: str, timeout: float = 5.0) -> dict:
        deadline = time.monotonic() + timeout
        paused = {"paused", "round_incomplete", "awaiting_plan"}
        terminal = {"completed", "stopped", "failed", "summary_failed"}
        while time.monotonic() < deadline:
            res = self.client.get("/api/status", headers=self.headers)
            self.assertEqual(res.status_code, 200)
            data = res.json()
            st = (data.get("state") or {}).get("status")
            if st == wanted:
                if wanted in paused and not data.get("is_paused"):
                    time.sleep(0.02)
                    continue
                if wanted in terminal and data.get("active"):
                    time.sleep(0.02)
                    continue
                return data
            time.sleep(0.02)
        self.fail(f"Status {wanted} not reached")

    def test_security_guards_token_host_origin_and_key_masking(self):
        # Missing token -> 401
        self.assertEqual(self.client.get("/api/status").status_code, 401)
        # Wrong token -> 401
        self.assertEqual(self.client.get("/api/status", headers={"X-Boardroom-Token": "wrong"}).status_code, 401)
        # Non-loopback host -> 403
        self.assertEqual(
            self.client.get("/api/status", headers={**self.headers, "Host": "evil.example:8765"}).status_code,
            403,
        )
        # Non-loopback origin -> 403
        self.assertEqual(
            self.client.post(
                "/api/session/stop",
                headers={**self.headers, "Origin": "https://evil.example"},
            ).status_code,
            403,
        )
        # Bootstrap works (verifies find_recoverable_session) and sets Cache-Control: no-store
        boot = self.client.get("/api/bootstrap", headers=self.headers)
        self.assertEqual(boot.status_code, 200, boot.text)
        self.assertEqual(boot.headers.get("cache-control"), "no-store")
        self.assertIn("settings", boot.json())
        self.assertNotIn("sk-or-v1-secret-test-key-12345", boot.text)

        # Strict boolean validation rejects string "false"/"true"
        bad_bool = self.client.post(
            "/api/session/start",
            headers=self.headers,
            json={"project": "Test", "allow_paid": "false"},
        )
        self.assertEqual(bad_bool.status_code, 400)

        # SPA index injects boardroom token meta tag
        index_res = self.client.get("/")
        self.assertEqual(index_res.status_code, 200)
        self.assertIn('name="boardroom-token" content="test-boardroom-token"', index_res.text)

        # Settings masks raw API keys and never returns plaintext secret
        settings_res = self.client.get("/api/settings", headers=self.headers)
        self.assertEqual(settings_res.status_code, 200)
        self.assertNotIn("sk-or-v1-secret-test-key-12345", settings_res.text)
        self.assertTrue(settings_res.json()["api_keys_status"]["openrouter"]["has_key"])

        # Updating rounds or passing empty api_keys_update preserves saved API key
        upd = self.client.put(
            "/api/settings",
            headers=self.headers,
            json={"rounds": 3, "api_keys_update": {"openrouter": ""}},
        )
        self.assertEqual(upd.status_code, 200)
        self.assertEqual(self.cfg["rounds"], 3)
        self.assertEqual(self.cfg["api_keys"]["openrouter"], "sk-or-v1-secret-test-key-12345")

        # Favicon serves real .ico bytes
        fav = self.client.get("/favicon.ico")
        self.assertEqual(fav.status_code, 200)
        self.assertGreater(len(fav.content), 100)

        # Process console redacts user paths & UUIDs and supports list/clear
        safe_cmd = format_safe_command([
            "C:\\Users\\example\\bin\\agy.exe",
            "--mode", "plan",
            "--settings", "C:\\Users\\example\\tmp\\ro.json",
            "--conversation", "effc4860-612b-4d98-aaa8-59da2721b6e6",
        ])
        self.assertTrue(safe_cmd.startswith("agy.exe "))
        self.assertNotIn("example", safe_cmd)
        self.assertNotIn("effc4860-612b-4d98-aaa8-59da2721b6e6", safe_cmd)
        self.console.record("command", "subprocess", "Alt süreç başlatıldı.", command=safe_cmd)
        con_res = self.client.get("/api/console", headers=self.headers)
        self.assertEqual(con_res.status_code, 200)
        self.assertEqual(len(con_res.json()["entries"]), 1)
        clr_res = self.client.post("/api/console/clear", headers=self.headers)
        self.assertEqual(clr_res.status_code, 200)
        self.assertEqual(self.client.get("/api/console", headers=self.headers).json()["entries"], [])

        # Theme preferences persist on disk and inject boardroom-theme meta into index.html
        pref_put = self.client.put("/api/preferences", headers=self.headers, json={"theme": "dark"})
        self.assertEqual(pref_put.status_code, 200)
        self.assertEqual(pref_put.json()["theme"], "dark")
        idx_dark = self.client.get("/")
        self.assertIn('name="boardroom-theme" content="dark"', idx_dark.text)

        # Spaced user paths and secret tokens are redacted in ProcessConsole
        spaced = self.console.record("error", "subprocess", "C:\\Users\\Sample User\\secret.txt sk-or-v1-abcdefghijklmno")
        self.assertNotIn("Sample User", spaced["message"])
        self.assertNotIn("sk-or-v1-abcdefghijklmno", spaced["message"])

    def test_full_hybrid_session_plan_and_three_decisions_with_privacy(self):
        agents_res = self.client.get("/api/agents", headers=self.headers)
        self.assertEqual(agents_res.status_code, 200)
        self.assertTrue(agents_res.json()["agents"]["codex"]["readonly_supported"])

        start_res = self.client.post(
            "/api/session/start",
            headers=self.headers,
            json={"project": "Yerel web arayüz testi", "rounds": 1},
        )
        self.assertEqual(start_res.status_code, 200, start_res.text)
        session_id = start_res.json()["result"]["session_id"]

        snap = self._wait_status("awaiting_plan")
        self.assertEqual(snap["next_action"], "approve_plan_or_extra_round")
        self.assertTrue(len(snap["state"].get("transcript") or []) >= 1)
        self.assertEqual(snap["state"].get("project"), "Yerel web arayüz testi")

        # String "true" on confirmed_by_user must be rejected (400), never coerced
        bad_confirm = self.client.post(
            "/api/session/plan-decision",
            headers=self.headers,
            json={"action": "handoff", "session_id": session_id, "confirmed_by_user": "true"},
        )
        self.assertEqual(bad_confirm.status_code, 400)

        approve_res = self.client.post("/api/session/approve-plan", headers=self.headers, json={"format_note": ""})
        self.assertEqual(approve_res.status_code, 200, approve_res.text)
        done = self._wait_status("completed")
        self.assertEqual(done["next_action"], "plan_decision")

        # Verify local CLI session IDs never leak in status or session detail
        detail_res = self.client.get(f"/api/sessions/{session_id}", headers=self.headers)
        self.assertEqual(detail_res.status_code, 200)
        combined_payload = json.dumps(done) + detail_res.text
        self.assertNotIn("web-secret-codex-9999", combined_payload)
        self.assertNotIn("web-secret-antigravity-9999", combined_payload)

        # Option 1: Save plan (md + html)
        save_md = self.client.post(
            "/api/session/plan-decision",
            headers=self.headers,
            json={"action": "save", "session_id": session_id, "format": "md"},
        )
        self.assertEqual(save_md.status_code, 200)
        self.assertIn("Yerel SQLite", save_md.json()["content"])

        save_html = self.client.post(
            "/api/session/plan-decision",
            headers=self.headers,
            json={"action": "save", "session_id": session_id, "format": "html"},
        )
        self.assertEqual(save_html.status_code, 200)
        self.assertIn("<html", save_html.json()["content"].lower())

        # Option 3: Handoff WITHOUT confirmation does NOT launch
        no_confirm = self.client.post(
            "/api/session/plan-decision",
            headers=self.headers,
            json={
                "action": "handoff",
                "session_id": session_id,
                "target_agent": "codex",
                "model": "gpt-6.2-sol",
                "reasoning_effort": "high",
                "workspace_path": str(self.root),
                "confirmed_by_user": False,
            },
        )
        self.assertEqual(no_confirm.status_code, 200)
        self.assertFalse(no_confirm.json()["launched"])
        self.assertEqual(len(self.launched), 0)

        # Option 3: Handoff WITH explicit confirmation launches once
        confirmed = self.client.post(
            "/api/session/plan-decision",
            headers=self.headers,
            json={
                "action": "handoff",
                "session_id": session_id,
                "target_agent": "codex",
                "model": "gpt-6.2-sol",
                "reasoning_effort": "high",
                "workspace_path": str(self.root),
                "confirmed_by_user": True,
            },
        )
        self.assertEqual(confirmed.status_code, 200, confirmed.text)
        self.assertTrue(confirmed.json()["launched"])
        self.assertEqual(len(self.launched), 1)

        # Option 2: Revise plan creates a new linked revision session
        rev = self.client.post(
            "/api/session/plan-decision",
            headers=self.headers,
            json={"action": "revise", "session_id": session_id, "revision_note": "Test ekle"},
        )
        self.assertEqual(rev.status_code, 200, rev.text)
        rev_id = rev.json()["result"]["session_id"]
        self.assertNotEqual(rev_id, session_id)
        self._wait_status("awaiting_plan")
        self.client.post("/api/session/stop", headers=self.headers)


if __name__ == "__main__":
    unittest.main()
