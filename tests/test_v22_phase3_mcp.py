"""Offline unit and real stdio subprocess tests for the Phase 3 MCP server."""
from __future__ import annotations

import asyncio
from copy import deepcopy
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

from ai_boardroom.agent_bridge import AgentBridge
from ai_boardroom.agent_transport import NESTED_MCP_ENV, AgentCleanupError
from ai_boardroom.config import DEFAULT_CONFIG, DEFAULT_ROUTING
from ai_boardroom.mcp_server import BoardroomMcpApp, McpToolError
from ai_boardroom.orchestrator import DiscussionEngine
from ai_boardroom.session_service import save_local_agent_session


PLAN_TEXT = (
    "## Kullan\nYerel SQLite kullanin.\n"
    "## Yap\n1. Tek dosyada kayit tutun.\n"
    "## Yapma\nSunucu eklemeyin.\n"
    "## Doğrula\nKaydi okuyun.\n"
    "---PLAN-KONTROL---\n"
    "KAPSAM: K0 | KARŞILANDI | Kullan | Yerel SQLite kullanin."
)


def _fake_discoverer(agent, executable=None, cancel_event=None):
    if agent == "codex":
        return {
            "agent": "codex",
            "available": True,
            "authenticated": True,
            "readonly_supported": True,
            "readonly_reason": "ok",
            "use_sandbox_flag": False,
            "options": [{"model": "gpt-6.2-sol", "effort": "high", "label": "GPT-6.2-Sol (high)"}],
            "error": None,
        }
    return {
        "agent": "antigravity",
        "available": True,
        "authenticated": True,
        "readonly_supported": True,
        "readonly_reason": "ok",
        "use_sandbox_flag": True,
        "options": [{"model": "gemini-4-neon-high", "effort": "high", "label": "Gemini Neon (High)"}],
        "error": None,
    }


def _extract_structured(result):
    if isinstance(result, tuple) and len(result) == 2 and isinstance(result[1], dict):
        return result[1]
    if hasattr(result, "structured_content") and result.structured_content is not None:
        return result.structured_content
    if hasattr(result, "structuredContent") and result.structuredContent is not None:
        return result.structuredContent
    content = getattr(result, "content", result)
    if isinstance(content, list) and content:
        text = getattr(content[0], "text", "")
        return json.loads(text)
    raise AssertionError(f"Cannot decode MCP tool result: {result!r}")


class McpServerInProcessTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.cfg = deepcopy(DEFAULT_CONFIG)
        self.cfg["routing"] = {**DEFAULT_ROUTING}
        guard = patch.object(DiscussionEngine, "_raw_call", side_effect=AssertionError("Network forbidden"))
        guard.start()
        self.addCleanup(guard.stop)

    def _make_app(self):
        def fake_turn(agent, executable, **kwargs):
            return {
                "text": f"CLI ajan gorusu (secret-{agent}-id-1).\n---META---\nKARAR: Yerel SQLite\nGÖRÜŞ: Depolama | SQLite | Sade",
                "session_id": f"secret-{agent}-id-1",
                "session_key": "thread_id" if agent == "codex" else "conversation_id",
                "model": kwargs["model"],
                "reasoning_effort": kwargs["reasoning_effort"],
                "usage": None,
            }

        bridge = AgentBridge(
            workspace_dir=self.root,
            discoverer=_fake_discoverer,
            executable_finder=lambda agent: f"/fake/{agent}",
            turn_runner=fake_turn,
        )
        app = BoardroomMcpApp(
            config_loader=lambda: deepcopy(self.cfg),
            sessions_dir=self.root,
            workspace_dir=self.root,
            agent_bridge=bridge,
            agent_discoverer=_fake_discoverer,
            catalog_reader=lambda: {
                "checked_at": "2026-12-22T00:00:00Z",
                "models": [
                    {"provider": "openrouter", "id": "demo/free:free", "name": "Demo Free", "tier": "free"},
                    {"provider": "openrouter", "id": "demo/paid", "name": "Demo Paid", "tier": "paid"},
                ],
            },
        )
        self.addCleanup(app.close)
        return app

    def test_full_hybrid_mcp_lifecycle_tools_resources_prompts_and_handoff(self):
        app = self._make_app()

        async def scenario():
            tools = await app.server.list_tools()
            tool_names = {t.name for t in tools}
            expected = {
                "boardroom_list_agents", "boardroom_list_models", "boardroom_configure_roster",
                "boardroom_start", "boardroom_resume", "boardroom_status", "boardroom_wait",
                "boardroom_message", "boardroom_continue", "boardroom_extra_round",
                "boardroom_request_plan", "boardroom_submit_participant_response",
                "boardroom_submit_chair_plan", "boardroom_plan_decision",
                "boardroom_stop", "boardroom_export", "boardroom_history",
            }
            self.assertTrue(expected <= tool_names)

            agents = _extract_structured(await app.server.call_tool("boardroom_list_agents", {}))
            self.assertTrue(agents["agents"]["codex"]["readonly_supported"])
            self.assertTrue(agents["agents"]["antigravity"]["readonly_supported"])

            free_models = _extract_structured(await app.server.call_tool("boardroom_list_models", {"mode": "free"}))
            self.assertEqual([m["id"] for m in free_models["models"]], ["demo/free:free"])

            # Hybrid board: Codex cli_agent participant + Antigravity external host participant + external chair
            started = _extract_structured(await app.server.call_tool("boardroom_start", {
                "project": "MCP entegrasyon testi",
                "participants": [
                    {"name": "CodexUye", "role": "Mimar", "kind": "cli_agent", "agent": "codex",
                     "model": "gpt-6.2-sol", "reasoning_effort": "high"},
                    {"name": "HostUye", "role": "Eleştirmen", "kind": "external", "agent": "antigravity",
                     "model": "gemini-4-neon-high", "reasoning_effort": "high"},
                ],
                "chair": {"kind": "external", "agent": "antigravity",
                          "model": "gemini-4-neon-high", "reasoning_effort": "high"},
                "rounds": 1,
                "mode": "paid",
                "allow_paid": False,
            }))
            sid = started["session_id"]
            self.assertTrue(sid)

            # Wait until CodexUye completes via AgentBridge and HostUye is requested
            seq = 0
            pending_part = None
            for _ in range(20):
                waited = _extract_structured(await app.server.call_tool(
                    "boardroom_wait", {"since_seq": seq, "timeout_seconds": 1.0}
                ))
                seq = waited["latest_seq"]
                req = waited["pending_participant_request"]
                if req and req["kind"] == "external" and req["speaker"] == "HostUye":
                    pending_part = req
                    break
            self.assertIsNotNone(pending_part)

            # Prompt template works for external participant
            prompt_res = await app.server.get_prompt("boardroom_participant_turn", {"speaker": "HostUye"})
            self.assertIn(pending_part["participant_request_id"], str(prompt_res))

            # Idempotent external participant submission
            sub_args = {
                "session_id": sid,
                "participant_request_id": pending_part["participant_request_id"],
                "prompt_digest": pending_part["prompt_digest"],
                "text": "Host gorusu.\n---META---\nDESTEK: D1 | Uygun\nGÖRÜŞ: Depolama | SQLite | Onay",
                "model": "gemini-4-neon-high",
                "reasoning_effort": "high",
            }
            r1 = _extract_structured(await app.server.call_tool("boardroom_submit_participant_response", sub_args))
            r2 = _extract_structured(await app.server.call_tool("boardroom_submit_participant_response", sub_args))
            self.assertEqual(r1, r2)

            # Wait for awaiting_plan
            for _ in range(20):
                waited = _extract_structured(await app.server.call_tool(
                    "boardroom_wait", {"since_seq": seq, "timeout_seconds": 1.0}
                ))
                seq = waited["latest_seq"]
                if waited["status"] == "awaiting_plan" and waited["is_paused"]:
                    break
            self.assertEqual(waited["next_action"], "request_plan_or_extra_round")

            # Request plan generation (separate from plan acceptance!)
            _extract_structured(await app.server.call_tool("boardroom_request_plan", {"session_id": sid}))

            pending_chair = None
            for _ in range(20):
                waited = _extract_structured(await app.server.call_tool(
                    "boardroom_wait", {"since_seq": seq, "timeout_seconds": 1.0}
                ))
                seq = waited["latest_seq"]
                if waited["pending_chair_request"]:
                    pending_chair = waited["pending_chair_request"]
                    break
            self.assertIsNotNone(pending_chair)

            chair_prompt = await app.server.get_prompt("boardroom_chair_plan", {})
            self.assertIn(pending_chair["chair_request_id"], str(chair_prompt))

            _extract_structured(await app.server.call_tool("boardroom_submit_chair_plan", {
                "session_id": sid,
                "chair_request_id": pending_chair["chair_request_id"],
                "prompt_digest": pending_chair["prompt_digest"],
                "text": PLAN_TEXT,
                "model": "gemini-4-neon-high",
                "reasoning_effort": "high",
            }))

            for _ in range(20):
                status = _extract_structured(await app.server.call_tool("boardroom_status", {}))
                if (status["state"] or {}).get("status") == "completed" and not status["active"]:
                    break
                await asyncio.sleep(0.05)
            self.assertEqual(status["state"]["status"], "completed")
            self.assertEqual(status["next_action"], "plan_decision_save_revise_or_handoff")

            # Resources: sessions list, sanitized state (NO secret-codex-id!), export.md
            save_local_agent_session(app.session.engine.session_path, "chair", {"conversation_id": "secret-chair-conv-9"})
            res_state = await app.server.read_resource(f"boardroom://sessions/{sid}/state")
            res_state_text = str(res_state)
            self.assertNotIn("secret-codex-id-1", res_state_text)
            self.assertNotIn("secret-chair-conv-9", res_state_text)

            res_md = await app.server.read_resource(f"boardroom://sessions/{sid}/export.md")
            self.assertIn("Yerel SQLite", str(res_md))
            self.assertNotIn("secret-codex-id-1", str(res_md))
            self.assertNotIn("secret-chair-conv-9", str(res_md))

            # Post-plan 3 options: save, handoff (never starts coding!), revise
            saved = _extract_structured(await app.server.call_tool(
                "boardroom_plan_decision", {"session_id": sid, "action": "save", "format": "md"}
            ))
            self.assertEqual(saved["action"], "save")

            handoff = _extract_structured(await app.server.call_tool(
                "boardroom_plan_decision",
                {"session_id": sid, "action": "handoff", "target_agent": "antigravity"},
            ))
            self.assertFalse(handoff["coding_started"])
            self.assertTrue(handoff["requires_explicit_user_approval"])
            self.assertTrue(handoff["plan_digest"])

            revised = _extract_structured(await app.server.call_tool(
                "boardroom_plan_decision",
                {"session_id": sid, "action": "revise", "revision_note": "Test maddesini netleştir."},
            ))
            self.assertEqual(revised["revised_from"], sid)
            self.assertEqual(revised["plan_version"], 2)
            await app.server.call_tool("boardroom_stop", {"session_id": revised["session_id"]})

        asyncio.run(scenario())

    def test_nested_mcp_recursion_guard_blocks_start(self):
        app = self._make_app()
        with patch.dict(os.environ, {NESTED_MCP_ENV: "1"}):
            async def call_start():
                return await app.server.call_tool("boardroom_start", {"project": "Nested attempt"})
            with self.assertRaises(Exception) as ctx:
                asyncio.run(call_start())
            self.assertIn("nested_mcp_forbidden", str(ctx.exception))

    def test_spoofing_cli_agent_via_mcp_is_rejected_and_catalog_cleanup_blocks_bridge(self):
        import threading

        gate = threading.Event()
        entered = threading.Event()

        def slow_turn(agent, executable, **kwargs):
            entered.set()
            gate.wait(5.0)
            return {
                "text": "Gerçek yanıt.\n---META---\nGÖRÜŞ: Test | Tamam | Gerekce",
                "session_id": "secret-codex-slow",
                "session_key": "thread_id",
                "model": kwargs["model"],
                "reasoning_effort": kwargs["reasoning_effort"],
                "usage": None,
            }

        bridge = AgentBridge(
            workspace_dir=self.root,
            discoverer=_fake_discoverer,
            executable_finder=lambda agent: f"/fake/{agent}",
            turn_runner=slow_turn,
        )
        app = BoardroomMcpApp(
            config_loader=lambda: deepcopy(self.cfg),
            sessions_dir=self.root,
            workspace_dir=self.root,
            agent_bridge=bridge,
            agent_discoverer=_fake_discoverer,
        )
        self.addCleanup(app.close)

        async def scenario():
            started = _extract_structured(await app.server.call_tool("boardroom_start", {
                "project": "Spoof koruması testi",
                "participants": [
                    {"name": "CodexUye", "role": "Mimar", "kind": "cli_agent", "agent": "codex",
                     "model": "gpt-6.2-sol", "reasoning_effort": "high"},
                ],
                "chair": {"kind": "external", "agent": "antigravity"},
                "rounds": 1,
                "mode": "paid",
            }))
            sid = started["session_id"]
            self.assertTrue(entered.wait(5.0))
            status = _extract_structured(await app.server.call_tool("boardroom_status", {}))
            req = status["pending_participant_request"]
            self.assertEqual(req["kind"], "cli_agent")
            with self.assertRaises(Exception) as err:
                await app.server.call_tool("boardroom_submit_participant_response", {
                    "session_id": sid,
                    "participant_request_id": req["participant_request_id"],
                    "prompt_digest": req["prompt_digest"],
                    "text": "Sahte yanıt",
                    "model": "gpt-6.2-sol",
                    "reasoning_effort": "high",
                })
            self.assertIn("invalid_state", str(err.exception))
            gate.set()
            await app.server.call_tool("boardroom_stop", {"session_id": sid})

        asyncio.run(scenario())

        # Catalog AgentCleanupError must block the bridge
        broken_bridge = AgentBridge(
            workspace_dir=self.root,
            discoverer=lambda *_a, **_kw: (_ for _ in ()).throw(AgentCleanupError()),
            executable_finder=lambda agent: f"/fake/{agent}",
        )
        broken_app = BoardroomMcpApp(
            config_loader=lambda: deepcopy(self.cfg),
            sessions_dir=self.root,
            workspace_dir=self.root,
            agent_bridge=broken_bridge,
        )
        self.addCleanup(broken_app.close)
        with self.assertRaises(Exception) as err:
            asyncio.run(broken_app.server.call_tool("boardroom_list_agents", {"agent": "codex"}))
        self.assertIn("cleanup_failed", str(err.exception))
        self.assertTrue(broken_bridge._cleanup_blocked)


