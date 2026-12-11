import sys
import queue
import os
import shutil
import json
import html
from copy import deepcopy
from pathlib import Path

from PyQt6.QtCore import Qt, QUrl, QTimer, QMarginsF, QIODevice, QSaveFile
from PyQt6.QtGui import (QDesktopServices, QColor, QFont, QIcon, QTextCharFormat, QTextCursor, QTextDocument,
                         QPageSize, QPageLayout, QPdfWriter)
from PyQt6.QtPrintSupport import QPrinter, QPrintPreviewDialog
from PyQt6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QLabel,
    QLineEdit, QTextEdit, QTextBrowser, QPushButton, QComboBox, QScrollArea,
    QGroupBox, QFormLayout, QSpinBox, QMessageBox, QTabWidget,
    QListWidget, QListWidgetItem, QFileDialog, QAbstractItemView, QFrame, QCompleter, QCheckBox, QDialog, QSizePolicy,
    QDialogButtonBox, QInputDialog, QStackedWidget, QGridLayout, QTabBar, QMenu, QToolTip
)

from .config import (load_config, save_config, SESSIONS_DIR, OPENROUTER_MODELS, active_api_keys,
                     apply_paid_plan_preset, apply_plan_team_preset, PLAN_CHAIR_SHORTCUTS, PLAN_TEAM_PRESETS,
                     PAID_PLAN_MODELS, PAID_PLAN_MODERATOR, PAID_PLAN_PARTICIPANTS)
from .plan_options import CODE_POLICIES, OUTPUT_LIMITS, PLAN_DETAILS, PROJECT_SCALES, normalize_plan_options
from .orchestrator import DiscussionWorker, SummaryWorker
from .session_log import (new_session_dir, build_summary_report, build_tracking_html, load_session_report,
                          build_api_html, read_session_state, session_status_label, extract_application_task,
                          load_history_views, extract_plan_review)
from .readable_report import (build_readable_html, build_readable_markdown,
                              load_session_state, write_readable_html)
from .routing import DEFAULT_ROUTING, RoutePolicy
from .model_ui import ModelLibrary, ModelPicker
from .activity_ui import ActivityPanel
from .account_ui import AccountPanel
from .classroom_style import CLASSROOM_STYLE

APP_ICON = Path(__file__).with_name("assets") / "ai-boardroom.ico"
WINDOWS_APP_ID = "FikrimVar.AIBoardroom"

PROVIDER_OPTIONS = ["anthropic", "openai", "gemini", "groq", "openrouter"]
PROVIDER_LABELS = {
    "anthropic": "Anthropic (Claude)",
    "openai": "OpenAI (GPT)",
    "gemini": "Google (Gemini)",
    "groq": "Groq (Llama vb.)",
    "openrouter": "OpenRouter (Çeşitli)"
}
COLORS = ["#205f98", "#a44623", "#147056", "#5f46a8", "#8e3267"]
EXAMPLE_PROJECT = ("Bir sınıf için ortak kitap ödünç alma düzeni nasıl kurabiliriz? "
                   "Telefonu olmayan öğrencilerin de kullanabileceği basit bir ilk sürüm önerin.")

PERSONA_TEMPLATES = {
    "Özel (Serbest)": {"name": "", "role": ""},
    "Mimar (Kodlama)": {"name": "Mimar", "role": "Sistem mimarı, performans ve veritabanı uzmanı. Sağlam altyapı tasarlar."},
    "Eleştirmen (Analiz)": {"name": "Eleştirmen", "role": "Kritik yaklaşım sergileyen, güvenlik açıklarını ve mantık hatalarını yakalayan uzman."},
    "Ürün-UX (Tasarım)": {"name": "Ürün-UX", "role": "Kullanıcı deneyimi, akış hızı ve işlevsellik odaklı ürün yöneticisi."},
    "Sanatçı (Görsel)": {"name": "Sanatçı", "role": "Estetik, renk teorisi ve görsel kompozisyon uzmanı. Görsel kaliteyi artırır."},
    "Müzisyen (Ses)": {"name": "Müzisyen", "role": "Ses tasarımı, ritim ve işitsel uyum konusunda uzman."},
    "Yazar (İçerik)": {"name": "Yazar", "role": "Etkili iletişim, marka dili ve metin akıcılığı konusunda uzman."}
}


def configure_model_suggestions(field, provider):
    if provider == "openrouter":
        completer = QCompleter(list(OPENROUTER_MODELS), field)
        completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        field.setCompleter(completer)
        field.setToolTip("Önerilen ücretsiz OpenRouter model kimlikleri:\n" +
                         "\n".join(OPENROUTER_MODELS) +
                         "\nBaşka bir geçerli OpenRouter kimliğini de yazabilirsiniz. Ücretsiz modellerde kota olabilir.")
    else:
        field.setCompleter(None)
        field.setToolTip("Seçilen sağlayıcının model kimliğini yazın.")


