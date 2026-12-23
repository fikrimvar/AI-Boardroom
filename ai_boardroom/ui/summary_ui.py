from pathlib import Path

from PyQt6.QtCore import pyqtSignal
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
    QFormLayout, QFrame, QHBoxLayout, QLabel, QLineEdit, QMenu, QPushButton,
    QTextBrowser, QVBoxLayout, QWidget,
)

from .history_ui import open_readable_html_report, save_readable_report


class CodingHandoffDialog(QDialog):
    """Explicit user-confirmation dialog for handing off a completed plan to a coding CLI agent."""

    def __init__(self, handoff_payload, agent_catalogs=None, default_workspace="", parent=None):
        super().__init__(parent)
        self.setWindowTitle("Planı Kodlama Ajanına Devret — Açık Onay")
        self.resize(620, 340)
        self._catalogs = dict(agent_catalogs or {})

        layout = QVBoxLayout(self)
        warning = QLabel(
            "Bu işlem, onayladığınız nihai uygulama planını seçilen kodlama ajanına tek seferlik olarak devreder. "
            "Açık onay vermeden hiçbir kodlama veya dosya değişikliği başlatılmaz."
        )
        warning.setWordWrap(True)
        layout.addWidget(warning)

        form = QFormLayout()
        digest = str(handoff_payload.get("plan_digest") or "")[:16]
        version = handoff_payload.get("plan_version", 1)
        form.addRow("Plan sürümü / özeti:", QLabel(f"v{version} · {digest}…"))

        self.agent_combo = QComboBox()
        self.agent_combo.addItem("Codex CLI", "codex")
        self.agent_combo.addItem("Antigravity CLI", "antigravity")
        self.agent_combo.currentIndexChanged.connect(self._sync_agent_options)
        form.addRow("Kodlama ajanı:", self.agent_combo)

        self.model_combo = QComboBox()
        self.model_combo.setEditable(True)
        form.addRow("Model:", self.model_combo)

        self.effort_combo = QComboBox()
        self.effort_combo.setEditable(True)
        form.addRow("Düşünme seviyesi:", self.effort_combo)

        ws_row = QHBoxLayout()
        self.workspace_input = QLineEdit(str(default_workspace or Path.cwd()))
        browse_btn = QPushButton("Klasör Seç…")
        browse_btn.clicked.connect(self._browse_workspace)
        ws_row.addWidget(self.workspace_input, 1)
        ws_row.addWidget(browse_btn)
        form.addRow("Hedef çalışma klasörü:", ws_row)
        layout.addLayout(form)

        self.confirm_check = QCheckBox(
            "Bu plan sürümünün seçilen kodlama ajanına devredilmesini ve hedef klasörde kodlama başlatılmasını açıkça onaylıyorum."
        )
        self.confirm_check.toggled.connect(self._update_accept_enabled)
        layout.addWidget(self.confirm_check)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.ok_btn = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.ok_btn.setText("Onayla ve Devret")
        self.ok_btn.setEnabled(False)
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Vazgeç")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self.workspace_input.textChanged.connect(self._update_accept_enabled)
        self.model_combo.currentTextChanged.connect(self._update_accept_enabled)
        self.effort_combo.currentTextChanged.connect(self._update_accept_enabled)
        self._sync_agent_options()

    def _browse_workspace(self):
        chosen = QFileDialog.getExistingDirectory(self, "Hedef Çalışma Klasörü", self.workspace_input.text())
        if chosen:
            self.workspace_input.setText(chosen)

    def _sync_agent_options(self):
        agent = self.agent_combo.currentData()
        catalog = self._catalogs.get(agent) or {}
        options = catalog.get("options") or []
        models = list(dict.fromkeys(opt["model"] for opt in options if opt.get("model")))
        efforts = list(dict.fromkeys(opt["effort"] for opt in options if opt.get("effort")))
        self.model_combo.blockSignals(True)
        self.effort_combo.blockSignals(True)
        self.model_combo.clear()
        self.effort_combo.clear()
        for model in models:
            self.model_combo.addItem(model)
        for effort in efforts or ["medium", "high"]:
            self.effort_combo.addItem(effort)
        self.model_combo.blockSignals(False)
        self.effort_combo.blockSignals(False)
        self._update_accept_enabled()

    def _update_accept_enabled(self):
        ready = (
            self.confirm_check.isChecked()
            and bool(self.workspace_input.text().strip())
            and bool(self.model_combo.currentText().strip())
            and bool(self.effort_combo.currentText().strip())
        )
        self.ok_btn.setEnabled(ready)

    def selection(self):
        return {
            "agent": self.agent_combo.currentData(),
            "model": self.model_combo.currentText().strip(),
            "reasoning_effort": self.effort_combo.currentText().strip(),
            "workspace_path": self.workspace_input.text().strip(),
            "confirmed_by_user": self.confirm_check.isChecked(),
        }


