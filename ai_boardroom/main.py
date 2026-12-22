import sys
import os
import html
from copy import deepcopy
from pathlib import Path

from PyQt6.QtCore import Qt, QUrl, QTimer
from PyQt6.QtGui import QDesktopServices, QIcon, QTextCursor
from PyQt6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QLabel,
    QLineEdit, QTextEdit, QTextBrowser, QPushButton, QComboBox,
    QMessageBox, QTabWidget, QFileDialog, QFrame, QCheckBox, QDialog, QSizePolicy,
    QDialogButtonBox, QInputDialog, QStackedWidget, QGridLayout, QMenu
)

from .config import load_config, save_config, SESSIONS_DIR, active_api_keys, PAID_PLAN_MODELS
from .plan_options import CODE_POLICIES, OUTPUT_LIMITS, PLAN_DETAILS, PROJECT_SCALES, normalize_plan_options
from .ui.workers import DiscussionWorker, SummaryWorker
from .session_log import (build_summary_report, build_tracking_html,
                          build_api_html, extract_application_task, extract_plan_review)
from .session_service import (available_handoff_options, create_discussion_engine,
                              output_retry_increases, prepare_resumed_engine, render_session_export,
                              validate_participants, validate_project, validate_session_routes,
                              validate_summary_retry)
from .readable_report import load_session_state
from .routing import DEFAULT_ROUTING
from .ui.history_ui import HistoryPanel, open_readable_html_report, save_readable_report
from .ui.settings_ui import (COLORS, PERSONA_TEMPLATES, PROVIDER_LABELS, PROVIDER_OPTIONS,
                             PersonaRow, SettingsPanel, configure_model_suggestions)
from .ui.model_ui import ModelLibrary, ModelPicker
from .ui.activity_ui import ActivityPanel
from .ui.account_ui import AccountPanel
from .ui.classroom_style import CLASSROOM_STYLE

APP_ICON = Path(__file__).with_name("assets") / "ai-boardroom.ico"
WINDOWS_APP_ID = "FikrimVar.AIBoardroom"