class McpStdioSubprocessTests(unittest.TestCase):
    def test_real_stdio_client_handshake_and_tools(self):
        """Launch real python -m ai_boardroom.mcp_server over stdio and verify JSON-RPC 2.0 protocol."""
        with tempfile.TemporaryDirectory() as tmp:
            sessions_dir = Path(tmp) / "sessions"
            sessions_dir.mkdir()
            env = {
                **os.environ,
                "PYTHONUTF8": "1",
                "PYTHONDONTWRITEBYTECODE": "1",
            }
            env.pop(NESTED_MCP_ENV, None)
            params = StdioServerParameters(
                command=sys.executable,
                args=["-B", "-m", "ai_boardroom.mcp_server", "--sessions-dir", str(sessions_dir), "--workspace-dir", tmp],
                env=env,
            )

            async def run_client():
                async with stdio_client(params) as (read, write):
                    async with ClientSession(read, write) as client:
                        init = await client.initialize()
                        self.assertEqual(init.server_info.name, "ai-boardroom")
                        tools = await client.list_tools()
                        names = {t.name for t in tools.tools}
                        self.assertIn("boardroom_start", names)
                        self.assertIn("boardroom_plan_decision", names)
                        hist = await client.call_tool("boardroom_history", {})
                        decoded = _extract_structured(hist)
                        self.assertEqual(decoded["sessions"], [])
                        status = await client.call_tool("boardroom_status", {})
                        st = _extract_structured(status)
                        self.assertEqual(st["next_action"], "start_or_resume")
                        res = await client.read_resource("boardroom://sessions")
                        self.assertIn("sessions", str(res))

            asyncio.run(run_client())


if __name__ == "__main__":
    unittest.main()
