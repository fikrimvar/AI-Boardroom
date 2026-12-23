"""Real Qt event loop, temporary profile and fake API; no network or user settings."""
from copy import deepcopy
from pathlib import Path
import os
import sys
import tempfile
import time
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QColor, QFontDatabase, QFont, QPalette
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QCheckBox, QDialogButtonBox, QLineEdit, QMessageBox, QPushButton
from ai_boardroom import config
from ai_boardroom.ui import main_window as ui
from ai_boardroom import orchestrator
from ai_boardroom import routing
from ai_boardroom.ui import model_ui
from ai_boardroom import session_log
from manual_demo import prepare_offline
from ai_boardroom.ui.model_ui import ModelPicker, ModelEditor


def main():
    with tempfile.TemporaryDirectory(prefix="boardroom-qt-test-") as temporary:
        cfg = deepcopy(config.DEFAULT_CONFIG)
        cfg["rounds"] = 3
        cfg["api_keys"] = {provider: "offline-test" for provider in cfg["api_keys"]}
        prepare_offline(ui, orchestrator, session_log, config, cfg, Path(temporary))
        original_catalog = model_ui.cached_catalog
        def catalog_with_reserve():
            data = original_catalog()
            data["models"].append({**data["models"][0], "id": "demo/zz-transfer:free", "name": "Devir adayı"})
            return data
        model_ui.cached_catalog = model_ui.fetch_catalog = routing.fetch_catalog = catalog_with_reserve
        ordinary_demo_call = orchestrator.DiscussionEngine._raw_call
        held = []
        failed_round_two = []
        recovery_clicked = []
        reviews = []
        def demo_call(self, provider, model, prompt, key, system_prompt=None):
            if self._request_context.get("purpose") == "Tur 2 / Mimar" and not failed_round_two:
                failed_round_two.append(True)
                raise RuntimeError("Çevrimdışı model hatası")
            if model == "demo/three:free" and not held:
                held.append(True)
                end = time.monotonic() + 3
                while time.monotonic() < end:
                    self._check_stop()
                    if self._skip_event.wait(0.01):
                        from ai_boardroom.api_transport import ModelSkipped
                        raise ModelSkipped()
                raise RuntimeError("Manual skip was not requested")
            answer = ordinary_demo_call(self, provider, model, prompt, key, system_prompt)
            if system_prompt and "Önce yanıtlanacak kullanıcı soruları: Q2." in prompt:
                answer += "\nYANIT: Q2 | Yerel SQLite kullanılabilir."
            return answer
        orchestrator.DiscussionEngine._raw_call = demo_call
        cfg["routing"].update(free_fallbacks=[], max_fallbacks=0, automatic_fallback=True,
                              free_catalog_fallback=True, free_max_fallbacks=0)
        errors = []
        QMessageBox.information = lambda *args: QMessageBox.StandardButton.Ok
        QMessageBox.critical = lambda *args: errors.append("UI error")
        QMessageBox.warning = lambda *args: errors.append("UI warning")
        app = QApplication([])
        if "--dark-settings" in sys.argv:
            palette = app.palette()
            palette.setColor(QPalette.ColorRole.Window, QColor("#1e1e1e"))
            palette.setColor(QPalette.ColorRole.Base, QColor("#252525"))
            palette.setColor(QPalette.ColorRole.WindowText, QColor("#ededed"))
            palette.setColor(QPalette.ColorRole.Text, QColor("#ededed"))
            app.setPalette(palette)
        # Windows offscreen Qt does not always discover native fonts automatically.
        font_path = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / "segoeui.ttf"
        if font_path.exists():
            QFontDatabase.addApplicationFont(str(font_path))
            app.setFont(QFont("Segoe UI", 10))
        window = ui.MainWindow()
        if "--scaled" in sys.argv:
            window.resize(910, 512)
        window.show()
        phase = ["discussion"]
        completed = []
        skip_clicked = []

        def preflight():
            try:
                from types import SimpleNamespace
                board = window.boardroom_panel
                assert [window.tabs.tabText(i) for i in range(window.tabs.count()) if window.tabs.isTabVisible(i)] == [
                    "Tartışma", "Uygulama Planı", "Geçmiş Kayıtlar"]
                assert board.discussion_stack.currentWidget() is board.empty_discussion
                assert board.start_btn.isVisible() and not board.continue_btn.isVisible()
                assert "3 tur" in board.roster_preview.text() and "Başkan" in board.roster_preview.text()
                assert all(row.name_input.text() in board.roster_preview.text() for row in window.settings_panel.persona_rows)
                assert window.model_library.table.verticalHeader().isHidden()
                assert all(window.model_library.table.horizontalHeaderItem(col).text()
                           for col in range(window.model_library.table.columnCount()))
                if "--scaled" in sys.argv:
                    assert window.devicePixelRatio() == 1.5, window.devicePixelRatio()
                    assert (window.width(), window.height()) == (910, 512), (window.width(), window.height())
                    board.project_scale_combo.setFocus(Qt.FocusReason.TabFocusReason)
                    QTest.keyClick(board.project_scale_combo, Qt.Key.Key_Tab)
                    focus = window.focusWidget()
                    assert focus is board.code_policy_combo, f"Plan seçeneklerinde Tab odağı: {focus}"
                for combo in (board.project_scale_combo, board.code_policy_combo, board.plan_detail_combo):
                    assert combo.toolTip() and combo.accessibleDescription()
                    assert all(combo.itemData(i, Qt.ItemDataRole.ToolTipRole) for i in range(combo.count()))
                assert board.plan_detail_combo.currentData() == "auto"
                board.plan_detail_combo.setCurrentIndex(board.plan_detail_combo.findData("detailed"))
                assert not board.stop_btn.isVisible() and not board.composer.isVisible()
                assert board.layer_status_label.isVisible() and "Ücretsiz OpenRouter" in board.layer_status_label.text()
                if "--screenshots" in sys.argv:
                    destination = Path(__file__).resolve().parents[1] / "outputs" / "ui_check"
                    destination.mkdir(parents=True, exist_ok=True)
                    window.grab().save(str(destination / "classroom_start.png"))
                board.example_btn.click()
                assert board.project_input.toPlainText() == ui.EXAMPLE_PROJECT and window.worker is None
                board.project_input.setPlainText("Tek kullanıcılı çevrimdışı not uygulaması")
                window.details_btn.click()
                assert window.tabs.isTabVisible(window.tabs.indexOf(window.settings_tab))
                window.open_details_tab(window.settings_tab)
                window.details_btn.click()
                assert window.tabs.currentWidget() is window.boardroom_tab
                window.api_settings_btn.click()
                assert window.tabs.currentWidget() is window.settings_tab
                assert window.settings_panel.free_api_group.isVisible() and not window.settings_panel.paid_api_group.isVisible()
                assert not window.settings_panel.summary_provider_combo.model().item(ui.PROVIDER_OPTIONS.index("openai")).isEnabled()
                if "--screenshots" in sys.argv:
                    app.processEvents()
                    window.grab().save(str(destination / "api_settings_free.png"))
                    window.settings_panel.usage_mode_combo.showPopup()
                    app.processEvents()
                    popup = window.settings_panel.usage_mode_combo.view().window()
                    popup.grab().save(str(destination / "api_mode_popup.png"))
                    window.settings_panel.usage_mode_combo.hidePopup()
                window.settings_panel.usage_mode_combo.setCurrentIndex(1)
                assert window.settings_panel.paid_api_group.isVisible() and not window.settings_panel.free_api_group.isVisible()
                assert not window.settings_panel.allow_paid_check.isChecked()
                if "--screenshots" in sys.argv:
                    app.processEvents()
                    window.grab().save(str(destination / "api_settings_paid.png"))
                window.settings_panel.usage_mode_combo.setCurrentIndex(0)
                window.details_btn.setChecked(False)
                error = "OpenRouter günlük kotası dolu. Yeni model isteği gönderilmedi."
                state = {"status": "failed", "last_error": error, "usage_mode": "free"}
                path = Path(temporary) / "eksik-test"
                path.mkdir()
                session_log.save_transcript_json(path, "Eksik oturum örneği", [], **state)
                window.worker = SimpleNamespace(session_status="failed", completed_rounds=0, rounds=2,
                                                last_error=error, isRunning=lambda: False, snapshot=lambda: state,
                                                project="Eksik oturum örneği", transcript=[])
                window.on_error(error)
                window.on_worker_finished()
                assert window.activity_alert.isVisible() and window.activity_alert_label.text() == error
                assert "gönderilemedi" in board.activity_panel.title.text()
                assert error in window.summary_panel.summary_view.toPlainText() and window.summary_panel.export_btn.isEnabled()
                window.history_panel.history_list.setCurrentRow(0)
                history = window.history_panel.history_view.toPlainText()
                assert "Eksik · Hata oluştu" in history and error in history
                assert "Nihai plan oluşturulmadı" in history
                assert "API Kullanımı" not in history and not window.history_panel.copy_history_task_btn.isVisible()
                window.history_panel.history_modes.setCurrentIndex(2)
                assert window.history_panel.history_view.toPlainText().count("API Kullanımı") == 1
                assert window.history_panel.history_view.verticalScrollBar().value() == 0
                legacy = Path(temporary) / "eski-markdown"
                legacy.mkdir()
                (legacy / "ozet.md").write_text("# Arşiv raporu\n\nEski rapor korunur.", encoding="utf-8")
                window.load_history_list()
                window.history_panel.history_list.setCurrentRow(0)
                assert window.history_panel.history_modes.currentIndex() == 0
                assert "Eski rapor korunur." in window.history_panel.history_view.toPlainText()
                assert not window.history_panel.history_views.task
                window.worker.session_status = "save_failed"
                window.update_classroom_controls()
                assert board.export_transcript_btn.isVisible()
                window.dismiss_activity_alert()
                assert not window.activity_alert.isVisible() and not errors
                window.worker = None
                free_picker = ModelPicker(window.model_library.entries(), "free", window)
                paid_picker = ModelPicker(window.model_library.entries(), "paid", window)
                assert free_picker.items.count() == 4 and paid_picker.items.count() == 1
                free_picker.items.setCurrentRow(0)
                free_picker.choose()
                assert free_picker.selected["tier"] == "free"
                editor = ModelEditor(parent=window)
                if "--screenshots" in sys.argv:
                    editor.show()
                    app.processEvents()
                    editor.grab().save(str(destination / "dark_model_editor.png"))
                    editor.hide()
                editor.provider.setCurrentText("openai")
                editor.identifier.setText("demo/custom-model")
                editor.name.setText("Elle eklenen deneme")
                editor.validate()
                entry = editor.value()
                window.model_library.custom_models.append(entry)
                window.model_library.filter.setCurrentIndex(1)
                window.model_library.populate()
                assert window.model_library.table.rowCount() == 2
                for row in range(window.model_library.table.rowCount()):
                    if window.model_library.table.item(row, 1).text() == entry["id"]:
                        window.model_library.table.setCurrentCell(row, 0)
                window.model_library.remove_model()
                assert not window.model_library.custom_models
                window.model_library.filter.setCurrentIndex(0)
                window.model_library.table.setCurrentCell(0, 0)
                urls = []
                ui.QDesktopServices.openUrl = lambda url: (urls.append(url.toString()) or True)
                window.model_library.open_selected()
                assert urls[0].startswith("https://openrouter.ai/demo/")
                paid_cfg = deepcopy(cfg)
                config.apply_paid_plan_preset(paid_cfg)
                paid_catalog = catalog_with_reserve()
                paid_entry = next(entry for entry in paid_catalog["models"] if entry["tier"] == "paid")
                paid_catalog["models"].extend({**paid_entry, "id": model, "name": model} for model in config.PAID_PLAN_MODELS)
                with patch.object(ui, "load_config", return_value=paid_cfg), patch.object(model_ui, "cached_catalog", return_value=paid_catalog):
                    paid_window = ui.MainWindow()
                try:
                    paid_window.show()
                    paid_window.open_details_tab(paid_window.settings_tab)
                    assert paid_window.settings_panel.team_preset_combo.count() == 3 and paid_window.settings_panel.load_team_preset_btn.isVisible()
                    assert paid_window.settings_panel.summary_model_input.text() == config.PAID_PLAN_MODERATOR
                    assert paid_window.model_library.table.rowCount() == len(config.PAID_PLAN_MODELS)
                    assert all(paid_window.model_library.table.item(row, 3).text() == "1M token: giriş $1 / çıkış $2"
                               for row in range(len(config.PAID_PLAN_MODELS)))
                    for index, preset in enumerate(config.PLAN_TEAM_PRESETS.values()):
                        paid_window.settings_panel.team_preset_combo.setCurrentIndex(index)
                        paid_window.settings_panel.load_team_preset_btn.click()
                        assert tuple(row.model_input.text() for row in paid_window.settings_panel.persona_rows) == preset["models"]
                        assert paid_window.settings_panel.summary_model_input.text() == preset["chair"]
                        assert paid_window.settings_panel.rounds_spin.value() == 2
                        assert paid_window.boardroom_panel.plan_detail_combo.currentData() == "balanced"
                    roster = [row.to_dict() for row in paid_window.settings_panel.persona_rows]
                    buttons = {button.text(): button for button in paid_window.settings_panel.chair_shortcuts.findChildren(QPushButton)}
                    for label, model in config.PLAN_CHAIR_SHORTCUTS:
                        assert buttons[label].isVisible()
                        buttons[label].click()
                        assert paid_window.settings_panel.summary_model_input.text() == model
                    assert [row.to_dict() for row in paid_window.settings_panel.persona_rows] == roster
                    assert not paid_window.settings_panel.allow_paid_check.isChecked() and paid_window.worker is None
                finally:
                    paid_window.close()
                # A paid key alone must never enable a paid run.
                window.settings_panel.usage_mode_combo.setCurrentIndex(1)
                window.settings_panel.paid_key_inputs["openrouter"].setText("separate-paid-demo-key")
                warnings = []
                original_warning = QMessageBox.warning
                QMessageBox.warning = lambda *args: warnings.append(True)
                window.on_start()
                QMessageBox.warning = original_warning
                assert warnings and window.worker is None
                window.settings_panel.usage_mode_combo.setCurrentIndex(0)
                window.details_btn.setChecked(False)
                window.on_start()
                assert board.discussion_stack.currentWidget() is board.transcript_view
                assert not board.topic_panel.isVisible()
                assert board.composer.isVisible() and board.stop_btn.isVisible()
                assert not board.start_btn.isVisible() and not board.continue_btn.isVisible()
            except Exception as exc:
                errors.append("UI preflight: " + str(exc))
                app.exit(1)

        def check():
            board = window.boardroom_panel
            if errors:
                app.exit(1)
                return
            if (not skip_clicked and board.activity_panel.phase == "attempt" and
                    board.activity_panel.current_model == "demo/three:free" and board.activity_panel.skip_button.isEnabled()):
                assert "Tur 1/3" in board.activity_panel.title.text() and "yanıtlıyor" in board.activity_panel.title.text()
                board.activity_panel.skip_button.click()
                skip_clicked.append(True)
            if board.continue_btn.isEnabled():
                if window.worker.session_status == "round_incomplete":
                    if recovery_clicked:
                        return  # The picker runs a nested Qt event loop.
                    if board.continue_btn.text() != "Eksik Yanıtları Dene" or "Mimar" not in board.activity_panel.title.text():
                        errors.append("Incomplete round recovery action missing")
                        app.exit(1)
                        return
                    if len([m for m in window.worker.transcript if m["round"] == 2 and m["speaker"] not in ("Mimar", "Sen")]) != 2:
                        errors.append("Remaining participants were not called before recovery")
                        app.exit(1)
                        return
                    recovery_clicked.append(True)
                    if "--screenshots" in sys.argv:
                        destination = Path(__file__).resolve().parents[1] / "outputs" / "ui_check"
                        window.grab().save(str(destination / "classroom_recovery.png"))
                    def choose_transfer():
                        dialog = app.activeModalWidget()
                        if not isinstance(dialog, ModelPicker):
                            errors.append("Handoff model picker did not open")
                            return
                        dialog.search.setText("demo/zz-transfer:free")
                        dialog.items.setCurrentRow(0)
                        dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok).click()
                    QTimer.singleShot(0, choose_transfer)
                    board.handoff_btn.click()
                    return
                if window.worker.completed_rounds == 1 and not window.worker.user_objections:
                    assert board.objection_btn.isEnabled()
                    board.user_input.setText("Çevrimdışı kullanım gerekli.")
                    board.objection_btn.click()
                    assert board.question_btn.isEnabled()
                    board.user_input.setText("Çevrimdışı kayıt nasıl tutulacak")
                    board.question_btn.click()
                    assert "Q2 · Yanıt bekliyor" in board.transcript_view.toPlainText()
                window.on_continue()
            if board.plan_actions.isVisible() and window.worker.session_status == "awaiting_plan":
                if window.worker.completed_rounds not in reviews:
                    assert board.plan_format_label.isVisible() and board.plan_format_hint.isVisible()
                    assert board.plan_format_label.buddy() is board.plan_format_input
                    assert "kontrol listesi" in board.plan_format_input.toolTip()
                    assert board.extra_round_btn.toolTip() and board.prepare_plan_btn.toolTip()
                    assert board.prepare_plan_btn.objectName() == "primary"
                    assert "Q2 · Yanıtlandı" in board.transcript_view.toPlainText()
                    reviews.append(window.worker.completed_rounds)
                    assert not any(call["purpose"] == "summary" for call in window.worker.api_calls)
                    if window.worker.completed_rounds == 3:
                        def select_roles():
                            dialog = app.activeModalWidget()
                            for check in dialog.findChildren(QCheckBox):
                                check.setChecked(check.text() == "Eleştirmen")
                            dialog.findChild(QLineEdit).setText("İlk kullanım riskini değerlendir.")
                            dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok).click()
                        QTimer.singleShot(0, select_roles)
                        board.extra_round_btn.click()
                    else:
                        board.plan_format_input.setText("Tek paragraf")
                        board.prepare_plan_btn.click()
            summary_panel = window.summary_panel
            if phase[0] == "discussion" and window.worker and not window._busy() and summary_panel.retry_summary_btn.isEnabled():
                if (window.worker.session_status != "completed" or len(window.worker.transcript) != 12
                        or not recovery_clicked or not window.worker.round_failures[0]["recovered_by"]
                        or not window.worker.model_handoffs
                        or window.worker.model_handoffs[0]["to"]["actual_model"] != "demo/zz-transfer:free"
                        or "Kullanıcı seçimiyle model devri" not in board.transcript_view.toPlainText()):
                    errors.append("Discussion did not complete")
                    app.exit(1)
                    return
                assert reviews == [3, 4]
                assert window.worker.last_full_round == 3
                assert not window.worker.unanswered_user_question_ids()
                assert any(q["from"] == "Sen" and q["answer"] == "Yerel SQLite kullanılabilir."
                           for q in window.worker.questions)
                assert window.worker.plan_detail == "detailed"
                assert "Plan ayrıntısı:** Ayrıntılı" in summary_panel.last_summary_md
                assert window.worker.round_extensions[0]["participants"] == ["Eleştirmen"]
                assert "Tek paragraf" in summary_panel.last_summary_md and "Odaklı ek değerlendirme" in summary_panel.last_summary_md
                assert window.tabs.currentWidget() is window.plan_tab
                assert summary_panel.plan_review_label.isVisible()
                plan_text = summary_panel.summary_view.toPlainText()
                assert "Çevrimdışı demo" in plan_text and "API kullanımı ve model değişimleri" not in plan_text
                assert "Üzerinde uzlaşılan konular" not in plan_text and "Sistem doğrulaması" not in plan_text
                assert summary_panel.copy_task_btn.isEnabled()
                summary_panel.full_report_btn.click()
                assert "API kullanımı ve model değişimleri" in summary_panel.summary_view.toPlainText()
                summary_panel.copy_task_btn.click()
                assert QApplication.clipboard().text() == summary_panel.last_plan_md
                assert "Uygulama görevi panoya kopyalandı." in summary_panel.plan_status_label.text()
                summary_panel.full_report_btn.click()
                assert summary_panel.summary_view.toPlainText() == plan_text
                if not all(text in window.tracking_view.toPlainText() for text in ("SQLite", "Çevrimdışı kullanım gerekli.", "Yanıt bekliyor")):
                    errors.append("Tracking view missing data")
                    app.exit(1)
                    return
                if not any(e["event"] == "fallback" for e in window.worker.routing_events):
                    errors.append("429 did not trigger a fallback")
                    app.exit(1)
                    return
                if not skip_clicked or not any(e.get("reason") == "user_skip" for e in window.worker.api_errors):
                    errors.append("Other model button did not skip the current request")
                    app.exit(1)
                    return
                plans = [e for e in window.worker.routing_events if e["event"] == "plan"]
                if not plans or len(plans[0]["candidates"]) != 4:
                    errors.append("Catalog pool was not used with empty manual pool and legacy zero limit")
                    app.exit(1)
                    return
                if "429" not in window.api_view.toPlainText():
                    errors.append("API usage view did not show quota error")
                    app.exit(1)
                    return
                if window.model_library.table.rowCount() != 4 or window.settings_panel.allow_paid_check.isChecked():
                    errors.append("Free model library or paid opt-in incorrect")
                    app.exit(1)
                    return
                if str(window.session_dir) not in board.session_location_label.text():
                    errors.append("Session location missing from UI")
                    app.exit(1)
                    return
                for row in range(window.history_panel.history_list.count()):
                    item = window.history_panel.history_list.item(row)
                    if item.data(Qt.ItemDataRole.UserRole) == window.session_dir.name:
                        window.history_panel.history_list.setCurrentRow(row)
                        break
                assert window.history_panel.history_modes.currentIndex() == 0
                history = window.history_panel.history_view.toPlainText()
                assert "Uygulama Planı" in history and "Sorularınız ve yanıtlar" in history
                assert "API Kullanımı" not in history and "Takip uyarıları" not in history
                assert window.history_panel.history_views.task == summary_panel.last_plan_md
                window.history_panel.copy_history_task_btn.click()
                assert QApplication.clipboard().text() == summary_panel.last_plan_md
                for index, name in enumerate(("Özet ve Plan", "Tartışma", "Teknik Kayıtlar")):
                    window.history_panel.history_modes.setCurrentIndex(index)
                    document = window.history_panel.history_print_document()
                    assert document.toPlainText() == window.history_panel.history_view.toPlainText()
                    assert document.toPlainText().startswith(name)
                    if index == 2:
                        assert document.toPlainText().count("Takip uyarıları") == 1
                        assert "Soru 2 (Q2)" in document.toPlainText()
                    pdf = Path(temporary) / f"rapor-{index}.pdf"
                    assert window.history_panel.save_history_pdf(str(pdf))
                    assert pdf.read_bytes().startswith(b"%PDF-") and pdf.read_bytes().rstrip().endswith(b"%%EOF")
                opened = []
                ui.QDesktopServices.openUrl = lambda url: (opened.append(url.toLocalFile()) or True)
                window.history_panel.on_open_session_folder()
                if not opened or Path(opened[0]).resolve() != window.session_dir.resolve():
                    errors.append("Wrong session folder")
                    app.exit(1)
                    return
                phase[0] = "summary"
                window.on_retry_summary()
            elif phase[0] == "summary" and not window._busy() and summary_panel.retry_summary_btn.isEnabled():
                if window.worker.session_status != "completed" or not summary_panel.last_summary_md:
                    errors.append("Summary retry failed")
                    app.exit(1)
                    return
                if "demo/one:free" not in board.activity_panel.history.toPlainText() or "demo/two:free" not in board.activity_panel.history.toPlainText():
                    errors.append("Visible activity panel lost attempted model names")
                    app.exit(1)
                    return
                if board.activity_panel.timer.isActive() or board.activity_panel.phase != "completed":
                    errors.append("Activity indicator did not finish with the worker")
                    app.exit(1)
                    return
                completed.append(True)
                if "--screenshots" in sys.argv:
                    destination = Path(__file__).resolve().parents[1] / "outputs" / "ui_check"
                    destination.mkdir(parents=True, exist_ok=True)
                    window.tabs.setCurrentWidget(window.plan_tab)
                    app.processEvents()
                    window.grab().save(str(destination / "classroom_plan.png"))
                    window.details_btn.setChecked(True)
                    for widget, name in [(window.model_library, "model_library"), (window.api_tab, "api_usage"),
                                         (window.tabs.widget(3), "settings")]:
                        window.tabs.setCurrentWidget(widget)
                        app.processEvents()
                        window.grab().save(str(destination / (name + ".png")))
                    window.setWindowTitle("ÇEVRİMDIŞI GÖRSEL TEST — gerçek API yok")
                    board.status_label.setText("SAHTE GÖRSEL TEST — gerçek çağrı yapılmıyor")
                    window.tabs.setCurrentIndex(0)
                    board.activity_panel.begin(clear=True)
                    common = {"requested_model": "demo/one:free", "provider": "openrouter", "purpose": "Tur 1 / Mimar"}
                    window.on_route_activity({**common, "event": "plan", "automatic_fallback": True, "catalog_fallback": True,
                                              "candidates": [{"provider": "openrouter", "model": mid} for mid in ["demo/one:free", "demo/two:free", "demo/three:free"]]})
                    window.on_route_activity({**common, "event": "attempt", "model": "demo/one:free", "request_id": "visual-1", "timeout_seconds": 60, "attempt": 1, "attempt_limit": 2, "candidate_index": 1, "candidate_count": 3})
                    window.on_route_activity({**common, "event": "failure", "model": "demo/one:free", "http_status": 429, "reason": "rate_limit"})
                    window.on_route_activity({**common, "event": "retry", "model": "demo/one:free", "seconds": 36})
                    window.on_route_activity({**common, "event": "wait", "model": "demo/one:free", "seconds": 36, "reason": "Kota sonrası yeniden deneme"})
                    app.processEvents()
                    window.grab().save(str(destination / "activity_wait.png"))
                    window.on_route_activity({**common, "event": "fallback", "model": "demo/two:free"})
                    window.on_route_activity({**common, "event": "attempt", "model": "demo/two:free", "request_id": "visual-2", "timeout_seconds": 60, "attempt": 1, "attempt_limit": 2, "candidate_index": 2, "candidate_count": 3})
                    app.processEvents()
                    window.grab().save(str(destination / "activity_fallback.png"))
                    window.grab().save(str(destination / "activity_deadline.png"))
                window.close()
                app.quit()

        timer = QTimer()
        timer.timeout.connect(check)
        timer.start(25)
        QTimer.singleShot(0, preflight)
        QTimer.singleShot(15000, lambda: (errors.append("Timeout"), window.on_stop(), app.exit(1)))
        result = app.exec()
        if window._busy():
            window.on_stop()
            if window.worker:
                window.worker.wait(3000)
            if window.summary_worker:
                window.summary_worker.wait(3000)
        if errors or not completed or result:
            print("Qt smoke test FAILED:", ", ".join(errors))
            return 1
        print("Qt smoke test OK: full rounds, focused round, plan approval, format note, 429 fallback, model handoff and summary retry; no network.")
        return 0


if __name__ == "__main__":
    sys.exit(main())
