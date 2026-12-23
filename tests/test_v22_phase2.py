"""Offline tests for Phase 2: agent_transport, agent_catalog, and AgentBridge."""
from __future__ import annotations

from copy import deepcopy
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from ai_boardroom.agent_bridge import AgentBridge
from ai_boardroom.agent_catalog import (
    AgentCatalogError,
    check_antigravity_readonly_support,
    check_codex_readonly_support,
    discover_agent_catalog,
    parse_agy_models,
    parse_codex_models,
    validate_agent_selection,
)
from ai_boardroom.agent_transport import (
    ANTIGRAVITY_READONLY_DENY_TOOLS,
    NESTED_MCP_ENV,
    AgentCancelled,
    AgentCleanupError,
    AgentTransportError,
    antigravity_readonly_settings,
    build_antigravity_args,
    build_codex_args,
    parse_antigravity_json,
    parse_codex_jsonl,
    run_antigravity_turn,
    run_codex_turn,
    run_managed_process,
    sanitized_agent_env,
)
from ai_boardroom.cli_session import CliSession
from ai_boardroom.config import DEFAULT_CONFIG, DEFAULT_ROUTING
from ai_boardroom.orchestrator import DiscussionEngine
from ai_boardroom.session_service import load_local_agent_sessions


AGY_HELP = """
Usage of agy.exe:
  --conversation  Resume a previous conversation by ID
  --effort  Reasoning effort (none|low|medium|high|xhigh|max)
  --input-format  Input format for print mode (text, stream-json)
  --mode  Execution mode (accept-edits, auto, plan)
  --model  Model
  --output-format  Output format (text, json, stream-json)
  --sandbox  Run in sandbox
  --settings  Session settings JSON
"""

AGY_MODELS = """Fetching available models...
gemini-4-neon-high\tGemini Neon (High)
gemini-4-neon-medium\tGemini Neon (Medium)
claude-opus-5-5-high\tClaude Opus 5.5 (High)
"""

CODEX_EXEC_HELP = "Usage: codex exec --sandbox read-only --ignore-user-config --no-subagents --model MODEL --config K=V"
CODEX_RESUME_HELP = "Usage: codex exec resume --ignore-user-config --model MODEL --config K=V"

PLAN_TEXT = (
    "## Kullan\nYerel SQLite kullanin.\n"
    "## Yap\n1. Kaydi yazin.\n"
    "## Yapma\nSunucu eklemeyin.\n"
    "## Doğrula\nKaydi okuyun."
)