class SummaryPanel(QWidget):
    retry_summary_requested = pyqtSignal()
    save_plan_requested = pyqtSignal()
    revise_plan_requested = pyqtSignal()
    handoff_to_agent_requested = pyqtSignal()

    def __init__(self, readable_state_getter, open_url_getter=None, parent=None):
        super().__init__(parent)
        self._readable_state_getter = readable_state_getter
        self._open_url_getter = open_url_getter or (lambda: QDesktopServices.openUrl)
        self.last_summary_md = ""
        self.last_plan_md = ""

        layout = QVBoxLayout(self)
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

        # Post-plan 3-option decision bar (Save / Revise / Hand off to chosen coding agent)
        self.plan_decision_frame = QFrame()
        decision_row = QHBoxLayout(self.plan_decision_frame)
        decision_row.setContentsMargins(0, 2, 0, 2)
        self.save_plan_btn = QPushButton("Planı Kaydet")
        self.save_plan_btn.setToolTip("Onaylanan uygulama planını Markdown veya JSON dosyasına kaydeder.")
        self.save_plan_btn.setEnabled(False)
        self.save_plan_btn.clicked.connect(self.save_plan_requested.emit)
        self.revise_plan_btn = QPushButton("Planı Revize Et")
        self.revise_plan_btn.setToolTip("Önceki planı koruyarak revizyon notunuzla yeni değerlendirme veya plan sürümü açar.")
        self.revise_plan_btn.setEnabled(False)
        self.revise_plan_btn.clicked.connect(self.revise_plan_requested.emit)
        self.handoff_agent_btn = QPushButton("Kodlama Ajanına Devret…")
        self.handoff_agent_btn.setObjectName("primary")
        self.handoff_agent_btn.setToolTip("Açık onayınızla planı seçtiğiniz kodlama ajanına (Codex veya Antigravity) devreder.")
        self.handoff_agent_btn.setEnabled(False)
        self.handoff_agent_btn.clicked.connect(self.handoff_to_agent_requested.emit)
        decision_row.addWidget(self.save_plan_btn)
        decision_row.addWidget(self.revise_plan_btn)
        decision_row.addWidget(self.handoff_agent_btn)
        decision_row.addStretch(1)
        self.plan_decision_frame.hide()
        layout.addWidget(self.plan_decision_frame)

        btn_row = QHBoxLayout()
        self.retry_summary_btn = QPushButton("Planı Yeniden Oluştur")
        self.retry_summary_btn.setToolTip("Aynı tartışma kayıtlarıyla moderatöre yeni bir plan isteği gönderir.")
        self.retry_summary_btn.setEnabled(False)
        self.retry_summary_btn.clicked.connect(self.retry_summary_requested.emit)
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

    def reset_for_session(self):
        self.last_summary_md = ""
        self.last_plan_md = ""
        self.plan_review_label.hide()
        self.plan_decision_frame.hide()
        self.save_plan_btn.setEnabled(False)
        self.revise_plan_btn.setEnabled(False)
        self.handoff_agent_btn.setEnabled(False)
        self.full_report_btn.setChecked(False)
        self.full_report_btn.setEnabled(False)
        self.copy_task_btn.setEnabled(False)
        self.readable_report_btn.setEnabled(False)
        self.export_btn.setEnabled(False)
        self.retry_summary_btn.setEnabled(False)
        self.summary_view.clear()
        self.plan_status_label.setText("Katılımcılar görüşlerini paylaşıyor. Turlar tamamlandığında planı isteyebilirsiniz.")

    def show_full_report(self, full):
        self.summary_view.setMarkdown(self.last_summary_md if full or not self.last_plan_md else self.last_plan_md)
        self.full_report_btn.setText("Plana Dön" if full else "Tam Raporu Göster")

    def show_completed_report(self, full_report, plan_md, has_review, completed_rounds, rounds):
        self.last_summary_md = full_report
        self.last_plan_md = plan_md
        self.plan_review_label.setVisible(bool(has_review))
        has_plan = bool(self.last_plan_md)
        self.plan_decision_frame.setVisible(has_plan)
        self.save_plan_btn.setEnabled(has_plan)
        self.revise_plan_btn.setEnabled(has_plan)
        self.handoff_agent_btn.setEnabled(has_plan)
        self.full_report_btn.setChecked(False)
        self.full_report_btn.setEnabled(has_plan)
        self.copy_task_btn.setEnabled(has_plan)
        self.readable_report_btn.setEnabled(True)
        self.export_btn.setEnabled(True)
        self.show_full_report(False)
        self.plan_status_label.setText(f"{completed_rounds}/{rounds} tur tamamlandı. Planı kaydedebilir, revize edebilir veya kodlama ajanına devredebilirsiniz.")

    def show_incomplete_report(self, report):
        self.last_plan_md = self.last_summary_md = report
        self.plan_decision_frame.hide()
        self.save_plan_btn.setEnabled(False)
        self.revise_plan_btn.setEnabled(False)
        self.handoff_agent_btn.setEnabled(False)
        self.summary_view.setMarkdown(report)
        self.readable_report_btn.setEnabled(True)
        self.export_btn.setEnabled(True)

    def update_retry_label(self, growth):
        self.retry_summary_btn.setText("Tavanı Artır ve Planı Dene" if growth else "Planı Yeniden Oluştur")
        self.retry_summary_btn.setToolTip(
            f"Plan tavanı {growth[0]:,} → {growth[1]:,} token olur.".replace(",", ".") if growth else
            "Aynı tartışma kayıtlarıyla moderatöre yeni bir plan isteği gönderir."
        )

    def on_copy_task(self):
        if self.copy_task_btn.isEnabled() and self.last_plan_md:
            QApplication.clipboard().setText(self.last_plan_md)
            self.plan_status_label.setText("Uygulama görevi panoya kopyalandı.")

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

    def on_open_readable_html(self):
        session_dir, state = self._readable_state_getter()
        open_readable_html_report(self, session_dir, state, open_url=self._open_url_getter())

    def on_export_readable_html(self):
        session_dir, state = self._readable_state_getter()
        name = session_dir.name if session_dir else "oturum"
        save_readable_report(self, state, name, "html")

    def on_export_readable_md(self):
        session_dir, state = self._readable_state_getter()
        name = session_dir.name if session_dir else "oturum"
        save_readable_report(self, state, name, "md")
