from copy import deepcopy
import json
import os
from pathlib import Path
import re
import subprocess

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QDesktopServices, QIcon
from PyQt6.QtWidgets import (
    QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QLabel,
    QTextBrowser, QPushButton, QComboBox, QMessageBox, QTabWidget,
    QFileDialog, QFrame, QInputDialog, QDialog,
)

from ..agent_bridge import AgentBridge
from ..agent_catalog import AgentCatalogError, find_agent_executable, validate_agent_selection
from ..agent_transport import sanitized_agent_env
from ..config import load_config, save_config, SESSIONS_DIR, active_api_keys, PAID_PLAN_MODELS
from ..orchestrator import is_cli_agent_participant
from .workers import AgentCatalogWorker, DiscussionWorker, SummaryWorker
from ..session_log import (build_summary_report, build_tracking_html,
                          build_api_html, extract_application_task, extract_plan_review)
from ..session_service import (available_handoff_options, build_coding_handoff, create_discussion_engine,
                              output_retry_increases, prepare_resumed_engine, prepare_revision_engine,
                              render_session_export, validate_participants, validate_project,
                              validate_session_routes, validate_summary_retry)
from ..readable_report import load_session_state
from ..routing import DEFAULT_ROUTING
from .boardroom_ui import BoardroomPanel, EXAMPLE_PROJECT
from .summary_ui import CodingHandoffDialog, SummaryPanel
from .history_ui import HistoryPanel
from .settings_ui import PROVIDER_OPTIONS, SettingsPanel
from .model_ui import ModelLibrary
from .account_ui import AccountPanel
from .classroom_style import CLASSROOM_STYLE