class AgentTransportAndCatalogTests(unittest.TestCase):
    def test_sanitized_env_strips_keys_and_sets_recursion_guard(self):
        env = sanitized_agent_env({
            "PATH": "/bin",
            "OPENAI_API_KEY": "secret-1",
            "OPENROUTER_API_KEY": "secret-2",
            "CUSTOM_API_TOKEN": "secret-3",
            "GH_TOKEN": "ghp_secret",
            "AWS_SECRET_ACCESS_KEY": "aws_secret",
            "GOOGLE_APPLICATION_CREDENTIALS": "/tmp/creds.json",
            "SAFE_VAR": "ok",
        })
        self.assertEqual(env["SAFE_VAR"], "ok")
        self.assertEqual(env[NESTED_MCP_ENV], "1")
        for forbidden in ("OPENAI_API_KEY", "OPENROUTER_API_KEY", "CUSTOM_API_TOKEN",
                          "GH_TOKEN", "AWS_SECRET_ACCESS_KEY", "GOOGLE_APPLICATION_CREDENTIALS"):
            self.assertNotIn(forbidden, env)

    def test_codex_and_antigravity_parsers_and_readonly_checks(self):
        codex_models = parse_codex_models([
            {
                "model": "gpt-6.2-sol",
                "displayName": "GPT-6.2-Sol",
                "inputModalities": ["text"],
                "supportedReasoningEfforts": [{"reasoningEffort": "medium"}, {"reasoningEffort": "high"}],
            },
            {"model": "hidden-model", "hidden": True, "supportedReasoningEfforts": [{"reasoningEffort": "low"}]},
        ])
        self.assertEqual(len(codex_models), 2)
        self.assertEqual(codex_models[1]["effort"], "high")

        agy_models = parse_agy_models(AGY_MODELS, AGY_HELP)
        self.assertEqual(len(agy_models), 3)
        self.assertEqual(agy_models[0]["model"], "gemini-4-neon-high")
        self.assertEqual(agy_models[0]["effort"], "high")

        ok, _ = check_codex_readonly_support(CODEX_EXEC_HELP, CODEX_RESUME_HELP)
        self.assertTrue(ok)
        ok_bad, _ = check_codex_readonly_support("codex exec --model M", CODEX_RESUME_HELP)
        self.assertFalse(ok_bad)

        agy_ok, _, has_sandbox = check_antigravity_readonly_support(AGY_HELP)
        self.assertTrue(agy_ok)
        self.assertTrue(has_sandbox)
        agy_no_sandbox, _, _ = check_antigravity_readonly_support(AGY_HELP.replace("--sandbox", ""))
        self.assertFalse(agy_no_sandbox)
        agy_bad, _, _ = check_antigravity_readonly_support("--print --output-format json --mode (auto) --model --effort")
        self.assertFalse(agy_bad)

    def test_fail_closed_antigravity_never_runs_without_readonly_verification(self):
        called = []

        def fake_proc(*args, **kwargs):
            called.append(args)
            return 0, '{"response": "ok"}', ""

        with self.assertRaises(AgentTransportError) as ctx:
            run_antigravity_turn(
                "agy.exe",
                prompt="hello",
                model="gemini-4-neon-high",
                reasoning_effort="high",
                cwd=".",
                readonly_verified=False,
                process_runner=fake_proc,
            )
        self.assertEqual(ctx.exception.code, "readonly_not_guaranteed")
        self.assertEqual(called, [])

        with self.assertRaises(AgentTransportError) as no_sb:
            run_antigravity_turn(
                "agy.exe",
                prompt="hello",
                model="gemini-4-neon-high",
                reasoning_effort="high",
                cwd=".",
                readonly_verified=True,
                use_sandbox_flag=False,
                process_runner=fake_proc,
            )
        self.assertEqual(no_sb.exception.code, "readonly_not_guaranteed")
        self.assertEqual(called, [])

        settings = antigravity_readonly_settings()
        self.assertEqual(settings["agentMode"], "plan")
        self.assertNotIn("mcpServers", settings)
        self.assertNotIn("mode", settings)
        for tool in ANTIGRAVITY_READONLY_DENY_TOOLS:
            self.assertIn(tool, settings["permissions"]["deny"])
        self.assertIn("mcp(*)", settings["permissions"]["deny"])

        with self.assertRaises(AgentCatalogError) as cat_err:
            validate_agent_selection(
                "antigravity",
                "gemini-4-neon-high",
                "high",
                catalog={
                    "agent": "antigravity",
                    "available": True,
                    "authenticated": True,
                    "readonly_supported": False,
                    "readonly_reason": "Plan kipi yok",
                    "options": [{"model": "gemini-4-neon-high", "effort": "high"}],
                },
            )
        self.assertEqual(cat_err.exception.code, "readonly_not_guaranteed")

    def test_codex_and_antigravity_args_and_output_parsing(self):
        codex_new = build_codex_args("codex.cmd", model="gpt-6.2-sol", reasoning_effort="high",
                                     output_file=Path("out.txt"), cwd=Path("."))
        self.assertIn("--ignore-user-config", codex_new)
        self.assertIn("--no-subagents", codex_new)
        self.assertIn("read-only", codex_new)
        self.assertIn('approval_policy="never"', codex_new)

        codex_resume = build_codex_args("codex.cmd", model="gpt-6.2-sol", reasoning_effort="high",
                                        output_file=Path("out.txt"), cwd=Path("."),
                                        session_id="01a29f2f-2a50-72f2-9bc6-a169ff744c66")
        self.assertIn("resume", codex_resume)
        self.assertIn("--ignore-user-config", codex_resume)

        parsed_codex = parse_codex_jsonl(
            '{"type":"thread.started","thread_id":"01a29f2f-2a50-72f2-9bc6-a169ff744c66"}\n'
            '{"type":"item.completed","item":{"type":"agent_message","text":"Merhaba"}}\n'
            '{"type":"turn.completed","usage":{"input_tokens":10,"output_tokens":5}}\n'
        )
        self.assertEqual(parsed_codex["session_id"], "01a29f2f-2a50-72f2-9bc6-a169ff744c66")
        self.assertEqual(parsed_codex["text"], "Merhaba")

        agy_args = build_antigravity_args("agy.exe", model="gemini-4-neon-high", reasoning_effort="high",
                                          settings_file=Path("ro.json"), session_id="conv-123", use_sandbox_flag=True)
        self.assertIn("--input-format", agy_args)
        self.assertIn("--output-format", agy_args)
        self.assertEqual(agy_args.count("stream-json"), 2)
        self.assertNotIn("--print", agy_args)
        self.assertNotIn("--disable-slash-commands", agy_args)
        self.assertIn("--mode", agy_args)
        self.assertIn("plan", agy_args)
        self.assertIn("--sandbox", agy_args)
        self.assertIn("--conversation", agy_args)

        parsed_agy = parse_antigravity_json('{"conversation_id":"conv-123","response":"Tamam","usage":{"tokens":4}}')
        self.assertEqual(parsed_agy["session_id"], "conv-123")
        self.assertEqual(parsed_agy["text"], "Tamam")

        stream_stdout = (
            '{"event":"init","conversation_id":"effc4860-612b-4d98-aaa8-59da2721b6e6"}\n'
            '{"event":"step_update","step_update":{"conversation_id":"effc4860-612b-4d98-aaa8-59da2721b6e6",'
            '"step_type":"agent_response","text_delta":"Plan hazir"}}\n'
            '{"event":"result","result":{"conversation_id":"effc4860-612b-4d98-aaa8-59da2721b6e6",'
            '"status":"SUCCESS","response":"## Kullan\\nSQLite\\n","usage":{"total_tokens":42}}}\n'
        )
        parsed_stream = parse_antigravity_json(stream_stdout)
        self.assertEqual(parsed_stream["session_id"], "effc4860-612b-4d98-aaa8-59da2721b6e6")
        self.assertEqual(parsed_stream["text"], "## Kullan\nSQLite\n")
        self.assertEqual(parsed_stream["usage"], {"total_tokens": 42})
        self.assertEqual(parsed_stream["errors"], [])

        stream_error = (
            '{"event":"result","result":{"conversation_id":"","status":"ERROR",'
            '"response":"","error":"Quota exceeded"}}\n'
        )
        parsed_err = parse_antigravity_json(stream_error)
        self.assertIn("Quota exceeded", " ".join(parsed_err["errors"]))
        self.assertIsNone(parsed_err["text"])

        truncated_stream = (
            '{"event":"init","conversation_id":"effc4860-612b-4d98-aaa8-59da2721b6e6"}\n'
            '{"event":"step_update","step_update":{"step_type":"agent_response","text_delta":"Yarim metin"}}\n'
        )
        parsed_trunc = parse_antigravity_json(truncated_stream)
        self.assertIsNone(parsed_trunc["text"])
        self.assertTrue(any("result" in err for err in parsed_trunc["errors"]))

        captured = {}

        def fake_agy_proc(args, **kwargs):
            captured["args"] = args
            captured["prompt_text"] = kwargs["prompt_text"]
            return 0, stream_stdout, ""

        turn = run_antigravity_turn(
            "agy.exe",
            prompt="Plan yaz",
            model="gemini-4-neon-high",
            reasoning_effort="high",
            cwd=".",
            readonly_verified=True,
            use_sandbox_flag=True,
            process_runner=fake_agy_proc,
        )
        self.assertEqual(turn["session_id"], "effc4860-612b-4d98-aaa8-59da2721b6e6")
        self.assertEqual(turn["text"], "## Kullan\nSQLite\n")
        sent = json.loads(captured["prompt_text"])
        self.assertEqual(sent, {"event": "user", "message": {"content": "Plan yaz"}})

    def test_discover_agent_catalog_offline(self):
        def fake_cmd(exe, *args):
            if args == ("login", "status"):
                return "Logged in using ChatGPT"
            if args == ("exec", "--help"):
                return CODEX_EXEC_HELP
            if args == ("exec", "resume", "--help"):
                return CODEX_RESUME_HELP
            if args == ("--help",):
                return AGY_HELP
            if args == ("models",):
                return AGY_MODELS
            raise AssertionError(f"Unexpected cmd: {args}")

        codex_cat = discover_agent_catalog(
            "codex",
            executable="codex.cmd",
            command_runner=fake_cmd,
            codex_loader=lambda _exe: [{
                "model": "gpt-6.2-sol",
                "displayName": "GPT-6.2-Sol",
                "supportedReasoningEfforts": [{"reasoningEffort": "high"}],
            }],
        )
        self.assertTrue(codex_cat["authenticated"])
        self.assertTrue(codex_cat["readonly_supported"])
        self.assertEqual(codex_cat["options"][0]["model"], "gpt-6.2-sol")

        agy_cat = discover_agent_catalog("antigravity", executable="agy.exe", command_runner=fake_cmd)
        self.assertTrue(agy_cat["authenticated"])
        self.assertTrue(agy_cat["readonly_supported"])
        self.assertEqual(len(agy_cat["options"]), 3)

    def test_real_subprocess_tree_cancel_and_timeout_cleanup(self):
        """Spawn a parent + grandchild Python tree and verify Job Object / killpg kills both."""
        with tempfile.TemporaryDirectory() as tmp:
            pid_file = Path(tmp) / "grandchild.pid"
            child_script = (
                "import subprocess, sys, time; from pathlib import Path; "
                f"p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); "
                f"Path({str(pid_file)!r}).write_text(str(p.pid), encoding='utf-8'); "
                "time.sleep(60)"
            )
            cancel = threading.Event()

            def trigger_cancel():
                deadline = time.monotonic() + 5.0
                while time.monotonic() < deadline and not pid_file.exists():
                    time.sleep(0.02)
                cancel.set()

            killer = threading.Thread(target=trigger_cancel, daemon=True)
            killer.start()
            with self.assertRaises(AgentCancelled):
                run_managed_process(
                    [sys.executable, "-c", child_script],
                    timeout_seconds=15.0,
                    cancel_event=cancel,
                )
            killer.join(timeout=2.0)
            self.assertTrue(pid_file.exists())
            grandchild_pid = int(pid_file.read_text(encoding="utf-8").strip())
            # Give OS a moment to reap the terminated grandchild.
            deadline = time.monotonic() + 3.0
            alive = True
            while time.monotonic() < deadline:
                if os.name == "nt":
                    import ctypes
                    handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, grandchild_pid)
                    if not handle:
                        alive = False
                        break
                    code = ctypes.c_ulong()
                    ok = ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
                    ctypes.windll.kernel32.CloseHandle(handle)
                    if ok and code.value != 259:  # STILL_ACTIVE
                        alive = False
                        break
                else:
                    try:
                        os.kill(grandchild_pid, 0)
                    except OSError:
                        alive = False
                        break
                time.sleep(0.05)
            self.assertFalse(alive, "Grandchild process survived process-tree cancellation")


class AgentBridgeIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.cfg = deepcopy(DEFAULT_CONFIG)
        self.cfg["routing"] = {**DEFAULT_ROUTING}
        guard = patch.object(DiscussionEngine, "_raw_call", side_effect=AssertionError("Network forbidden"))
        guard.start()
        self.addCleanup(guard.stop)

    @staticmethod
    def _fake_catalog(agent, executable=None):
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

    def _wait_status(self, cli, status, timeout=5.0):
        paused_states = {"paused", "round_incomplete", "awaiting_plan"}
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            snap = cli.status()
            if snap["state"] and snap["state"]["status"] == status:
                if status not in paused_states or snap["is_paused"]:
                    return snap
            time.sleep(0.01)
        self.fail(f"Status {status} not reached; latest={cli.status()['state']}")

    def test_hybrid_cli_agent_and_external_with_isolated_role_sessions(self):
        calls = []
        session_counter = {"codex": 0, "antigravity": 0}

        def fake_runner(agent, executable, **kwargs):
            calls.append({"agent": agent, "model": kwargs["model"], "effort": kwargs["reasoning_effort"],
                          "session_id": kwargs["session_id"], "has_sys": kwargs["system_prompt"] is not None})
            sid = kwargs["session_id"]
            if not sid:
                session_counter[agent] += 1
                sid = f"secret-{agent}-session-{session_counter[agent]}"
            if kwargs["system_prompt"] is None:
                text = PLAN_TEXT
            else:
                text = (
                    f"{agent} gorusu.\n---META---\n"
                    f"KARAR: Yerel SQLite\nGÖRÜŞ: Depolama | SQLite | Sade"
                )
            return {
                "text": text,
                "session_id": sid,
                "session_key": "thread_id" if agent == "codex" else "conversation_id",
                "model": kwargs["model"],
                "reasoning_effort": kwargs["reasoning_effort"],
                "usage": None,
            }

        activities = []
        bridge = AgentBridge(
            workspace_dir=self.root,
            discoverer=self._fake_catalog,
            executable_finder=lambda agent: f"/fake/{agent}",
            turn_runner=fake_runner,
            on_activity=activities.append,
        )
        events = []
        cli = CliSession(events.append, config_loader=lambda: self.cfg, sessions_dir=self.root, agent_bridge=bridge)
        self.addCleanup(cli.close)

        # Two Codex cli_agent roles + one external host role + one Antigravity cli_agent chair!
        participants = [
            {"name": "Mimar", "role": "Mimari", "kind": "cli_agent", "agent": "codex",
             "model": "gpt-6.2-sol", "reasoning_effort": "high"},
            {"name": "Eleştirmen", "role": "Risk", "kind": "cli_agent", "agent": "codex",
             "model": "gpt-6.2-sol", "reasoning_effort": "high"},
            {"name": "AnaAjan", "role": "Koordinatör", "kind": "external", "agent": "antigravity"},
        ]
        chair = {"kind": "cli_agent", "agent": "antigravity", "model": "gemini-4-neon-high", "reasoning_effort": "high"}

        cli.start(project="Hibrit oturum testi", participants=participants, chair=chair, rounds=2, mode="paid")

        # Round 1: Mimar & Elestirmen auto-run via AgentBridge; AnaAjan waits for host!
        deadline = time.monotonic() + 5.0
        ext_req = None
        while time.monotonic() < deadline:
            pending = cli.status()["pending_participant_request"]
            if pending and pending["kind"] == "external" and pending["speaker"] == "AnaAjan":
                ext_req = pending
                break
            time.sleep(0.01)
        self.assertIsNotNone(ext_req)
        cli.submit_participant_response(
            cli.session_id, ext_req["participant_request_id"],
            "Ana ajan 1. tur gorusu.\n---META---\nGÖRÜŞ: Depolama | SQLite | Uygun",
            prompt_digest=ext_req["prompt_digest"],
        )
        self._wait_status(cli, "paused")

        # Round 2: same Codex roles resume their own independent thread_ids!
        cli.continue_round()
        deadline = time.monotonic() + 5.0
        ext_req2 = None
        while time.monotonic() < deadline:
            pending = cli.status()["pending_participant_request"]
            if pending and pending["kind"] == "external" and pending["round"] == 2:
                ext_req2 = pending
                break
            time.sleep(0.01)
        self.assertIsNotNone(ext_req2)
        cli.submit_participant_response(
            cli.session_id, ext_req2["participant_request_id"],
            "Ana ajan 2. tur gorusu.\n---META---\nGÖRÜŞ: Depolama | SQLite | Onay",
            prompt_digest=ext_req2["prompt_digest"],
        )
        self._wait_status(cli, "awaiting_plan")
        cli.approve()
        cli.worker.join(timeout=5.0)
        self.assertFalse(cli.worker.is_alive())
        state = cli.status()["state"]
        self.assertEqual(state["status"], "completed")

        # Verify per-role session continuity: 2 separate Codex sessions reused in round 2!
        codex_calls = [c for c in calls if c["agent"] == "codex"]
        self.assertEqual(len(codex_calls), 4)
        self.assertIsNone(codex_calls[0]["session_id"])
        self.assertIsNone(codex_calls[1]["session_id"])
        self.assertEqual(codex_calls[2]["session_id"], "secret-codex-session-1")
        self.assertEqual(codex_calls[3]["session_id"], "secret-codex-session-2")

        # Verify local storage kept real IDs while exported state has ZERO leakage!
        local_map = load_local_agent_sessions(cli.engine.session_path)
        self.assertEqual(local_map["participant-1"]["thread_id"], "secret-codex-session-1")
        self.assertEqual(local_map["participant-2"]["thread_id"], "secret-codex-session-2")
        self.assertEqual(local_map["chair"]["conversation_id"], "secret-antigravity-session-1")
        exported_json = json.dumps(cli.export("json")["content"], ensure_ascii=False)
        self.assertNotIn("secret-codex-session", exported_json)
        self.assertNotIn("secret-antigravity-session", exported_json)
        self.assertTrue(any(act["event"] == "attempt" for act in activities))

    def test_quota_failure_pauses_round_without_switching_model_and_cleanup_blocks_next(self):
        attempts = []

        def failing_runner(agent, executable, **kwargs):
            attempts.append((agent, kwargs["model"]))
            if len(attempts) == 1:
                raise AgentTransportError("quota_exceeded", "Abonelik kotası doldu.", retryable=False)
            raise AgentCleanupError()

        bridge = AgentBridge(
            workspace_dir=self.root,
            discoverer=self._fake_catalog,
            executable_finder=lambda agent: f"/fake/{agent}",
            turn_runner=failing_runner,
        )
        cli = CliSession(lambda _e: None, config_loader=lambda: self.cfg, sessions_dir=self.root, agent_bridge=bridge)
        self.addCleanup(cli.close)

        participants = [
            {"name": "Mimar", "role": "Mimari", "kind": "cli_agent", "agent": "codex",
             "model": "gpt-6.2-sol", "reasoning_effort": "high"},
        ]
        chair = {"kind": "cli_agent", "agent": "antigravity", "model": "gemini-4-neon-high", "reasoning_effort": "high"}
        cli.start(project="Kota hatası testi", participants=participants, chair=chair, rounds=1, mode="paid")

        snap = self._wait_status(cli, "round_incomplete")
        self.assertEqual(attempts, [("codex", "gpt-6.2-sol")])
        self.assertEqual(snap["state"]["round_failures"][0]["error_code"], "quota_exceeded")

        # User explicitly retries -> triggers AgentCleanupError -> blocks further calls!
        cli.continue_round()
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            state = cli.status()["state"]
            if len(state["round_failures"]) >= 2 and cli.status()["is_paused"]:
                break
            time.sleep(0.01)
        self.assertEqual(cli.status()["state"]["round_failures"][-1]["error_code"], "cleanup_failed")
        self.assertTrue(bridge._cleanup_blocked)

        # Next attempt is immediately refused without calling failing_runner again!
        cli.continue_round()
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            state = cli.status()["state"]
            if len(state["round_failures"]) >= 3 and cli.status()["is_paused"]:
                break
            time.sleep(0.01)
        self.assertEqual(len(attempts), 2)
        self.assertEqual(cli.status()["state"]["round_failures"][-1]["error_code"], "cleanup_failed")

    def test_rejected_response_does_not_overwrite_session_id_and_catalog_cleanup_propagates(self):
        def meta_only_runner(agent, executable, **kwargs):
            return {
                "text": "---META---\nGÖRÜŞ: Depolama | SQLite | Sade",
                "session_id": "should-not-be-saved",
                "session_key": "thread_id",
                "model": kwargs["model"],
                "reasoning_effort": kwargs["reasoning_effort"],
                "usage": None,
            }

        bridge = AgentBridge(
            workspace_dir=self.root,
            discoverer=self._fake_catalog,
            executable_finder=lambda agent: f"/fake/{agent}",
            turn_runner=meta_only_runner,
        )
        cli = CliSession(lambda _e: None, config_loader=lambda: self.cfg, sessions_dir=self.root, agent_bridge=bridge)
        self.addCleanup(cli.close)
        participants = [
            {"name": "Mimar", "role": "Mimari", "kind": "cli_agent", "agent": "codex",
             "model": "gpt-6.2-sol", "reasoning_effort": "high"},
        ]
        chair = {"kind": "cli_agent", "agent": "antigravity", "model": "gemini-4-neon-high", "reasoning_effort": "high"}
        cli.start(project="Reddedilen yanit testi", participants=participants, chair=chair, rounds=1, mode="paid")
        self._wait_status(cli, "round_incomplete")
        self.assertEqual(load_local_agent_sessions(cli.engine.session_path), {})

        # Verify AgentCleanupError propagates out of discover_agent_catalog without being swallowed.
        with self.assertRaises(AgentCleanupError):
            discover_agent_catalog(
                "codex",
                executable="codex.cmd",
                command_runner=lambda *_a, **_kw: (_ for _ in ()).throw(AgentCleanupError()),
            )

    def test_effort_scaled_timeout_and_custom_override(self):
        from ai_boardroom.agent_transport import recommended_timeout_for_effort

        self.assertEqual(recommended_timeout_for_effort("low"), 240.0)
        self.assertEqual(recommended_timeout_for_effort("medium"), 300.0)
        self.assertEqual(recommended_timeout_for_effort("high"), 420.0)
        self.assertEqual(recommended_timeout_for_effort("xhigh"), 600.0)
        self.assertEqual(recommended_timeout_for_effort("max"), 600.0)
        # Explicit caller override (e.g., short test timeout) is never silently inflated
        self.assertEqual(recommended_timeout_for_effort("high", base_timeout=15.0), 15.0)


if __name__ == "__main__":
    unittest.main()
