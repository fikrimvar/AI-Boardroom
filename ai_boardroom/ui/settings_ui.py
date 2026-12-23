"""Settings tab, API layer controls, presets, and participant roster editor."""
from copy import deepcopy

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (QCheckBox, QComboBox, QCompleter, QDialog, QFormLayout,
                             QFrame, QGroupBox, QHBoxLayout, QLabel, QLineEdit,
                             QListWidget, QListWidgetItem, QMessageBox, QPushButton,
                             QScrollArea, QSpinBox, QVBoxLayout, QWidget)

from ..config import (OPENROUTER_MODELS, PAID_PLAN_MODERATOR, PAID_PLAN_MODELS,
                      PAID_PLAN_PARTICIPANTS, PLAN_CHAIR_SHORTCUTS, PLAN_TEAM_PRESETS,
                      apply_paid_plan_preset, apply_plan_team_preset)
from .model_ui import ModelPicker

PROVIDER_OPTIONS = ["anthropic", "openai", "gemini", "groq", "openrouter"]
AGENT_SOURCE_OPTIONS = [
    ("API Sağlayıcı", "api"),
    ("Codex (Abonelik CLI)", "codex"),
    ("Antigravity (Abonelik CLI)", "antigravity"),
]
PROVIDER_LABELS = {
    "anthropic": "Anthropic (Claude)",
    "openai": "OpenAI (GPT)",
    "gemini": "Google (Gemini)",
    "groq": "Groq (Llama vb.)",
    "openrouter": "OpenRouter (Çeşitli)",
}
COLORS = ["#205f98", "#a44623", "#147056", "#5f46a8", "#8e3267"]