APP_ICON = Path(__file__).resolve().parents[1] / "assets" / "ai-boardroom.ico"
WINDOWS_APP_ID = "FikrimVar.AIBoardroom"


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowIcon(QIcon(str(APP_ICON)))
        self.setStyleSheet(CLASSROOM_STYLE)
        self.setWindowTitle("AI-Boardroom 2.0 — İnsan denetimli müzakere")
        screen = self.screen().availableGeometry()
        self.resize(min(1080, screen.width() - 16), min(760, screen.height() - 40))

        self.cfg = load_config()
        self.cfg.setdefault("routing", deepcopy(DEFAULT_ROUTING))
        self.cfg.setdefault("paid_api_keys", {})
        self.cfg.setdefault("custom_models", [])
        self.paid_plan_only = bool(self.cfg["routing"].get("paid_plan_only"))
        self.worker = None
        self.summary_worker = None
        self.agent_catalog_worker = None
        self._agent_bridge_factory = lambda: AgentBridge()
        self._coding_handoff_launcher = self._default_coding_handoff_launcher
        self._cleanup_blocked_bridge = False
        self._discussion_active = False
        self._summary_active = False
        self.session_dir = None
        self._summary_retry_failed = False
        self._persistent_error = ""

        self.tabs = QTabWidget()
        workspace = QWidget()
        workspace.setObjectName("workspace")
        workspace_layout = QVBoxLayout(workspace)
        workspace_layout.setContentsMargins(16, 10, 16, 10)
        workspace_layout.setSpacing(10)

        header = QFrame()
        header.setObjectName("appHeader")
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(16, 10, 12, 10)
        identity = QVBoxLayout()
        identity.setSpacing(1)
        brand = QLabel("AI-Boardroom")
        brand.setObjectName("brand")
        identity.addWidget(brand)
        tagline = QLabel("Fikirden uygulama planına")
        tagline.setObjectName("tagline")
        identity.addWidget(tagline)
        header_layout.addLayout(identity, 1)
        self.api_settings_btn = QPushButton("API Ayarları")
        self.api_settings_btn.setToolTip("API anahtarını, kullanım katmanını, rolleri ve başlangıçtaki tur sayısını ayarlayın.")
        self.api_settings_btn.clicked.connect(lambda: self.open_details_tab(self.settings_tab))
        header_layout.addWidget(self.api_settings_btn)
        self.details_btn = QPushButton("Ayrıntıları Aç")
        self.details_btn.setCheckable(True)
        self.details_btn.setToolTip("Ayarlar, Model Kütüphanesi, Müzakere Takibi ve API Kullanımı sekmelerini gösterir veya gizler.")
        self.details_btn.toggled.connect(self.set_details_visible)
        header_layout.addWidget(self.details_btn)
        workspace_layout.addWidget(header)
        self.startup_resume_source = None
        self.recovery_banner = QFrame()
        self.recovery_banner.setObjectName("topicPanel")
        recovery_layout = QHBoxLayout(self.recovery_banner)
        self.recovery_label = QLabel()
        self.recovery_label.setTextFormat(Qt.TextFormat.PlainText)
        self.recovery_label.setWordWrap(True)
        recovery_layout.addWidget(self.recovery_label, 1)
        self.resume_startup_btn = QPushButton("Kaldığı Yerden Devam Et")
        self.resume_startup_btn.setObjectName("primary")
        self.resume_startup_btn.setToolTip("Oturumu son kayıttan açar. Model çağrısı için onayınızı bekler.")
        self.resume_startup_btn.clicked.connect(lambda: self.resume_saved_session(self.startup_resume_source))
        recovery_layout.addWidget(self.resume_startup_btn)
        self.new_session_btn = QPushButton("Yeni Oturum")
        self.new_session_btn.setToolTip("Tartışma ekranına döner. Yarım oturum Geçmiş Kayıtlar'da kalır.")
        self.new_session_btn.clicked.connect(self.dismiss_startup_recovery)
        recovery_layout.addWidget(self.new_session_btn)
        self.recovery_banner.hide()
        workspace_layout.addWidget(self.recovery_banner)
        self.activity_alert = QFrame()
        self.activity_alert.setObjectName("activityAlert")
        alert_layout = QHBoxLayout(self.activity_alert)
        self.activity_alert_label = QLabel()
        self.activity_alert_label.setTextFormat(Qt.TextFormat.PlainText)
        self.activity_alert_label.setWordWrap(True)
        alert_layout.addWidget(self.activity_alert_label, 1)
        details = QPushButton("Durumu Göster")
        details.setToolTip("Tartışma ekranına ve o anki model durumuna döner.")
        details.clicked.connect(lambda: self.tabs.setCurrentIndex(0))
        alert_layout.addWidget(details)
        api_details = QPushButton("API Günlüğü")
        api_details.setToolTip("Bu oturumun model denemelerini, hata kayıtlarını ve bildirilen token kullanımını açar.")
        api_details.clicked.connect(lambda: self.open_details_tab(self.api_tab))
        alert_layout.addWidget(api_details)
        dismiss = QPushButton("Kapat")
        dismiss.setToolTip("Bu bildirimi gizler. Tartışma akışı devam eder.")
        dismiss.clicked.connect(self.dismiss_activity_alert)
        alert_layout.addWidget(dismiss)
        self.activity_alert.hide()
        workspace_layout.addWidget(self.activity_alert)
        workspace_layout.addWidget(self.tabs, 1)
        self.setCentralWidget(workspace)

        self.setup_boardroom_tab()
        self.setup_summary_tab()
        self.setup_history_tab()
        self.setup_settings_tab()
        self.model_library = ModelLibrary(self.cfg["custom_models"], auto_refresh=self.cfg.get("catalog_auto_refresh", True),
                                          allowed_ids=PAID_PLAN_MODELS if self.paid_plan_only else None)
        self.model_library.changed.connect(self.on_catalog_changed)
        self.tabs.addTab(self.model_library, "Model Kütüphanesi")
        self.setup_tracking_tab()
        self.api_view = QTextBrowser()
        self.api_view.setHtml(build_api_html({"usage_mode": self.settings_panel.usage_mode_combo.currentData()}))
        self.api_tab = QWidget()
        api_layout = QVBoxLayout(self.api_tab)
        self.account_panel = AccountPanel(self.settings_panel.openrouter_key)
        api_layout.addWidget(self.account_panel)
        api_layout.addWidget(self.api_view, 1)
        self.tabs.addTab(self.api_tab, "API Kullanımı / Bakiye")
        self.tabs.currentChanged.connect(lambda: self.account_panel.refresh()
                                        if self.tabs.currentWidget() is self.api_tab else None)
        self.tabs.currentChanged.connect(self.update_roster_preview)

        self.load_history_list(offer_recovery=True)
        self.update_paid_plan_settings()
        self.settings_panel.on_usage_mode_changed()
        self.set_details_visible(False)
        self.update_roster_preview()

    def set_details_visible(self, visible):
        advanced = (self.settings_tab, self.model_library, self.tracking_tab, self.api_tab)
        if not visible and self.tabs.currentWidget() in advanced:
            self.tabs.setCurrentWidget(self.boardroom_tab)
        for page in advanced:
            self.tabs.setTabVisible(self.tabs.indexOf(page), visible)
        self.details_btn.setText("Ayrıntıları Kapat" if visible else "Ayrıntıları Aç")
        self.update_classroom_controls()

    def open_details_tab(self, tab):
        self.details_btn.setChecked(True)
        self.tabs.setCurrentWidget(tab)

    def update_classroom_controls(self):
        advanced = self.details_btn.isChecked()
        panel = self.boardroom_panel
        worker = self.worker
        discussion_running = bool(worker and (self._discussion_active or worker.isRunning()))
        summary_running = bool(self.summary_worker and (self._summary_active or self.summary_worker.isRunning()))
        busy = discussion_running or summary_running
        starting = not busy
        stopping = bool(worker and hasattr(worker, "is_stopping") and worker.is_stopping())
        mode = getattr(worker, "session_status", "")
        paused = discussion_running and not stopping and bool(getattr(worker, "is_paused", False))
        can_continue = paused and mode != "awaiting_plan"
        can_compose = discussion_running and not stopping and bool(getattr(worker, "accepting_messages", False))
        can_retry_summary = bool(
            starting and worker
            and worker.completed_rounds == worker.rounds
            and (
                (getattr(worker, "external_chair", None) is None and mode in ("completed", "summary_failed"))
                or (is_cli_agent_participant(getattr(worker, "chair", None)) and mode == "summary_failed")
            )
        )
        show_output = self.paid_plan_only and (starting or paused)

        panel.start_btn.setEnabled(starting)
        panel.start_btn.setVisible(starting)
        panel.continue_btn.setEnabled(can_continue)
        panel.continue_btn.setVisible(can_continue)
        panel.stop_btn.setEnabled(busy and not stopping)
        panel.stop_btn.setVisible(busy)
        panel.topic_panel.setVisible(starting)
        panel.set_output_controls_location(starting)
        panel.project_scale_combo.setEnabled(starting)
        panel.code_policy_combo.setEnabled(starting)
        panel.plan_detail_combo.setEnabled(starting)
        panel.output_controls.setVisible(show_output)
        panel.set_composer_enabled(can_compose)
        panel.composer.setVisible(can_compose)
        panel.status_label.setVisible(not starting or bool(panel.status_label.text()))
        panel.session_location_label.setVisible(advanced and worker is not None)
        panel.export_transcript_btn.setVisible(worker is not None and (advanced or mode == "save_failed"))
        self.summary_panel.retry_summary_btn.setEnabled(can_retry_summary)
        self.summary_panel.retry_summary_btn.setVisible(
            can_retry_summary
            and (advanced or not self.summary_panel.last_plan_md or mode == "summary_failed")
        )

    def update_roster_preview(self):
        if self.tabs.currentWidget() is not self.boardroom_tab:
            return
        roster = [row.to_dict() for row in self.settings_panel.persona_rows]
        chair = self.settings_panel.chair_config()
        if chair.get("kind") == "cli_agent":
            effort = f" ({chair['reasoning_effort']})" if chair.get("reasoning_effort") else ""
            moderator = f"{chair['agent'].capitalize()} CLI · {chair.get('model') or 'Model seçilmedi'}{effort}"
        else:
            moderator = chair.get("model") or "Model seçilmedi"
        self.boardroom_panel.update_roster_preview(roster, self.settings_panel.rounds_spin.value(), moderator)

    def setup_boardroom_tab(self):
        self.boardroom_panel = BoardroomPanel(self.cfg.get("discussion_options"), SESSIONS_DIR, parent=self)
        self.boardroom_tab = self.boardroom_panel
        self.boardroom_panel.start_requested.connect(self.on_start)
        self.boardroom_panel.continue_requested.connect(self.on_continue)
        self.boardroom_panel.stop_requested.connect(self.on_stop)
        self.boardroom_panel.handoff_requested.connect(self.on_model_handoff)
        self.boardroom_panel.export_transcript_requested.connect(self.on_export_transcript)
        self.boardroom_panel.prepare_plan_requested.connect(self.on_prepare_plan)
        self.boardroom_panel.extra_round_requested.connect(self.on_extra_round)
        self.boardroom_panel.send_message_requested.connect(
            lambda objection, question: self.on_send_user_msg(objection=objection, question=question)
        )
        self.boardroom_panel.output_limit_changed.connect(self.update_output_retry_labels)
        self.boardroom_panel.activity_notification.connect(self.on_activity_notification)
        self.boardroom_panel.skip_model_requested.connect(self.on_skip_model)
        index = self.tabs.addTab(self.boardroom_panel, "Tartışma")
        self.tabs.setTabToolTip(index, "Konuyu girin, katılımcı görüşlerini izleyin ve planı ne zaman isteyeceğinize karar verin.")

    def setup_summary_tab(self):
        self.summary_panel = SummaryPanel(
            lambda: (getattr(self, "session_dir", None), self._current_readable_state()),
            open_url_getter=lambda: QDesktopServices.openUrl,
            parent=self,
        )
        self.plan_tab = self.summary_panel
        self.summary_panel.retry_summary_requested.connect(self.on_retry_summary)
        self.summary_panel.save_plan_requested.connect(self.on_save_plan)
        self.summary_panel.revise_plan_requested.connect(self.on_revise_plan)
        self.summary_panel.handoff_to_agent_requested.connect(self.on_handoff_to_coding_agent)
        index = self.tabs.addTab(self.summary_panel, "Uygulama Planı")
        self.tabs.setTabToolTip(index, "Uygulama planını ve tamamlanan oturumun tam raporunu inceleyin.")

    def setup_tracking_tab(self):
        tab = QWidget()
        self.tracking_tab = tab
        layout = QVBoxLayout(tab)
        info = QLabel("Görüşler ve destekler modelin META kayıtlarından izlenir. Sessizlik onay sayılmaz; raporu inceleyin.")
        info.setWordWrap(True)
        layout.addWidget(info)
        self.tracking_view = QTextBrowser()
        layout.addWidget(self.tracking_view)
        row = QHBoxLayout()
        self.cancel_decision_combo = QComboBox()
        self.cancel_decision_btn = QPushButton("Seçili öneriyi iptal et")
        self.cancel_decision_btn.setEnabled(False)
        self.cancel_decision_btn.clicked.connect(self.on_cancel_decision)
        row.addWidget(self.cancel_decision_combo)
        row.addWidget(self.cancel_decision_btn)
        layout.addLayout(row)
        self.tabs.addTab(tab, "Müzakere Takibi")

    def on_cancel_decision(self):
        decision_id = self.cancel_decision_combo.currentData()
        if decision_id and self.worker and self.worker.accepting_messages:
            try:
                self.worker.submit_user_message(f"İPTAL: {decision_id}")
            except Exception:
                self.on_error("İptal talimatı kaydedilemedi. Disk alanını kontrol edin.")
                self.on_stop()

    def setup_history_tab(self):
        self.history_panel = HistoryPanel(
            lambda: SESSIONS_DIR,
            self._busy,
            open_url_getter=lambda: QDesktopServices.openUrl,
            recovery_active_getter=lambda: not self.recovery_banner.isHidden(),
            parent=self,
        )
        self.history_panel.resume_requested.connect(self.resume_saved_session)
        self.history_panel.recovery_candidate_changed.connect(self._on_recovery_candidate)
        index = self.tabs.addTab(self.history_panel, "Geçmiş Kayıtlar")
        self.tabs.setTabToolTip(index, "Daha önce kaydedilen oturumları ve raporları açın.")

    def _on_recovery_candidate(self, latest):
        if latest:
            self.startup_resume_source = latest["name"]
            topic = latest["topic"]
            state = latest["state"]
            display_topic = topic[:96].rstrip() + ("…" if len(topic) > 96 else "")
            self.recovery_label.setText(f"Yarım kalan oturum · {state['completed_rounds']}/{state['rounds']} tur tamamlandı\n{display_topic}")
            self.recovery_banner.show()
        else:
            self.startup_resume_source = None
            self.recovery_banner.hide()

    def load_history_list(self, *, offer_recovery=False):
        self.history_panel.load_history_list(offer_recovery=offer_recovery or not self.recovery_banner.isHidden())

    def setup_settings_tab(self):
        self.settings_panel = SettingsPanel(
            self.cfg,
            is_busy=self._busy,
            catalog_entries_getter=lambda: self.model_library.entries() if hasattr(self, "model_library") else [],
            collect_all_cb=self.collect_settings,
            parent=self,
        )
        self.settings_tab = self.settings_panel
        self.settings_panel.open_library_requested.connect(lambda: self.open_details_tab(self.model_library))
        self.settings_panel.save_requested.connect(self.on_save_settings)
        self.settings_panel.usage_mode_changed.connect(self.on_usage_mode_changed)
        self.settings_panel.readiness_changed.connect(self.update_api_readiness)
        self.settings_panel.paid_plan_activated.connect(self._on_paid_plan_activated)
        self.settings_panel.discussion_options_loaded.connect(self.show_discussion_options)
        self.settings_panel.catalog_sync_requested.connect(self._sync_catalog_if_ready)
        self.settings_panel.refresh_cli_agents_requested.connect(self.refresh_cli_agents)
        self.tabs.addTab(self.settings_panel, "Ayarlar")

    def refresh_cli_agents(self):
        if self.agent_catalog_worker and self.agent_catalog_worker.isRunning():
            return
        self.settings_panel.cli_status_label.setText("Yerel Codex ve Antigravity CLI katalogları sorgulanıyor…")
        self.settings_panel.refresh_cli_btn.setEnabled(False)
        worker = AgentCatalogWorker(parent=self)
        self.agent_catalog_worker = worker
        worker.result.connect(self.settings_panel.set_agent_catalogs)
        worker.error.connect(self.settings_panel.cli_status_label.setText)

        def _cleanup_worker(w=worker):
            self.settings_panel.refresh_cli_btn.setEnabled(True)
            if self.agent_catalog_worker is w:
                self.agent_catalog_worker = None
            w.deleteLater()

        worker.finished.connect(_cleanup_worker)
        worker.start()

    def _sync_catalog_if_ready(self):
        if hasattr(self, "model_library"):
            self.on_catalog_changed()

    def _on_paid_plan_activated(self):
        self.paid_plan_only = True
        self.model_library.set_scope(PAID_PLAN_MODELS)
        self.update_paid_plan_settings()
        self.update_classroom_controls()

    def update_api_readiness(self):
        if self._busy():
            return
        self.boardroom_panel.layer_status_label.setText(self.settings_panel.readiness_text())

    def on_usage_mode_changed(self):
        self.update_api_readiness()
        if hasattr(self, "model_library"):
            self.on_catalog_changed()

    def on_catalog_changed(self):
        self.settings_panel.sync_catalog(self.model_library.entries())
        if self.worker and self.worker.handoff_targets():
            self.on_round_paused(self.worker.completed_rounds + 1)

    def update_paid_plan_settings(self):
        if not self.settings_panel.paid_plan_only:
            return
        self.paid_plan_only = True
        self.settings_panel.apply_paid_plan_ui()
        self.model_library.note.setText("Bu modeller hem katılımcı hem başkan olarak seçilebilir.")
        account_source = self.account_panel.source
        previous = account_source.blockSignals(True)
        account_source.setCurrentIndex(account_source.findData("paid"))
        account_source.blockSignals(previous)

    def show_discussion_options(self, options):
        self.boardroom_panel.show_discussion_options(options)

    def collect_settings(self):
        self.settings_panel.paid_plan_only = self.paid_plan_only
        self.settings_panel.write_to_config(self.cfg, self.model_library.custom_models,
                                            self.boardroom_panel.discussion_options())

    def dismiss_startup_recovery(self):
        self.startup_resume_source = None
        self.recovery_banner.hide()
        self.tabs.setCurrentWidget(self.boardroom_tab)
        self.boardroom_panel.project_input.setFocus()

    def _show_validation_issue(self, issue):
        QMessageBox.warning(self, issue.title, issue.message)
        if issue.open_settings:
            self.open_details_tab(self.settings_tab)

    def _needs_agent_bridge(self, personas, chair):
        return any(is_cli_agent_participant(p) for p in personas) or is_cli_agent_participant(chair)

    def _check_bridge_ready_for_new_session(self):
        bridge = getattr(self.worker, "agent_bridge", None)
        if bridge is not None:
            if bridge.is_cleanup_blocked():
                self._cleanup_blocked_bridge = True
            elif bridge.is_busy():
                QMessageBox.warning(
                    self,
                    "Ajan süreci kapanıyor",
                    "Önceki CLI ajan süreci henüz tamamen kapanmadı. Lütfen kapanmasını bekleyin.",
                )
                return False
        if self._cleanup_blocked_bridge:
            QMessageBox.critical(
                self,
                "Ajan temizlik kilidi",
                "Önceki CLI ajan süreç ağacının kapandığı doğrulanamadığı için yeni oturum engellendi. "
                "Lütfen uygulamayı yeniden başlatın.",
            )
            return False
        return True

    def _validate_cli_agents(self, personas, chair):
        cli_roles = [p for p in personas if is_cli_agent_participant(p)]
        if is_cli_agent_participant(chair):
            cli_roles.append(chair)
        if not cli_roles:
            return True
        if not self._check_bridge_ready_for_new_session():
            return False
        missing_cached = [r["agent"] for r in cli_roles if self.settings_panel.agent_catalogs.get(r["agent"]) is None]
        if missing_cached and self.agent_catalog_worker and self.agent_catalog_worker.isRunning():
            QMessageBox.information(
                self,
                "CLI kataloğu taranıyor",
                "Yerel CLI ajan katalog taraması sürüyor. Tarama tamamlandığında tekrar deneyin.",
            )
            return False
        bridge = self._agent_bridge_factory()
        for role in cli_roles:
            agent = role["agent"]
            cached = self.settings_panel.agent_catalogs.get(agent)
            try:
                info = validate_agent_selection(
                    agent, role.get("model", ""), role.get("reasoning_effort", ""),
                    catalog=cached, discoverer=bridge._discoverer,
                )
            except AgentCatalogError as exc:
                QMessageBox.warning(self, "Abonelik CLI doğrulaması", str(exc))
                self.open_details_tab(self.settings_tab)
                return False
            if cached is None:
                self.settings_panel.set_agent_catalogs({**self.settings_panel.agent_catalogs, agent: info})
        return True

    def resume_saved_session(self, source):
        if not source or self._busy():
            return
        try:
            self.collect_settings()
            engine, options, issue = prepare_resumed_engine(source, self.cfg, sessions_dir=SESSIONS_DIR,
                                                            require_plan_approval=True, allow_cli_agents=True)
            if issue is not None:
                self._show_validation_issue(issue)
                return
            chair = engine.snapshot().get("chair") or {}
            if not self._validate_cli_agents(engine.personas, chair):
                return
            bridge = self._agent_bridge_factory() if self._needs_agent_bridge(engine.personas, chair) else None
            worker = DiscussionWorker(engine=engine, agent_bridge=bridge)
        except (OSError, ValueError, TypeError, KeyError):
            QMessageBox.warning(self, "Oturum kaydı", "Yarım oturum geçerli bir çalışma kaydı olarak açılamadı.")
            return
        self.boardroom_panel.project_input.setPlainText(worker.project)
        self.show_discussion_options(options)
        self.launch_discussion(worker)

    def _current_readable_state(self):
        if getattr(self, "session_dir", None):
            saved = load_session_state(self.session_dir)
            if saved:
                return saved
        if self.worker:
            snap = self.worker.snapshot()
            snap.setdefault("project", self.worker.project)
            return snap
        return None

    def on_save_settings(self, show_message=True):
        self.collect_settings()
        try:
            save_config(self.cfg)
        except Exception:
            QMessageBox.critical(self, "Ayarlar", "Ayarlar kaydedilemedi. Disk erişimini kontrol edin.")
            return False
        if show_message:
            QMessageBox.information(self, "Başarılı", "Ayarlar kaydedildi. Ücretsiz ve ücretli anahtarlar ayrı tutulur.")
        return True

    def on_export_transcript(self):
        if not self.worker:
            return
        file_path, _ = QFileDialog.getSaveFileName(self, "Oturum Kaydı", "oturum.md",
                                                 "Markdown (*.md);;JSON (*.json)")
        if not file_path:
            return
        try:
            fmt = "json" if file_path.lower().endswith(".json") else "md"
            content = render_session_export(self.worker, fmt=fmt)
            with open(file_path, "w", encoding="utf-8") as stream:
                stream.write(content)
        except Exception:
            QMessageBox.critical(self, "Dışa aktarma", "Dosya yazılamadı; farklı bir kayıt konumu seçin.")

    def on_send_user_msg(self, *, objection=False, question=False):
        text = self.boardroom_panel.user_input.text().strip()
        if not text:
            return
        if not self.worker or not self.worker.accepting_messages:
            QMessageBox.information(self, "Müdahale", "Müdahale için çalışan bir tartışma gerekli.")
            return
        try:
            if self.worker.submit_user_message(text, objection=objection, question=question):
                self.boardroom_panel.user_input.clear()
        except Exception:
            QMessageBox.critical(self, "Kayıt hatası", "Mesaj kaydedilemedi. Tartışmayı durdurun.")
            self.on_stop()

    def on_start(self):
        if self._busy() or not self._check_bridge_ready_for_new_session():
            return
        project = self.boardroom_panel.project_input.toPlainText().strip()
        if issue := validate_project(project):
            self._show_validation_issue(issue)
            self.boardroom_panel.project_input.setFocus()
            return
        personas = [row.to_dict() for row in self.settings_panel.persona_rows]
        if issue := validate_participants(personas):
            self._show_validation_issue(issue)
            return
        chair = self.settings_panel.chair_config()
        if not self._validate_cli_agents(personas, chair):
            return
        self.collect_settings()
        if not self.check_session_routes([*personas, chair]) or not self.on_save_settings(show_message=False):
            return
        external_chair = chair if is_cli_agent_participant(chair) else None
        engine = create_discussion_engine(project, personas, self.settings_panel.rounds_spin.value(), self.cfg,
                                          sessions_dir=SESSIONS_DIR, require_plan_approval=True,
                                          external_chair=external_chair)
        bridge = self._agent_bridge_factory() if self._needs_agent_bridge(personas, chair) else None
        self.launch_discussion(DiscussionWorker(engine=engine, agent_bridge=bridge))

    def on_save_plan(self):
        if not self.worker:
            return
        self.on_export_transcript()

    def on_revise_plan(self):
        if self._busy() or not self._check_bridge_ready_for_new_session() or not self.worker or not self.session_dir:
            return
        if self.worker.session_status != "completed":
            QMessageBox.information(self, "Plan revizyonu", "Revizyon için tamamlanmış bir plan gerekli.")
            return
        note, accepted = QInputDialog.getMultiLineText(
            self,
            "Planı Revize Et",
            "Revizyon notunuzu veya düzeltilmesini istediğiniz maddeleri yazın:",
        )
        if not accepted:
            return
        try:
            self.collect_settings()
            engine, options, issue = prepare_revision_engine(
                self.session_dir.name,
                self.cfg,
                sessions_dir=SESSIONS_DIR,
                revision_note=note.strip(),
                require_plan_approval=True,
                allow_cli_agents=True,
            )
            if issue is not None:
                self._show_validation_issue(issue)
                return
            chair = engine.snapshot().get("chair") or {}
            if not self._validate_cli_agents(engine.personas, chair):
                return
            bridge = self._agent_bridge_factory() if self._needs_agent_bridge(engine.personas, chair) else None
            worker = DiscussionWorker(engine=engine, agent_bridge=bridge)
        except (OSError, ValueError, TypeError, KeyError) as exc:
            QMessageBox.warning(self, "Plan revizyonu", f"Revizyon oturumu başlatılamadı: {exc}")
            return
        self.boardroom_panel.project_input.setPlainText(worker.project)
        self.show_discussion_options(options)
        self.launch_discussion(worker)

    def on_handoff_to_coding_agent(self):
        if self._busy() or not self.worker:
            return
        try:
            handoff = build_coding_handoff(self.worker.engine)
        except ValueError as exc:
            QMessageBox.warning(self, "Kodlama ajanına devir", str(exc))
            return
        dialog = CodingHandoffDialog(
            handoff,
            agent_catalogs=self.settings_panel.agent_catalogs,
            default_workspace=str(Path.cwd()),
            parent=self,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        selection = dialog.selection()
        if not selection.get("confirmed_by_user"):
            return
        try:
            self._coding_handoff_launcher(handoff, selection)
        except Exception as exc:
            QMessageBox.critical(self, "Kodlama devri başarısız", f"Kodlama ajanı başlatılamadı: {exc}")
            return
        self.summary_panel.plan_status_label.setText(
            f"Plan (v{handoff['plan_version']}, {handoff['plan_digest'][:12]}…) açık onayınızla "
            f"{selection['agent'].capitalize()} kodlama ajanına devredildi."
        )

    def _default_coding_handoff_launcher(self, handoff, selection):
        agent = selection["agent"]
        if agent not in ("codex", "antigravity"):
            raise ValueError("Geçersiz kodlama ajanı.")
        model = str(selection.get("model") or "").strip()
        effort = str(selection.get("reasoning_effort") or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9_.:/+-]{1,160}", model) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", effort):
            raise ValueError("Model veya düşünme seviyesi geçersiz karakter içeriyor.")
        workspace = Path(selection["workspace_path"]).resolve()
        if not workspace.is_dir():
            raise ValueError("Seçilen hedef çalışma klasörü bulunamadı.")
        executable = find_agent_executable(agent)
        if not executable:
            raise ValueError(f"{agent.capitalize()} CLI bulunamadı.")
        handoff_file = ((self.session_dir or workspace) / f"coding_handoff_v{handoff['plan_version']}.md").resolve()
        # Reject control characters and Windows cmd.exe metacharacters on paths passed to CLI/batch shims.
        unsafe_path_re = re.compile(r'[\x00-\x1f&|^<>%!`";]')
        if unsafe_path_re.search(str(workspace)) or unsafe_path_re.search(str(handoff_file)):
            raise ValueError("Çalışma veya devir dosya yolu güvenli olmayan kabuk karakterleri içeriyor.")
        handoff_file.write_text(
            f"# Onaylı Uygulama Planı (v{handoff['plan_version']} · {handoff['plan_digest']})\n\n"
            f"{handoff['application_task']}\n",
            encoding="utf-8",
        )
        # Keep CLI argument single-line and short (Windows .cmd 8KB/shell metacharacter safe).
        short_prompt = (
            f"Onayli uygulama planini (v{handoff['plan_version']}, ozet {handoff['plan_digest'][:12]}) "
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
        popen_kwargs = {"cwd": str(workspace), "env": sanitized_agent_env()}
        if os.name == "nt":
            popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
        subprocess.Popen(cmd, **popen_kwargs)

    def check_session_routes(self, routes):
        if issue := validate_session_routes(self.cfg, routes):
            self._show_validation_issue(issue)
            return False
        return True

    def launch_discussion(self, worker):
        panel = self.boardroom_panel
        self.worker = worker
        self.summary_worker = None
        self._discussion_active = True
        self._summary_active = False
        self.recovery_banner.hide()
        panel.reset_for_session(worker)
        self.summary_panel.reset_for_session()
        self.session_dir = worker.session_path
        self.activity_alert.hide()
        self._persistent_error = ""

        worker.message_ready.connect(lambda entry, w=worker: panel.append_message(entry) if w is self.worker else None)
        worker.status.connect(lambda text, w=worker: panel.status_label.setText(text) if w is self.worker else None)
        worker.round_paused.connect(lambda rnd, w=worker: self.on_round_paused(rnd) if w is self.worker else None)
        worker.finished_all.connect(
            lambda summary, transcript, source, w=worker:
            self.on_finished(summary, transcript, source) if w is self.worker else None
        )
        worker.error.connect(lambda msg, w=worker: self.on_error(msg) if w is self.worker else None)
        worker.finished.connect(lambda w=worker: self.on_worker_finished(worker=w))
        worker.state_changed.connect(lambda state, w=worker: self.on_state_changed(state) if w is self.worker else None)
        worker.routing_event.connect(lambda event, w=worker: self.on_route_activity(event) if w is self.worker else None)
        panel.project_input.setReadOnly(True)
        self.history_panel.delete_history_btn.setEnabled(False)
        self.history_panel.resume_history_btn.setEnabled(False)

        panel.continue_btn.setText("Sonraki Tura Geç")
        self.tabs.setCurrentWidget(self.boardroom_tab)
        worker.start()
        self.update_classroom_controls()

    def on_round_paused(self, rnd):
        panel = self.boardroom_panel
        awaiting_plan = bool(self.worker and self.worker.session_status == "awaiting_plan")
        focus_plan = (awaiting_plan and self.tabs.currentWidget() is self.boardroom_tab
                      and self.focusWidget() in (None, panel.continue_btn, panel.stop_btn))
        if self.worker and self.worker.is_stopping():
            panel.continue_btn.setEnabled(False)
            panel.plan_actions.hide()
            self.update_classroom_controls()
            panel.handoff_btn.hide()
            panel.activity_panel.stopping()
            return
        missing = self.worker.missing_round_roles() if self.worker else []
        reason = ""
        can_handoff = False
        if missing:
            can_handoff = bool(self.available_model_handoffs())
            gaps = self.worker.snapshot()["round_failures"]
            last_gap = next((gap for gap in reversed(gaps)
                             if gap["round"] == rnd and gap["speaker"] in missing and not gap["recovered_by"]), None)
            reason = last_gap["reason"] if last_gap else ""
        panel.activity_panel.pause(rnd, missing, reason, can_handoff=can_handoff, awaiting_plan=awaiting_plan)
        panel.continue_btn.setText("Eksik Yanıtları Dene" if missing else "Sonraki Tura Geç")
        panel.continue_btn.setToolTip(
            "Yalnızca eksik rolleri çağırır. Takip kaydı hatasında açık görüş ister. Kesilen yanıtta token tavanını genişletir."
            if missing else "Bu turdaki görüşleri ve notlarınızı kullanarak sıradaki turu başlatır."
        )
        if awaiting_plan:
            pending_questions = self.worker.unanswered_user_question_ids()
            status = (f"Kullanıcı soruları yanıt bekliyor ({', '.join(pending_questions)}). Ek tur açabilirsiniz."
                      if pending_questions else "Yanıtları inceleyin. Planı hazırlatabilir veya ek tur açabilirsiniz.")
            self.summary_panel.plan_status_label.setText("Tartışma ekranında Planı Hazırla veya Ek Tur Aç ile devam edebilirsiniz.")
        elif can_handoff:
            status = "Eksik yanıtları yeniden deneyebilir veya uygun bir modeli seçerek rolü devredebilirsiniz."
        elif missing:
            status = "Eksik Yanıtları Dene ile bu turda yanıtı eksik kalan modelleri yeniden çağırabilirsiniz."
        else:
            status = f"Tur {rnd} tamamlandı. Sonraki Tura Geç'e basın."
        panel.status_label.setText(status)
        panel.plan_actions.setVisible(awaiting_plan)
        panel.handoff_btn.setVisible(can_handoff)
        self.update_classroom_controls()
        self.update_output_retry_labels()
        if focus_plan:
            panel.prepare_plan_btn.setFocus(Qt.FocusReason.OtherFocusReason)

    def update_output_retry_labels(self):
        worker = self.worker
        if not worker or not self.paid_plan_only:
            return
        panel = self.boardroom_panel
        limit = panel.output_limit_combo.currentData()
        provider = self.settings_panel.summary_provider_combo.currentData()
        model = self.settings_panel.summary_model_input.text().strip()
        role_increases, growth = output_retry_increases(
            worker, limit, provider, model,
            include_missing=panel.continue_btn.isEnabled(),
            include_summary=self.summary_panel.retry_summary_btn.isEnabled(),
        )
        if panel.continue_btn.isEnabled() and worker.missing_round_roles():
            increases = [f"{name} · {before:,} → {after:,} token".replace(",", ".") for name, before, after in role_increases]
            panel.continue_btn.setText("Tavanı Artır ve Dene" if increases else "Eksik Yanıtları Dene")
            if increases:
                panel.continue_btn.setToolTip("Yalnızca eksik roller çağrılır.\n" + "\n".join(increases))
                panel.status_label.setText("Yanıt token sınırında kesildi. " + " · ".join(increases))
        self.summary_panel.update_retry_label(growth)

    def available_model_handoffs(self):
        return available_handoff_options(self.worker, self.model_library.entries(), PROVIDER_OPTIONS)

    def on_model_handoff(self):
        worker = self.worker
        choices = self.available_model_handoffs()
        if not choices:
            return
        panel = self.boardroom_panel
        selection = panel.ask_model_handoff(choices, worker.role_models, worker.routing_config["mode"])
        if selection is not None:
            speaker, selected = selection
            worker.set_output_limit(panel.output_limit_combo.currentData())
            if worker.request_handoff(speaker, selected):
                panel.activity_panel.begin(f"{speaker} için seçilen model deneniyor…", clear=False)
                panel.continue_btn.setEnabled(False)
                panel.handoff_btn.hide()
                self.update_classroom_controls()
            else:
                QMessageBox.information(self, "Modeli Devret", "Bu rol veya model artık devir için uygun değil.")

    def on_continue(self):
        panel = self.boardroom_panel
        if not self.worker or not panel.continue_btn.isEnabled():
            return
        retry = self.worker and self.worker.session_status == "round_incomplete"
        panel.activity_panel.begin("Bu turun eksik yanıtları yeniden deneniyor..." if retry
                                   else "Sonraki tur hazırlanıyor...", clear=False)
        panel.continue_btn.setEnabled(False)
        panel.handoff_btn.hide()
        if self.worker:
            self.worker.set_output_limit(panel.output_limit_combo.currentData())
            self.worker.resume()
        self.update_classroom_controls()

    def on_prepare_plan(self):
        worker = self.worker
        panel = self.boardroom_panel
        if not worker or worker.session_status != "awaiting_plan":
            return
        if worker.has_pending_user_messages():
            panel.status_label.setText("Son müdahaleniz henüz değerlendirilmedi. Ek Tur Aç ile ilgili rollere iletin.")
            return
        pending_questions = worker.unanswered_user_question_ids()
        if pending_questions:
            reply = QMessageBox.question(
                self, "Yanıt bekleyen sorular",
                f"{', '.join(pending_questions)} sorularının kayıtlı yanıtı yok. Bu sorular açıkken planı hazırlamak ister misiniz? "
                "Yanıt istemek için Ek Tur Aç seçeneğini kullanabilirsiniz.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                return
        worker.set_output_limit(panel.output_limit_combo.currentData())
        if worker.request_plan(panel.plan_format_input.text(), allow_unanswered_questions=bool(pending_questions)):
            panel.plan_actions.hide()
            panel.set_composer_enabled(False)
            self.update_classroom_controls()
            self.summary_panel.plan_status_label.setText("Moderatör uygulama planını hazırlıyor.")
            panel.activity_panel.begin("Moderatör isteği hazırlanıyor…", clear=False)

    def on_extra_round(self):
        worker = self.worker
        panel = self.boardroom_panel
        if not worker or worker.session_status != "awaiting_plan":
            return
        selection = panel.ask_extra_round(worker.personas)
        if selection is not None:
            selected, instruction = selection
            worker.set_output_limit(panel.output_limit_combo.currentData())
            if worker.request_extra_round(selected, instruction):
                panel.plan_actions.hide()
                self.summary_panel.plan_status_label.setText("Ek tur tamamlandığında planı isteyebilirsiniz.")
                panel.activity_panel.begin("Seçilen rollerin ek turu hazırlanıyor…", clear=False)
                self.update_classroom_controls()

    def _busy(self):
        bridge = getattr(self.worker, "agent_bridge", None)
        return bool(
            self._discussion_active
            or self._summary_active
            or (self.worker and self.worker.isRunning())
            or (bridge is not None and bridge.is_busy())
            or (self.summary_worker and self.summary_worker.isRunning())
        )

    def on_stop(self):
        panel = self.boardroom_panel
        if self.worker:
            self.worker.stop()
        panel.stop_btn.setEnabled(False)
        panel.continue_btn.setEnabled(False)
        panel.plan_actions.hide()
        panel.handoff_btn.hide()
        panel.set_composer_enabled(False)
        self.cancel_decision_btn.setEnabled(False)
        panel.status_label.setText("Durdurma istendi; istemci isteği güvenle kapatılıyor...")
        panel.activity_panel.stopping()
        self.update_classroom_controls()
        self.show_activity_alert("Durdurma istendi. Yeni model denenmeyecek; istemci isteği kapatılıyor.", "warning")

    def on_skip_model(self):
        activity = self.boardroom_panel.activity_panel
        request_id = activity.current_request_id
        if self.worker and request_id and self.worker.request_skip_current_model(request_id):
            activity.skipping()
            self.show_activity_alert("Bu model atlanıyor. Mevcut istek kapatıldıktan sonra sıradaki uygun model denenecek.", "warning")
        else:
            activity.skip_button.setEnabled(False)
            self.show_activity_alert("Bu istek zaten sona erdi veya değişti; güncel model bildirimi bekleniyor.", "info")

    def show_activity_alert(self, text, tone="warning"):
        colors = {"warning": ("#fff5df", "#c28a32", "#583b13"),
                  "success": ("#e5f6ef", "#67a990", "#144939"),
                  "info": ("#e9f4fb", "#82adc9", "#153d56")}
        background, border, foreground = colors.get(tone, colors["warning"])
        self.activity_alert.setStyleSheet(f"QFrame#activityAlert{{background:{background};border:1px solid {border};border-radius:5px}}"
                                          f"QFrame#activityAlert QLabel{{color:{foreground};font-weight:600;border:0}}")
        self.activity_alert_label.setText(text)
        self.activity_alert.show()

    def dismiss_activity_alert(self):
        self._persistent_error = ""
        self.activity_alert.hide()

    def on_activity_notification(self, text, tone):
        if self._persistent_error:
            return
        if self.tabs.currentIndex() == 0:
            self.activity_alert.hide()
        else:
            self.show_activity_alert(text, tone)

    def on_route_activity(self, event):
        self.boardroom_panel.activity_panel.handle_event({**event, "total_rounds": self.worker.rounds})

    def on_state_changed(self, state):
        panel = self.boardroom_panel
        panel.sync_answered_questions(state)
        self.api_view.setHtml(build_api_html(state))
        if self._busy():
            panel.layer_status_label.setText("Bu oturum: " + ("Ücretsiz OpenRouter" if state.get("usage_mode") == "free" else "Ücretli / diğer API"))
        panel.set_composer_enabled(bool(self.worker and self.worker.accepting_messages))
        panel.composer.setVisible(bool(self.worker and (self._discussion_active or self.worker.isRunning())
                                       and not (hasattr(self.worker, "is_stopping") and self.worker.is_stopping())
                                       and self.worker.accepting_messages))
        self.tracking_view.setHtml(build_tracking_html(state))
        selected = self.cancel_decision_combo.currentData()
        self.cancel_decision_combo.clear()
        for decision in state.get("decisions", []):
            if decision["durum"] == "AKTİF":
                self.cancel_decision_combo.addItem(f"{decision['id']}: {decision['ozet']}", decision["id"])
        index = self.cancel_decision_combo.findData(selected)
        if index >= 0:
            self.cancel_decision_combo.setCurrentIndex(index)
        self.cancel_decision_btn.setEnabled(bool(self.worker and self.worker.accepting_messages
                                                 and self.cancel_decision_combo.count()))

    def on_worker_finished(self, *, worker=None):
        if worker is not None and worker is not self.worker:
            return
        self._discussion_active = False
        panel = self.boardroom_panel
        status = self.worker.session_status
        panel.activity_panel.finish(status, self._persistent_error or self.worker.last_error)
        if status == "completed" and not self._summary_retry_failed:
            self.activity_alert.hide()
        panel.start_btn.setEnabled(True)
        panel.continue_btn.setEnabled(False)
        panel.plan_actions.hide()
        panel.handoff_btn.hide()
        panel.stop_btn.setEnabled(False)
        panel.set_composer_enabled(False)
        self.cancel_decision_btn.setEnabled(False)
        panel.project_input.setReadOnly(False)
        self.history_panel.delete_history_btn.setEnabled(True)
        bridge = getattr(self.worker, "agent_bridge", None)
        if bridge is not None and bridge.is_cleanup_blocked():
            self._cleanup_blocked_bridge = True
        self.summary_panel.retry_summary_btn.setEnabled(bool(self.worker and
            self.worker.completed_rounds == self.worker.rounds and (
                (getattr(self.worker, "external_chair", None) is None and self.worker.session_status in ("completed", "summary_failed"))
                or (is_cli_agent_participant(getattr(self.worker, "chair", None)) and self.worker.session_status == "summary_failed")
            )))
        labels = {"stopped": "Durduruldu — eksik oturum; mesajlar korundu.",
                  "review_required": "Son müdahale değerlendirilmedi; nihai rapor üretilmedi.",
                  "summary_failed": "Turlar tamamlandı; nihai rapor oluşturulamadı.",
                  "failed": "Hata — eksik oturum; kaydedilen mesajlar korundu.",
                  "save_failed": "Kayıt hatası — konuşmayı dışa aktarın."}
        if self.worker.session_status in labels:
            panel.status_label.setText(labels[self.worker.session_status])
            self.summary_panel.plan_status_label.setText(labels[self.worker.session_status])
            if not self.summary_panel.last_plan_md:
                state = self.worker.snapshot()
                report = build_summary_report(self.worker.project, self.worker.transcript,
                    "Nihai uygulama planı oluşmadı. Kaydedilen konuşmalar aşağıda.", "—",
                    session_status=status, state=state)
                self.summary_panel.show_incomplete_report(report)
        self.update_api_readiness()
        self.update_classroom_controls()
        self.update_output_retry_labels()
        self.load_history_list()

    def on_retry_summary(self):
        if self._busy() or not self.worker:
            return
        if (
            is_cli_agent_participant(getattr(self.worker, "chair", None))
            and self.worker.session_status == "summary_failed"
            and self.session_dir is not None
        ):
            self.resume_saved_session(self.session_dir.name)
            return
        panel = self.boardroom_panel
        self.collect_settings()
        if issue := validate_summary_retry(self.worker, self.cfg):
            self._show_validation_issue(issue)
            return
        self.worker.prepare_summary_retry(active_api_keys(self.cfg), self.cfg["routing"],
                                          output_limit=panel.output_limit_combo.currentData())
        panel.status_label.setText("Özet arka planda yeniden oluşturuluyor...")
        self._persistent_error = ""
        panel.activity_panel.begin("Özet modeli ve yedekler kontrol ediliyor...", clear=False)
        self.show_activity_alert("Özet yeniden oluşturuluyor. Canlı durumu izleyebilir veya API günlüğünü açabilirsiniz.", "info")
        target_worker = self.worker
        summary_worker = SummaryWorker(target_worker, self.cfg.get("summary_provider"), self.cfg.get("summary_model"))
        self.summary_worker = summary_worker
        self._summary_active = True
        self._summary_retry_failed = False
        summary_worker.result.connect(
            lambda text, source, sw=summary_worker, dw=target_worker:
            self.on_summary_rebuilt(text, source, summary_worker=sw, target_worker=dw)
        )
        summary_worker.error.connect(
            lambda message, sw=summary_worker, dw=target_worker:
            self.on_summary_retry_error(message, summary_worker=sw, target_worker=dw)
        )
        summary_worker.finished.connect(
            lambda sw=summary_worker, dw=target_worker:
            self.on_summary_thread_finished(summary_worker=sw, target_worker=dw)
        )
        panel.start_btn.setEnabled(False)
        self.summary_panel.retry_summary_btn.setEnabled(False)
        panel.stop_btn.setEnabled(True)
        self.history_panel.delete_history_btn.setEnabled(False)
        summary_worker.start()
        self.update_classroom_controls()

    def on_summary_rebuilt(self, text, source, *, summary_worker=None, target_worker=None):
        if summary_worker is not None and summary_worker is not self.summary_worker:
            return
        if target_worker is not None and target_worker is not self.worker:
            return
        if not self.worker:
            return
        try:
            self.worker.save_summary_result(text, source)
            self.on_finished(text, self.worker.transcript, source)
        except Exception:
            self._summary_retry_failed = True
            self.on_error("Yeni rapor kaydedilemedi. Önceki raporu ve disk alanını kontrol edin.")

    def on_summary_thread_finished(self, *, summary_worker=None, target_worker=None):
        if summary_worker is not None and summary_worker is not self.summary_worker:
            return
        if target_worker is not None and target_worker is not self.worker:
            return
        self._summary_active = False
        self.on_worker_finished()
        if self._summary_retry_failed:
            self.boardroom_panel.activity_panel.finish("summary_failed", self._persistent_error)
            self.boardroom_panel.status_label.setText("Yeni özet üretilemedi; önceki rapor korundu. Nedenler model günlüğünde.")

    def on_summary_retry_error(self, message, *, summary_worker=None, target_worker=None):
        if summary_worker is not None and summary_worker is not self.summary_worker:
            return
        if target_worker is not None and target_worker is not self.worker:
            return
        self._summary_retry_failed = True
        self._persistent_error = message
        self.boardroom_panel.activity_panel.history_toggle.setChecked(True)
        self.show_activity_alert(message, "warning")

    def closeEvent(self, event):
        if self.account_panel.worker and self.account_panel.worker.isRunning():
            event.ignore()
            self.account_panel.timer.stop()
            QTimer.singleShot(250, self.close)
            return
        if self.agent_catalog_worker and self.agent_catalog_worker.isRunning():
            self.agent_catalog_worker.cancel()
            event.ignore()
            QTimer.singleShot(200, self.close)
            return
        if self.model_library.worker and self.model_library.worker.isRunning():
            if self._busy():
                self.on_stop()
            QMessageBox.information(self, "Katalog yenileniyor", "Model kataloğu isteği bitince pencereyi kapatabilirsiniz.")
            event.ignore()
            return
        if self._busy():
            self.on_stop()
            QMessageBox.information(self, "İşlem sürüyor", "Durdurma istendi. Arka plan işlemi bitince pencereyi kapatın.")
            event.ignore()
        else:
            event.accept()

    def on_finished(self, summary, transcript, source_label):
        project = self.worker.project
        full_report = build_summary_report(project, transcript, summary, source_label, state=self.worker.snapshot())
        self.summary_panel.show_completed_report(
            full_report,
            extract_application_task(summary),
            bool(extract_plan_review(summary)),
            self.worker.completed_rounds,
            self.worker.rounds,
        )
        self.tabs.setCurrentWidget(self.plan_tab)
        self.boardroom_panel.status_label.setText("Rapor hazır — insan incelemesi gerekli.")

        self.load_history_list()


    def on_error(self, msg):
        if self.worker and (self.worker.session_status in ("failed", "summary_failed", "save_failed") or
                            (self.summary_worker and (self._summary_active or self.summary_worker.isRunning()))):
            self._persistent_error = msg
            self.show_activity_alert(msg, "warning")
            self.boardroom_panel.status_label.setText("Model denemeleri sona erdi; nedenler yukarıdaki günlükte gösteriliyor.")
        else:
            QMessageBox.critical(self, "Hata", msg)
            self.boardroom_panel.status_label.setText("Hata oluştu.")