class PersonaRow(QFrame):
    def __init__(self, persona, color, remove_cb, up_cb, down_cb):
        super().__init__()
        self.setObjectName("personaCard")
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.color = color
        self.remove_cb = remove_cb
        self.up_cb = up_cb
        self.down_cb = down_cb

        layout = QFormLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)

        self.template_combo = QComboBox()
        self.template_combo.addItems(list(PERSONA_TEMPLATES.keys()))
        self.template_combo.currentIndexChanged.connect(self.on_template_changed)
        self.template_combo.setToolTip(
            "Şablon, isim ve görev açıklamasını değiştirir. Yanıt verecek yapay zekâyı Model Seç ile ayarlayın."
        )

        self.name_input = QLineEdit(persona.get("name", ""))
        self.role_input = QLineEdit(persona.get("role", ""))
        self.role_input.setToolTip(
            "Bu alan hem katılımcının kimliğini hem de cevap uzunluğunu/tonunu belirler.\n"
            "Örnek: 'Kısa ve öz cevap ver, 3 cümleyi geçme.'"
        )
        self.provider_combo = QComboBox()
        for p in PROVIDER_OPTIONS:
            self.provider_combo.addItem(PROVIDER_LABELS[p], p)
        idx = PROVIDER_OPTIONS.index(persona.get("provider", "openai")) if persona.get("provider") in PROVIDER_OPTIONS else 0
        self.provider_combo.setCurrentIndex(idx)
        self.model_input = QLineEdit(persona.get("model", ""))
        self.provider_combo.currentIndexChanged.connect(
            lambda: configure_model_suggestions(self.model_input, self.provider_combo.currentData()))
        configure_model_suggestions(self.model_input, self.provider_combo.currentData())

        header_layout = QHBoxLayout()
        self.name_label = QLabel(f"● Katılımcı")
        self.name_label.setStyleSheet(f"color:{color}; font-weight:bold;")
        self.up_btn = QPushButton("▲")
        self.up_btn.setFixedWidth(30)
        self.up_btn.clicked.connect(lambda: self.up_cb(self))
        self.down_btn = QPushButton("▼")
        self.down_btn.setFixedWidth(30)
        self.down_btn.clicked.connect(lambda: self.down_cb(self))
        self.remove_btn = QPushButton("Sil")
        self.remove_btn.setFixedWidth(50)
        self.remove_btn.clicked.connect(lambda: self.remove_cb(self))

        header_layout.addWidget(self.name_label)
        header_layout.addStretch()
        header_layout.addWidget(self.up_btn)
        header_layout.addWidget(self.down_btn)
        header_layout.addWidget(self.remove_btn)

        layout.addRow(header_layout)
        layout.addRow("Rol şablonu:", self.template_combo)
        layout.addRow("İsim:", self.name_input)
        layout.addRow("Rol/Bakış Açısı:", self.role_input)
        layout.addRow("Sağlayıcı:", self.provider_combo)
        model_row = QHBoxLayout()
        model_row.addWidget(self.model_input)
        self.pick_model_btn = QPushButton("Model Seç")
        model_row.addWidget(self.pick_model_btn)
        layout.addRow("Model:", model_row)

    def on_template_changed(self):
        tmpl = self.template_combo.currentText()
        if tmpl in PERSONA_TEMPLATES and tmpl != "Özel (Serbest)":
            self.name_input.setText(PERSONA_TEMPLATES[tmpl]["name"])
            self.role_input.setText(PERSONA_TEMPLATES[tmpl]["role"])

    def to_dict(self):
        return {
            "name": self.name_input.text().strip() or "İsimsiz",
            "role": self.role_input.text().strip(),
            "provider": self.provider_combo.currentData(),
            "model": self.model_input.text().strip(),
        }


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
        self.api_view.setHtml(build_api_html({"usage_mode": self.usage_mode_combo.currentData()}))
        self.api_tab = QWidget()
        api_layout = QVBoxLayout(self.api_tab)
        self.account_panel = AccountPanel(lambda mode: (self.key_inputs['openrouter'] if mode == 'free'
                                                        else self.paid_key_inputs['openrouter']).text().strip())
        api_layout.addWidget(self.account_panel)
        api_layout.addWidget(self.api_view, 1)
        self.tabs.addTab(self.api_tab, "API Kullanımı / Bakiye")
        self.tabs.currentChanged.connect(lambda: self.account_panel.refresh()
                                        if self.tabs.currentWidget() is self.api_tab else None)
        self.tabs.currentChanged.connect(self.update_roster_preview)

        self.load_history_list(offer_recovery=True)
        self.update_paid_plan_settings()
        self.on_usage_mode_changed()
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
        roster = [row.to_dict() for row in self.persona_rows]
        names = " · ".join(persona["name"] for persona in roster)
        moderator = self.summary_model_input.text().strip() or "Model seçilmedi"
        self.roster_preview.setText(f"{self.rounds_spin.value()} tur · {names}  |  Başkan · {moderator}")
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
        tab = QWidget()
        layout = QHBoxLayout(tab)
        layout.setContentsMargins(8, 8, 8, 8)

        left_widget = QWidget()
        left_layout = QVBoxLayout(left_widget)
        left_layout.setContentsMargins(0, 0, 0, 0)
        self.history_list = QListWidget()
        self.history_list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.history_list.setAccessibleName("Kaydedilmiş oturumlar")
        self.history_list.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.history_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.history_list.currentItemChanged.connect(self.on_history_select)
        left_layout.addWidget(QLabel("Birden fazla seçim yapabilirsiniz (Ctrl/Shift):"))
        left_layout.addWidget(self.history_list)
        self.resume_history_btn = QPushButton("Eksik Turdan Devam Et")
        self.resume_history_btn.setToolTip("Kaydı açar. Model isteği, yeniden deneme veya model devri seçtiğinizde başlar.")
        self.resume_history_btn.setEnabled(False)
        self.resume_history_btn.clicked.connect(self.on_resume_history)
        left_layout.addWidget(self.resume_history_btn)
        self.delete_history_btn = QPushButton("Seçili Kayıtları Sil")
        self.delete_history_btn.setToolTip("Seçilen oturum kayıtlarını silmek için onay ister.")
        self.delete_history_btn.clicked.connect(self.on_delete_history)
        left_layout.addWidget(self.delete_history_btn)
        folder_label = QLabel(f"Kayıt klasörü: {SESSIONS_DIR}")
        folder_label.setWordWrap(True)
        folder_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        left_layout.addWidget(folder_label)
        open_folder_btn = QPushButton("Seçili Kaydın Klasörünü Aç")
        open_folder_btn.setToolTip("Rapor ve konuşma dosyalarının bulunduğu oturum klasörünü açar.")
        open_folder_btn.clicked.connect(self.on_open_session_folder)
        left_layout.addWidget(open_folder_btn)

        right_widget = QWidget()
        right_layout = QVBoxLayout(right_widget)
        right_layout.setContentsMargins(0, 0, 0, 0)
        header = QHBoxLayout()
        self.history_modes = QTabBar()
        self.history_modes.setAccessibleName("Geçmiş kayıt görünümü")
        self.history_modes.setDrawBase(False)
        self.history_modes.setExpanding(False)
        for label in ("Özet ve Plan", "Tartışma", "Teknik Kayıtlar"):
            self.history_modes.addTab(label)
        self.history_modes.currentChanged.connect(self.show_history_view)
        header.addWidget(self.history_modes, 1)
        history_help_btn = QPushButton("?")
        history_help_btn.setAccessibleName("Rapor Terimleri")
        history_help_btn.setToolTip("Rapordaki kimlikleri, uzlaşıyı ve takip uyarılarını açıklar.")
        history_help_btn.clicked.connect(self.show_history_terms)
        header.addWidget(history_help_btn)
        self.print_history_btn = QPushButton("Yazdır / PDF")
        self.print_history_btn.setToolTip("Seçili görünümün baskı önizlemesini açın veya PDF olarak kaydedin.")
        print_menu = QMenu(self.print_history_btn)
        print_menu.addAction("Yazdır ve Önizle…", self.preview_history_print)
        print_menu.addAction("PDF Olarak Kaydet…", self.on_save_history_pdf)
        self.print_history_btn.setMenu(print_menu)
        header.addWidget(self.print_history_btn)
        right_layout.addLayout(header)

        self.history_views = None
        self.history_state = None
        self.history_view = QTextBrowser()
        self.history_view.setObjectName("readingView")
        self.history_view.setAccessibleName("Geçmiş oturum raporu")
        right_layout.addWidget(self.history_view)
        actions = QHBoxLayout()
        self.copy_history_task_btn = QPushButton("Uygulama Görevini Kopyala")
        self.copy_history_task_btn.setToolTip("Yalnızca seçili oturumdaki uygulama görevinin metnini kopyalar.")
        self.copy_history_task_btn.clicked.connect(self.copy_history_task)
        actions.addWidget(self.copy_history_task_btn)
        self.readable_history_btn = QPushButton("Okunabilir Rapor")
        self.readable_history_btn.setAccessibleName("Geçmiş Okunabilir Rapor (İnsan Okuması)")
        self.readable_history_btn.setToolTip("Seçili oturumu insan gözüne uygun okunabilir düzende (HTML veya sade Markdown) tarayıcıda açar ya da kaydeder.")
        readable_history_menu = QMenu(self.readable_history_btn)
        readable_history_menu.addAction("Tarayıcıda Aç (.html)", self.on_open_history_readable_html)
        readable_history_menu.addAction("HTML Olarak Kaydet…", self.on_export_history_readable_html)
        readable_history_menu.addAction("Okunabilir Özet Kaydet (.md)", self.on_export_history_readable_md)
        self.readable_history_btn.setMenu(readable_history_menu)
        actions.addWidget(self.readable_history_btn)
        self.export_history_btn = QPushButton("Tam Kaydı Dışa Aktar (.md)")
        self.export_history_btn.setToolTip("Tüm konuşma, müzakere ve API günlüklerini içeren tam teknik kaydı (yapay zekâ/ajan kullanımına uygun) Markdown dosyasına kaydeder.")
        self.export_history_btn.clicked.connect(self.on_export_history_md)
        actions.addWidget(self.export_history_btn)
        actions.addStretch(1)
        right_layout.addLayout(actions)
        self.show_history_view()

        layout.addWidget(left_widget, 1)
        layout.addWidget(right_widget, 2)

        index = self.tabs.addTab(tab, "Geçmiş Kayıtlar")
        self.tabs.setTabToolTip(index, "Daha önce kaydedilen oturumları ve raporları açın.")

    def setup_settings_tab(self):
        tab = QWidget()
        self.settings_tab = tab
        main_layout = QVBoxLayout(tab)

        self.settings_scroll = QScrollArea()
        self.settings_scroll.setObjectName("settingsScroll")
        self.settings_scroll.setWidgetResizable(True)
        self.settings_scroll.viewport().setObjectName("settingsViewport")
        content_widget = QWidget()
        content_widget.setObjectName("settingsContent")
        layout = QVBoxLayout(content_widget)
        layout.setContentsMargins(14, 10, 14, 14)
        layout.setSpacing(12)

        route = self.cfg["routing"]
        mode_group = QGroupBox("API Kullanımı")
        mode_form = QFormLayout(mode_group)
        self.usage_mode_combo = QComboBox()
        self.usage_mode_combo.addItem("Ücretsiz API · OpenRouter", "free")
        self.usage_mode_combo.addItem("Ücretli API / diğer sağlayıcılar", "paid")
        self.usage_mode_combo.setCurrentIndex(1 if route.get("mode") == "paid" else 0)
        mode_form.addRow("Etkin katman:", self.usage_mode_combo)
        library_button = QPushButton("Model Kütüphanesini Aç")
        library_button.clicked.connect(lambda: self.tabs.setCurrentWidget(self.model_library))
        mode_form.addRow(library_button)
        self.paid_plan_preset_btn = QPushButton("Ücretli Plan Kadrosunu Kur")
        self.paid_plan_preset_btn.clicked.connect(self.apply_paid_preset)
        mode_form.addRow(self.paid_plan_preset_btn)
        self.team_preset_controls = QWidget()
        team_preset_row = QHBoxLayout(self.team_preset_controls)
        team_preset_row.setContentsMargins(0, 0, 0, 0)
        self.team_preset_combo = QComboBox()
        self.team_preset_combo.setAccessibleName("Hazır Ekip Önayarı")
        self.team_preset_combo.setToolTip("Sonraki oturumun Planlayıcı, Mimar, Ürün‑UX ve Başkan kadrosunu seçin.")
        for key, preset in PLAN_TEAM_PRESETS.items():
            self.team_preset_combo.addItem(preset["label"], key)
        team_preset_row.addWidget(self.team_preset_combo, 1)
        self.load_team_preset_btn = QPushButton("Ekibi Yükle")
        self.load_team_preset_btn.setToolTip("Seçilen ekibi iki tur ve dengeli plan ayrıntısıyla yükler.")
        self.load_team_preset_btn.clicked.connect(self.load_selected_team_preset)
        team_preset_row.addWidget(self.load_team_preset_btn)
        mode_form.addRow("Hazır Ekip Önayarı", self.team_preset_controls)
        mode_form.setRowVisible(self.team_preset_controls, False)
        self.api_mode_form = mode_form
        self.paid_roster_note = QLabel()
        self.paid_roster_note.setWordWrap(True)
        self.paid_roster_note.setObjectName("quiet")
        self.paid_roster_note.hide()
        mode_form.addRow(self.paid_roster_note)
        layout.addWidget(mode_group)

        self.free_api_group = QGroupBox("Ücretsiz API — OpenRouter")
        free_form = QFormLayout(self.free_api_group)
        self.key_inputs = {"openrouter": QLineEdit(self.cfg["api_keys"].get("openrouter", ""))}
        self.key_inputs["openrouter"].setEchoMode(QLineEdit.EchoMode.Password)
        free_form.addRow("Ücretsiz kullanım anahtarı:", self.key_inputs["openrouter"])
        free_note = QLabel("OpenRouter anahtarınızı girin. Bu seçenek doğrulanmış ücretsiz metin modellerini kullanır.")
        free_note.setWordWrap(True)
        free_form.addRow(free_note)
        preset = QPushButton("Katılımcıları ve Planı Ücretsiz OpenRouter Modellerine Ayarla")
        preset.clicked.connect(self.apply_free_preset)
        free_form.addRow(preset)
        free_rules = QWidget()
        free_form.addRow(free_rules)
        free_form = QFormLayout(free_rules)
        free_form.setContentsMargins(0, 0, 0, 0)
        self.free_pool = QListWidget()
        self.free_pool.setMaximumHeight(100)
        for identifier in route.get("free_fallbacks", OPENROUTER_MODELS):
            self.free_pool.addItem(identifier)
        free_form.addRow("Ücretsiz yedek havuzu (sıralı):", self.free_pool)
        free_buttons = QHBoxLayout()
        add_free = QPushButton("Ücretsiz Yedek Ekle")
        add_free.clicked.connect(lambda: self.add_fallback("free"))
        remove_free = QPushButton("Seçili Yedeği Kaldır")
        remove_free.clicked.connect(lambda: self.free_pool.takeItem(self.free_pool.currentRow()))
        free_buttons.addWidget(add_free)
        free_buttons.addWidget(remove_free)
        free_form.addRow(free_buttons)
        self.free_catalog_fallback_check = QCheckBox("Tercih edilen yedeklerden sonra kütüphanedeki diğer ücretsiz modelleri de dene")
        self.free_catalog_fallback_check.setChecked(route.get("free_catalog_fallback", True))
        free_form.addRow(self.free_catalog_fallback_check)
        self.free_retry_same_check = QCheckBox("Hata veren ücretsiz modeli önce yeniden dene (kapalıysa sıradaki modele geç)")
        self.free_retry_same_check.setChecked(route.get("free_retry_same_model", False))
        free_form.addRow(self.free_retry_same_check)
        self.free_max_fallback_spin = QSpinBox()
        self.free_max_fallback_spin.setRange(0, 100)
        self.free_max_fallback_spin.setSpecialValueText("Tüm uygun ücretsiz modeller")
        self.free_max_fallback_spin.setValue(route.get("free_max_fallbacks", 0))
        free_form.addRow("Ücretsiz yedek sınırı (0 = tümü):", self.free_max_fallback_spin)
        self.free_interval_spin = QSpinBox()
        self.free_interval_spin.setRange(4, 120)
        self.free_interval_spin.setSuffix(" sn")
        self.free_interval_spin.setValue(route.get("free_interval_seconds", 6))
        free_form.addRow("Çağrı başlangıçları arası en az:", self.free_interval_spin)
        layout.addWidget(self.free_api_group)

        self.paid_api_group = QGroupBox("Ücretli API Anahtarları")
        paid_form = QFormLayout(self.paid_api_group)
        self.allow_paid_check = QCheckBox("Ücretli API çağrılarına izin ver")
        self.allow_paid_check.setChecked(bool(route.get("paid_enabled", False)))
        paid_form.addRow(self.allow_paid_check)
        self.paid_key_inputs = {}
        for prov in PROVIDER_OPTIONS:
            inp = QLineEdit(self.cfg["paid_api_keys"].get(prov, ""))
            inp.setEchoMode(QLineEdit.EchoMode.Password)
            self.paid_key_inputs[prov] = inp
            paid_form.addRow(PROVIDER_LABELS[prov] + ":", inp)
        self.paid_note = QLabel("Kullanacağınız sağlayıcının anahtarını girin, ücretli çağrılara izin verin ve ayarları kaydedin.")
        self.paid_note.setWordWrap(True)
        paid_form.addRow(self.paid_note)
        self.paid_keys_form = paid_form
        paid_rules = QWidget()
        paid_form.addRow(paid_rules)
        paid_form = QFormLayout(paid_rules)
        self.paid_rules_form = paid_form
        paid_form.setContentsMargins(0, 0, 0, 0)
        self.paid_pool = QListWidget()
        self.paid_pool.setMaximumHeight(90)
        for item in route.get("paid_fallbacks", []):
            widget_item = QListWidgetItem(f"{item['provider']} / {item['model']}")
            widget_item.setData(Qt.ItemDataRole.UserRole, item)
            self.paid_pool.addItem(widget_item)
        paid_form.addRow("Açıkça seçilmiş ücretli yedekler:", self.paid_pool)
        paid_buttons = QHBoxLayout()
        self.paid_fallback_buttons = paid_buttons
        add_paid = QPushButton("Ücretli / Diğer Yedek Ekle")
        add_paid.clicked.connect(lambda: self.add_fallback("paid"))
        remove_paid = QPushButton("Seçili Yedeği Kaldır")
        remove_paid.clicked.connect(lambda: self.paid_pool.takeItem(self.paid_pool.currentRow()))
        paid_buttons.addWidget(add_paid)
        paid_buttons.addWidget(remove_paid)
        paid_form.addRow(paid_buttons)
        self.max_fallback_spin = QSpinBox()
        self.max_fallback_spin.setRange(0, 5)
        self.max_fallback_spin.setSpecialValueText("Yedek yok")
        self.max_fallback_spin.setValue(route.get("max_fallbacks", 3))
        paid_form.addRow("Ücretli farklı yedek sınırı:", self.max_fallback_spin)
        self.paid_interval_spin = QSpinBox()
        self.paid_interval_spin.setRange(1, 120)
        self.paid_interval_spin.setValue(route.get("paid_interval_seconds", 3))
        self.paid_interval_spin.setSuffix(" sn")
        paid_form.addRow("Çağrı aralığı:", self.paid_interval_spin)
        layout.addWidget(self.paid_api_group)

        retry_group = QGroupBox("Hata ve yedek model yönetimi")
        retry_form = QFormLayout(retry_group)
        self.auto_fallback_check = QCheckBox("Hata devam ederse aynı katmandaki yedek modele geç")
        self.auto_fallback_check.setChecked(route.get("automatic_fallback", True))
        retry_form.addRow(self.auto_fallback_check)
        self.response_timeout_spin = QSpinBox()
        self.response_timeout_spin.setRange(30, 60)
        self.response_timeout_spin.setSingleStep(30)
        self.response_timeout_spin.setSuffix(" sn")
        self.response_timeout_spin.setValue(route.get("response_timeout_seconds", 60))
        retry_form.addRow("Bir model yanıtı için toplam süre sınırı:", self.response_timeout_spin)
        self.retry_count_spin = QSpinBox()
        self.retry_count_spin.setRange(0, 2)
        self.retry_count_spin.setValue(route.get("max_retries", 1))
        self.retry_count_spin.setToolTip("Ücretsiz katmanda bu sayı yalnızca 'Hata veren ücretsiz modeli önce yeniden dene' seçeneği açıksa uygulanır. Varsayılan kapalıdır; hata sonrası sıradaki modele geçilir.")
        retry_form.addRow("Aynı modelde ek deneme:", self.retry_count_spin)
        self.backoff_spin = QSpinBox()
        self.backoff_spin.setRange(10, 120)
        self.backoff_spin.setSuffix(" sn")
        self.backoff_spin.setValue(route.get("backoff_seconds", 20))
        retry_form.addRow("İlk hata sonrası bekleme:", self.backoff_spin)
        retry_note = QLabel("Ortak hız sınırında OpenRouter’ın bildirdiği bekleme süresi uygulanır. Başarısız veya gönderildikten sonra atlanan istekler günlük haktan düşebilir. Günlük kota ortak olduğu için model değişince yenilenmez.")
        retry_note.setWordWrap(True)
        retry_form.addRow(retry_note)
        routing_details = QPushButton("Gelişmiş Yönlendirme Ayarları")
        routing_details.setCheckable(True)
        layout.addWidget(routing_details)
        layout.addWidget(retry_group)
        for panel in (free_rules, paid_rules, retry_group):
            panel.hide()
            routing_details.toggled.connect(panel.setVisible)
        self.usage_mode_combo.currentIndexChanged.connect(self.on_usage_mode_changed)

        general_group = QGroupBox("Genel Ayarlar")
        general_layout = QHBoxLayout(general_group)
        general_layout.addWidget(QLabel("Tur Sayısı:"))
        self.rounds_spin = QSpinBox()
        self.rounds_spin.setRange(1, 10)
        self.rounds_spin.setValue(self.cfg.get("rounds", 2))
        self.rounds_spin.setToolTip(
            "Her turda katılımcı başına bir çağrı yapılır. Planı Hazırla seçildiğinde moderatör çağrılır."
        )
        general_layout.addWidget(self.rounds_spin)
        general_layout.addStretch()
        layout.addWidget(general_group)

        self.summary_group = QGroupBox("Başkan (Moderatör)")
        summary_form = QFormLayout(self.summary_group)
        self.summary_provider_combo = QComboBox()
        for p in PROVIDER_OPTIONS:
            self.summary_provider_combo.addItem(PROVIDER_LABELS[p], p)
        saved_summary_prov = self.cfg.get("summary_provider", "gemini")
        if saved_summary_prov in PROVIDER_OPTIONS:
            self.summary_provider_combo.setCurrentIndex(PROVIDER_OPTIONS.index(saved_summary_prov))
        self.summary_model_input = QLineEdit(self.cfg.get("summary_model", ""))
        self.summary_model_input.setPlaceholderText("Boş bırakılırsa varsayılan model kullanılır")
        self.summary_provider_combo.currentIndexChanged.connect(
            lambda: configure_model_suggestions(self.summary_model_input, self.summary_provider_combo.currentData()))
        configure_model_suggestions(self.summary_model_input, self.summary_provider_combo.currentData())
        summary_form.addRow("Sağlayıcı:", self.summary_provider_combo)
        summary_model_row = QHBoxLayout()
        summary_model_row.addWidget(self.summary_model_input)
        self.summary_pick = QPushButton("Başkan Modelini Seç")
        self.summary_pick.setToolTip("Planı Hazırla seçildiğinde nihai görevi yazacak modeli seçin.")
        self.summary_pick.clicked.connect(self.pick_summary_model)
        summary_model_row.addWidget(self.summary_pick)
        summary_form.addRow("Model:", summary_model_row)
        self.chair_shortcuts = QWidget()
        chair_shortcut_row = QHBoxLayout(self.chair_shortcuts)
        chair_shortcut_row.setContentsMargins(0, 0, 0, 0)
        for label, model in PLAN_CHAIR_SHORTCUTS:
            button = QPushButton(label)
            button.setToolTip(f"Başkan modelini {label} yapar.")
            button.clicked.connect(lambda _checked=False, model=model: self.select_chair_shortcut(model))
            chair_shortcut_row.addWidget(button)
        chair_shortcut_row.addStretch()
        summary_form.addRow("Hızlı Başkan seçimi", self.chair_shortcuts)
        summary_form.setRowVisible(self.chair_shortcuts, False)
        self.summary_hint = QLabel("Başkan, Planı Hazırla seçildiğinde nihai görevi yazar ve tartışma turlarına katılmaz.")
        self.summary_hint.setWordWrap(True)
        self.summary_hint.setObjectName("quiet")
        summary_form.addRow(self.summary_hint)
        layout.addWidget(self.summary_group)

        self.persona_group = QGroupBox("Tartışma Katılımcıları")
        persona_group_layout = QVBoxLayout(self.persona_group)
        participant_hint = QLabel("Rolü ve o rolün modelini ayrı seçin. Oklar konuşma sırasını değiştirir.")
        participant_hint.setObjectName("quiet")
        participant_hint.setWordWrap(True)
        persona_group_layout.addWidget(participant_hint)
        self.persona_layout = QVBoxLayout()
        persona_group_layout.addLayout(self.persona_layout)
        self.persona_rows = []
        for p in self.cfg.get("personas", []):
            self.add_persona_row(p)
        layout.addWidget(self.persona_group)

        btn_layout = QHBoxLayout()
        add_persona_btn = QPushButton("+ Yeni Katılımcı Ekle")
        add_persona_btn.clicked.connect(lambda: self.add_persona_row())
        info_btn = QPushButton("ℹ️ Sıralama Stratejileri (Tavsiye)")
        info_btn.setStyleSheet("color: #2b78e4; font-weight: bold;")
        info_btn.clicked.connect(self.show_sorting_info)
        btn_layout.addWidget(add_persona_btn)
        btn_layout.addWidget(info_btn)
        layout.addLayout(btn_layout)

        layout.addStretch()
        self.settings_scroll.setWidget(content_widget)
        main_layout.addWidget(self.settings_scroll, 1)
        actions = QHBoxLayout()
        actions.addStretch(1)
        save_btn = QPushButton("Ayarları Kaydet")
        save_btn.setObjectName("primary")
        save_btn.clicked.connect(lambda: self.on_save_settings())
        actions.addWidget(save_btn)
        main_layout.addLayout(actions)

        self.tabs.addTab(tab, "Ayarlar")
        for field in (*self.key_inputs.values(), *self.paid_key_inputs.values()):
            field.textChanged.connect(self.update_api_readiness)
        self.summary_provider_combo.currentIndexChanged.connect(self.update_api_readiness)
        self.allow_paid_check.toggled.connect(self.update_api_readiness)

    def update_api_readiness(self):
        if self._busy():
            return
        free = self.usage_mode_combo.currentData() == "free"
        providers = {row.provider_combo.currentData() for row in self.persona_rows}
        providers.add(self.summary_provider_combo.currentData())
        if free:
            readiness = ("Rolleri OpenRouter’a ayarlayın" if providers != {"openrouter"}
                         else "Anahtar girildi" if self.key_inputs["openrouter"].text().strip() else "Anahtar gerekli")
            label = "Ücretsiz OpenRouter"
        else:
            readiness = ("Ücret izni gerekli" if not self.allow_paid_check.isChecked()
                         else "Anahtar gerekli" if any(not self.paid_key_inputs[p].text().strip() for p in providers)
                         else "Anahtar girildi")
            label = "Ücretli OpenRouter" if self.paid_plan_only else "Ücretli / diğer API"
        self.layer_status_label.setText(f"{label} · {readiness}")

    def on_usage_mode_changed(self):
        free = self.usage_mode_combo.currentData() == "free"
        self.free_api_group.setVisible(free)
        self.paid_api_group.setVisible(not free)
        self.free_api_group.setEnabled(free)
        self.paid_api_group.setEnabled(not free)
        self.update_api_readiness()
        if hasattr(self, "model_library"):
            self.on_catalog_changed()

    def on_catalog_changed(self):
        mode = self.usage_mode_combo.currentData()
        models = self.model_library.entries()
        openrouter_ids = {e["id"] for e in models if e["provider"] == "openrouter"}
        free_ids = {e["id"] for e in models if e["provider"] == "openrouter" and e["tier"] == "free"}
        for index in range(self.free_pool.count()):
            item = self.free_pool.item(index)
            item.setHidden(bool(openrouter_ids) and item.text() not in free_ids)
        for index in range(self.paid_pool.count()):
            item = self.paid_pool.item(index)
            route = item.data(Qt.ItemDataRole.UserRole)
            item.setHidden(route["provider"] == "openrouter" and route["model"] not in openrouter_ids)
        entries = [e for e in models if (e.get("tier") == "free") == (mode == "free")]
        for combo in [self.summary_provider_combo, *(row.provider_combo for row in self.persona_rows)]:
            for index in range(combo.count()):
                item = combo.model().item(index)
                item.setEnabled((mode != "free" and not self.paid_plan_only) or combo.itemData(index) == "openrouter")
        fields = [(row.model_input, row.provider_combo.currentData()) for row in self.persona_rows]
        fields.append((self.summary_model_input, self.summary_provider_combo.currentData()))
        for field, provider in fields:
            identifiers = [e["id"] for e in entries if e["provider"] == provider]
            if self.paid_plan_only:
                identifiers = sorted(PAID_PLAN_MODELS)
            if identifiers:
                completer = QCompleter(identifiers, field)
                completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
                field.setCompleter(completer)
            else:
                field.setCompleter(None)
        if self.worker and self.worker.handoff_targets():
            self.on_round_paused(self.worker.completed_rounds + 1)

    def choose_model(self, mode=None, *, title=None):
        mode = mode or self.usage_mode_combo.currentData()
        entries = self.model_library.entries()
        if not entries:
            QMessageBox.information(self, "Model kütüphanesi", "Önce Model Kütüphanesi'nden Kataloğu Yenile düğmesine basın.")
            self.open_details_tab(self.model_library)
            return None
        if self.paid_plan_only:
            entries = [{**entry, "name": "ChatGPT (GPT-5.4 mini)"}
                       if entry["id"] == PAID_PLAN_MODERATOR else entry for entry in entries]
        picker = ModelPicker(entries, mode, self)
        if title:
            picker.setWindowTitle(title)
        return picker.selected if picker.exec() == QDialog.DialogCode.Accepted else None

    def pick_persona_model(self, row):
        entry = self.choose_model(title="Katılımcı Modelini Seç")
        if entry:
            row.provider_combo.setCurrentIndex(PROVIDER_OPTIONS.index(entry["provider"]))
            row.model_input.setText(entry["id"])

    def pick_summary_model(self):
        entry = self.choose_model(title="Başkan Modelini Seç")
        if entry:
            self.summary_provider_combo.setCurrentIndex(PROVIDER_OPTIONS.index(entry["provider"]))
            self.summary_model_input.setText(entry["id"])

    def add_fallback(self, mode):
        entry = self.choose_model(mode)
        if not entry:
            return
        if mode == "free":
            if entry["provider"] == "openrouter" and not any(self.free_pool.item(i).text() == entry["id"] for i in range(self.free_pool.count())):
                self.free_pool.addItem(entry["id"])
        else:
            value = {"provider": entry["provider"], "model": entry["id"]}
            if not any(self.paid_pool.item(i).data(Qt.ItemDataRole.UserRole) == value for i in range(self.paid_pool.count())):
                item = QListWidgetItem(f"{value['provider']} / {value['model']}")
                item.setData(Qt.ItemDataRole.UserRole, value)
                self.paid_pool.addItem(item)

    def apply_free_preset(self):
        self.usage_mode_combo.setCurrentIndex(0)
        for index, row in enumerate(self.persona_rows):
            row.provider_combo.setCurrentIndex(PROVIDER_OPTIONS.index("openrouter"))
            row.model_input.setText(OPENROUTER_MODELS[index % len(OPENROUTER_MODELS)])
        self.summary_provider_combo.setCurrentIndex(PROVIDER_OPTIONS.index("openrouter"))
        self.summary_model_input.setText(OPENROUTER_MODELS[0])

    def update_paid_plan_settings(self):
        if not self.paid_plan_only:
            return
        self.usage_mode_combo.setItemText(self.usage_mode_combo.findData("paid"), "Ücretli OpenRouter · plan kadrosu")
        self.usage_mode_combo.setEnabled(False)
        self.paid_plan_preset_btn.hide()
        self.api_mode_form.setRowVisible(self.team_preset_controls, True)
        self.summary_group.layout().setRowVisible(self.chair_shortcuts, True)
        self.model_library.note.setText("Bu modeller hem katılımcı hem başkan olarak seçilebilir.")
        for provider, field in self.paid_key_inputs.items():
            self.paid_keys_form.setRowVisible(field, provider == "openrouter")
        self.paid_note.setText("OpenRouter anahtarınızı girin. Çağrı yapmak istediğinizde ücret iznini açın ve ayarları kaydedin.")
        self.summary_provider_combo.setCurrentIndex(self.summary_provider_combo.findData("openrouter"))
        self.summary_provider_combo.setEnabled(False)
        self.summary_model_input.setReadOnly(True)
        self.summary_model_input.setToolTip(self.summary_pick.toolTip())
        for row in (self.paid_pool, self.paid_fallback_buttons, self.max_fallback_spin):
            self.paid_rules_form.setRowVisible(row, False)
        for field in (self.auto_fallback_check, self.retry_count_spin):
            field.setEnabled(False)
        account_source = self.account_panel.source
        previous = account_source.blockSignals(True)
        account_source.setCurrentIndex(account_source.findData("paid"))
        account_source.blockSignals(previous)

    def apply_paid_preset(self):
        if self._busy():
            return
        self.collect_settings()
        apply_paid_plan_preset(self.cfg)
        self.paid_plan_only = True
        self.allow_paid_check.setChecked(False)
        self.auto_fallback_check.setChecked(False)
        self.retry_count_spin.setValue(0)
        self.max_fallback_spin.setValue(0)
        self.paid_pool.clear()
        self.load_plan_roster()
        self.model_library.set_scope(PAID_PLAN_MODELS)
        self.usage_mode_combo.setCurrentIndex(self.usage_mode_combo.findData("paid"))
        self.update_paid_plan_settings()
        self.on_usage_mode_changed()
        self.update_classroom_controls()

    def load_selected_team_preset(self):
        if self._busy() or not self.paid_plan_only:
            return
        self.collect_settings()
        apply_plan_team_preset(self.cfg, self.team_preset_combo.currentData())
        self.load_plan_roster()
        self.show_discussion_options(self.cfg["discussion_options"])
        self.paid_roster_note.setText(f"{self.team_preset_combo.currentText()} ekibi yüklendi. Kalıcı yapmak için ayarları kaydedin.")
        self.paid_roster_note.show()

    def select_chair_shortcut(self, model):
        if self.paid_plan_only and not self._busy():
            self.summary_model_input.setText(model)

    def load_plan_roster(self):
        self.rounds_spin.setValue(self.cfg["rounds"])
        self.summary_model_input.setText(self.cfg["summary_model"])
        for row in self.persona_rows:
            self.persona_layout.removeWidget(row)
            row.deleteLater()
        self.persona_rows.clear()
        for persona in self.cfg["personas"]:
            self.add_persona_row(persona)

    def show_discussion_options(self, options):
        for combo, name in ((self.project_scale_combo, "scale"), (self.code_policy_combo, "code"),
                            (self.plan_detail_combo, "detail"), (self.output_limit_combo, "output_limit")):
            combo.setCurrentIndex(combo.findData(options[name]))

    def collect_settings(self):
        self.cfg["api_keys"]["openrouter"] = self.key_inputs["openrouter"].text().strip()
        self.cfg["paid_api_keys"] = {p: field.text().strip() for p, field in self.paid_key_inputs.items()}
        self.cfg["routing"] = {"mode": self.usage_mode_combo.currentData(), "paid_enabled": self.allow_paid_check.isChecked(),
            "paid_plan_only": self.paid_plan_only,
            "automatic_fallback": self.auto_fallback_check.isChecked(), "free_interval_seconds": self.free_interval_spin.value(),
            "paid_interval_seconds": self.paid_interval_spin.value(), "max_retries": self.retry_count_spin.value(),
            "backoff_seconds": self.backoff_spin.value(), "max_fallbacks": self.max_fallback_spin.value(),
            "free_catalog_fallback": self.free_catalog_fallback_check.isChecked(),
            "free_retry_same_model": self.free_retry_same_check.isChecked(),
            "free_max_fallbacks": self.free_max_fallback_spin.value(),
            "response_timeout_seconds": self.response_timeout_spin.value(),
            "free_fallbacks": [self.free_pool.item(i).text() for i in range(self.free_pool.count())],
            "paid_fallbacks": [self.paid_pool.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.paid_pool.count())]}
        self.cfg["custom_models"] = deepcopy(self.model_library.custom_models)
        self.cfg["rounds"] = self.rounds_spin.value()
        self.cfg["discussion_options"] = {"scale": self.project_scale_combo.currentData(),
                                          "code": self.code_policy_combo.currentData(),
                                          "detail": self.plan_detail_combo.currentData(),
                                          "output_limit": self.output_limit_combo.currentData()}
        self.cfg["summary_provider"] = self.summary_provider_combo.currentData()
        self.cfg["summary_model"] = self.summary_model_input.text().strip()
        self.cfg["personas"] = [row.to_dict() for row in self.persona_rows]

    def show_sorting_info(self):
        info_text = (
            "İlk sıradaki katılımcı o turda ilk görüşü verir. Örneğin önce Planlayıcı, ardından Eleştirmen konuşabilir.\n\n"
            "Başkan ayrı bir görevdir. Planı Hazırla dediğinizde tartışma kayıtlarını kullanarak uygulama görevini yazar."
        )
        QMessageBox.information(self, "Konuşma Sırası ve Başkan", info_text)

    def add_persona_row(self, persona_data=None):
        if len(self.persona_rows) >= 5:
            QMessageBox.warning(self, "Uyarı", "Maksimum 5 katılımcı ekleyebilirsiniz.")
            return
        if not persona_data:
            default_model = PAID_PLAN_PARTICIPANTS[0]["model"] if self.paid_plan_only else OPENROUTER_MODELS[0]
            persona_data = {"name": "Yeni Katılımcı", "role": "", "provider": "openrouter", "model": default_model}
        color = COLORS[len(self.persona_rows) % len(COLORS)]
        row = PersonaRow(persona_data, color, self.remove_persona_row, self.move_persona_up, self.move_persona_down)
        row.pick_model_btn.clicked.connect(lambda: self.pick_persona_model(row))
        row.provider_combo.currentIndexChanged.connect(self.update_api_readiness)
        self.persona_rows.append(row)
        self.persona_layout.addWidget(row)
        self.update_row_buttons()
        if hasattr(self, "model_library"):
            self.on_catalog_changed()
            self.update_api_readiness()

    def remove_persona_row(self, row_widget):
        if len(self.persona_rows) <= 1:
            QMessageBox.warning(self, "Uyarı", "En az 1 katılımcı olmalıdır.")
            return
        self.persona_layout.removeWidget(row_widget)
        self.persona_rows.remove(row_widget)
        row_widget.deleteLater()
        self.update_row_buttons()
        self.update_api_readiness()

    def move_persona_up(self, row_widget):
        idx = self.persona_rows.index(row_widget)
        if idx > 0:
            self.persona_rows.insert(idx - 1, self.persona_rows.pop(idx))
            self.persona_layout.insertWidget(idx - 1, row_widget)
            self.update_row_buttons()

    def move_persona_down(self, row_widget):
        idx = self.persona_rows.index(row_widget)
        if idx < len(self.persona_rows) - 1:
            self.persona_rows.insert(idx + 1, self.persona_rows.pop(idx))
            self.persona_layout.insertWidget(idx + 1, row_widget)
            self.update_row_buttons()

    def update_row_buttons(self):
        can_remove = len(self.persona_rows) > 1
        for i, row in enumerate(self.persona_rows):
            row.remove_btn.setEnabled(can_remove)
            row.up_btn.setEnabled(i > 0)
            row.down_btn.setEnabled(i < len(self.persona_rows) - 1)
            row.color = COLORS[i % len(COLORS)]
            row.name_label.setStyleSheet(f"color:{row.color}; font-weight:bold;")

    def load_history_list(self, *, offer_recovery=False):
        offer_recovery = offer_recovery or self.recovery_banner.isVisible()
        self.history_list.clear()
        self.history_views = None
        self.show_history_view()
        self.resume_history_btn.setEnabled(False)
        if not SESSIONS_DIR.exists():
            self.recovery_banner.hide()
            return
        candidates = []
        resumed_sources = set()
        dirs = sorted([d for d in SESSIONS_DIR.iterdir() if d.is_dir()], reverse=True)
        for d in dirs:
            if not (d.joinpath("transcript.json").is_file() or d.joinpath("ozet.md").is_file()):
                continue
            try:
                state = read_session_state(d)
            except (OSError, ValueError):
                state = {}
            date = str(state.get("timestamp") or "")[:16].replace("T", " ")
            topic = " ".join(str(state.get("project") or d.name).split())
            heading = " · ".join(part for part in (session_status_label(state.get("status", "legacy")), date) if part)
            item = QListWidgetItem(f"{heading}\n{topic[:78]}{'…' if len(topic) > 78 else ''}")
            item.setToolTip(topic)
            item.setData(Qt.ItemDataRole.UserRole, d.name)
            self.history_list.addItem(item)
            if offer_recovery:
                source = state.get("resumed_from")
                if isinstance(source, str) and source:
                    resumed_sources.add(source)
                if DiscussionWorker.can_resume_round(state):
                    candidates.append((str(state.get("timestamp") or d.name), d.name, topic, state))
        latest = max((item for item in candidates if item[1] not in resumed_sources), default=None, key=lambda item: item[:2])
        if latest:
            _, self.startup_resume_source, topic, state = latest
            display_topic = topic[:96].rstrip() + ("…" if len(topic) > 96 else "")
            self.recovery_label.setText(f"Yarım kalan oturum · {state['completed_rounds']}/{state['rounds']} tur tamamlandı\n{display_topic}")
            self.recovery_banner.show()
        elif offer_recovery:
            self.startup_resume_source = None
            self.recovery_banner.hide()

    def dismiss_startup_recovery(self):
        self.recovery_banner.hide()
        self.tabs.setCurrentWidget(self.boardroom_tab)
        self.project_input.setFocus()

    def on_history_select(self, current, previous):
        self.resume_history_btn.setEnabled(False)
        self.history_views = None
        self.history_state = None
        if not current:
            self.show_history_view()
            return
        session_name = current.data(Qt.ItemDataRole.UserRole)
        try:
            self.history_views, state = load_history_views(SESSIONS_DIR / session_name)
            self.history_state = state if isinstance(state, dict) and "status" in state else None
            if self.history_modes.currentIndex() != 0:
                self.history_modes.setCurrentIndex(0)
            else:
                self.show_history_view()
            self.resume_history_btn.setEnabled(not self._busy() and DiscussionWorker.can_resume_round(state))
        except Exception:
            self.history_views = None
            self.history_state = None
            self.show_history_view()
            self.history_view.setPlainText("Kayıt okunamadı. Dosyaları veya disk erişimini kontrol edin.")

    def show_history_view(self):
        views = self.history_views
        self.history_modes.setEnabled(views is not None)
        self.print_history_btn.setEnabled(views is not None)
        self.export_history_btn.setEnabled(views is not None)
        self.readable_history_btn.setEnabled(self.history_state is not None)
        index = self.history_modes.currentIndex()
        self.copy_history_task_btn.setVisible(bool(views and views.task and index == 0))
        if views is None:
            self.history_view.setPlainText("Sol listeden bir oturum seçin.")
        elif index == 2:
            self.history_view.setHtml(views.technical_html)
        else:
            self.history_view.setMarkdown(views.overview if index == 0 else views.discussion)
        self.history_view.moveCursor(QTextCursor.MoveOperation.Start)
        self.history_view.verticalScrollBar().setValue(0)

    def copy_history_task(self):
        if self.history_views and self.history_views.task:
            QApplication.clipboard().setText(self.history_views.task)
            button = self.copy_history_task_btn
            QToolTip.showText(button.mapToGlobal(button.rect().center()), "Uygulama görevi panoya kopyalandı.", button)

    def show_history_terms(self):
        QMessageBox.information(
            self, "Rapor Terimleri",
            "Öneri (D) · Kurulun değerlendirdiği çözüm veya karar adayı.\n"
            "Soru (Q) · Kullanıcının veya bir katılımcının yanıt bekleyen sorusu.\n"
            "Mesaj (M) · Tartışmadaki bir konuşma kaydı.\n"
            "Açık konu (I) · Açıklığa kavuşturulması gereken nokta.\n"
            "İtiraz (O / U) · Katılımcının (O) veya kullanıcının (U) kayda geçen itirazı.\n"
            "Ortak destek · Son tam kurul turunda tüm rollerin açık desteği kaydedilmiş ve açık itiraz kalmamış.\n"
            "Takip kaydı (META) · Öneri, oy ve yanıtları birbirine bağlayan bilgiler. Takip uyarısı, bu bağlardan "
            "birinin doğrulanamadığını gösterir. Oturumun tamamlanma durumu ayrı kaydedilir.",
        )

    def history_print_document(self):
        document = self.history_view.document().clone()
        document.setDefaultFont(QFont("Segoe UI", 10))
        # The print page is white even when Windows uses a dark palette.
        ink = QTextCharFormat()
        ink.setForeground(QColor("#17232d"))
        cursor = QTextCursor(document)
        cursor.select(QTextCursor.SelectionType.Document)
        cursor.mergeCharFormat(ink)
        document.setMetaInformation(QTextDocument.MetaInformation.DocumentTitle,
                                    self.history_modes.tabText(self.history_modes.currentIndex()))
        return document

    def history_print_layout(self):
        orientation = (QPageLayout.Orientation.Landscape if self.history_modes.currentIndex() == 2
                       else QPageLayout.Orientation.Portrait)
        return QPageLayout(QPageSize(QPageSize.PageSizeId.A4), orientation,
                           QMarginsF(15, 15, 15, 15), QPageLayout.Unit.Millimeter)

    def preview_history_print(self):
        if not self.history_views:
            return
        document = self.history_print_document()
        printer = QPrinter(QPrinter.PrinterMode.ScreenResolution)
        printer.setResolution(96)
        printer.setPageLayout(self.history_print_layout())
        printer.setDocName(document.metaInformation(QTextDocument.MetaInformation.DocumentTitle))
        preview = QPrintPreviewDialog(printer, self)
        preview.setWindowTitle("Baskı Önizleme · " + printer.docName())
        preview.paintRequested.connect(document.print)
        preview.exec()

    def save_history_pdf(self, path):
        destination = QSaveFile(path)
        if not destination.open(QIODevice.OpenModeFlag.WriteOnly):
            return False
        document = self.history_print_document()
        writer = QPdfWriter(destination)
        writer.setResolution(96)
        writer.setPageLayout(self.history_print_layout())
        writer.setTitle(document.metaInformation(QTextDocument.MetaInformation.DocumentTitle))
        document.print(writer)
        del writer
        return destination.commit()

    def on_save_history_pdf(self):
        if not self.history_views:
            return
        index = self.history_modes.currentIndex()
        name = ("ozet_ve_plan", "tartisma", "teknik_kayitlar")[index]
        path, _ = QFileDialog.getSaveFileName(self, "PDF Olarak Kaydet", f"{name}.pdf", "PDF Dosyası (*.pdf)")
        if path and not self.save_history_pdf(path if path.lower().endswith(".pdf") else path + ".pdf"):
            QMessageBox.warning(self, "PDF", "PDF kaydedilemedi. Dosya yolunu veya yazma iznini kontrol edin.")

    def on_resume_history(self):
        current = self.history_list.currentItem()
        if current:
            self.resume_saved_session(current.data(Qt.ItemDataRole.UserRole))

    def resume_saved_session(self, source):
        if not source or self._busy():
            return
        try:
            state = read_session_state(SESSIONS_DIR / source)
            if not DiscussionWorker.can_resume_round(state):
                raise ValueError("Eksik tur bulunamadı")
            self.collect_settings()
            if state["usage_mode"] != self.cfg["routing"]["mode"]:
                QMessageBox.warning(self, "Kullanım katmanı", "Devam etmek için bu kayıtta kullanılan API katmanını seçin.")
                self.open_details_tab(self.settings_tab)
                return
            personas = state["participants"]
            summary = {"provider": state.get("summary_provider", self.cfg["summary_provider"]),
                       "model": state.get("summary_model", self.cfg["summary_model"])}
            pinned_routes = [{"provider": entry["provider"], "model": entry["route_model"]}
                             for entry in state.get("role_models", {}).values()]
            if not self.check_session_routes([*personas, *pinned_routes, summary]):
                return
            options = normalize_plan_options(state.get("discussion_options"))
            worker = DiscussionWorker(state["project"], personas, state["rounds"], active_api_keys(self.cfg),
                                      queue.Queue(), summary_provider=summary["provider"], summary_model=summary["model"],
                                      routing_config=self.cfg["routing"], discussion_options=options,
                                      require_plan_approval=True)
            worker.restore_round(state, source)
            worker.session_path = new_session_dir(worker.project)
        except (OSError, ValueError, TypeError, KeyError):
            QMessageBox.warning(self, "Oturum kaydı", "Yarım oturum geçerli bir çalışma kaydı olarak açılamadı.")
            return
        self.project_input.setPlainText(worker.project)
        self.show_discussion_options(options)
        self.launch_discussion(worker)

    def on_delete_history(self):
        if self._busy():
            return
        selected_items = self.history_list.selectedItems()
        if not selected_items:
            QMessageBox.warning(self, "Uyarı", "Silmek için listeden kayıt seçmelisiniz.")
            return
        count = len(selected_items)
        reply = QMessageBox.question(
            self, "Kayıt Silme Onayı",
            f"Seçili {count} kayıt tamamen silinecek. Emin misiniz?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No
        )
        if reply == QMessageBox.StandardButton.Yes:
            for item in selected_items:
                session_name = item.data(Qt.ItemDataRole.UserRole)
                session_path = SESSIONS_DIR / session_name
                try:
                    if session_path.exists() and session_path.is_dir():
                        shutil.rmtree(session_path)
                except Exception:
                    pass
            self.load_history_list()
            self.history_view.clear()

    def on_open_session_folder(self):
        current = self.history_list.currentItem()
        folder = SESSIONS_DIR / current.data(Qt.ItemDataRole.UserRole) if current else SESSIONS_DIR
        if not folder.exists() or not QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder))):
            QMessageBox.warning(self, "Kayıt klasörü", "Klasör açılamadı. Ekrandaki kayıt yolunu kullanabilirsiniz.")

    def on_export_history_md(self):
        current = self.history_list.currentItem()
        if not current:
            return
        session_name = current.data(Qt.ItemDataRole.UserRole)
        session_path = SESSIONS_DIR / session_name
        try:
            content, _ = load_session_report(session_path)
        except Exception:
            QMessageBox.warning(self, "Kayıt", "Oturum kaydı okunamadı.")
            return
        file_path, _ = QFileDialog.getSaveFileName(
            self, "Geçmişi Kaydet",
            f"{session_name}_tam_kayit.md",
            "Markdown Dosyaları (*.md);;Tüm Dosyalar (*)"
        )
        if file_path:
            try:
                with open(file_path, "w", encoding="utf-8") as f:
                    f.write(content)
            except Exception:
                pass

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

    def _selected_history_session_and_state(self):
        current = self.history_list.currentItem()
        if not current:
            return None, None
        session_name = current.data(Qt.ItemDataRole.UserRole)
        session_path = SESSIONS_DIR / session_name
        state = load_session_state(session_path) or self.history_state
        return session_path, state

    def _open_readable_html_for(self, session_path, state):
        if not state or not session_path:
            QMessageBox.warning(self, "Okunabilir Rapor", "Bu kayıt için yapılandırılmış oturum verisi bulunamadı.")
            return
        try:
            html_path = write_readable_html(session_path, state)
        except Exception:
            QMessageBox.warning(self, "Okunabilir Rapor", "HTML raporu oluşturulamadı. Disk erişimini kontrol edin.")
            return
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(html_path))):
            QMessageBox.warning(self, "Okunabilir Rapor", "Rapor tarayıcıda açılamadı; oturum klasöründen açabilirsiniz.")

    def _save_readable_for(self, state, default_name, fmt):
        if not state:
            QMessageBox.warning(self, "Okunabilir Rapor", "Bu kayıt için yapılandırılmış oturum verisi bulunamadı.")
            return
        if fmt == "html":
            title, ext_filter = "Okunabilir Raporu Kaydet (HTML)", "HTML Dosyaları (*.html);;Tüm Dosyalar (*)"
            suggested = f"{default_name}_okunabilir.html"
            content = build_readable_html(state)
        else:
            title, ext_filter = "Okunabilir Özeti Kaydet (Markdown)", "Markdown Dosyaları (*.md);;Tüm Dosyalar (*)"
            suggested = f"{default_name}_okunabilir.md"
            content = build_readable_markdown(state)
        file_path, _ = QFileDialog.getSaveFileName(self, title, suggested, ext_filter)
        if file_path:
            try:
                Path(file_path).write_text(content, encoding="utf-8")
            except Exception:
                QMessageBox.warning(self, "Okunabilir Rapor", "Dosya kaydedilemedi.")

    def on_open_readable_html(self):
        self._open_readable_html_for(getattr(self, "session_dir", None), self._current_readable_state())

    def on_export_readable_html(self):
        name = self.session_dir.name if getattr(self, "session_dir", None) else "oturum"
        self._save_readable_for(self._current_readable_state(), name, "html")

    def on_export_readable_md(self):
        name = self.session_dir.name if getattr(self, "session_dir", None) else "oturum"
        self._save_readable_for(self._current_readable_state(), name, "md")

    def on_open_history_readable_html(self):
        session_path, state = self._selected_history_session_and_state()
        self._open_readable_html_for(session_path, state)

    def on_export_history_readable_html(self):
        session_path, state = self._selected_history_session_and_state()
        name = session_path.name if session_path else "oturum"
        self._save_readable_for(state, name, "html")

    def on_export_history_readable_md(self):
        session_path, state = self._selected_history_session_and_state()
        name = session_path.name if session_path else "oturum"
        self._save_readable_for(state, name, "md")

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
            with self.worker._lock:
                state = self.worker.snapshot()
                if file_path.lower().endswith(".json"):
                    content = json.dumps({"project": self.worker.project,
                                          "transcript": self.worker.transcript, **state}, ensure_ascii=False, indent=2)
                else:
                    content = build_summary_report(self.worker.project, self.worker.transcript,
                        self.worker.summary_text or "Nihai rapor oluşturulmadı.",
                        self.worker.summary_source or "—", session_status=self.worker.session_status, state=state)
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
        if not project:
            QMessageBox.warning(self, "Eksik bilgi", "Konu veya proje açıklaması giriniz.")
            self.project_input.setFocus()
            return
        personas = [row.to_dict() for row in self.persona_rows]
        names = [p["name"].casefold() for p in personas]
        if not personas or len(names) != len(set(names)) or "sen" in names:
            QMessageBox.warning(self, "Katılımcılar", "Katılımcı isimleri benzersiz olmalı; Sen adı ayrılmıştır.")
            return
        self.collect_settings()
        summary = {"provider": self.cfg["summary_provider"], "model": self.cfg["summary_model"]}
        if not self.check_session_routes([*personas, summary]) or not self.on_save_settings(show_message=False):
            return
        worker = DiscussionWorker(project, personas, self.rounds_spin.value(), active_api_keys(self.cfg), queue.Queue(),
                                  summary_provider=summary["provider"], summary_model=summary["model"],
                                  session_path=new_session_dir(project), routing_config=self.cfg["routing"],
                                  discussion_options=self.cfg["discussion_options"], require_plan_approval=True)
        self.launch_discussion(worker)

    def check_session_routes(self, routes):
        route = self.cfg["routing"]
        providers = {item["provider"] for item in routes}
        if route["mode"] == "paid" and not route["paid_enabled"]:
            QMessageBox.warning(self, "Ücretli katman kapalı", "API Ayarları'nda ücretli çağrı iznini etkinleştirin.")
            self.open_details_tab(self.settings_tab)
            return False
        if route["mode"] == "free" and providers != {"openrouter"}:
            QMessageBox.warning(self, "Ücretsiz katman", "Ücretsiz modda yalnızca doğrulanmış OpenRouter modelleri kullanılır. Ayarlardaki ücretsiz şablon düğmesiyle sağlayıcıları değiştirebilir veya Model Seç'i kullanabilirsiniz. Eski ayarlar kendiliğinden değiştirilmez.")
            self.open_details_tab(self.settings_tab)
            return False
        keys = active_api_keys(self.cfg)
        if self.paid_plan_only:
            chosen_models = {item["model"] for item in routes}
            if providers != {"openrouter"} or not chosen_models <= PAID_PLAN_MODELS:
                QMessageBox.warning(self, "Model seçimi", "Başkan ve katılımcı modellerini Ayarlar'daki seçim düğmelerinden seçin.")
                self.open_details_tab(self.settings_tab)
                return False
        if any(not keys.get(provider) for provider in providers):
            QMessageBox.warning(self, "API anahtarı", "Seçili katmanda kullanılan sağlayıcıların anahtarlarını girin.")
            self.open_details_tab(self.settings_tab)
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
        self.delete_history_btn.setEnabled(False)
        self.resume_history_btn.setEnabled(False)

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
        if self.worker and self.worker._stop_event.is_set():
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
        missing = worker.missing_round_roles()
        if missing and self.continue_btn.isEnabled():
            increases = []
            for persona in worker.personas:
                name = persona["name"]
                if name not in missing:
                    continue
                route = worker.role_models.get(name) or persona
                model = route.get("route_model") or route["model"]
                growth = worker.retry_output_increase(route["provider"], model,
                                                      f"Tur {worker.completed_rounds + 1} / {name}", limit)
                if growth:
                    before, after = growth
                    increases.append(f"{name} · {before:,} → {after:,} token".replace(",", "."))
            self.continue_btn.setText("Tavanı Artır ve Dene" if increases else "Eksik Yanıtları Dene")
            if increases:
                self.continue_btn.setToolTip("Yalnızca eksik roller çağrılır.\n" + "\n".join(increases))
                self.status_label.setText("Yanıt token sınırında kesildi. " + " · ".join(increases))
        provider = self.summary_provider_combo.currentData()
        model = self.summary_model_input.text().strip()
        growth = worker.retry_output_increase(provider, model, "summary", limit) if self.retry_summary_btn.isEnabled() else None
        self.retry_summary_btn.setText("Tavanı Artır ve Planı Dene" if growth else "Planı Yeniden Oluştur")
        self.retry_summary_btn.setToolTip(
            f"Plan tavanı {growth[0]:,} → {growth[1]:,} token olur.".replace(",", ".") if growth else
            "Aynı tartışma kayıtlarıyla moderatöre yeni bir plan isteği gönderir."
        )

    def available_model_handoffs(self):
        worker = self.worker
        targets = worker.handoff_targets() if worker else []
        if not targets:
            return {}
        entries = self.model_library.entries()
        if worker.routing_config["mode"] == "paid":
            routes = [*worker.personas, *worker.routing_config.get("paid_fallbacks", []),
                      {"provider": worker.summary_provider, "model": worker.summary_model}]
            known = {(entry["provider"], entry["id"]) for entry in entries}
            for route in routes:
                provider, model = route.get("provider"), route.get("model")
                if provider in PROVIDER_OPTIONS and provider != "openrouter" and model and (provider, model) not in known:
                    entries.append({"provider": provider, "id": model, "name": model, "tier": "unverified"})
                    known.add((provider, model))
        return {speaker: options for speaker in targets if (options := worker.handoff_options(speaker, entries))}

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
            worker.discussion_options["output_limit"] = self.output_limit_combo.currentData()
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
            self.worker.discussion_options["output_limit"] = self.output_limit_combo.currentData()
            self.worker.resume()
        self.update_classroom_controls()

    def on_prepare_plan(self):
        worker = self.worker
        if not worker or worker.session_status != "awaiting_plan":
            return
        if not worker.pending_user_msgs.empty():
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
        worker.discussion_options["output_limit"] = self.output_limit_combo.currentData()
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
            worker.discussion_options["output_limit"] = self.output_limit_combo.currentData()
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
        self.delete_history_btn.setEnabled(True)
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
        if self.worker.completed_rounds != self.worker.rounds or self.worker.session_status not in ("completed", "summary_failed"):
            QMessageBox.warning(self, "Eksik oturum", "Nihai rapor için tüm turlar tamamlanmış olmalı.")
            return
        self.collect_settings()
        if self.cfg["routing"]["mode"] != self.worker.routing_config["mode"]:
            QMessageBox.warning(self, "Katman değişti", "Bu oturumun özeti aynı kullanım katmanında üretilmelidir. Katman değişikliği için yeni oturum açın.")
            return
        if self.cfg["routing"]["mode"] == "paid" and not self.cfg["routing"]["paid_enabled"]:
            QMessageBox.warning(self, "Ücretli katman", "Ücretli çağrı izni kapalı.")
            return
        self.worker.api_keys = active_api_keys(self.cfg)
        self.worker.route_policy = RoutePolicy(deepcopy(self.cfg["routing"]))
        self.worker.routing_config = self.worker.route_policy.config
        self.worker.discussion_options["output_limit"] = self.output_limit_combo.currentData()
        self.status_label.setText("Özet arka planda yeniden oluşturuluyor...")
        self.worker._stop_event.clear()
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
        self.delete_history_btn.setEnabled(False)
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
