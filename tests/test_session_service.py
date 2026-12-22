"""Qt-independent unit tests for ai_boardroom.session_service."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from ai_boardroom.config import DEFAULT_CONFIG, DEFAULT_ROUTING, OPENROUTER_MODELS, PAID_PLAN_MODELS, apply_paid_plan_preset
from ai_boardroom.session_log import save_transcript_json
from ai_boardroom.session_service import (
    available_handoff_options,
    create_discussion_engine,
    delete_sessions,
    find_recoverable_session,
    list_sessions,
    prepare_resumed_engine,
    render_session_export,
    validate_participants,
    validate_project,
    validate_session_routes,
    validate_summary_retry,
)


class SessionServiceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="boardroom-service-")
        self.addCleanup(self.temp.cleanup)
        self.sessions = Path(self.temp.name) / "sessions"
        self.sessions.mkdir()
        self.cfg = deepcopy(DEFAULT_CONFIG)
        self.cfg["routing"] = deepcopy(DEFAULT_ROUTING)
        self.cfg["api_keys"]["openrouter"] = "free-key"
        self.cfg["paid_api_keys"] = {p: "" for p in self.cfg["api_keys"]}

    def test_module_imports_without_pyqt6(self):
        code = (
            "import sys; sys.modules['PyQt6'] = None; sys.modules['PyQt6.QtCore'] = None; "
            "from ai_boardroom import session_service; assert hasattr(session_service, 'create_discussion_engine')"
        )
        completed = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
        self.assertEqual(completed.returncode, 0, completed.stderr)

    def test_validation_rules(self):
        self.assertEqual(validate_project("  ").code, "empty_project")
        self.assertIsNone(validate_project("Geçerli proje"))
        self.assertEqual(validate_participants([{"name": "A"}, {"name": "a"}]).code, "invalid_participants")
        self.assertEqual(validate_participants([{"name": "Sen"}]).code, "invalid_participants")
        self.assertIsNone(validate_participants([{"name": "Mimar"}, {"name": "Eleştirmen"}]))

        routes = [{"provider": "openrouter", "model": OPENROUTER_MODELS[0]}]
        self.assertIsNone(validate_session_routes(self.cfg, routes))
        self.assertEqual(
            validate_session_routes(self.cfg, [{"provider": "openai", "model": "gpt"}]).code,
            "free_provider_mismatch",
        )
        self.cfg["api_keys"]["openrouter"] = ""
        self.assertEqual(validate_session_routes(self.cfg, routes).code, "missing_api_key")

        paid_cfg = deepcopy(self.cfg)
        apply_paid_plan_preset(paid_cfg)
        paid_cfg["paid_api_keys"]["openrouter"] = "paid-key"
        self.assertEqual(
            validate_session_routes(paid_cfg, [{"provider": "openrouter", "model": next(iter(PAID_PLAN_MODELS))}]).code,
            "paid_disabled",
        )
        paid_cfg["routing"]["paid_enabled"] = True
        self.assertEqual(
            validate_session_routes(paid_cfg, [{"provider": "openrouter", "model": "other/model"}]).code,
            "paid_plan_scope",
        )
        self.assertIsNone(
            validate_session_routes(paid_cfg, [{"provider": "openrouter", "model": next(iter(PAID_PLAN_MODELS))}])
        )

    def test_create_export_list_recover_resume_and_safe_delete(self):
        personas = [{"name": "Mimar", "role": "Test", "provider": "openrouter", "model": OPENROUTER_MODELS[0]}]
        engine = create_discussion_engine("İlk proje", personas, 2, self.cfg, sessions_dir=self.sessions)
        self.assertEqual(engine.session_path.parent, self.sessions)
        engine.submit_user_message("Kullanıcı notu")
        engine.session_status = "stopped"
        engine.completed_rounds = 1
        engine.checkpoint()

        exported_json = json.loads(render_session_export(engine, fmt="json"))
        self.assertEqual(exported_json["project"], "İlk proje")
        self.assertEqual(len(exported_json["transcript"]), 1)
        self.assertIn("İlk proje", render_session_export(engine, fmt="md"))

        sessions = list_sessions(self.sessions)
        self.assertEqual(len(sessions), 1)
        recoverable = find_recoverable_session(sessions)
        self.assertEqual(recoverable["name"], engine.session_path.name)

        # Resume creates a NEW directory and never overwrites source.
        resumed, options, issue = prepare_resumed_engine(recoverable["name"], self.cfg, sessions_dir=self.sessions)
        self.assertIsNone(issue)
        self.assertEqual(options["scale"], "individual")
        self.assertNotEqual(resumed.session_path, engine.session_path)
        self.assertEqual(resumed.resumed_from, recoverable["name"])
        self.assertTrue((engine.session_path / "transcript.json").is_file())

        # Layer mismatch returns validation issue without creating a directory.
        paid_cfg = deepcopy(self.cfg)
        paid_cfg["routing"]["mode"] = "paid"
        resumed_bad, _, issue_bad = prepare_resumed_engine(recoverable["name"], paid_cfg, sessions_dir=self.sessions)
        self.assertIsNone(resumed_bad)
        self.assertEqual(issue_bad.code, "layer_mismatch")
        self.assertTrue(issue_bad.open_settings)

        # Summary retry validation checks completion, layer, and paid flag.
        self.assertEqual(validate_summary_retry(engine, self.cfg).code, "incomplete_session")
        engine.completed_rounds = 2
        engine.session_status = "completed"
        self.assertIsNone(validate_summary_retry(engine, self.cfg))
        self.assertEqual(validate_summary_retry(engine, paid_cfg).code, "layer_changed")

        # Safe deletion rejects traversal attempts outside sessions_dir.
        outside = Path(self.temp.name) / "outside"
        outside.mkdir()
        deleted = delete_sessions(self.sessions, ["../outside", engine.session_path.name])
        self.assertEqual(deleted, [engine.session_path.name])
        self.assertTrue(outside.exists())
        self.assertFalse(engine.session_path.exists())

    def test_available_handoff_options_includes_native_paid_routes(self):
        cfg = deepcopy(self.cfg)
        cfg["routing"].update(mode="paid", paid_enabled=True, paid_plan_only=False,
                              paid_fallbacks=[{"provider": "anthropic", "model": "claude-alt"}])
        cfg["paid_api_keys"].update(openai="k1", anthropic="k2")
        cfg["summary_provider"], cfg["summary_model"] = "openai", "gpt-chair"
        personas = [{"name": "Mimar", "role": "Test", "provider": "openai", "model": "gpt-primary"}]
        engine = create_discussion_engine("Devir testi", personas, 2, cfg, sessions_dir=self.sessions)
        engine.role_models["Mimar"] = {"provider": "openai", "route_model": "gpt-primary", "actual_model": "gpt-primary"}
        engine.session_status = "round_incomplete"
        engine.is_paused = True

        options = available_handoff_options(engine, [], ("openai", "anthropic", "gemini", "groq", "openrouter"))
        self.assertEqual({item["id"] for item in options["Mimar"]}, {"claude-alt", "gpt-chair"})

    def test_linked_session_directory_cannot_delete_sibling_session(self):
        import os
        from unittest.mock import patch

        actual = self.sessions / "actual"
        actual.mkdir()
        save_transcript_json(actual, "Asıl oturum", [], status="completed", rounds=1, completed_rounds=1)
        alias = self.sessions / "alias"

        try:
            if sys.platform == "win32":
                import _winapi
                _winapi.CreateJunction(str(actual), str(alias))
                self.addCleanup(lambda: os.rmdir(alias) if alias.exists() else None)
            else:
                os.symlink(actual, alias, target_is_directory=True)
                self.addCleanup(lambda: alias.unlink() if alias.is_symlink() else None)
        except OSError as exc:
            self.skipTest(f"OS/sandbox does not permit creating directory links here: {exc}")

        listed_names = [item["name"] for item in list_sessions(self.sessions)]
        self.assertEqual(listed_names, ["actual"])

        rmtree_targets = []
        with patch("ai_boardroom.session_service.shutil.rmtree", side_effect=lambda p: rmtree_targets.append(Path(p))):
            deleted = delete_sessions(self.sessions, ["alias"])
        self.assertEqual(deleted, [])
        self.assertEqual(rmtree_targets, [])
        self.assertTrue((actual / "transcript.json").is_file())

        # Direct selection of the real session directory still deletes normally.
        deleted_real = delete_sessions(self.sessions, ["actual"])
        self.assertEqual(deleted_real, ["actual"])
        self.assertFalse(actual.exists())

    def test_delete_sessions_rejects_reparse_and_resolved_alias_targets(self):
        from unittest.mock import patch

        actual = self.sessions / "actual"
        actual.mkdir()
        save_transcript_json(actual, "Asıl oturum", [], status="completed", rounds=1, completed_rounds=1)
        alias = self.sessions / "alias"
        alias.mkdir()
        save_transcript_json(alias, "Bağlantı taklidi", [], status="completed", rounds=1, completed_rounds=1)

        original_resolve = Path.resolve

        def fake_resolve(path_obj, *args, **kwargs):
            if path_obj.name == "alias" and path_obj.parent == self.sessions.resolve():
                return original_resolve(actual)
            return original_resolve(path_obj, *args, **kwargs)

        rmtree_targets = []
        with patch.object(Path, "resolve", fake_resolve), patch(
            "ai_boardroom.session_service.shutil.rmtree", side_effect=lambda p: rmtree_targets.append(Path(p))
        ):
            deleted = delete_sessions(self.sessions, ["alias", "actual/../actual", "sub/actual"])
        self.assertEqual(deleted, [])
        self.assertEqual(rmtree_targets, [])
        self.assertTrue((actual / "transcript.json").is_file())


if __name__ == "__main__":
    unittest.main()
