import html

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QTextCursor
from PyQt6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFrame, QGridLayout,
    QHBoxLayout, QInputDialog, QLabel, QLineEdit, QMessageBox, QPushButton,
    QSizePolicy, QStackedWidget, QTextBrowser, QTextEdit, QVBoxLayout, QWidget,
)

from ..plan_options import CODE_POLICIES, OUTPUT_LIMITS, PLAN_DETAILS, PROJECT_SCALES, normalize_plan_options
from .activity_ui import ActivityPanel
from .model_ui import ModelPicker
from .settings_ui import COLORS, PROVIDER_LABELS

EXAMPLE_PROJECT = ("Bir sınıf için ortak kitap ödünç alma düzeni nasıl kurabiliriz? "
                   "Telefonu olmayan öğrencilerin de kullanabileceği basit bir ilk sürüm önerin.")


class BoardroomPanel(QWidget):
    start_requested = pyqtSignal()
    continue_requested = pyqtSignal()
    stop_requested = pyqtSignal()
    handoff_requested = pyqtSignal()
    export_transcript_requested = pyqtSignal()
    prepare_plan_requested = pyqtSignal()
    extra_round_requested = pyqtSignal()
    send_message_requested = pyqtSignal(bool, bool)
    output_limit_changed = pyqtSignal()
    activity_notification = pyqtSignal(str, str)
    skip_model_requested = pyqtSignal()

    def __init__(self, discussion_options, sessions_dir, parent=None):
        super().__init__(parent)
        self.worker = None
        self.transcript_round = None
        self.question_headings = {}
        self.answered_questions = set()

        layout = QVBoxLayout(self)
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
        options = normalize_plan_options(discussion_options)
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
        self.output_limit_combo.currentIndexChanged.connect(lambda _index: self.output_limit_changed.emit())
        self.setup_options.addWidget(self.output_controls, 1, 2, 1, 2)
        self.setup_options.setColumnStretch(1, 1)
        self.setup_options.setColumnStretch(3, 1)
        topic_layout.addLayout(self.setup_options)
        layout.addWidget(self.topic_panel)

        self.activity_panel = ActivityPanel()
        self.activity_panel.notification.connect(self.activity_notification.emit)
        self.activity_panel.skip_requested.connect(self.skip_model_requested.emit)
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
        self.session_location_label = QLabel(f"Kayıt kökü: {sessions_dir}")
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
        self.user_input.returnPressed.connect(lambda: self.send_message_requested.emit(False, False))
        send_btn = QPushButton("Gönder")
        send_btn.setToolTip("Mesajı sıradaki modele iletir. Soru işaretiyle biten mesajlar takip edilir.\n"
                            "Bir öneriyi güncellemek için GÜNCELLE: D1 | yeni öneri | gerekçe biçimini kullanın.")
        self.send_btn = send_btn
        send_btn.setEnabled(False)
        send_btn.clicked.connect(lambda: self.send_message_requested.emit(False, False))
        self.question_btn = QPushButton("Soru Sor")
        self.question_btn.setToolTip("Mesajı numaralı bir kullanıcı sorusu olarak kaydeder. Soru işareti yazmanız gerekmez.")
        self.question_btn.setEnabled(False)
        self.question_btn.clicked.connect(lambda: self.send_message_requested.emit(False, True))
        self.objection_btn = QPushButton("İtiraz Gönder")
        self.objection_btn.setToolTip("Mesajı takip edilecek bir itiraz olarak kaydeder ve ilgili model yanıtlarını buna bağlar.")
        self.objection_btn.setEnabled(False)
        self.objection_btn.clicked.connect(lambda: self.send_message_requested.emit(True, False))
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
        self.prepare_plan_btn.clicked.connect(self.prepare_plan_requested.emit)
        self.extra_round_btn = QPushButton("Ek Tur Aç…")
        self.extra_round_btn.setToolTip("Ek soru veya görev yazabilir ve bu turda yanıt verecek rolleri seçebilirsiniz.")
        self.extra_round_btn.clicked.connect(self.extra_round_requested.emit)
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
        self.start_btn.clicked.connect(self.start_requested.emit)
        self.continue_btn = QPushButton("Sonraki Tura Geç")
        self.continue_btn.setObjectName("primary")
        self.continue_btn.clicked.connect(self.continue_requested.emit)
        self.continue_btn.setEnabled(False)
        self.handoff_btn = QPushButton("Modeli Devret…")
        self.handoff_btn.setToolTip("Yanıtı eksik bir rol için uygun başka bir model seçmenizi sağlar.")
        self.handoff_btn.clicked.connect(self.handoff_requested.emit)
        self.handoff_btn.hide()
        self.stop_btn = QPushButton("Durdur")
        self.stop_btn.setToolTip("Oturumu durdurur ve o ana kadar alınan yanıtları kayıtta tutar.")
        self.stop_btn.clicked.connect(self.stop_requested.emit)
        self.stop_btn.setEnabled(False)
        btn_row.addWidget(self.continue_btn)
        btn_row.addWidget(self.handoff_btn)
        btn_row.addWidget(self.stop_btn)
        self.export_transcript_btn = QPushButton("Konuşmayı Dışa Aktar")
        self.export_transcript_btn.setToolTip("Bu oturumda şimdiye kadar yapılan konuşmayı dosyaya kaydeder.")
        self.export_transcript_btn.clicked.connect(self.export_transcript_requested.emit)
        btn_row.addWidget(self.export_transcript_btn)
        btn_row.addStretch(1)
        btn_row.addWidget(self.layer_status_label)
        btn_row.addWidget(self.start_btn)
        layout.addLayout(btn_row)

    def fill_example_project(self):
        current = self.project_input.toPlainText().strip()
        if current and current != EXAMPLE_PROJECT:
            answer = QMessageBox.question(self, "Örnek fikir", "Yazdığınız konunun yerine örnek fikir eklensin mi?")
            if answer != QMessageBox.StandardButton.Yes:
                return
        self.project_input.setPlainText(EXAMPLE_PROJECT)
        self.project_input.setFocus()

    def discussion_options(self):
        return {
            "scale": self.project_scale_combo.currentData(),
            "code": self.code_policy_combo.currentData(),
            "detail": self.plan_detail_combo.currentData(),
            "output_limit": self.output_limit_combo.currentData(),
        }

    def show_discussion_options(self, options):
        for combo, name in ((self.project_scale_combo, "scale"), (self.code_policy_combo, "code"),
                            (self.plan_detail_combo, "detail"), (self.output_limit_combo, "output_limit")):
            combo.setCurrentIndex(combo.findData(options[name]))

    def update_roster_preview(self, roster, rounds, moderator):
        names = " · ".join(persona["name"] for persona in roster)
        self.roster_preview.setText(f"{rounds} tur · {names}  |  Başkan · {moderator}")
        tips = []
        for persona in roster:
            if persona.get("kind") == "cli_agent":
                effort = f" ({persona.get('reasoning_effort')})" if persona.get("reasoning_effort") else ""
                tips.append(f"{persona['name']} · {persona.get('agent', '').capitalize()} CLI / {persona.get('model', '')}{effort}")
            else:
                tips.append(f"{persona['name']} · {persona.get('model', '')}")
        self.roster_preview.setToolTip("\n".join(tips))

    def set_output_controls_location(self, in_setup):
        if in_setup and self.setup_options.indexOf(self.output_controls) == -1:
            self.review_status.removeWidget(self.output_controls)
            self.setup_options.addWidget(self.output_controls, 1, 2, 1, 2)
        elif not in_setup and self.review_status.indexOf(self.output_controls) == -1:
            self.setup_options.removeWidget(self.output_controls)
            self.review_status.addWidget(self.output_controls)

    def set_composer_enabled(self, enabled):
        self.send_btn.setEnabled(enabled)
        self.question_btn.setEnabled(enabled)
        self.objection_btn.setEnabled(enabled)

    def reset_for_session(self, worker):
        self.worker = worker
        self.transcript_round = None
        self.question_headings.clear()
        self.answered_questions = {q["id"] for q in worker.snapshot()["questions"]
                                   if q["from"] == "Sen" and q["status"] == "answered"}
        self.transcript_view.clear()
        for entry in worker.transcript:
            self.append_message(entry)
        self.discussion_stack.setCurrentWidget(self.transcript_view)
        self.plan_actions.hide()
        self.plan_format_input.setText(worker.plan_format_note)
        self.session_location_label.setText(f"Bu oturumun kaydı: {worker.session_path}")
        self.activity_panel.begin()
        self.activity_panel.show()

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
                if entry.get("participant_kind") in ("cli_agent", "external") or entry.get("agent"):
                    agent_label = str(entry.get("agent") or "Ajan").capitalize()
                    kind_tag = "CLI" if entry.get("participant_kind") == "cli_agent" else "Harici"
                    effort_txt = f" ({entry['reasoning_effort']})" if entry.get("reasoning_effort") else ""
                    model_txt = (
                        f" <span style='color:#496174'>· {html.escape(agent_label)} ({kind_tag}) / "
                        f"{html.escape(entry['model'])}{html.escape(effort_txt)}</span>"
                    )
                else:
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

    def sync_answered_questions(self, state):
        answered = {q["id"] for q in state.get("questions", [])
                    if q["from"] == "Sen" and q["status"] == "answered"}
        changed = self.answered_questions ^ answered
        self.answered_questions = answered
        for question_id in changed & self.question_headings.keys():
            self.update_question_heading(question_id)

    def ask_extra_round(self, personas):
        dialog = QDialog(self)
        dialog.setWindowTitle("Ek Tur Aç")
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel("Bu turda yanıt verecek rolleri seçin."))
        roles = {}
        for persona in personas:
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
            return selected, instruction.text()
        return None

    def ask_model_handoff(self, choices, role_models, mode):
        targets = list(choices)
        if len(targets) == 1:
            speaker = targets[0]
        else:
            speaker, approved = QInputDialog.getItem(self, "Modeli Devret", "Yanıtı eksik rol:", targets, 0, False)
            if not approved:
                return None
        entries = choices[speaker]
        previous = role_models[speaker]["actual_model"]
        picker = ModelPicker(entries, mode, self)
        picker.setWindowTitle(f"Modeli Devret · {speaker}")
        picker.note.setText(f"Sabit model: {previous}. Seçtiğiniz aday bir kez denenir. Geçerli yanıt gelirse rolü devralır.")
        buttons = picker.findChild(QDialogButtonBox)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Seçilen Modeli Dene")
        if picker.exec() == QDialog.DialogCode.Accepted and picker.selected:
            return speaker, picker.selected
        return None
