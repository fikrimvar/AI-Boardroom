"""Stage 1 baseline behavior & profile-isolation tests for UI startup, recovery, and summary retry."""
from copy import deepcopy
import os
from pathlib import Path
import queue
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication, QMessageBox

from ai_boardroom import account, config, model_catalog, orchestrator, routing, session_log
from ai_boardroom.ui import account_ui, main_window as ui, model_ui
from ai_boardroom.ui.workers import DiscussionWorker


def _sample_catalog():
    models = [
        {"provider": "openrouter", "id": mid, "name": mid, "tier": "free",
         "pricing": {"prompt": "0", "completion": "0"}, "source": "catalog"}
        for mid in config.OPENROUTER_MODELS
    ]
    models.extend(
        {"provider": "openrouter", "id": mid, "name": mid, "tier": "paid",
         "pricing": {"prompt": "0.000001", "completion": "0.000002"}, "source": "catalog"}
        for mid in sorted(config.PAID_PLAN_MODELS)
    )
    return {"checked_at": "TEST", "models": models}


class BaselineBehaviorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="boardroom-baseline-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.sessions = self.root / "sessions"
        self.sessions.mkdir()
        self.cfg = deepcopy(config.DEFAULT_CONFIG)
        self.cfg["catalog_auto_refresh"] = False
        self.cfg["api_keys"]["openrouter"] = "offline-free-key"
        self.cfg["paid_api_keys"] = {p: "" for p in self.cfg["api_keys"]}
        self.cfg["routing"] = deepcopy(routing.DEFAULT_ROUTING)
        self.cfg["custom_models"] = []
        self.catalog = _sample_catalog()
        self.saved_configs = []
        self.warnings = []
        self.criticals = []

        self.patches = [
            patch.object(config, "CONFIG_DIR", self.root),
            patch.object(config, "CONFIG_FILE", self.root / "config.json"),
            patch.object(config, "SESSIONS_DIR", self.sessions),
            patch.object(session_log, "SESSIONS_DIR", self.sessions),
            patch.object(ui, "SESSIONS_DIR", self.sessions),
            patch.object(model_catalog, "CATALOG_FILE", self.root / "openrouter_models.json"),
            patch.object(model_catalog, "fetch_catalog", side_effect=AssertionError("Network forbidden")),
            patch.object(model_catalog, "cached_catalog", side_effect=lambda: deepcopy(self.catalog)),
            patch.object(model_ui, "cached_catalog", side_effect=lambda: deepcopy(self.catalog)),
            patch.object(model_ui, "fetch_catalog", side_effect=AssertionError("Network forbidden")),
            patch.object(routing, "fetch_catalog", side_effect=AssertionError("Network forbidden")),
            patch.object(routing, "fetch_free_quota", side_effect=AssertionError("Network forbidden")),
            patch.object(account, "fetch_account", side_effect=AssertionError("Network forbidden")),
            patch.object(account_ui, "fetch_account", side_effect=AssertionError("Network forbidden")),
            patch.object(orchestrator.DiscussionEngine, "_raw_call", side_effect=AssertionError("Network forbidden")),
            patch.object(ui, "load_config", side_effect=lambda: deepcopy(self.cfg)),
            patch.object(ui, "save_config", side_effect=lambda data: self.saved_configs.append(deepcopy(data))),
            patch.object(QMessageBox, "warning", side_effect=lambda *args: (self.warnings.append(args[1:3]) or QMessageBox.StandardButton.Ok)),
            patch.object(QMessageBox, "critical", side_effect=lambda *args: (self.criticals.append(args[1:3]) or QMessageBox.StandardButton.Ok)),
            patch.object(QMessageBox, "information", return_value=QMessageBox.StandardButton.Ok),
        ]
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)

    def make_window(self):
        window = ui.MainWindow()
        self.addCleanup(window.close)
        self.addCleanup(window.account_panel.timer.stop)
        return window

    def test_startup_validation_blocks_empty_topic_duplicate_or_reserved_names(self):
        window = self.make_window()
        window.boardroom_panel.project_input.setPlainText("   ")
        window.on_start()
        self.assertIsNone(window.worker)
        self.assertEqual(self.warnings[-1][0], "Eksik bilgi")

        window.boardroom_panel.project_input.setPlainText("Geçerli bir konu")
        window.settings_panel.persona_rows[0].name_input.setText("Mimar")
        window.settings_panel.persona_rows[1].name_input.setText("mimar")
        window.on_start()
        self.assertIsNone(window.worker)
        self.assertEqual(self.warnings[-1][0], "Katılımcılar")

        window.settings_panel.persona_rows[1].name_input.setText("Sen")
        window.on_start()
        self.assertIsNone(window.worker)
        self.assertEqual(self.warnings[-1][0], "Katılımcılar")

    def test_startup_validation_enforces_layer_permissions_keys_and_paid_plan_scope(self):
        window = self.make_window()
        window.boardroom_panel.project_input.setPlainText("Katman doğrulaması")

        # Free mode with non-OpenRouter provider must fail and open settings.
        window.settings_panel.persona_rows[0].provider_combo.setCurrentIndex(ui.PROVIDER_OPTIONS.index("openai"))
        window.on_start()
        self.assertIsNone(window.worker)
        self.assertEqual(self.warnings[-1][0], "Ücretsiz katman")
        self.assertIs(window.tabs.currentWidget(), window.settings_tab)

        # Free mode with missing key must fail.
        window.settings_panel.persona_rows[0].provider_combo.setCurrentIndex(ui.PROVIDER_OPTIONS.index("openrouter"))
        window.settings_panel.key_inputs["openrouter"].setText("")
        window.on_start()
        self.assertIsNone(window.worker)
        self.assertEqual(self.warnings[-1][0], "API anahtarı")

        # Paid mode without explicit permission must fail even when key is present.
        window.settings_panel.usage_mode_combo.setCurrentIndex(window.settings_panel.usage_mode_combo.findData("paid"))
        window.settings_panel.paid_key_inputs["openrouter"].setText("paid-key")
        window.settings_panel.allow_paid_check.setChecked(False)
        window.on_start()
        self.assertIsNone(window.worker)
        self.assertEqual(self.warnings[-1][0], "Ücretli katman kapalı")

        # Paid plan scope rejects unapproved model IDs.
        window.paid_plan_only = True
        window.settings_panel.allow_paid_check.setChecked(True)
        window.settings_panel.persona_rows[0].model_input.setText("unapproved/model")
        window.on_start()
        self.assertIsNone(window.worker)
        self.assertEqual(self.warnings[-1][0], "Model seçimi")

    def test_settings_save_failure_blocks_start_and_reports_critical_error(self):
        window = self.make_window()
        window.boardroom_panel.project_input.setPlainText("Kayıt hatası testi")
        with patch.object(ui, "save_config", side_effect=OSError("disk full")):
            self.assertFalse(window.on_save_settings())
            self.assertEqual(self.criticals[-1][0], "Ayarlar")
            window.on_start()
            self.assertIsNone(window.worker)

    def test_recovery_candidate_selection_skips_completed_and_already_resumed_sessions(self):
        participants = [{"name": "Mimar", "role": "Test", "provider": "openrouter", "model": config.OPENROUTER_MODELS[0]}]
        base = {
            "schema_version": 2, "participants": participants, "rounds": 2, "completed_rounds": 1,
            "usage_mode": "free", "summary": "",
        }
        # 1) Oldest incomplete session (already resumed by #2) -> should NOT be offered.
        s1 = self.sessions / "20261201_100000_ilk"
        s1.mkdir()
        session_log.save_transcript_json(s1, "İlk yarım oturum", [], **{**base, "status": "stopped", "timestamp": "2026-12-01T10:00:00"})

        # 2) Resumed from s1 and completed -> should NOT be offered, and marks s1 as resumed.
        s2 = self.sessions / "20261201_110000_ikinci"
        s2.mkdir()
        session_log.save_transcript_json(s2, "İlk oturum tamamlandı", [], **{
            **base, "status": "completed", "completed_rounds": 2, "summary": "Plan",
            "resumed_from": s1.name, "timestamp": "2026-12-01T11:00:00",
        })

        # 3) Active resumable candidate (latest non-resumed).
        s3 = self.sessions / "20261201_120000_ucuncu"
        s3.mkdir()
        session_log.save_transcript_json(s3, "Kurtarılacak oturum", [], **{
            **base, "status": "round_incomplete", "timestamp": "2026-12-01T12:00:00",
        })

        window = self.make_window()
        self.assertEqual(window.startup_resume_source, s3.name)
        self.assertFalse(window.recovery_banner.isHidden())
        self.assertIn("Kurtarılacak oturum", window.recovery_label.text())

        # Once s3 is also superseded by a completed resumed session, no banner should appear.
        s4 = self.sessions / "20261201_130000_dorduncu"
        s4.mkdir()
        session_log.save_transcript_json(s4, "Son tamamlanan", [], **{
            **base, "status": "completed", "completed_rounds": 2, "summary": "Plan",
            "resumed_from": s3.name, "timestamp": "2026-12-01T13:00:00",
        })
        window.load_history_list(offer_recovery=True)
        self.assertIsNone(window.startup_resume_source)
        self.assertTrue(window.recovery_banner.isHidden())

    def test_summary_retry_guards_layer_permission_and_preserves_report_on_error(self):
        window = self.make_window()
        engine = orchestrator.DiscussionEngine(
            "Konu", [{"name": "Mimar", "role": "Test", "provider": "openrouter", "model": config.OPENROUTER_MODELS[0]}],
            1, {"openrouter": "offline-free-key"}, queue.Queue(),
            summary_provider="openrouter", summary_model=config.OPENROUTER_MODELS[0],
            session_path=self.sessions / "retry-test",
            routing_config={**deepcopy(routing.DEFAULT_ROUTING), "mode": "free"},
        )
        engine.session_path.mkdir()
        engine.completed_rounds = 1
        engine.session_status = "completed"
        engine.summary_text = "Önceki özet"
        worker = DiscussionWorker(engine=engine)
        window.worker = worker
        window.summary_panel.last_summary_md = "Önceki tam rapor"
        window.summary_panel.last_plan_md = "Önceki plan"

        # Layer mismatch must block retry.
        window.settings_panel.usage_mode_combo.setCurrentIndex(window.settings_panel.usage_mode_combo.findData("paid"))
        window.settings_panel.allow_paid_check.setChecked(True)
        window.on_retry_summary()
        self.assertIsNone(window.summary_worker)
        self.assertEqual(self.warnings[-1][0], "Katman değişti")

        # Paid session without paid_enabled must block retry.
        engine.routing_config["mode"] = "paid"
        window.settings_panel.allow_paid_check.setChecked(False)
        window.on_retry_summary()
        self.assertIsNone(window.summary_worker)
        self.assertEqual(self.warnings[-1][0], "Ücretli katman")

        # Save error during on_summary_rebuilt keeps previous rendered report intact.
        with patch.object(engine, "save_summary_result", side_effect=OSError("disk")):
            window.on_summary_rebuilt("Yeni özet", "Test")
        self.assertTrue(window._summary_retry_failed)
        self.assertEqual(window.summary_panel.last_summary_md, "Önceki tam rapor")
        self.assertEqual(window.summary_panel.last_plan_md, "Önceki plan")

    def test_update_classroom_controls_derives_visibility_from_real_worker_state(self):
        from types import SimpleNamespace
        window = self.make_window()
        board = window.boardroom_panel
        summary = window.summary_panel

        # Idle state: start visible, stop/continue/composer hidden.
        window.update_classroom_controls()
        self.assertTrue(board.start_btn.isEnabled() and not board.start_btn.isHidden())
        self.assertTrue(board.stop_btn.isHidden() and board.continue_btn.isHidden() and board.composer.isHidden())

        # Running + paused between rounds -> continue and composer visible, start hidden, even if start_btn was tampered.
        window.worker = SimpleNamespace(
            isRunning=lambda: True, is_stopping=lambda: False,
            is_paused=True, accepting_messages=True,
            session_status="paused", completed_rounds=1, rounds=2,
        )
        board.start_btn.setEnabled(True)  # Stale button flag must NOT fool update_classroom_controls.
        window.update_classroom_controls()
        self.assertFalse(board.start_btn.isEnabled())
        self.assertTrue(board.start_btn.isHidden())
        self.assertTrue(board.continue_btn.isEnabled() and not board.continue_btn.isHidden())
        self.assertTrue(board.composer.isEnabled() and not board.composer.isHidden())
        self.assertTrue(board.stop_btn.isEnabled() and not board.stop_btn.isHidden())

        # Stopping -> stop disabled (still visible while thread exits), continue & composer hidden.
        window.worker.is_stopping = lambda: True
        window.update_classroom_controls()
        self.assertFalse(board.stop_btn.isEnabled())
        self.assertFalse(board.stop_btn.isHidden())
        self.assertTrue(board.continue_btn.isHidden() and board.composer.isHidden())

        # Finished completed with summary_worker running -> busy=True, composer hidden, retry disabled.
        window.worker = SimpleNamespace(
            isRunning=lambda: False, is_stopping=lambda: False,
            is_paused=False, accepting_messages=False,
            session_status="completed", completed_rounds=2, rounds=2,
        )
        window.summary_worker = SimpleNamespace(isRunning=lambda: True)
        window.update_classroom_controls()
        self.assertTrue(board.start_btn.isHidden() and board.composer.isHidden())
        self.assertFalse(board.stop_btn.isHidden())
        self.assertFalse(summary.retry_summary_btn.isEnabled())

        # Summary worker finished -> starting=True, retry enabled.
        window.summary_worker = SimpleNamespace(isRunning=lambda: False)
        window.update_classroom_controls()
        self.assertTrue(board.start_btn.isEnabled() and not board.start_btn.isHidden())
        self.assertTrue(summary.retry_summary_btn.isEnabled())
        window.worker = None
        window.summary_worker = None

    def test_queued_stale_summary_cannot_enable_start_or_overwrite_new_session(self):
        import json
        import threading

        window = self.make_window()
        old_dir = self.sessions / "old-session"
        old_dir.mkdir()
        old_engine = orchestrator.DiscussionEngine(
            "Old project",
            [{"name": "Mimar", "role": "Test", "provider": "openrouter", "model": config.OPENROUTER_MODELS[0]}],
            1, {"openrouter": "offline-free-key"}, queue.Queue(),
            summary_provider="openrouter", summary_model=config.OPENROUTER_MODELS[0],
            session_path=old_dir,
            routing_config={**deepcopy(routing.DEFAULT_ROUTING), "mode": "free"},
            catalog_loader=lambda: deepcopy(self.catalog),
            quota_loader=lambda key: None,
        )
        old_engine.completed_rounds = 1
        old_engine.session_status = "completed"
        old_engine.save_summary_result("OLD_PRIOR", "Old source")
        old_engine.generate_summary_only = lambda provider=None, model=None: ("OLD_REBUILT", "Old rebuilt")
        old_worker = DiscussionWorker(engine=old_engine)
        window.worker = old_worker
        window.session_dir = old_dir
        window.summary_panel.last_plan_md = "OLD_PRIOR"
        window.summary_panel.last_summary_md = "OLD_PRIOR"

        # Start real Qt SummaryWorker and wait for the thread to exit BEFORE processing Qt events.
        window.on_retry_summary()
        old_summary_worker = window.summary_worker
        self.assertIsNotNone(old_summary_worker)
        self.assertTrue(old_summary_worker.wait(3000))

        # Trigger UI refresh while result/finished signals are still queued.
        window.set_details_visible(True)
        self.assertTrue(window._busy())
        self.assertFalse(window.boardroom_panel.start_btn.isEnabled())

        # Attempting to start a new session before queued signals are handled must be blocked.
        window.boardroom_panel.project_input.setPlainText("New project")
        window.on_start()
        self.assertIs(window.worker, old_worker)

        # Drain queued events so the old summary retry completes cleanly.
        for _ in range(20):
            self.app.processEvents()
        self.assertFalse(window._busy())
        self.assertTrue(window.boardroom_panel.start_btn.isEnabled())
        self.assertEqual(old_engine.summary_text, "OLD_REBUILT")

        # Now start a new session held in a controlled barrier and emit a late stale signal from old_summary_worker.
        entered = threading.Event()
        release = threading.Event()
        new_dir = self.sessions / "new-session"
        new_dir.mkdir()

        def held_raw_call(*args, **kwargs):
            entered.set()
            release.wait(5)
            return "Yeni görüş.\n---META---\nGÖRÜŞ: Test | Yeni | Gerekçe"

        new_engine = orchestrator.DiscussionEngine(
            "New project",
            [{"name": "Mimar", "role": "Test", "provider": "openrouter", "model": config.OPENROUTER_MODELS[0]}],
            1, {"openrouter": "offline-free-key"}, queue.Queue(),
            summary_provider="openrouter", summary_model=config.OPENROUTER_MODELS[0],
            session_path=new_dir,
            routing_config={**deepcopy(routing.DEFAULT_ROUTING), "mode": "free", "free_interval_seconds": 0},
            catalog_loader=lambda: deepcopy(self.catalog),
            quota_loader=lambda key: None,
            require_plan_approval=True,
        )
        new_engine._raw_call = held_raw_call
        new_engine._routing_wait = lambda seconds, reason="": new_engine._check_stop()
        new_worker = DiscussionWorker(engine=new_engine)
        window.launch_discussion(new_worker)
        try:
            self.assertTrue(entered.wait(5))
            old_summary_worker.result.emit("STALE_OLD_REBUILT", "Stale source")
            old_summary_worker.error.emit("Stale error")
            old_summary_worker.finished.emit()
            for _ in range(20):
                self.app.processEvents()
            self.assertEqual(new_engine.summary_text, "")
            self.assertNotEqual(new_engine.session_status, "completed")
            self.assertEqual(new_engine.completed_rounds, 0)
            self.assertEqual(window.summary_panel.last_plan_md, "")
            saved_new = json.loads((new_dir / "transcript.json").read_text(encoding="utf-8"))
            self.assertEqual(saved_new["summary"], "")
            self.assertNotEqual(saved_new["status"], "completed")
        finally:
            new_worker.stop()
            release.set()
            new_worker.wait(3000)
            for _ in range(20):
                self.app.processEvents()

    def test_deleting_recoverable_session_updates_or_hides_recovery_banner(self):
        from PyQt6.QtCore import Qt

        participants = [{"name": "Mimar", "role": "Test", "provider": "openrouter", "model": config.OPENROUTER_MODELS[0]}]
        base = {
            "schema_version": 2, "participants": participants, "rounds": 2, "completed_rounds": 1,
            "usage_mode": "free", "summary": "", "status": "stopped",
        }
        older = self.sessions / "20261201_100000_older"
        older.mkdir()
        session_log.save_transcript_json(older, "Eski kurtarılabilir oturum", [], **{**base, "timestamp": "2026-12-01T10:00:00"})
        newer = self.sessions / "20261201_110000_newer"
        newer.mkdir()
        session_log.save_transcript_json(newer, "Yeni kurtarılabilir oturum", [], **{**base, "timestamp": "2026-12-01T11:00:00"})

        window = self.make_window()
        self.assertEqual(window.startup_resume_source, newer.name)
        self.assertFalse(window.recovery_banner.isHidden())

        def select_by_name(target_name):
            lst = window.history_panel.history_list
            lst.clearSelection()
            for row in range(lst.count()):
                item = lst.item(row)
                if item.data(Qt.ItemDataRole.UserRole) == target_name:
                    item.setSelected(True)
                    lst.setCurrentRow(row)
                    return
            self.fail(f"Session not found in history list: {target_name}")

        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            select_by_name(newer.name)
            window.history_panel.on_delete_history()
            self.assertFalse(newer.exists())
            self.assertTrue(older.exists())
            self.assertEqual(window.startup_resume_source, older.name)
            self.assertFalse(window.recovery_banner.isHidden())
            self.assertIn("Eski kurtarılabilir oturum", window.recovery_label.text())

            select_by_name(older.name)
            window.history_panel.on_delete_history()
            self.assertFalse(older.exists())
            self.assertIsNone(window.startup_resume_source)
            self.assertTrue(window.recovery_banner.isHidden())


if __name__ == "__main__":
    unittest.main()
