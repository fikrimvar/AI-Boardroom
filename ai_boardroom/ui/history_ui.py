"""Saved session history browser, readable/technical views, print preview, PDF and export."""
from pathlib import Path

from PyQt6.QtCore import QIODevice, QMarginsF, QSaveFile, Qt, QUrl, pyqtSignal
from PyQt6.QtGui import (QColor, QDesktopServices, QFont, QPageLayout, QPageSize,
                         QPdfWriter, QTextCharFormat, QTextCursor, QTextDocument)
from PyQt6.QtPrintSupport import QPrinter, QPrintPreviewDialog
from PyQt6.QtWidgets import (QAbstractItemView, QApplication, QFileDialog, QHBoxLayout,
                             QLabel, QListWidget, QListWidgetItem, QMenu, QMessageBox,
                             QPushButton, QTabBar, QTextBrowser, QToolTip, QVBoxLayout, QWidget)

from ..readable_report import (build_readable_html, build_readable_markdown,
                               load_session_state, write_readable_html)
from ..session_log import load_history_views, load_session_report
from ..session_service import can_resume_session, delete_sessions, find_recoverable_session, list_sessions


def open_readable_html_report(parent, session_path, state, *, open_url=None):
    if not state or not session_path:
        QMessageBox.warning(parent, "Okunabilir Rapor", "Bu kayıt için yapılandırılmış oturum verisi bulunamadı.")
        return
    try:
        html_path = write_readable_html(session_path, state)
    except Exception:
        QMessageBox.warning(parent, "Okunabilir Rapor", "HTML raporu oluşturulamadı. Disk erişimini kontrol edin.")
        return
    opener = open_url or QDesktopServices.openUrl
    if not opener(QUrl.fromLocalFile(str(html_path))):
        QMessageBox.warning(parent, "Okunabilir Rapor", "Rapor tarayıcıda açılamadı; oturum klasöründen açabilirsiniz.")


def save_readable_report(parent, state, default_name, fmt):
    if not state:
        QMessageBox.warning(parent, "Okunabilir Rapor", "Bu kayıt için yapılandırılmış oturum verisi bulunamadı.")
        return
    if fmt == "html":
        title, ext_filter = "Okunabilir Raporu Kaydet (HTML)", "HTML Dosyaları (*.html);;Tüm Dosyalar (*)"
        suggested = f"{default_name}_okunabilir.html"
        content = build_readable_html(state)
    else:
        title, ext_filter = "Okunabilir Özeti Kaydet (Markdown)", "Markdown Dosyaları (*.md);;Tüm Dosyalar (*)"
        suggested = f"{default_name}_okunabilir.md"
        content = build_readable_markdown(state)
    file_path, _ = QFileDialog.getSaveFileName(parent, title, suggested, ext_filter)
    if file_path:
        try:
            Path(file_path).write_text(content, encoding="utf-8")
        except Exception:
            QMessageBox.warning(parent, "Okunabilir Rapor", "Dosya kaydedilemedi.")


class HistoryPanel(QWidget):
    resume_requested = pyqtSignal(str)
    recovery_candidate_changed = pyqtSignal(object)

    def __init__(self, sessions_dir_getter, is_busy, *, open_url_getter=None, recovery_active_getter=None, parent=None):
        super().__init__(parent)
        self._sessions_dir_getter = sessions_dir_getter
        self._is_busy = is_busy
        self._open_url_getter = open_url_getter or (lambda: QDesktopServices.openUrl)
        self._recovery_active_getter = recovery_active_getter or (lambda: False)
        self.history_views = None
        self.history_state = None

        layout = QHBoxLayout(self)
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
        folder_label = QLabel(f"Kayıt klasörü: {self._sessions_dir_getter()}")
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

    def load_history_list(self, *, offer_recovery=False):
        self.history_list.clear()
        self.history_views = None
        self.show_history_view()
        self.resume_history_btn.setEnabled(False)
        sessions_dir = self._sessions_dir_getter()
        sessions = list_sessions(sessions_dir)
        if not sessions and not sessions_dir.exists():
            if offer_recovery:
                self.recovery_candidate_changed.emit(None)
            return
        for entry in sessions:
            topic = entry["topic"]
            item = QListWidgetItem(f"{entry['heading']}\n{topic[:78]}{'…' if len(topic) > 78 else ''}")
            item.setToolTip(topic)
            item.setData(Qt.ItemDataRole.UserRole, entry["name"])
            self.history_list.addItem(item)
        if offer_recovery:
            self.recovery_candidate_changed.emit(find_recoverable_session(sessions, allow_cli_agents=True))

    def on_history_select(self, current, previous):
        self.resume_history_btn.setEnabled(False)
        self.history_views = None
        self.history_state = None
        if not current:
            self.show_history_view()
            return
        session_name = current.data(Qt.ItemDataRole.UserRole)
        try:
            self.history_views, state = load_history_views(self._sessions_dir_getter() / session_name)
            self.history_state = state if isinstance(state, dict) and "status" in state else None
            if self.history_modes.currentIndex() != 0:
                self.history_modes.setCurrentIndex(0)
            else:
                self.show_history_view()
            self.resume_history_btn.setEnabled(not self._is_busy() and can_resume_session(state, allow_cli_agents=True))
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
            self.resume_requested.emit(current.data(Qt.ItemDataRole.UserRole))

    def on_delete_history(self):
        if self._is_busy():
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
            delete_sessions(self._sessions_dir_getter(), [item.data(Qt.ItemDataRole.UserRole) for item in selected_items])
            self.load_history_list(offer_recovery=bool(self._recovery_active_getter()))
            self.history_view.clear()

    def on_open_session_folder(self):
        current = self.history_list.currentItem()
        sessions_dir = self._sessions_dir_getter()
        folder = sessions_dir / current.data(Qt.ItemDataRole.UserRole) if current else sessions_dir
        if not folder.exists() or not self._open_url_getter()(QUrl.fromLocalFile(str(folder))):
            QMessageBox.warning(self, "Kayıt klasörü", "Klasör açılamadı. Ekrandaki kayıt yolunu kullanabilirsiniz.")

    def on_export_history_md(self):
        current = self.history_list.currentItem()
        if not current:
            return
        session_name = current.data(Qt.ItemDataRole.UserRole)
        session_path = self._sessions_dir_getter() / session_name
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

    def _selected_history_session_and_state(self):
        current = self.history_list.currentItem()
        if not current:
            return None, None
        session_name = current.data(Qt.ItemDataRole.UserRole)
        session_path = self._sessions_dir_getter() / session_name
        state = load_session_state(session_path) or self.history_state
        return session_path, state

    def on_open_history_readable_html(self):
        session_path, state = self._selected_history_session_and_state()
        open_readable_html_report(self, session_path, state, open_url=self._open_url_getter())

    def on_export_history_readable_html(self):
        session_path, state = self._selected_history_session_and_state()
        name = session_path.name if session_path else "oturum"
        save_readable_report(self, state, name, "html")

    def on_export_history_readable_md(self):
        session_path, state = self._selected_history_session_and_state()
        name = session_path.name if session_path else "oturum"
        save_readable_report(self, state, name, "md")