EXAMPLE_PROJECT = ("Bir sınıf için ortak kitap ödünç alma düzeni nasıl kurabiliriz? "
                   "Telefonu olmayan öğrencilerin de kullanabileceği basit bir ilk sürüm önerin.")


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
        self.session_dir = None
        self.last_summary_md = ""
        self.last_plan_md = ""
        self._summary_retry_failed = False
        self._persistent_error = ""
        self.transcript_round = None
        self.question_headings = {}
        self.answered_questions = set()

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
        starting = self.start_btn.isEnabled()
        self.start_btn.setVisible(starting)
        self.continue_btn.setVisible(self.continue_btn.isEnabled())
        self.stop_btn.setVisible(not starting)
        paused = not starting and bool(self.worker and self.worker.is_paused)
        show_output = self.paid_plan_only and (starting or paused)
        self.topic_panel.setVisible(starting)
        if starting and self.setup_options.indexOf(self.output_controls) == -1:
            self.review_status.removeWidget(self.output_controls)
            self.setup_options.addWidget(self.output_controls, 1, 2, 1, 2)
        elif not starting and self.review_status.indexOf(self.output_controls) == -1:
            self.setup_options.removeWidget(self.output_controls)
            self.review_status.addWidget(self.output_controls)
        self.project_scale_combo.setEnabled(starting)
        self.code_policy_combo.setEnabled(starting)
        self.plan_detail_combo.setEnabled(starting)
        self.output_controls.setVisible(show_output)
        self.composer.setVisible(self.send_btn.isEnabled())
        self.status_label.setVisible(not starting or bool(self.status_label.text()))
        self.session_location_label.setVisible(advanced and self.worker is not None)
        mode = getattr(self.worker, "session_status", "")
        self.export_transcript_btn.setVisible(self.worker is not None and (advanced or mode == "save_failed"))
        self.retry_summary_btn.setVisible(self.retry_summary_btn.isEnabled()
                                          and (advanced or not self.last_plan_md or mode == "summary_failed"))

    def update_roster_preview(self):
        if self.tabs.currentWidget() is not self.boardroom_tab:
            return
        roster = [row.to_dict() for row in self.settings_panel.persona_rows]
        names = " · ".join(persona["name"] for persona in roster)
        moderator = self.settings_panel.summary_model_input.text().strip() or "Model seçilmedi"
        self.roster_preview.setText(f"{self.settings_panel.rounds_spin.value()} tur · {names}  |  Başkan · {moderator}")
        self.roster_preview.setToolTip("\n".join(
            f"{persona['name']} · {persona['model']}" for persona in roster
        ))

    def setup_boardroom_tab(self):
        tab = QWidget()
        self.boardroom_tab = tab
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(14, 8, 14, 8)
        layout.setSpacing(7)

        self.topic_panel = QFrame()
        self.topic_panel.setObjectName("topicPanel")
        topic_layout = QVBoxLayout(self.topic_panel)
        topic_layout.setContentsMargins(12, 8, 12, 10)
        self.topic_fields = QWidget()
        topic_fields = QVBoxLayout(self.topic_fields)
        topic_fields.setContentsMargins(0, 0, 0, 0)
        topic_fields.setSpacing(4)
        topic_layout.addWidget(self.topic_fields)
        topic_row = QHBoxLayout()
        topic_title = QLabel("Hangi fikri tartışalım?")
        topic_title.setObjectName("sectionTitle")
        topic_row.addWidget(topic_title, 1)
        self.example_btn = QPushButton("Örnek Fikir")
        self.example_btn.setToolTip("Konu alanına örnek bir fikir yerleştirir. Tartışmayı Başlat düğmesiyle ilerleyebilirsiniz.")
        self.example_btn.clicked.connect(self.fill_example_project)
        topic_row.addWidget(self.example_btn)
        topic_fields.addLayout(topic_row)
        self.project_input = QTextEdit()
        self.project_input.setObjectName("topicInput")
        self.project_input.setAcceptRichText(False)
        self.project_input.setAccessibleName("Tartışma konusu")
        self.project_input.setPlaceholderText("Fikrinizi ve varsa önemli bir kısıtı yazın.")
        self.project_input.setToolTip("Tartışılacak fikri ve mutlaka uyulması gereken kısıtları yazın. Örn. tek ekran, çevrimdışı.")
        self.project_input.setFixedHeight(62)
        topic_fields.addWidget(self.project_input)
        self.roster_preview = QLabel()
        self.roster_preview.setObjectName("rosterPreview")
        self.roster_preview.setTextFormat(Qt.TextFormat.PlainText)
        self.roster_preview.setWordWrap(True)
        self.roster_preview.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        topic_fields.addWidget(self.roster_preview)
        options = normalize_plan_options(self.cfg.get("discussion_options"))
        self.setup_options = QGridLayout()
        self.output_controls = QWidget()
        output_layout = QHBoxLayout(self.output_controls)
        output_layout.setContentsMargins(0, 0, 0, 0)
        self.project_scale_combo = QComboBox()
        self.code_policy_combo = QComboBox()
        self.plan_detail_combo = QComboBox()
        self.output_limit_combo = QComboBox()
        for index, (combo, label, choices, selected, description, item_help) in enumerate((
            (self.project_scale_combo, "Proje ölçeği", PROJECT_SCALES, options["scale"],
             "Önerileri işi üstlenecek ekibin kapasitesine göre ayarlar.", {
                 "individual": "Bir kişinin kurabileceği ve sürdürebileceği yalın bir ilk sürüm.",
                 "small_team": "2–5 kişi için iş bölümü ve yönetilebilir bakım yükü.",
                 "organization": "Gerekli ekip sorumlulukları, güvenlik ve işletim koşulları.",
             }),
            (self.code_policy_combo, "Kod örneği", CODE_POLICIES, options["code"],
             "Tartışmada ve planda kod örneği kullanılıp kullanılmayacağını belirler.", {
                 "plan_only": "Adımlar ve kararlar düz yazıyla anlatılır.",
                 "short_example": "Bir kararı açıklamak gerekirse en fazla 10 satırlık tek örnek istenir.",
             }),
            (self.plan_detail_combo, "Plan ayrıntısı", PLAN_DETAILS, options["detail"],
             "Katılımcı yanıtlarının ve nihai planın ayrıntı düzeyini ayarlar.", {
                 "auto": "Bireysel için Kısa, küçük ekip için Dengeli, kurumsal için Ayrıntılı seçer.",
                 "short": "Küçük işler için kısa görüşler ve temel adımlar.",
                 "balanced": "Adımlarla birlikte önemli gerekçeler ve riskler.",
                 "detailed": "Bağımlılıklar ve seçenekler için daha geniş yanıt bütçesi.",
             }),
            (self.output_limit_combo, "Yanıt tavanı", OUTPUT_LIMITS, options["output_limit"],
             "Ücretli plan kadrosunda her model isteğinin başlangıç çıkış tavanını seçer. Model yanıtı daha kısa bitirebilir.",
             {value: "Ayrıntıya ve göreve göre tavanı seçer." if not value else
              f"İlk denemeye en fazla {title} ayırır. Yanıt kesilirse yeniden deneme tavanı artırabilir."
              for value, title in OUTPUT_LIMITS.items()}),
        )):
            field_label = QLabel(label)
            field_label.setBuddy(combo)
            combo.setAccessibleName(label)
            combo.setAccessibleDescription(description)
            tooltip = description + "\n" + "\n".join(f"{title} · {item_help[value]}" for value, title in choices.items())
            combo.setToolTip(tooltip)
            field_label.setToolTip(tooltip)
            for value, title in choices.items():
                combo.addItem(title, value)
                combo.setItemData(combo.count() - 1, item_help[value], Qt.ItemDataRole.ToolTipRole)
            combo.setCurrentIndex(combo.findData(selected))
            if combo is self.output_limit_combo:
                output_layout.addWidget(field_label)
                output_layout.addWidget(combo, 1)
            else:
                row, column = divmod(index, 2)
                self.setup_options.addWidget(field_label, row, column * 2)
                self.setup_options.addWidget(combo, row, column * 2 + 1)
        self.setup_options.addWidget(self.output_controls, 1, 2, 1, 2)
        self.setup_options.setColumnStretch(1, 1)
        self.setup_options.setColumnStretch(3, 1)
        topic_layout.addLayout(self.setup_options)
        layout.addWidget(self.topic_panel)

        self.activity_panel = ActivityPanel()
        self.activity_panel.notification.connect(self.on_activity_notification)
        self.activity_panel.skip_requested.connect(self.on_skip_model)
        self.activity_panel.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        layout.addWidget(self.activity_panel)
        self.activity_panel.hide()

        self.discussion_stack = QStackedWidget()
        self.empty_discussion = QFrame()
        self.empty_discussion.setObjectName("emptyDiscussion")
        empty_layout = QVBoxLayout(self.empty_discussion)
        empty_layout.setContentsMargins(16, 12, 16, 12)
        empty_layout.addStretch(1)
        empty_caption = QLabel("Katılımcı görüşleri burada görünecek.")
        empty_caption.setObjectName("quiet")
        empty_caption.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_layout.addWidget(empty_caption, alignment=Qt.AlignmentFlag.AlignHCenter)
        empty_layout.addStretch(1)
        self.discussion_stack.addWidget(self.empty_discussion)
        self.transcript_view = QTextBrowser()
        self.transcript_view.setObjectName("readingView")
        self.transcript_view.setPlaceholderText("Katılımcıların yanıtları burada görünecek.")
        self.transcript_view.document().setDocumentMargin(14)
        self.transcript_view.setMinimumHeight(72)
        self.discussion_stack.addWidget(self.transcript_view)
        layout.addWidget(self.discussion_stack, 1)

        self.review_status = QHBoxLayout()
        self.status_label = QLabel()
        self.status_label.setObjectName("quiet")
        self.status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.status_label.setWordWrap(True)
        self.review_status.addWidget(self.status_label, 1)
        layout.addLayout(self.review_status)
        self.layer_status_label = QLabel("Kullanım katmanı: Ücretsiz")
        self.session_location_label = QLabel(f"Kayıt kökü: {SESSIONS_DIR}")
        self.session_location_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.session_location_label.setWordWrap(True)
        layout.addWidget(self.session_location_label)

        self.composer = QWidget()
        input_row = QHBoxLayout(self.composer)
        input_row.setContentsMargins(0, 0, 0, 0)
        self.user_input = QLineEdit()
        self.user_input.setPlaceholderText("Not, soru veya itiraz yazın…")
        self.user_input.setAccessibleName("Tartışmaya müdahale")
        self.user_input.setToolTip("Katılımcıların değerlendirmesini istediğiniz bir not, kısıt veya itiraz yazın.")
        self.user_input.returnPressed.connect(self.on_send_user_msg)
        send_btn = QPushButton("Gönder")
        send_btn.setToolTip("Mesajı sıradaki modele iletir. Soru işaretiyle biten mesajlar takip edilir.\n"
                            "Bir öneriyi güncellemek için GÜNCELLE: D1 | yeni öneri | gerekçe biçimini kullanın.")
        self.send_btn = send_btn
        send_btn.setEnabled(False)
        send_btn.clicked.connect(self.on_send_user_msg)
        self.question_btn = QPushButton("Soru Sor")
        self.question_btn.setToolTip("Mesajı numaralı bir kullanıcı sorusu olarak kaydeder. Soru işareti yazmanız gerekmez.")
        self.question_btn.setEnabled(False)
        self.question_btn.clicked.connect(lambda: self.on_send_user_msg(question=True))
        self.objection_btn = QPushButton("İtiraz Gönder")
        self.objection_btn.setToolTip("Mesajı takip edilecek bir itiraz olarak kaydeder ve ilgili model yanıtlarını buna bağlar.")
        self.objection_btn.setEnabled(False)
        self.objection_btn.clicked.connect(lambda: self.on_send_user_msg(objection=True))
        input_row.addWidget(self.user_input)
        input_row.addWidget(send_btn)
        input_row.addWidget(self.question_btn)
        input_row.addWidget(self.objection_btn)
        layout.addWidget(self.composer)

        self.plan_actions = QWidget()
        plan_layout = QVBoxLayout(self.plan_actions)
        plan_layout.setContentsMargins(0, 0, 0, 0)
        plan_layout.setSpacing(4)
        plan_row = QHBoxLayout()
        plan_layout.addLayout(plan_row)
        self.plan_format_label = QLabel("Plan biçimi")
        self.plan_format_input = QLineEdit()
        self.plan_format_input.setPlaceholderText("İsteğe bağlı")
        self.plan_format_input.setAccessibleName("Plan biçimi")
        format_help = ("Nihai planın nasıl sunulacağını yazın. Örn. tek paragraf veya üç maddelik kontrol listesi. "
                       "Boş bırakılırsa standart uygulama planı hazırlanır.")
        self.plan_format_label.setBuddy(self.plan_format_input)
        self.plan_format_label.setToolTip(format_help)
        self.plan_format_input.setToolTip(format_help)
        self.plan_format_input.setAccessibleDescription(format_help)
        self.plan_format_input.setMaxLength(240)
        self.prepare_plan_btn = QPushButton("Planı Hazırla")
        self.prepare_plan_btn.setObjectName("primary")
        self.prepare_plan_btn.setToolTip("Tartışma kayıtlarını ve varsa biçim notunu moderatöre gönderip nihai planı hazırlar.")
        self.prepare_plan_btn.clicked.connect(self.on_prepare_plan)
        self.extra_round_btn = QPushButton("Ek Tur Aç…")
        self.extra_round_btn.setToolTip("Ek soru veya görev yazabilir ve bu turda yanıt verecek rolleri seçebilirsiniz.")
        self.extra_round_btn.clicked.connect(self.on_extra_round)
        plan_row.addWidget(self.plan_format_label)
        plan_row.addWidget(self.plan_format_input, 1)
        plan_row.addWidget(self.prepare_plan_btn)
        plan_row.addWidget(self.extra_round_btn)
        self.plan_format_hint = QLabel("Planın sunumunu tarif edin. Örn. tek paragraf veya üç maddelik kontrol listesi.")
        self.plan_format_hint.setObjectName("quiet")
        self.plan_format_hint.setWordWrap(True)
        plan_layout.addWidget(self.plan_format_hint)
        self.plan_actions.hide()
        layout.addWidget(self.plan_actions)

        btn_row = QHBoxLayout()
        self.start_btn = QPushButton("Tartışmayı Başlat")
        self.start_btn.setObjectName("primary")
        self.start_btn.setToolTip("Konu ve seçimlerinizle ilk tartışma turunu başlatır.")
        self.start_btn.clicked.connect(self.on_start)
        self.continue_btn = QPushButton("Sonraki Tura Geç")
        self.continue_btn.setObjectName("primary")
        self.continue_btn.clicked.connect(self.on_continue)
        self.continue_btn.setEnabled(False)
        self.handoff_btn = QPushButton("Modeli Devret…")
        self.handoff_btn.setToolTip("Yanıtı eksik bir rol için uygun başka bir model seçmenizi sağlar.")
        self.handoff_btn.clicked.connect(self.on_model_handoff)
        self.handoff_btn.hide()
        self.stop_btn = QPushButton("Durdur")
        self.stop_btn.setToolTip("Oturumu durdurur ve o ana kadar alınan yanıtları kayıtta tutar.")
        self.stop_btn.clicked.connect(self.on_stop)
        self.stop_btn.setEnabled(False)
        btn_row.addWidget(self.continue_btn)
        btn_row.addWidget(self.handoff_btn)
        btn_row.addWidget(self.stop_btn)
        self.export_transcript_btn = QPushButton("Konuşmayı Dışa Aktar")
        self.export_transcript_btn.setToolTip("Bu oturumda şimdiye kadar yapılan konuşmayı dosyaya kaydeder.")
        self.export_transcript_btn.clicked.connect(self.on_export_transcript)
        btn_row.addWidget(self.export_transcript_btn)
        btn_row.addStretch(1)
        btn_row.addWidget(self.layer_status_label)
        btn_row.addWidget(self.start_btn)
        layout.addLayout(btn_row)

        index = self.tabs.addTab(tab, "Tartışma")
        self.tabs.setTabToolTip(index, "Konuyu girin, katılımcı görüşlerini izleyin ve planı ne zaman isteyeceğinize karar verin.")

    def fill_example_project(self):
        current = self.project_input.toPlainText().strip()
        if current and current != EXAMPLE_PROJECT:
            answer = QMessageBox.question(self, "Örnek fikir", "Yazdığınız konunun yerine örnek fikir eklensin mi?")
            if answer != QMessageBox.StandardButton.Yes:
                return
        self.project_input.setPlainText(EXAMPLE_PROJECT)
        self.project_input.setFocus()

    def setup_summary_tab(self):
        tab = QWidget()
        self.plan_tab = tab
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(14, 12, 14, 12)
        title = QLabel("Uygulama görevi")
        title.setObjectName("sectionTitle")
        layout.addWidget(title)
        self.plan_status_label = QLabel("Tartışma tamamlandığında önerilen adımlar burada gösterilir.")
        self.plan_status_label.setObjectName("quiet")
        self.plan_status_label.setWordWrap(True)
        layout.addWidget(self.plan_status_label)
        self.plan_review_label = QLabel("Bazı plan karşılıkları veya kullanıcı kararları inceleme bekliyor. Tam raporda Plan kontrol notları bölümünü açın.")
        self.plan_review_label.setWordWrap(True)
        self.plan_review_label.hide()
        layout.addWidget(self.plan_review_label)

        self.summary_view = QTextBrowser()
        self.summary_view.setObjectName("readingView")
        self.summary_view.document().setDocumentMargin(16)
        layout.addWidget(self.summary_view)

        btn_row = QHBoxLayout()
        self.retry_summary_btn = QPushButton("Planı Yeniden Oluştur")
        self.retry_summary_btn.setToolTip("Aynı tartışma kayıtlarıyla moderatöre yeni bir plan isteği gönderir.")
        self.retry_summary_btn.setEnabled(False)
        self.retry_summary_btn.clicked.connect(self.on_retry_summary)
        self.output_limit_combo.currentIndexChanged.connect(self.update_output_retry_labels)
        btn_row.addWidget(self.retry_summary_btn)
        self.full_report_btn = QPushButton("Tam Raporu Göster")
        self.full_report_btn.setToolTip("Uygulama planı ile konuşma, müzakere ve API kayıtlarını içeren tam rapor arasında geçiş yapar.")
        self.full_report_btn.setCheckable(True)
        self.full_report_btn.setEnabled(False)
        self.full_report_btn.toggled.connect(self.show_full_report)
        btn_row.addWidget(self.full_report_btn)
        btn_row.addStretch(1)
        self.copy_task_btn = QPushButton("Uygulama Görevini Kopyala")
        self.copy_task_btn.setToolTip("İşi üstlenecek kişi veya yapay zekâyla paylaşmak için yalnızca görev metnini kopyalar.")
        self.copy_task_btn.setEnabled(False)
        self.copy_task_btn.clicked.connect(self.on_copy_task)
        btn_row.addWidget(self.copy_task_btn)
        self.readable_report_btn = QPushButton("Okunabilir Rapor")
        self.readable_report_btn.setAccessibleName("Okunabilir Rapor (İnsan Okuması)")
        self.readable_report_btn.setToolTip("Oturumu insan gözüne uygun okunabilir düzende (HTML veya sade Markdown) tarayıcıda açar ya da kaydeder.")
        self.readable_report_btn.setEnabled(False)
        readable_menu = QMenu(self.readable_report_btn)
        readable_menu.addAction("Tarayıcıda Aç (.html)", self.on_open_readable_html)
        readable_menu.addAction("HTML Olarak Kaydet…", self.on_export_readable_html)
        readable_menu.addAction("Okunabilir Özet Kaydet (.md)", self.on_export_readable_md)
        self.readable_report_btn.setMenu(readable_menu)
        btn_row.addWidget(self.readable_report_btn)
        self.export_btn = QPushButton("Tam Raporu Kaydet")
        self.export_btn.setToolTip("Planı ve tüm teknik oturum kayıtlarını (yapay zekâ/ajan kullanımına uygun) Markdown dosyasına kaydeder.")
        self.export_btn.setEnabled(False)
        self.export_btn.clicked.connect(self.on_export_md)
        btn_row.addWidget(self.export_btn)
        layout.addLayout(btn_row)

        index = self.tabs.addTab(tab, "Uygulama Planı")
        self.tabs.setTabToolTip(index, "Uygulama planını ve tamamlanan oturumun tam raporunu inceleyin.")

    def show_full_report(self, full):
        self.summary_view.setMarkdown(self.last_summary_md if full or not self.last_plan_md else self.last_plan_md)
        self.full_report_btn.setText("Plana Dön" if full else "Tam Raporu Göster")

    def on_copy_task(self):
        if self.copy_task_btn.isEnabled() and self.last_plan_md:
            QApplication.clipboard().setText(self.last_plan_md)
            self.plan_status_label.setText("Uygulama görevi panoya kopyalandı.")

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
        self.history_panel.load_history_list(offer_recovery=offer_recovery or self.recovery_banner.isVisible())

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
        self.tabs.addTab(self.settings_panel, "Ayarlar")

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
        self.layer_status_label.setText(self.settings_panel.readiness_text())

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
        for combo, name in ((self.project_scale_combo, "scale"), (self.code_policy_combo, "code"),
                            (self.plan_detail_combo, "detail"), (self.output_limit_combo, "output_limit")):
            combo.setCurrentIndex(combo.findData(options[name]))

    def collect_settings(self):
        self.settings_panel.paid_plan_only = self.paid_plan_only
        discussion_options = {
            "scale": self.project_scale_combo.currentData(),
            "code": self.code_policy_combo.currentData(),
            "detail": self.plan_detail_combo.currentData(),
            "output_limit": self.output_limit_combo.currentData(),
        }
        self.settings_panel.write_to_config(self.cfg, self.model_library.custom_models, discussion_options)

    def dismiss_startup_recovery(self):
        self.recovery_banner.hide()
        self.tabs.setCurrentWidget(self.boardroom_tab)
        self.project_input.setFocus()

    def _show_validation_issue(self, issue):
        QMessageBox.warning(self, issue.title, issue.message)
        if issue.open_settings:
            self.open_details_tab(self.settings_tab)

    def resume_saved_session(self, source):
        if not source or self._busy():
            return
        try:
            self.collect_settings()
            engine, options, issue = prepare_resumed_engine(source, self.cfg, sessions_dir=SESSIONS_DIR,
                                                            require_plan_approval=True)
            if issue is not None:
                self._show_validation_issue(issue)
                return
            worker = DiscussionWorker(engine=engine)
        except (OSError, ValueError, TypeError, KeyError):
            QMessageBox.warning(self, "Oturum kaydı", "Yarım oturum geçerli bir çalışma kaydı olarak açılamadı.")
            return
        self.project_input.setPlainText(worker.project)
        self.show_discussion_options(options)
        self.launch_discussion(worker)

    def on_export_md(self):
        if not self.last_summary_md:
            return
        file_path, _ = QFileDialog.getSaveFileName(
            self, "Özeti Kaydet", "",
            "Markdown Dosyaları (*.md);;Tüm Dosyalar (*)"
        )
        if file_path:
            try:
                with open(file_path, "w", encoding="utf-8") as f:
                    f.write(self.last_summary_md)
            except Exception:
                pass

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

    def on_open_readable_html(self):
        open_readable_html_report(self, getattr(self, "session_dir", None), self._current_readable_state(),
                                  open_url=QDesktopServices.openUrl)

    def on_export_readable_html(self):
        name = self.session_dir.name if getattr(self, "session_dir", None) else "oturum"
        save_readable_report(self, self._current_readable_state(), name, "html")

    def on_export_readable_md(self):
        name = self.session_dir.name if getattr(self, "session_dir", None) else "oturum"
        save_readable_report(self, self._current_readable_state(), name, "md")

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

    def append_message(self, entry):
        round_number = entry.get("round")
        if round_number and round_number != self.transcript_round:
            self.transcript_view.append(f"<h3 style='color:#102b3d'>Tur {html.escape(str(round_number))}</h3>")
            self.transcript_round = round_number

        color = "#888888"
        model_txt = ""
        if entry["speaker"] == "Sen":
            color = "#444444"
        else:
            idx_map = {persona["name"]: i for i, persona in enumerate(self.worker.personas)}
            if entry["speaker"] in idx_map:
                color = COLORS[idx_map[entry["speaker"]] % len(COLORS)]
            if entry.get("model"):
                prov_label = PROVIDER_LABELS.get(entry.get("provider", ""), entry.get("provider", ""))
                model_txt = f" <span style='color:#496174'>· {html.escape(prov_label)} / {html.escape(entry['model'])}</span>"

        references = " · ".join(entry[key] for key in ("message_id", "user_question_id", "user_objection_id") if entry.get(key))
        header = f"<b style='color:{color}'>{html.escape(entry['speaker'])}</b>{model_txt}"
        if references:
            header += f" <span style='color:#496174'>· {html.escape(references)}</span>"
        self.transcript_view.append(f"<p style='margin-top:9px; margin-bottom:2px'>{header}</p>")
        question_id = entry.get("user_question_id")
        if question_id:
            block = self.transcript_view.document().lastBlock()
            heading_end = QTextCursor(block)
            heading_end.movePosition(QTextCursor.MoveOperation.EndOfBlock)
            self.question_headings[question_id] = (block, heading_end.positionInBlock())
            self.update_question_heading(question_id)

        route_note = ""
        if entry.get("fallback_used"):
            requested = html.escape(entry.get("requested_model", "bilinmiyor"))
            route_note = f"<br><small>İstenen: {requested} → Yedek model yanıtladı; ajan rolü korundu.</small>"
        if entry.get("model_handoff"):
            handoff = entry["model_handoff"]
            old = html.escape(handoff["from"]["actual_model"])
            new = html.escape(handoff["to"]["actual_model"])
            route_note = f"<br><small>Kullanıcı seçimiyle model devri: {old} → {new}</small>"
        body = html.escape(entry["text"]).replace("\n", "<br>")
        rendered_html = f"<p style='margin-top:2px; margin-bottom:10px'>{body}{route_note}</p>"
        self.transcript_view.append(rendered_html)

    def update_question_heading(self, question_id):
        block, offset = self.question_headings[question_id]
        cursor = QTextCursor(block)
        cursor.setPosition(block.position() + offset)
        cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock, QTextCursor.MoveMode.KeepAnchor)
        cursor.removeSelectedText()
        answered = question_id in self.answered_questions
        status = "Yanıtlandı" if answered else "Yanıt bekliyor"
        color = "#08685e" if answered else "#714709"
        cursor.insertHtml(f"&nbsp;·&nbsp;<b style='color:{color}'>{status}</b>")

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
        text = self.user_input.text().strip()
        if not text:
            return
        if not self.worker or not self.worker.accepting_messages:
            QMessageBox.information(self, "Müdahale", "Müdahale için çalışan bir tartışma gerekli.")
            return
        try:
            if self.worker.submit_user_message(text, objection=objection, question=question):
                self.user_input.clear()
        except Exception:
            QMessageBox.critical(self, "Kayıt hatası", "Mesaj kaydedilemedi. Tartışmayı durdurun.")
            self.on_stop()

    def on_start(self):
        if self._busy():
            return
        project = self.project_input.toPlainText().strip()
        if issue := validate_project(project):
            self._show_validation_issue(issue)
            self.project_input.setFocus()
            return
        personas = [row.to_dict() for row in self.settings_panel.persona_rows]
        if issue := validate_participants(personas):
            self._show_validation_issue(issue)
            return
        self.collect_settings()
        summary = {"provider": self.cfg["summary_provider"], "model": self.cfg["summary_model"]}
        if not self.check_session_routes([*personas, summary]) or not self.on_save_settings(show_message=False):
            return
        engine = create_discussion_engine(project, personas, self.settings_panel.rounds_spin.value(), self.cfg,
                                          sessions_dir=SESSIONS_DIR, require_plan_approval=True)
        self.launch_discussion(DiscussionWorker(engine=engine))

    def check_session_routes(self, routes):
        if issue := validate_session_routes(self.cfg, routes):
            self._show_validation_issue(issue)
            return False
        return True

    def launch_discussion(self, worker):
        self.worker = worker
        self.recovery_banner.hide()
        self.transcript_round = None
        self.question_headings.clear()
        self.answered_questions = {q["id"] for q in worker.snapshot()["questions"]
                                   if q["from"] == "Sen" and q["status"] == "answered"}
        self.transcript_view.clear()
        for entry in worker.transcript:
            self.append_message(entry)
        self.discussion_stack.setCurrentWidget(self.transcript_view)
        self.last_summary_md = ""
        self.last_plan_md = ""
        self.plan_review_label.hide()
        self.full_report_btn.setChecked(False)
        self.full_report_btn.setEnabled(False)
        self.copy_task_btn.setEnabled(False)
        self.readable_report_btn.setEnabled(False)
        self.export_btn.setEnabled(False)
        self.summary_view.clear()
        self.plan_actions.hide()
        self.plan_format_input.setText(worker.plan_format_note)
        self.plan_status_label.setText("Katılımcılar görüşlerini paylaşıyor. Turlar tamamlandığında planı isteyebilirsiniz.")
        self.session_dir = worker.session_path
        self.session_location_label.setText(f"Bu oturumun kaydı: {self.session_dir}")
        self.activity_alert.hide()
        self._persistent_error = ""
        self.activity_panel.begin()
        self.activity_panel.show()

        self.worker.message_ready.connect(self.append_message)
        self.worker.status.connect(self.status_label.setText)
        self.worker.round_paused.connect(self.on_round_paused)
        self.worker.finished_all.connect(self.on_finished)
        self.worker.error.connect(self.on_error)
        self.worker.finished.connect(self.on_worker_finished)
        self.worker.state_changed.connect(self.on_state_changed)
        self.worker.routing_event.connect(self.on_route_activity)
        self.send_btn.setEnabled(True)
        self.question_btn.setEnabled(True)
        self.objection_btn.setEnabled(True)
        self.retry_summary_btn.setEnabled(False)
        self.project_input.setReadOnly(True)
        self.history_panel.delete_history_btn.setEnabled(False)
        self.history_panel.resume_history_btn.setEnabled(False)

        self.start_btn.setEnabled(False)
        self.continue_btn.setText("Sonraki Tura Geç")
        self.continue_btn.setEnabled(False)
        self.stop_btn.setEnabled(True)
        self.tabs.setCurrentWidget(self.boardroom_tab)
        self.update_classroom_controls()
        self.worker.start()

    def on_round_paused(self, rnd):
        awaiting_plan = bool(self.worker and self.worker.session_status == "awaiting_plan")
        focus_plan = (awaiting_plan and self.tabs.currentWidget() is self.boardroom_tab
                      and self.focusWidget() in (None, self.continue_btn, self.stop_btn))
        if self.worker and self.worker.is_stopping():
            self.continue_btn.setEnabled(False)
            self.plan_actions.hide()
            self.update_classroom_controls()
            self.handoff_btn.hide()
            self.activity_panel.stopping()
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
        self.activity_panel.pause(rnd, missing, reason, can_handoff=can_handoff, awaiting_plan=awaiting_plan)
        self.continue_btn.setText("Eksik Yanıtları Dene" if missing else "Sonraki Tura Geç")
        self.continue_btn.setToolTip(
            "Yalnızca eksik rolleri çağırır. Takip kaydı hatasında açık görüş ister. Kesilen yanıtta token tavanını genişletir."
            if missing else "Bu turdaki görüşleri ve notlarınızı kullanarak sıradaki turu başlatır."
        )
        if awaiting_plan:
            pending_questions = self.worker.unanswered_user_question_ids()
            status = (f"Kullanıcı soruları yanıt bekliyor ({', '.join(pending_questions)}). Ek tur açabilirsiniz."
                      if pending_questions else "Yanıtları inceleyin. Planı hazırlatabilir veya ek tur açabilirsiniz.")
            self.plan_status_label.setText("Tartışma ekranında Planı Hazırla veya Ek Tur Aç ile devam edebilirsiniz.")
        elif can_handoff:
            status = "Eksik yanıtları yeniden deneyebilir veya uygun bir modeli seçerek rolü devredebilirsiniz."
        elif missing:
            status = "Eksik Yanıtları Dene ile bu turda yanıtı eksik kalan modelleri yeniden çağırabilirsiniz."
        else:
            status = f"Tur {rnd} tamamlandı. Sonraki Tura Geç'e basın."
        self.status_label.setText(status)
        self.continue_btn.setEnabled(not awaiting_plan)
        self.plan_actions.setVisible(awaiting_plan)
        self.handoff_btn.setVisible(can_handoff)
        self.update_output_retry_labels()
        self.update_classroom_controls()
        if focus_plan:
            self.prepare_plan_btn.setFocus(Qt.FocusReason.OtherFocusReason)

    def update_output_retry_labels(self):
        worker = self.worker
        if not worker or not self.paid_plan_only:
            return
        limit = self.output_limit_combo.currentData()
        provider = self.settings_panel.summary_provider_combo.currentData()
        model = self.settings_panel.summary_model_input.text().strip()
        role_increases, growth = output_retry_increases(
            worker, limit, provider, model,
            include_missing=self.continue_btn.isEnabled(),
            include_summary=self.retry_summary_btn.isEnabled(),
        )
        if self.continue_btn.isEnabled() and worker.missing_round_roles():
            increases = [f"{name} · {before:,} → {after:,} token".replace(",", ".") for name, before, after in role_increases]
            self.continue_btn.setText("Tavanı Artır ve Dene" if increases else "Eksik Yanıtları Dene")
            if increases:
                self.continue_btn.setToolTip("Yalnızca eksik roller çağrılır.\n" + "\n".join(increases))
                self.status_label.setText("Yanıt token sınırında kesildi. " + " · ".join(increases))
        self.retry_summary_btn.setText("Tavanı Artır ve Planı Dene" if growth else "Planı Yeniden Oluştur")
        self.retry_summary_btn.setToolTip(
            f"Plan tavanı {growth[0]:,} → {growth[1]:,} token olur.".replace(",", ".") if growth else
            "Aynı tartışma kayıtlarıyla moderatöre yeni bir plan isteği gönderir."
        )

    def available_model_handoffs(self):
        return available_handoff_options(self.worker, self.model_library.entries(), PROVIDER_OPTIONS)

    def on_model_handoff(self):
        worker = self.worker
        choices = self.available_model_handoffs()
        if not choices:
            return
        targets = list(choices)
        if len(targets) == 1:
            speaker = targets[0]
        else:
            speaker, approved = QInputDialog.getItem(self, "Modeli Devret", "Yanıtı eksik rol:", targets, 0, False)
            if not approved:
                return
        entries = choices[speaker]
        previous = worker.role_models[speaker]["actual_model"]
        picker = ModelPicker(entries, worker.routing_config["mode"], self)
        picker.setWindowTitle(f"Modeli Devret · {speaker}")
        picker.note.setText(f"Sabit model: {previous}. Seçtiğiniz aday bir kez denenir. Geçerli yanıt gelirse rolü devralır.")
        buttons = picker.findChild(QDialogButtonBox)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Seçilen Modeli Dene")
        if picker.exec() == QDialog.DialogCode.Accepted and picker.selected:
            worker.set_output_limit(self.output_limit_combo.currentData())
            if worker.request_handoff(speaker, picker.selected):
                self.activity_panel.begin(f"{speaker} için seçilen model deneniyor…", clear=False)
                self.continue_btn.setEnabled(False)
                self.handoff_btn.hide()
                self.update_classroom_controls()
            else:
                QMessageBox.information(self, "Modeli Devret", "Bu rol veya model artık devir için uygun değil.")

    def on_continue(self):
        if not self.worker or not self.continue_btn.isEnabled():
            return
        retry = self.worker and self.worker.session_status == "round_incomplete"
        self.activity_panel.begin("Bu turun eksik yanıtları yeniden deneniyor..." if retry
                                  else "Sonraki tur hazırlanıyor...", clear=False)
        self.continue_btn.setEnabled(False)
        self.handoff_btn.hide()
        if self.worker:
            self.worker.set_output_limit(self.output_limit_combo.currentData())
            self.worker.resume()
        self.update_classroom_controls()

    def on_prepare_plan(self):
        worker = self.worker
        if not worker or worker.session_status != "awaiting_plan":
            return
        if worker.has_pending_user_messages():
            self.status_label.setText("Son müdahaleniz henüz değerlendirilmedi. Ek Tur Aç ile ilgili rollere iletin.")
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
        worker.set_output_limit(self.output_limit_combo.currentData())
        if worker.request_plan(self.plan_format_input.text(), allow_unanswered_questions=bool(pending_questions)):
            self.plan_actions.hide()
            self.send_btn.setEnabled(False)
            self.question_btn.setEnabled(False)
            self.objection_btn.setEnabled(False)
            self.update_classroom_controls()
            self.plan_status_label.setText("Moderatör uygulama planını hazırlıyor.")
            self.activity_panel.begin("Moderatör isteği hazırlanıyor…", clear=False)

    def on_extra_round(self):
        worker = self.worker
        if not worker or worker.session_status != "awaiting_plan":
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Ek Tur Aç")
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel("Bu turda yanıt verecek rolleri seçin."))
        roles = {}
        for persona in worker.personas:
            role = QCheckBox(persona["name"])
            role.setChecked(True)
            roles[persona["name"]] = role
            layout.addWidget(role)
        instruction = QLineEdit()
        instruction.setAccessibleName("Ek tur sorusu")
        instruction.setPlaceholderText("Kısa soru veya görev (isteğe bağlı)")
        instruction.setToolTip("Yazdığınız soru veya görev bu ek turda yalnızca seçili rollere gönderilir.")
        instruction.setMaxLength(400)
        layout.addWidget(instruction)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        start = buttons.button(QDialogButtonBox.StandardButton.Ok)
        start.setText("Ek Turu Başlat")
        start.setToolTip("İşaretli roller için yeni turu başlatır.")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Vazgeç")
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        for role in roles.values():
            role.toggled.connect(lambda: start.setEnabled(any(check.isChecked() for check in roles.values())))
        layout.addWidget(buttons)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            selected = [name for name, role in roles.items() if role.isChecked()]
            worker.set_output_limit(self.output_limit_combo.currentData())
            if worker.request_extra_round(selected, instruction.text()):
                self.plan_actions.hide()
                self.plan_status_label.setText("Ek tur tamamlandığında planı isteyebilirsiniz.")
                self.activity_panel.begin("Seçilen rollerin ek turu hazırlanıyor…", clear=False)
                self.update_classroom_controls()

    def _busy(self):
        return bool((self.worker and self.worker.isRunning()) or
                    (self.summary_worker and self.summary_worker.isRunning()))

    def on_stop(self):
        if self.worker:
            self.worker.stop()
        self.stop_btn.setEnabled(False)
        self.continue_btn.setEnabled(False)
        self.plan_actions.hide()
        self.handoff_btn.hide()
        self.send_btn.setEnabled(False)
        self.question_btn.setEnabled(False)
        self.objection_btn.setEnabled(False)
        self.cancel_decision_btn.setEnabled(False)
        self.status_label.setText("Durdurma istendi; istemci isteği güvenle kapatılıyor...")
        self.activity_panel.stopping()
        self.update_classroom_controls()
        self.show_activity_alert("Durdurma istendi. Yeni model denenmeyecek; istemci isteği kapatılıyor.", "warning")

    def on_skip_model(self):
        request_id = self.activity_panel.current_request_id
        if self.worker and request_id and self.worker.request_skip_current_model(request_id):
            self.activity_panel.skipping()
            self.show_activity_alert("Bu model atlanıyor. Mevcut istek kapatıldıktan sonra sıradaki uygun model denenecek.", "warning")
        else:
            self.activity_panel.skip_button.setEnabled(False)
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
        self.activity_panel.handle_event({**event, "total_rounds": self.worker.rounds})

    def on_state_changed(self, state):
        answered = {q["id"] for q in state.get("questions", [])
                    if q["from"] == "Sen" and q["status"] == "answered"}
        changed = self.answered_questions ^ answered
        self.answered_questions = answered
        for question_id in changed & self.question_headings.keys():
            self.update_question_heading(question_id)
        self.api_view.setHtml(build_api_html(state))
        if self._busy():
            self.layer_status_label.setText("Bu oturum: " + ("Ücretsiz OpenRouter" if state.get("usage_mode") == "free" else "Ücretli / diğer API"))
        self.send_btn.setEnabled(bool(self.worker and self.worker.accepting_messages))
        self.question_btn.setEnabled(self.send_btn.isEnabled())
        self.objection_btn.setEnabled(self.send_btn.isEnabled())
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

    def on_worker_finished(self):
        status = self.worker.session_status
        self.activity_panel.finish(status, self._persistent_error or self.worker.last_error)
        if status == "completed" and not self._summary_retry_failed:
            self.activity_alert.hide()
        self.start_btn.setEnabled(True)
        self.continue_btn.setEnabled(False)
        self.plan_actions.hide()
        self.handoff_btn.hide()
        self.stop_btn.setEnabled(False)
        self.send_btn.setEnabled(False)
        self.question_btn.setEnabled(False)
        self.objection_btn.setEnabled(False)
        self.cancel_decision_btn.setEnabled(False)
        self.project_input.setReadOnly(False)
        self.history_panel.delete_history_btn.setEnabled(True)
        self.retry_summary_btn.setEnabled(bool(self.worker and
            self.worker.completed_rounds == self.worker.rounds and
            self.worker.session_status in ("completed", "summary_failed")))
        labels = {"stopped": "Durduruldu — eksik oturum; mesajlar korundu.",
                  "review_required": "Son müdahale değerlendirilmedi; nihai rapor üretilmedi.",
                  "summary_failed": "Turlar tamamlandı; nihai rapor oluşturulamadı.",
                  "failed": "Hata — eksik oturum; kaydedilen mesajlar korundu.",
                  "save_failed": "Kayıt hatası — konuşmayı dışa aktarın."}
        if self.worker.session_status in labels:
            self.status_label.setText(labels[self.worker.session_status])
            self.plan_status_label.setText(labels[self.worker.session_status])
            if not self.last_plan_md:
                state = self.worker.snapshot()
                report = build_summary_report(self.worker.project, self.worker.transcript,
                    "Nihai uygulama planı oluşmadı. Kaydedilen konuşmalar aşağıda.", "—",
                    session_status=status, state=state)
                self.last_plan_md = self.last_summary_md = report
                self.summary_view.setMarkdown(report)
                self.readable_report_btn.setEnabled(True)
                self.export_btn.setEnabled(True)
        self.update_api_readiness()
        self.update_output_retry_labels()
        self.update_classroom_controls()
        self.load_history_list()

    def on_retry_summary(self):
        if self._busy() or not self.worker:
            return
        self.collect_settings()
        if issue := validate_summary_retry(self.worker, self.cfg):
            self._show_validation_issue(issue)
            return
        self.worker.prepare_summary_retry(active_api_keys(self.cfg), self.cfg["routing"],
                                          output_limit=self.output_limit_combo.currentData())
        self.status_label.setText("Özet arka planda yeniden oluşturuluyor...")
        self._persistent_error = ""
        self.activity_panel.begin("Özet modeli ve yedekler kontrol ediliyor...", clear=False)
        self.show_activity_alert("Özet yeniden oluşturuluyor. Canlı durumu izleyebilir veya API günlüğünü açabilirsiniz.", "info")
        self.summary_worker = SummaryWorker(self.worker, self.cfg.get("summary_provider"), self.cfg.get("summary_model"))
        self._summary_retry_failed = False
        self.summary_worker.result.connect(self.on_summary_rebuilt)
        self.summary_worker.error.connect(self.on_summary_retry_error)
        self.summary_worker.finished.connect(self.on_summary_thread_finished)
        self.start_btn.setEnabled(False)
        self.retry_summary_btn.setEnabled(False)
        self.stop_btn.setEnabled(True)
        self.history_panel.delete_history_btn.setEnabled(False)
        self.summary_worker.start()
        self.update_classroom_controls()

    def on_summary_rebuilt(self, text, source):
        try:
            self.worker.save_summary_result(text, source)
            self.on_finished(text, self.worker.transcript, source)
        except Exception:
            self._summary_retry_failed = True
            self.on_error("Yeni rapor kaydedilemedi. Önceki raporu ve disk alanını kontrol edin.")

    def on_summary_thread_finished(self):
        self.on_worker_finished()
        if self._summary_retry_failed:
            self.activity_panel.finish("summary_failed", self._persistent_error)
            self.status_label.setText("Yeni özet üretilemedi; önceki rapor korundu. Nedenler model günlüğünde.")

    def on_summary_retry_error(self, message):
        self._summary_retry_failed = True
        self._persistent_error = message
        self.activity_panel.history_toggle.setChecked(True)
        self.show_activity_alert(message, "warning")

    def closeEvent(self, event):
        if self.account_panel.worker and self.account_panel.worker.isRunning():
            event.ignore()
            self.account_panel.timer.stop()
            QTimer.singleShot(250, self.close)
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
        self.last_summary_md = full_report
        self.last_plan_md = extract_application_task(summary)
        self.plan_review_label.setVisible(bool(extract_plan_review(summary)))
        self.full_report_btn.setChecked(False)
        self.full_report_btn.setEnabled(bool(self.last_plan_md))
        self.copy_task_btn.setEnabled(bool(self.last_plan_md))
        self.readable_report_btn.setEnabled(True)
        self.export_btn.setEnabled(True)
        self.show_full_report(False)
        self.plan_status_label.setText(f"{self.worker.completed_rounds}/{self.worker.rounds} tur tamamlandı. Uygulamadan önce önerileri gözden geçirin.")
        self.tabs.setCurrentWidget(self.plan_tab)
        self.status_label.setText("Rapor hazır — insan incelemesi gerekli.")

        self.load_history_list()


    def on_error(self, msg):
        if self.worker and (self.worker.session_status in ("failed", "summary_failed", "save_failed") or
                            (self.summary_worker and self.summary_worker.isRunning())):
            self._persistent_error = msg
            self.show_activity_alert(msg, "warning")
            self.status_label.setText("Model denemeleri sona erdi; nedenler yukarıdaki günlükte gösteriliyor.")
        else:
            QMessageBox.critical(self, "Hata", msg)
            self.status_label.setText("Hata oluştu.")


def main():
    if sys.platform == "win32":
        from ctypes import windll

        # Explorer groups and pins this window with the shortcut that carries the same ID.
        windll.shell32.SetCurrentProcessExplicitAppUserModelID(WINDOWS_APP_ID)
    app = QApplication(sys.argv)
    app.setApplicationDisplayName("AI-Boardroom")
    app.setWindowIcon(QIcon(str(APP_ICON)))
    win = MainWindow()
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
