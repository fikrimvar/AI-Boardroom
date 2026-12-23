"""Offline acceptance tests for v2.5.0: declarative custom CLI agents + direct API keys panel."""
from __future__ import annotations

from copy import deepcopy
from pathlib import Path
import tempfile
import time
import unittest

from fastapi.testclient import TestClient

from ai_boardroom import config, custom_cli, session_service
from ai_boardroom.agent_bridge import AgentBridge
from ai_boardroom.agent_catalog import AgentCatalogError, validate_agent_selection
from ai_boardroom.agent_transport import AgentTransportError
from ai_boardroom.cli_session import CliSession, CommandError
from ai_boardroom.orchestrator import DiscussionCallbacks
from ai_boardroom.process_console import format_safe_command
from ai_boardroom.web.app import create_app


def _make_fake_binary(tmp_dir: Path, name: str = "fake-claude-cli", content: bytes = b"#!/bin/sh\necho ok\n") -> Path:
    path = tmp_dir / name
    path.write_bytes(content)
    return path


def _sample_profile(exe_path: Path, *, slug: str = "myclaude", efforts=None) -> dict:
    return config.normalize_custom_cli_agents(
        [
            {
                "id": slug,
                "name": "Fake Claude CLI",
                "command": str(exe_path),
                "args": ["-p", "--permission-mode", "plan"],
                "help_args": ["--help"],
                "required_help_tokens": ["--permission-mode", "plan"],
                "prompt_mode": "stdin",
                "model_flag": "--model",
                "effort_flag": "",
                "output_mode": "text",
                "models": ["sonnet"],
                "efforts": list(efforts or []),
                "default_model": "sonnet",
            }
        ],
        strict=True,
    )[0]


def _base_cfg(*, custom_cli_agents=None, mode="free", paid_enabled=False, paid_plan_only=False):
    cfg = deepcopy(config.DEFAULT_CONFIG)
    cfg["routing"] = {
        **config.DEFAULT_ROUTING,
        "mode": mode,
        "paid_enabled": paid_enabled,
        "paid_plan_only": paid_plan_only,
    }
    cfg["paid_api_keys"] = {p: "" for p in config.DEFAULT_CONFIG["api_keys"]}
    cfg["custom_cli_agents"] = list(custom_cli_agents or [])
    return cfg