PERSONA_TEMPLATES = {
    "Özel (Serbest)": {"name": "", "role": ""},
    "Mimar (Kodlama)": {"name": "Mimar", "role": "Sistem mimarı, performans ve veritabanı uzmanı. Sağlam altyapı tasarlar."},
    "Eleştirmen (Analiz)": {"name": "Eleştirmen", "role": "Kritik yaklaşım sergileyen, güvenlik açıklarını ve mantık hatalarını yakalayan uzman."},
    "Ürün-UX (Tasarım)": {"name": "Ürün-UX", "role": "Kullanıcı deneyimi, akış hızı ve işlevsellik odaklı ürün yöneticisi."},
    "Sanatçı (Görsel)": {"name": "Sanatçı", "role": "Estetik, renk teorisi ve görsel kompozisyon uzmanı. Görsel kaliteyi artırır."},
    "Müzisyen (Ses)": {"name": "Müzisyen", "role": "Ses tasarımı, ritim ve işitsel uyum konusunda uzman."},
    "Yazar (İçerik)": {"name": "Yazar", "role": "Etkili iletişim, marka dili ve metin akıcılığı konusunda uzman."},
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
        self._agent_catalogs = {}

        layout = QFormLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        self.form_layout = layout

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

        self.source_combo = QComboBox()
        for label, value in AGENT_SOURCE_OPTIONS:
            self.source_combo.addItem(label, value)
        initial_source = persona.get("agent") if persona.get("kind") == "cli_agent" else "api"
        src_idx = self.source_combo.findData(initial_source)
        self.source_combo.setCurrentIndex(src_idx if src_idx >= 0 else 0)

        self.provider_combo = QComboBox()
        for p in PROVIDER_OPTIONS:
            self.provider_combo.addItem(PROVIDER_LABELS[p], p)
        idx = PROVIDER_OPTIONS.index(persona.get("provider", "openai")) if persona.get("provider") in PROVIDER_OPTIONS else 0
        self.provider_combo.setCurrentIndex(idx)
        self.model_input = QLineEdit(persona.get("model", ""))
        self.provider_combo.currentIndexChanged.connect(
            lambda: configure_model_suggestions(self.model_input, self.provider_combo.currentData()))
        configure_model_suggestions(self.model_input, self.provider_combo.currentData())

        self.agent_model_combo = QComboBox()
        self.agent_model_combo.setEditable(True)
        if persona.get("kind") == "cli_agent" and persona.get("model"):
            self.agent_model_combo.addItem(persona["model"])
            self.agent_model_combo.setCurrentText(persona["model"])
        self.agent_effort_combo = QComboBox()
        self.agent_effort_combo.setEditable(True)
        if persona.get("kind") == "cli_agent" and persona.get("reasoning_effort"):
            self.agent_effort_combo.addItem(persona["reasoning_effort"])
            self.agent_effort_combo.setCurrentText(persona["reasoning_effort"])

        header_layout = QHBoxLayout()
        self.name_label = QLabel("● Katılımcı")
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
        layout.addRow("Yürütme kaynağı:", self.source_combo)
        layout.addRow("Sağlayıcı:", self.provider_combo)
        self.api_model_widget = QWidget()
        model_row = QHBoxLayout(self.api_model_widget)
        model_row.setContentsMargins(0, 0, 0, 0)
        model_row.addWidget(self.model_input)
        self.pick_model_btn = QPushButton("Model Seç")
        model_row.addWidget(self.pick_model_btn)
        layout.addRow("Model:", self.api_model_widget)
        layout.addRow("CLI Model:", self.agent_model_combo)
        layout.addRow("Düşünme seviyesi:", self.agent_effort_combo)

        self.source_combo.currentIndexChanged.connect(self._on_source_changed)
        self.agent_model_combo.currentTextChanged.connect(self._sync_efforts_for_model)
        self._on_source_changed()

    def set_agent_catalogs(self, catalogs):
        self._agent_catalogs = dict(catalogs or {})
        self._populate_agent_choices()

    def _populate_agent_choices(self):
        source = self.source_combo.currentData()
        if source == "api":
            return
        catalog = self._agent_catalogs.get(source) or {}
        options = catalog.get("options") or []
        if not options:
            return
        prev_model = self.agent_model_combo.currentText().strip()
        prev_effort = self.agent_effort_combo.currentText().strip()
        models = list(dict.fromkeys(opt["model"] for opt in options if opt.get("model")))
        self.agent_model_combo.blockSignals(True)
        self.agent_model_combo.clear()
        for m in models:
            self.agent_model_combo.addItem(m)
        if prev_model:
            if prev_model in models:
                self.agent_model_combo.setCurrentText(prev_model)
            else:
                self.agent_model_combo.setCurrentIndex(-1)
                self.agent_model_combo.setEditText(prev_model)
        self.agent_model_combo.blockSignals(False)
        self._sync_efforts_for_model(preferred_effort=prev_effort)

    def _sync_efforts_for_model(self, _text=None, *, preferred_effort=None):
        source = self.source_combo.currentData()
        if source == "api":
            return
        catalog = self._agent_catalogs.get(source) or {}
        options = catalog.get("options") or []
        if not options:
            return
        selected_model = self.agent_model_combo.currentText().strip()
        efforts = list(dict.fromkeys(
            opt["effort"] for opt in options
            if opt.get("effort") and (not selected_model or opt.get("model") == selected_model)
        ))
        if not efforts:
            efforts = list(dict.fromkeys(opt["effort"] for opt in options if opt.get("effort")))
        current = preferred_effort if preferred_effort is not None else self.agent_effort_combo.currentText().strip()
        self.agent_effort_combo.blockSignals(True)
        self.agent_effort_combo.clear()
        for eff in efforts:
            self.agent_effort_combo.addItem(eff)
        if current:
            if current in efforts:
                self.agent_effort_combo.setCurrentText(current)
            else:
                self.agent_effort_combo.setCurrentIndex(-1)
                self.agent_effort_combo.setEditText(current)
        self.agent_effort_combo.blockSignals(False)

    def _on_source_changed(self):
        is_cli = self.source_combo.currentData() != "api"
        self.form_layout.setRowVisible(self.provider_combo, not is_cli)
        self.form_layout.setRowVisible(self.api_model_widget, not is_cli)
        self.form_layout.setRowVisible(self.agent_model_combo, is_cli)
        self.form_layout.setRowVisible(self.agent_effort_combo, is_cli)
        if is_cli:
            self._populate_agent_choices()

    def on_template_changed(self):
        tmpl = self.template_combo.currentText()
        if tmpl in PERSONA_TEMPLATES and tmpl != "Özel (Serbest)":
            self.name_input.setText(PERSONA_TEMPLATES[tmpl]["name"])
            self.role_input.setText(PERSONA_TEMPLATES[tmpl]["role"])

    def to_dict(self):
        source = self.source_combo.currentData()
        if source != "api":
            return {
                "name": self.name_input.text().strip() or "İsimsiz",
                "role": self.role_input.text().strip(),
                "kind": "cli_agent",
                "agent": source,
                "model": self.agent_model_combo.currentText().strip(),
                "reasoning_effort": self.agent_effort_combo.currentText().strip(),
            }
        return {
            "name": self.name_input.text().strip() or "İsimsiz",
            "role": self.role_input.text().strip(),
            "provider": self.provider_combo.currentData(),
            "model": self.model_input.text().strip(),
        }


class SettingsPanel(QWidget):
    open_library_requested = pyqtSignal()
    save_requested = pyqtSignal()
    usage_mode_changed = pyqtSignal()
    readiness_changed = pyqtSignal()
    paid_plan_activated = pyqtSignal()
    discussion_options_loaded = pyqtSignal(dict)
    catalog_sync_requested = pyqtSignal()
    refresh_cli_agents_requested = pyqtSignal()

    def __init__(self, cfg, *, is_busy, catalog_entries_getter, collect_all_cb, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self._is_busy = is_busy
        self._catalog_entries_getter = catalog_entries_getter
        self._collect_all_cb = collect_all_cb
        self.paid_plan_only = bool(cfg["routing"].get("paid_plan_only"))
        self.agent_catalogs = {}

        main_layout = QVBoxLayout(self)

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
        library_button.clicked.connect(self.open_library_requested.emit)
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
        self.summary_form = summary_form

        cli_bar = QHBoxLayout()
        self.refresh_cli_btn = QPushButton("CLI Ajanlarını Yenile (Codex / Antigravity)")
        self.refresh_cli_btn.setToolTip("Yerel Codex ve Antigravity CLI oturumunu, salt okunur sınırını ve güncel model/düşünme listesini sorgular.")
        self.refresh_cli_btn.clicked.connect(self.refresh_cli_agents_requested.emit)
        self.cli_status_label = QLabel("Abonelik CLI kataloğu henüz yenilenmedi.")
        self.cli_status_label.setObjectName("quiet")
        self.cli_status_label.setWordWrap(True)
        cli_bar.addWidget(self.refresh_cli_btn)
        cli_bar.addWidget(self.cli_status_label, 1)
        summary_form.addRow("Abonelik CLI:", cli_bar)

        saved_chair = self.cfg.get("chair") if isinstance(self.cfg.get("chair"), dict) else {}
        self.summary_source_combo = QComboBox()
        for label, value in AGENT_SOURCE_OPTIONS:
            self.summary_source_combo.addItem(label, value)
        chair_source = saved_chair.get("agent") if saved_chair.get("kind") == "cli_agent" else "api"
        c_idx = self.summary_source_combo.findData(chair_source)
        self.summary_source_combo.setCurrentIndex(c_idx if c_idx >= 0 else 0)
        summary_form.addRow("Başkan kaynağı:", self.summary_source_combo)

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
        self.summary_api_model_widget = QWidget()
        summary_model_row = QHBoxLayout(self.summary_api_model_widget)
        summary_model_row.setContentsMargins(0, 0, 0, 0)
        summary_model_row.addWidget(self.summary_model_input)
        self.summary_pick = QPushButton("Başkan Modelini Seç")
        self.summary_pick.setToolTip("Planı Hazırla seçildiğinde nihai görevi yazacak modeli seçin.")
        self.summary_pick.clicked.connect(self.pick_summary_model)
        summary_model_row.addWidget(self.summary_pick)
        summary_form.addRow("Model:", self.summary_api_model_widget)

        self.summary_agent_model_combo = QComboBox()
        self.summary_agent_model_combo.setEditable(True)
        if saved_chair.get("kind") == "cli_agent" and saved_chair.get("model"):
            self.summary_agent_model_combo.addItem(saved_chair["model"])
            self.summary_agent_model_combo.setCurrentText(saved_chair["model"])
        self.summary_agent_effort_combo = QComboBox()
        self.summary_agent_effort_combo.setEditable(True)
        if saved_chair.get("kind") == "cli_agent" and saved_chair.get("reasoning_effort"):
            self.summary_agent_effort_combo.addItem(saved_chair["reasoning_effort"])
            self.summary_agent_effort_combo.setCurrentText(saved_chair["reasoning_effort"])
        summary_form.addRow("Başkan CLI Modeli:", self.summary_agent_model_combo)
        summary_form.addRow("Başkan Düşünme Seviyesi:", self.summary_agent_effort_combo)
        self.summary_source_combo.currentIndexChanged.connect(self._on_summary_source_changed)
        self.summary_agent_model_combo.currentTextChanged.connect(self._sync_summary_efforts)
        self._on_summary_source_changed()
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
        save_btn.clicked.connect(self.save_requested.emit)
        actions.addWidget(save_btn)
        main_layout.addLayout(actions)

        for field in (*self.key_inputs.values(), *self.paid_key_inputs.values()):
            field.textChanged.connect(self.readiness_changed.emit)
        self.summary_provider_combo.currentIndexChanged.connect(self.readiness_changed.emit)
        self.allow_paid_check.toggled.connect(self.readiness_changed.emit)

    def _on_summary_source_changed(self):
        is_cli = self.summary_source_combo.currentData() != "api"
        self.summary_form.setRowVisible(self.summary_provider_combo, not is_cli)
        self.summary_form.setRowVisible(self.summary_api_model_widget, not is_cli)
        self.summary_form.setRowVisible(self.summary_agent_model_combo, is_cli)
        self.summary_form.setRowVisible(self.summary_agent_effort_combo, is_cli)
        if is_cli:
            self._populate_summary_agent_choices()
        self.readiness_changed.emit()

    def _populate_summary_agent_choices(self):
        source = self.summary_source_combo.currentData()
        if source == "api":
            return
        catalog = self.agent_catalogs.get(source) or {}
        options = catalog.get("options") or []
        if not options:
            return
        prev_model = self.summary_agent_model_combo.currentText().strip()
        prev_effort = self.summary_agent_effort_combo.currentText().strip()
        models = list(dict.fromkeys(opt["model"] for opt in options if opt.get("model")))
        self.summary_agent_model_combo.blockSignals(True)
        self.summary_agent_model_combo.clear()
        for m in models:
            self.summary_agent_model_combo.addItem(m)
        if prev_model:
            if prev_model in models:
                self.summary_agent_model_combo.setCurrentText(prev_model)
            else:
                self.summary_agent_model_combo.setCurrentIndex(-1)
                self.summary_agent_model_combo.setEditText(prev_model)
        self.summary_agent_model_combo.blockSignals(False)
        self._sync_summary_efforts(preferred_effort=prev_effort)

    def _sync_summary_efforts(self, _text=None, *, preferred_effort=None):
        source = self.summary_source_combo.currentData()
        if source == "api":
            return
        catalog = self.agent_catalogs.get(source) or {}
        options = catalog.get("options") or []
        if not options:
            return
        selected_model = self.summary_agent_model_combo.currentText().strip()
        efforts = list(dict.fromkeys(
            opt["effort"] for opt in options
            if opt.get("effort") and (not selected_model or opt.get("model") == selected_model)
        ))
        if not efforts:
            efforts = list(dict.fromkeys(opt["effort"] for opt in options if opt.get("effort")))
        current = preferred_effort if preferred_effort is not None else self.summary_agent_effort_combo.currentText().strip()
        self.summary_agent_effort_combo.blockSignals(True)
        self.summary_agent_effort_combo.clear()
        for eff in efforts:
            self.summary_agent_effort_combo.addItem(eff)
        if current:
            if current in efforts:
                self.summary_agent_effort_combo.setCurrentText(current)
            else:
                self.summary_agent_effort_combo.setCurrentIndex(-1)
                self.summary_agent_effort_combo.setEditText(current)
        self.summary_agent_effort_combo.blockSignals(False)

    def set_agent_catalogs(self, catalogs):
        self.agent_catalogs = dict(catalogs or {})
        parts = []
        for agent in ("codex", "antigravity"):
            info = self.agent_catalogs.get(agent)
            if not info:
                continue
            if info.get("available") and info.get("authenticated") and info.get("readonly_supported"):
                parts.append(f"{agent.capitalize()}: hazır ({len(info.get('options') or [])} seçenek)")
            else:
                parts.append(f"{agent.capitalize()}: {info.get('error') or info.get('readonly_reason') or 'hazır değil'}")
        if parts:
            self.cli_status_label.setText(" · ".join(parts))
        self._populate_summary_agent_choices()
        for row in self.persona_rows:
            row.set_agent_catalogs(self.agent_catalogs)
        self.readiness_changed.emit()

    def chair_config(self):
        source = self.summary_source_combo.currentData()
        if source != "api":
            return {
                "kind": "cli_agent",
                "agent": source,
                "model": self.summary_agent_model_combo.currentText().strip(),
                "reasoning_effort": self.summary_agent_effort_combo.currentText().strip(),
            }
        return {
            "provider": self.summary_provider_combo.currentData(),
            "model": self.summary_model_input.text().strip(),
        }

    def openrouter_key(self, mode):
        return (self.key_inputs["openrouter"] if mode == "free" else self.paid_key_inputs["openrouter"]).text().strip()

    def readiness_text(self):
        free = self.usage_mode_combo.currentData() == "free"
        api_providers = {row.provider_combo.currentData() for row in self.persona_rows if row.source_combo.currentData() == "api"}
        cli_agents = {row.source_combo.currentData() for row in self.persona_rows if row.source_combo.currentData() != "api"}
        if self.summary_source_combo.currentData() == "api":
            api_providers.add(self.summary_provider_combo.currentData())
        else:
            cli_agents.add(self.summary_source_combo.currentData())
        if not api_providers and cli_agents:
            return f"Abonelik CLI ({', '.join(sorted(a.capitalize() for a in cli_agents))}) · API anahtarı gerekmez"
        if free:
            readiness = ("Rolleri OpenRouter’a ayarlayın" if api_providers != {"openrouter"}
                         else "Anahtar girildi" if self.key_inputs["openrouter"].text().strip() else "Anahtar gerekli")
            label = "Ücretsiz OpenRouter"
        else:
            readiness = ("Ücret izni gerekli" if not self.allow_paid_check.isChecked()
                         else "Anahtar gerekli" if any(not self.paid_key_inputs[p].text().strip() for p in api_providers)
                         else "Anahtar girildi")
            label = "Ücretli OpenRouter" if self.paid_plan_only else "Ücretli / diğer API"
        if cli_agents:
            label += " + CLI"
        return f"{label} · {readiness}"

    def on_usage_mode_changed(self):
        free = self.usage_mode_combo.currentData() == "free"
        self.free_api_group.setVisible(free)
        self.paid_api_group.setVisible(not free)
        self.free_api_group.setEnabled(free)
        self.paid_api_group.setEnabled(not free)
        self.readiness_changed.emit()
        self.usage_mode_changed.emit()

    def sync_catalog(self, models):
        mode = self.usage_mode_combo.currentData()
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

    def choose_model(self, mode=None, *, title=None):
        mode = mode or self.usage_mode_combo.currentData()
        entries = self._catalog_entries_getter()
        if not entries:
            QMessageBox.information(self, "Model kütüphanesi", "Önce Model Kütüphanesi'nden Kataloğu Yenile düğmesine basın.")
            self.open_library_requested.emit()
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
            row.source_combo.setCurrentIndex(0)
            row.provider_combo.setCurrentIndex(PROVIDER_OPTIONS.index("openrouter"))
            row.model_input.setText(OPENROUTER_MODELS[index % len(OPENROUTER_MODELS)])
        self.summary_source_combo.setCurrentIndex(0)
        self.summary_provider_combo.setCurrentIndex(PROVIDER_OPTIONS.index("openrouter"))
        self.summary_model_input.setText(OPENROUTER_MODELS[0])

    def apply_paid_plan_ui(self):
        if not self.paid_plan_only:
            return
        self.usage_mode_combo.setItemText(self.usage_mode_combo.findData("paid"), "Ücretli OpenRouter · plan kadrosu")
        self.usage_mode_combo.setEnabled(False)
        self.paid_plan_preset_btn.hide()
        self.api_mode_form.setRowVisible(self.team_preset_controls, True)
        self.summary_group.layout().setRowVisible(self.chair_shortcuts, True)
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

    def apply_paid_preset(self):
        if self._is_busy():
            return
        self._collect_all_cb()
        apply_paid_plan_preset(self.cfg)
        self.paid_plan_only = True
        self.allow_paid_check.setChecked(False)
        self.auto_fallback_check.setChecked(False)
        self.retry_count_spin.setValue(0)
        self.max_fallback_spin.setValue(0)
        self.paid_pool.clear()
        self.load_plan_roster()
        self.usage_mode_combo.setCurrentIndex(self.usage_mode_combo.findData("paid"))
        self.apply_paid_plan_ui()
        self.paid_plan_activated.emit()
        self.on_usage_mode_changed()

    def load_selected_team_preset(self):
        if self._is_busy() or not self.paid_plan_only:
            return
        self._collect_all_cb()
        apply_plan_team_preset(self.cfg, self.team_preset_combo.currentData())
        self.load_plan_roster()
        self.discussion_options_loaded.emit(dict(self.cfg["discussion_options"]))
        self.paid_roster_note.setText(f"{self.team_preset_combo.currentText()} ekibi yüklendi. Kalıcı yapmak için ayarları kaydedin.")
        self.paid_roster_note.show()

    def select_chair_shortcut(self, model):
        if self.paid_plan_only and not self._is_busy():
            self.summary_model_input.setText(model)

    def load_plan_roster(self):
        self.rounds_spin.setValue(self.cfg["rounds"])
        self.summary_source_combo.setCurrentIndex(0)
        self.summary_model_input.setText(self.cfg["summary_model"])
        for row in self.persona_rows:
            self.persona_layout.removeWidget(row)
            row.deleteLater()
        self.persona_rows.clear()
        for persona in self.cfg["personas"]:
            self.add_persona_row(persona)

    def write_to_config(self, cfg, custom_models, discussion_options):
        cfg["api_keys"]["openrouter"] = self.key_inputs["openrouter"].text().strip()
        cfg["paid_api_keys"] = {p: field.text().strip() for p, field in self.paid_key_inputs.items()}
        cfg["routing"] = {
            "mode": self.usage_mode_combo.currentData(),
            "paid_enabled": self.allow_paid_check.isChecked(),
            "paid_plan_only": self.paid_plan_only,
            "automatic_fallback": self.auto_fallback_check.isChecked(),
            "free_interval_seconds": self.free_interval_spin.value(),
            "paid_interval_seconds": self.paid_interval_spin.value(),
            "max_retries": self.retry_count_spin.value(),
            "backoff_seconds": self.backoff_spin.value(),
            "max_fallbacks": self.max_fallback_spin.value(),
            "free_catalog_fallback": self.free_catalog_fallback_check.isChecked(),
            "free_retry_same_model": self.free_retry_same_check.isChecked(),
            "free_max_fallbacks": self.free_max_fallback_spin.value(),
            "response_timeout_seconds": self.response_timeout_spin.value(),
            "free_fallbacks": [self.free_pool.item(i).text() for i in range(self.free_pool.count())],
            "paid_fallbacks": [self.paid_pool.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.paid_pool.count())],
        }
        cfg["custom_models"] = deepcopy(custom_models)
        cfg["rounds"] = self.rounds_spin.value()
        cfg["discussion_options"] = dict(discussion_options)
        cfg["summary_provider"] = self.summary_provider_combo.currentData()
        cfg["summary_model"] = self.summary_model_input.text().strip()
        chair = self.chair_config()
        if chair.get("kind") == "cli_agent":
            cfg["chair"] = chair
        else:
            cfg.pop("chair", None)
        cfg["personas"] = [row.to_dict() for row in self.persona_rows]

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
        if self.agent_catalogs:
            row.set_agent_catalogs(self.agent_catalogs)
        row.pick_model_btn.clicked.connect(lambda: self.pick_persona_model(row))
        row.provider_combo.currentIndexChanged.connect(self.readiness_changed.emit)
        row.source_combo.currentIndexChanged.connect(self.readiness_changed.emit)
        self.persona_rows.append(row)
        self.persona_layout.addWidget(row)
        self.update_row_buttons()
        self.catalog_sync_requested.emit()
        self.readiness_changed.emit()

    def remove_persona_row(self, row_widget):
        if len(self.persona_rows) <= 1:
            QMessageBox.warning(self, "Uyarı", "En az 1 katılımcı olmalıdır.")
            return
        self.persona_layout.removeWidget(row_widget)
        self.persona_rows.remove(row_widget)
        row_widget.deleteLater()
        self.update_row_buttons()
        self.readiness_changed.emit()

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
