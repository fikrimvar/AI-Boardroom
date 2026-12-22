from PyQt6.QtCore import pyqtSignal
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import (
    QApplication, QFileDialog, QHBoxLayout, QLabel, QMenu, QPushButton,
    QTextBrowser, QVBoxLayout, QWidget,
)

from .history_ui import open_readable_html_report, save_readable_report


class SummaryPanel(QWidget):
    retry_summary_requested = pyqtSignal()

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
        self.full_report_btn.setChecked(False)
        self.full_report_btn.setEnabled(bool(self.last_plan_md))
        self.copy_task_btn.setEnabled(bool(self.last_plan_md))
        self.readable_report_btn.setEnabled(True)
        self.export_btn.setEnabled(True)
        self.show_full_report(False)
        self.plan_status_label.setText(f"{completed_rounds}/{rounds} tur tamamlandı. Uygulamadan önce önerileri gözden geçirin.")

    def show_incomplete_report(self, report):
        self.last_plan_md = self.last_summary_md = report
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