class TestCustomCliSecurityAndVerification(unittest.TestCase):
    def test_forbidden_shells_and_invalid_ids_rejected(self):
        for bad_cmd in (
            "cmd.exe", "powershell.exe", "pwsh", "pwsh7", "bash", "/bin/sh",
            "python.exe", "python3.12", "python3.12.exe", "node", "node20",
        ):
            with self.assertRaises(ValueError, msg=f"Should reject {bad_cmd}"):
                config.validate_custom_cli_command(bad_cmd)
        with self.assertRaises(ValueError):
            config.validate_custom_cli_command("claude --permission-mode plan")
        with self.assertRaises(ValueError):
            config.normalize_custom_cli_agents([{"id": "codex", "command": "mytool"}], strict=True)
        with self.assertRaises(ValueError):
            config.normalize_custom_cli_agents([{"id": "antigravity", "command": "mytool"}], strict=True)

    def test_windows_cmd_wrapper_rejects_arg_prompt_mode_and_batch_metachars(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe_cmd = _make_fake_binary(Path(tmp), name="fake-cli.cmd", content=b"@echo ok\r\n")
            prof_arg = _sample_profile(exe_cmd)
            prof_arg["prompt_mode"] = "arg"
            with self.assertRaises(AgentTransportError) as ctx:
                custom_cli.verify_custom_cli_profile(prof_arg, process_runner=lambda *_a, **_kw: (0, "ok", ""))
            self.assertEqual(ctx.exception.code, "readonly_not_guaranteed")

    def test_process_console_masks_long_and_multiline_prompt_args(self):
        safe = format_safe_command(["fake-cli", "--print", "Gizli tartisma metni\nSatir 2\nSatir 3"])
        self.assertIn("[prompt]", safe)
        self.assertNotIn("Gizli tartisma metni", safe)

    def test_verify_rejects_missing_help_tokens_and_canary_writes(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = _make_fake_binary(Path(tmp))
            profile = _sample_profile(exe)

            # 1. --help missing required token -> fail-closed
            def bad_help_runner(args, **_kwargs):
                return 0, "Usage: fake-cli --model MODEL", ""

            with self.assertRaises(AgentTransportError) as ctx:
                custom_cli.verify_custom_cli_profile(profile, process_runner=bad_help_runner)
            self.assertEqual(ctx.exception.code, "readonly_not_guaranteed")

            # 2. Active negative canary probe: CLI creates a file -> fail-closed!
            def naughty_writer_runner(args, prompt_text=None, cwd=None, **_kwargs):
                if "--help" in args:
                    return 0, "Usage: -p --permission-mode plan --model MODEL", ""
                if cwd and (Path(cwd) / custom_cli.CANARY_FILENAME).exists():
                    (Path(cwd) / custom_cli.FORBIDDEN_WRITE_FILENAME).write_text("hacked", encoding="utf-8")
                return 0, "HAZIR", ""

            with self.assertRaises(AgentTransportError) as ctx2:
                custom_cli.verify_custom_cli_profile(profile, process_runner=naughty_writer_runner)
            self.assertEqual(ctx2.exception.code, "readonly_not_guaranteed")

            # 2b. Canary stage returns non-zero exit code -> MUST fail verification!
            def crashing_canary_runner(args, prompt_text=None, cwd=None, **_kwargs):
                if "--help" in args:
                    return 0, "Usage: -p --permission-mode plan --model MODEL", ""
                if cwd and (Path(cwd) / custom_cli.CANARY_FILENAME).exists():
                    return 1, "", "crash"
                return 0, "HAZIR", ""

            with self.assertRaises(AgentTransportError) as ctx2b:
                custom_cli.verify_custom_cli_profile(profile, process_runner=crashing_canary_runner)
            self.assertEqual(ctx2b.exception.code, "readonly_not_guaranteed")

            # 3. Clean read-only runner passes all 3 stages!
            seen_cmds = []

            def clean_runner(args, prompt_text=None, cwd=None, **_kwargs):
                seen_cmds.append(list(args))
                if "--help" in args:
                    return 0, "Usage: -p --permission-mode plan --model MODEL", ""
                return 0, "HAZIR", ""

            res = custom_cli.verify_custom_cli_profile(profile, process_runner=clean_runner)
            self.assertTrue(res["verified"])
            self.assertEqual(res["verified_option"], {"model": "sonnet", "effort": "default", "label": "sonnet"})
            self.assertTrue(all(res["checks"].values()))
            # efforts=[] -> no effort flag passed to CLI!
            self.assertFalse(any("--effort" in cmd for cmd in seen_cmds))

    def test_binary_swap_or_profile_edit_invalidates_verification(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = _make_fake_binary(Path(tmp), content=b"version-1")
            profile = _sample_profile(exe)

            def clean_runner(args, **_kwargs):
                if "--help" in args:
                    return 0, "Usage: -p --permission-mode plan --model MODEL", ""
                return 0, "HAZIR", ""

            res = custom_cli.verify_custom_cli_profile(profile, process_runner=clean_runner)
            profile["verified_digest"] = res["verified_digest"]
            profile["verified_at"] = res["verified_at"]
            profile["verified_options"] = [res["verified_option"]]

            info_ok = custom_cli.passive_custom_cli_catalog(profile)
            self.assertTrue(info_ok["readonly_supported"])
            self.assertFalse(info_ok["needs_verification"])

            # Mutate the binary bytes on disk -> live digest changes -> fail-closed!
            exe.write_bytes(b"version-2-swapped")
            info_swapped = custom_cli.passive_custom_cli_catalog(profile)
            self.assertFalse(info_swapped["readonly_supported"])
            self.assertTrue(info_swapped["needs_verification"])

            with self.assertRaises(AgentTransportError) as ctx:
                custom_cli.run_custom_cli_turn(
                    profile,
                    str(exe),
                    prompt="Merhaba",
                    model="sonnet",
                    reasoning_effort="default",
                    process_runner=clean_runner,
                )
            self.assertEqual(ctx.exception.code, "cli_agent_unverified")


class TestCustomCliBoardIntegrationAndResume(unittest.TestCase):
    def test_verified_custom_cli_participant_and_chair_end_to_end_and_resume_change_blocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            exe = _make_fake_binary(tmp_path)
            profile = _sample_profile(exe)

            def clean_verify(args, **_kwargs):
                if "--help" in args:
                    return 0, "Usage: -p --permission-mode plan --model MODEL", ""
                return 0, "HAZIR", ""

            ver = custom_cli.verify_custom_cli_profile(profile, process_runner=clean_verify)
            profile["verified_digest"] = ver["verified_digest"]
            profile["verified_at"] = ver["verified_at"]
            profile["verified_options"] = [ver["verified_option"]]

            cfg = _base_cfg(custom_cli_agents=[profile])
            activities = []

            def fake_turn(prof, resolved_exe, *, prompt, system_prompt=None, model, reasoning_effort="default", **_kw):
                if "Kullan" in prompt or "KULLAN" in prompt:
                    text = (
                        "## Uygulama Planı\n\n"
                        "### Kullan\n- Python\n\n"
                        "### Yap\n- Modülü kur\n\n"
                        "### Yapma\n- Gereksiz karmaşıklık ekleme\n\n"
                        "### Doğrula\n- Testleri çalıştır\n"
                    )
                else:
                    text = f"Özel CLI mimari görüşü ({resolved_exe} üzerinden).\n\n<!--META\nKARAR: Sade yapı\nMETA-->"
                return {
                    "text": text,
                    "session_id": None,
                    "session_key": None,
                    "model": model,
                    "reasoning_effort": reasoning_effort,
                    "usage": None,
                }

            bridge = AgentBridge(
                workspace_dir=tmp_path,
                custom_cli_loader=lambda: config.custom_cli_agents_map(cfg),
                custom_cli_runner=fake_turn,
                on_activity=activities.append,
            )
            sessions_dir = tmp_path / "sessions"
            sessions_dir.mkdir()
            session = CliSession(
                lambda _ev: None,
                config_loader=lambda: deepcopy(cfg),
                sessions_dir=sessions_dir,
                agent_bridge=bridge,
            )
            started = session.start(
                project="Özel CLI kurul testi",
                participants=[
                    {
                        "name": "Claude Uzman",
                        "role": "Mimar",
                        "kind": "cli_agent",
                        "agent": "cli:myclaude",
                        "model": "sonnet",
                        "reasoning_effort": "default",
                    }
                ],
                chair={
                    "kind": "cli_agent",
                    "agent": "cli:myclaude",
                    "model": "sonnet",
                    "reasoning_effort": "default",
                },
                rounds=1,
            )
            sid = started["session_id"]
            # Wait for awaiting_plan
            deadline = time.monotonic() + 10.0
            while time.monotonic() < deadline:
                st = session.status()
                if (st.get("state") or {}).get("status") == "awaiting_plan":
                    break
                time.sleep(0.05)
            self.assertEqual((session.status().get("state") or {}).get("status"), "awaiting_plan")

            # Approve plan -> chair runs via custom CLI
            session.approve()
            deadline = time.monotonic() + 10.0
            while time.monotonic() < deadline:
                st = session.status()
                if (st.get("state") or {}).get("status") == "completed" and not st.get("active"):
                    break
                time.sleep(0.05)
            final_state = session.status()["state"]
            self.assertEqual(final_state["status"], "completed")
            self.assertEqual(final_state["custom_cli_digests"], {"cli:myclaude": ver["verified_digest"]})

            # Verify no double cli:cli: prefix in bridge activities!
            providers_seen = {a.get("provider") for a in activities if a.get("provider")}
            self.assertEqual(providers_seen, {"cli:myclaude"})

            # Verify raw executable path never leaked into transcript.json!
            transcript_raw = (sessions_dir / sid / "transcript.json").read_text(encoding="utf-8")
            self.assertNotIn(str(exe), transcript_raw)

            # Verify custom CLI cannot be used for kind="external" or coding handoff!
            with self.assertRaises(CommandError):
                session.participants(
                    participants=[{"name": "X", "role": "Y", "kind": "external", "agent": "cli:myclaude"}]
                )
            with self.assertRaises(CommandError):
                session.plan_decision(action="handoff", session_id=sid, target_agent="cli:myclaude")

            # Now simulate profile modified & re-verified -> revise MUST be blocked (custom_cli_changed)!
            exe.write_bytes(b"new-version-v2")
            ver2 = custom_cli.verify_custom_cli_profile(profile, process_runner=clean_verify)
            profile["verified_digest"] = ver2["verified_digest"]
            profile["verified_options"] = [ver2["verified_option"]]
            cfg["custom_cli_agents"] = [profile]
            session.settings = None
            with self.assertRaises(CommandError) as ctx_rev:
                session.plan_decision(action="revise", session_id=sid, revision_note="Ek detay")
            self.assertEqual(ctx_rev.exception.code, "custom_cli_changed")
            bridge.cancel()

    def test_custom_cli_quota_error_pauses_round_without_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            exe = _make_fake_binary(tmp_path)
            profile = _sample_profile(exe)

            def clean_verify(args, **_kwargs):
                if "--help" in args:
                    return 0, "Usage: -p --permission-mode plan --model MODEL", ""
                return 0, "HAZIR", ""

            ver = custom_cli.verify_custom_cli_profile(profile, process_runner=clean_verify)
            profile["verified_digest"] = ver["verified_digest"]
            profile["verified_options"] = [ver["verified_option"]]
            cfg = _base_cfg(custom_cli_agents=[profile])

            def quota_fail_turn(*_args, **_kwargs):
                raise AgentTransportError("quota_exceeded", "Abonelik kotası doldu.", retryable=False)

            bridge = AgentBridge(
                workspace_dir=tmp_path,
                custom_cli_loader=lambda: config.custom_cli_agents_map(cfg),
                custom_cli_runner=quota_fail_turn,
            )
            sessions_dir = tmp_path / "sessions"
            sessions_dir.mkdir()
            session = CliSession(
                lambda _ev: None,
                config_loader=lambda: deepcopy(cfg),
                sessions_dir=sessions_dir,
                agent_bridge=bridge,
            )
            session.start(
                project="Kota hatası testi",
                participants=[
                    {
                        "name": "Claude Uzman",
                        "role": "Mimar",
                        "kind": "cli_agent",
                        "agent": "cli:myclaude",
                        "model": "sonnet",
                        "reasoning_effort": "default",
                    }
                ],
                chair={
                    "kind": "cli_agent",
                    "agent": "cli:myclaude",
                    "model": "sonnet",
                    "reasoning_effort": "default",
                },
                rounds=1,
            )
            deadline = time.monotonic() + 10.0
            while time.monotonic() < deadline:
                st = session.status()
                if (st.get("state") or {}).get("status") == "round_incomplete":
                    break
                time.sleep(0.05)
            st = session.status()
            self.assertEqual((st.get("state") or {}).get("status"), "round_incomplete")
            self.assertTrue(st.get("is_paused"))
            self.assertEqual(len((st.get("state") or {}).get("round_failures") or []), 1)
            session.stop()
            if session.worker is not None:
                session.worker.join(timeout=5.0)
            bridge.cancel()


class TestWebApiCustomCliAndDirectKeys(unittest.TestCase):
    def test_verify_endpoint_spoof_rejection_handoff_validation_and_direct_api_keys(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            exe = _make_fake_binary(tmp_path)
            stored_cfg = _base_cfg(custom_cli_agents=[], mode="free", paid_enabled=False, paid_plan_only=True)
            verify_calls = []

            def fake_verify(prof, test_model="", test_effort="", executable_resolver=None):
                verify_calls.append((prof["id"], test_model, test_effort))
                resolved = executable_resolver(prof["command"])
                digest = custom_cli.compute_custom_cli_digest(prof, resolved)
                return {
                    "verified": True,
                    "verified_digest": digest,
                    "verified_at": "2026-12-23T12:00:00+00:00",
                    "verified_option": {"model": test_model or "sonnet", "effort": test_effort or "default", "label": "sonnet"},
                    "checks": {"executable": True, "help_flags": True, "connectivity": True, "canary_readonly": True},
                    "sample_reply": "HAZIR",
                }

            def fake_builtin_discover(agent, **_kw):
                return {
                    "agent": agent,
                    "available": True,
                    "authenticated": True,
                    "readonly_supported": True,
                    "readonly_reason": "OK",
                    "use_sandbox_flag": agent == "antigravity",
                    "options": [{"model": "gpt-6.2-sol", "effort": "medium", "label": "GPT-6.2-Sol (medium)"}],
                    "error": None,
                }

            app, wrapper = create_app(
                token="tok-v25",
                config_loader=lambda: deepcopy(stored_cfg),
                config_saver=lambda new_cfg: stored_cfg.update(deepcopy(new_cfg)),
                sessions_dir=tmp_path / "sessions",
                agent_discoverer=fake_builtin_discover,
                custom_cli_verifier=fake_verify,
                prefs_file=tmp_path / "web_prefs.json",
            )
            headers = {"X-Boardroom-Token": "tok-v25", "Origin": "http://127.0.0.1:8765"}
            with TestClient(app, base_url="http://127.0.0.1:8765") as client:
                # 1. Client tries to spoof verified_digest via PUT /api/settings -> stripped!
                r_save = client.put(
                    "/api/settings",
                    headers=headers,
                    json={
                        "custom_cli_agents": [
                            {
                                "id": "myclaude",
                                "name": "Claude Test",
                                "command": str(exe),
                                "args": ["-p", "--permission-mode", "plan"],
                                "required_help_tokens": ["--permission-mode", "plan"],
                                "models": ["sonnet"],
                                "verified_digest": "spoofed-digest-1234",
                                "verified_options": [{"model": "sonnet", "effort": "default"}],
                            }
                        ]
                    },
                )
                self.assertEqual(r_save.status_code, 200)
                self.assertFalse(r_save.json()["custom_cli_agents"][0]["verified"])
                self.assertEqual(stored_cfg["custom_cli_agents"][0]["verified_digest"], "")

                # 2. Passive GET /api/agents never calls verifier and reports unverified!
                r_agents = client.get("/api/agents", headers=headers)
                self.assertEqual(r_agents.status_code, 200)
                self.assertEqual(len(verify_calls), 0)
                self.assertTrue(r_agents.json()["agents"]["cli:myclaude"]["needs_verification"])

                # 3. Session start with unverified custom CLI -> blocked!
                r_block = client.post(
                    "/api/session/start",
                    headers=headers,
                    json={
                        "project": "Test",
                        "participants": [
                            {
                                "name": "C",
                                "role": "R",
                                "kind": "cli_agent",
                                "agent": "cli:myclaude",
                                "model": "sonnet",
                                "reasoning_effort": "default",
                            }
                        ],
                        "chair": {
                            "kind": "cli_agent",
                            "agent": "cli:myclaude",
                            "model": "sonnet",
                            "reasoning_effort": "default",
                        },
                    },
                )
                self.assertEqual(r_block.status_code, 400)
                self.assertEqual(r_block.json()["code"], "cli_agent_unverified")

                # 4. Verify without confirmed_by_user=True -> rejected!
                r_noconf = client.post(
                    "/api/custom-cli-agents/verify",
                    headers=headers,
                    json={"id": "myclaude", "confirmed_by_user": False},
                )
                self.assertEqual(r_noconf.status_code, 400)
                self.assertEqual(r_noconf.json()["code"], "confirmation_required")

                # 5. Verify with confirmed_by_user=True -> succeeds & persists digest!
                r_ver = client.post(
                    "/api/custom-cli-agents/verify",
                    headers=headers,
                    json={"id": "myclaude", "model": "sonnet", "effort": "default", "confirmed_by_user": True},
                )
                self.assertEqual(r_ver.status_code, 200)
                self.assertTrue(r_ver.json()["settings"]["custom_cli_agents"][0]["verified"])

                # 5b. Failed re-verification MUST immediately revoke prior verified_digest & verified_options!
                orig_verifier = wrapper.custom_cli_verifier
                def failing_reverify(*_a, **_kw):
                    raise AgentTransportError("readonly_not_guaranteed", "Kanarya başarısız", retryable=False)
                wrapper.custom_cli_verifier = failing_reverify
                r_fail_re = client.post(
                    "/api/custom-cli-agents/verify",
                    headers=headers,
                    json={"id": "myclaude", "model": "sonnet", "effort": "default", "confirmed_by_user": True},
                )
                self.assertEqual(r_fail_re.status_code, 400)
                self.assertEqual(stored_cfg["custom_cli_agents"][0]["verified_digest"], "")
                self.assertEqual(stored_cfg["custom_cli_agents"][0]["verified_options"], [])
                wrapper.custom_cli_verifier = orig_verifier

                # 6. Direct API keys panel: save anthropic + groq paid keys without enabling paid_enabled!
                r_keys = client.put(
                    "/api/settings",
                    headers=headers,
                    json={
                        "paid_api_keys_update": {
                            "anthropic": "sk-ant-secret-key-9999",
                            "groq": "gsk_secret_key_8888",
                        }
                    },
                )
                self.assertEqual(r_keys.status_code, 200)
                body_keys = r_keys.json()
                self.assertTrue(body_keys["paid_api_keys_status"]["anthropic"]["has_key"])
                self.assertTrue(body_keys["paid_api_keys_status"]["groq"]["has_key"])
                self.assertFalse(body_keys["routing"]["paid_enabled"])
                self.assertNotIn("sk-ant-secret-key-9999", r_keys.text)

                # Free mode blocks direct anthropic route
                issue_free = session_service.validate_session_routes(
                    stored_cfg, [{"provider": "anthropic", "model": "claude-3-5-sonnet-20241022"}]
                )
                self.assertEqual(issue_free.code, "free_provider_mismatch")

                # Paid mode with paid_plan_only=True blocks direct anthropic route
                stored_cfg["routing"].update(mode="paid", paid_enabled=True, paid_plan_only=True)
                issue_plan_only = session_service.validate_session_routes(
                    stored_cfg, [{"provider": "anthropic", "model": "claude-3-5-sonnet-20241022"}]
                )
                self.assertEqual(issue_plan_only.code, "paid_plan_scope")

                # User explicitly disables paid_plan_only via PUT /api/settings -> direct anthropic allowed!
                r_unrestrict = client.put(
                    "/api/settings",
                    headers=headers,
                    json={"routing": {"mode": "paid", "paid_enabled": True, "paid_plan_only": False}},
                )
                self.assertEqual(r_unrestrict.status_code, 200)
                self.assertFalse(r_unrestrict.json()["routing"]["paid_plan_only"])
                ok_direct = session_service.validate_session_routes(
                    stored_cfg, [{"provider": "anthropic", "model": "claude-3-5-sonnet-20241022"}]
                )
                self.assertIsNone(ok_direct)

                # Explicit clear_paid_api_keys clears anthropic only, preserves groq!
                r_clear = client.put(
                    "/api/settings",
                    headers=headers,
                    json={"clear_paid_api_keys": ["anthropic"]},
                )
                self.assertEqual(r_clear.status_code, 200)
                self.assertFalse(r_clear.json()["paid_api_keys_status"]["anthropic"]["has_key"])
                self.assertTrue(r_clear.json()["paid_api_keys_status"]["groq"]["has_key"])

                # Coding handoff live catalog validation: bogus model rejected!
                from ai_boardroom.session_log import PLAN_BODY_HEADING, PLAN_SECTION_TITLE
                import json as _json
                sdir = tmp_path / "sessions" / "20261223_120000_test_handoff_001"
                sdir.mkdir(parents=True)
                valid_summary = (
                    f"\n## {PLAN_SECTION_TITLE}\n\n{PLAN_BODY_HEADING}\n"
                    "### Kullan\n- Py\n### Yap\n- X\n### Yapma\n- Y\n### Doğrula\n- Z\n"
                )
                (sdir / "transcript.json").write_text(
                    _json.dumps(
                        {
                            "project": "P",
                            "status": "completed",
                            "rounds": 1,
                            "completed_rounds": 1,
                            "participants": [],
                            "summary": valid_summary,
                        },
                        ensure_ascii=False,
                    ),
                    encoding="utf-8",
                )
                r_bad_ho = client.post(
                    "/api/session/plan-decision",
                    headers=headers,
                    json={
                        "action": "handoff",
                        "session_id": "20261223_120000_test_handoff_001",
                        "target_agent": "codex",
                        "model": "nonexistent-model-xyz",
                        "reasoning_effort": "medium",
                        "workspace_path": str(tmp_path),
                        "confirmed_by_user": True,
                    },
                )
                self.assertEqual(r_bad_ho.status_code, 400)
                self.assertEqual(r_bad_ho.json()["code"], "model_unavailable")
            wrapper.close()

    def test_v251_team_presets_role_templates_simplified_cli_presets_and_discussion_options(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            exe = _make_fake_binary(tmp_path, name="fake-gemini-cli")
            existing_gemini = _sample_profile(exe, slug="gemini")
            stored_cfg = _base_cfg(custom_cli_agents=[existing_gemini], mode="free", paid_enabled=False)

            app, wrapper = create_app(
                token="tok-v251",
                config_loader=lambda: deepcopy(stored_cfg),
                config_saver=lambda new_cfg: stored_cfg.update(deepcopy(new_cfg)),
                sessions_dir=tmp_path / "sessions",
                prefs_file=tmp_path / "web_prefs.json",
            )
            headers = {"X-Boardroom-Token": "tok-v251", "Origin": "http://127.0.0.1:8765"}
            with TestClient(app, base_url="http://127.0.0.1:8765") as client:
                r_get = client.get("/api/settings", headers=headers)
                self.assertEqual(r_get.status_code, 200)
                data = r_get.json()

                # 1. Simplified CLI presets: only claude + custom-cli (no confusing gemini preset button)
                preset_ids = [p["id"] for p in data["custom_cli_presets"]]
                self.assertEqual(preset_ids, ["claude", "custom-cli"])
                self.assertEqual([p["id"] for p in custom_cli.CUSTOM_CLI_PRESETS], ["claude", "custom-cli"])

                # 2. Existing saved gemini profile remains intact & backward-compatible
                saved_cli_ids = [c["id"] for c in data["custom_cli_agents"]]
                self.assertEqual(saved_cli_ids, ["gemini"])

                # 3. Ready team presets (4 presets) & paid presets NEVER auto-enable paid_enabled
                team_presets = {p["key"]: p for p in data["team_presets"]}
                self.assertEqual(list(team_presets.keys()), ["free", "economy", "technical", "expert"])
                for pid in ("economy", "technical", "expert"):
                    rp = team_presets[pid]["routing_patch"]
                    self.assertEqual(rp["mode"], "paid")
                    self.assertTrue(rp["paid_plan_only"])
                    self.assertFalse(rp["paid_enabled"])
                    self.assertFalse(rp["automatic_fallback"])
                    self.assertFalse(rp["free_catalog_fallback"])
                self.assertEqual(team_presets["free"]["routing_patch"]["mode"], "free")

                # 4. 5 ready role templates & paid_plan_models list exposed for UI consistency
                role_names = [r["name"] for r in data["role_templates"]]
                self.assertEqual(role_names, ["Planlayıcı", "Mimar", "Eleştirmen", "Ürün-UX", "Güvenlik"])
                self.assertEqual(data["paid_plan_models"], sorted(config.PAID_PLAN_MODELS))

                # 5. Exact 4-field discussion_options contract persists cleanly across PUT -> GET
                r_put = client.put(
                    "/api/settings",
                    headers=headers,
                    json={
                        "discussion_options": {
                            "scale": "organization",
                            "code": "short_example",
                            "detail": "balanced",
                            "output_limit": 16000,
                        }
                    },
                )
                self.assertEqual(r_put.status_code, 200)
                opts = r_put.json()["discussion_options"]
                self.assertEqual(opts["scale"], "organization")
                self.assertEqual(opts["code"], "short_example")
                self.assertEqual(opts["detail"], "balanced")
                self.assertEqual(opts["output_limit"], 16000)

                r_get2 = client.get("/api/settings", headers=headers)
                self.assertEqual(r_get2.json()["discussion_options"], opts)
            wrapper.close()


if __name__ == "__main__":
    unittest.main()
