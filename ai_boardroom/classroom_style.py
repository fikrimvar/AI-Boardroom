"""Visual layout shared by the classroom views."""

CLASSROOM_STYLE = """
QWidget#workspace { background: #eef3f7; color: #142838; }
QDialog, QMessageBox { background: #f7fafc; color: #142838; }
QToolTip { background: #f7fafc; color: #142838; border: 1px solid #a8bfce; padding: 5px; }
QComboBox QAbstractItemView {
    background: #ffffff; color: #142838; border: 1px solid #a8bfce;
    selection-background-color: #b9e3dc; selection-color: #102b3d;
}
QComboBox QAbstractItemView::item { min-height: 22px; }
QComboBox QAbstractItemView::item:hover { background: #e5f2f4; color: #102b3d; }
QComboBox QAbstractItemView::item:selected { background: #b9e3dc; color: #102b3d; }
QHeaderView, QTableCornerButton::section { background: #e4edf3; }
QHeaderView::section {
    background: #e4edf3; color: #18394b; padding: 5px; border: 1px solid #cddbe5;
}
QFrame#appHeader { background: #102b3d; border-radius: 12px; }
QLabel#brand { color: #ffffff; font-size: 23px; font-weight: 700; }
QLabel#tagline { color: #bfd6e2; font-size: 13px; }
QFrame#appHeader QPushButton {
    background: #193b50; color: #ffffff; border-color: #507487;
}
QFrame#appHeader QPushButton:hover, QFrame#appHeader QPushButton:checked {
    background: #2a5368;
}
QLabel { color: #152b3b; }
QLabel#sectionTitle { font-size: 17px; font-weight: 700; }
QLabel#quiet { color: #496174; }
QLabel#rosterPreview { color: #28495e; }
QScrollArea#settingsScroll { border: 1px solid #cddbe5; border-radius: 7px; background: #f7fafc; }
QWidget#settingsViewport, QWidget#settingsContent { background: #f7fafc; }
QFrame#topicPanel, QFrame#emptyDiscussion {
    background: #ffffff; border: 1px solid #cddbe5; border-radius: 10px;
}
QFrame#emptyDiscussion QLabel { background: transparent; }
QTabWidget::pane {
    background: #f7fafc; border: 1px solid #cddbe5; border-radius: 10px;
}
QTabBar::tab {
    color: #3e596c; background: #e4edf3; margin-right: 4px;
    border: 1px solid transparent; border-radius: 7px; padding: 8px 13px;
}
QTabBar::tab:selected {
    color: #075950; background: #ffffff; border-color: #b4d6d0; font-weight: 700;
}
QTabBar::tab:hover:!selected { background: #d8e7ef; }
QTabBar::tab:focus { border-color: #08796b; }
QTextEdit, QTextBrowser, QLineEdit, QPlainTextEdit, QListWidget, QTableWidget, QComboBox, QSpinBox {
    color: #142838; background: #ffffff; border: 1px solid #c2d4df;
    border-radius: 7px; padding: 5px; selection-background-color: #b9e3dc; selection-color: #102b3d;
}
QTextEdit#topicInput { background: #f7fafc; }
QTextBrowser#readingView { font-size: 15px; }
QTextEdit:focus, QTextBrowser:focus, QLineEdit:focus, QComboBox:focus, QSpinBox:focus,
QTableWidget:focus, QListWidget:focus { border-color: #08796b; }
QLineEdit:disabled { background: #edf3f6; color: #647a8a; }
QPushButton {
    background: #ffffff; color: #18394b; border: 1px solid #a8bfce; border-radius: 7px;
    padding: 6px 10px;
}
QPushButton:hover, QPushButton:checked { background: #e5f2f4; border-color: #578997; }
QPushButton:focus { border: 2px solid #218c81; padding: 5px 9px; }
QPushButton:disabled { color: #617888; background: #edf3f6; border-color: #d4e0e8; }
QPushButton#primary {
    background: #08685e; color: #ffffff; border-color: #08685e; font-weight: 700;
    padding: 8px 14px;
}
QPushButton#primary:hover { background: #07574f; }
QPushButton#primary:focus { border-color: #81d4c4; padding: 7px 13px; }
QPushButton#primary:disabled { background: #edf3f6; color: #617888; border-color: #d4e0e8; }
QGroupBox { color: #18394b; border: 1px solid #cddbe5; border-radius: 8px; margin-top: 10px; }
QWidget#settingsContent QGroupBox { background: #ffffff; }
QWidget#settingsContent QGroupBox QLabel, QWidget#settingsContent QGroupBox QCheckBox { background: transparent; }
QFrame#personaCard { background: #f7fafc; border: 1px solid #cddbe5; border-radius: 7px; }
QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 4px; }
QCheckBox { color: #18394b; }
QCheckBox::indicator {
    width: 14px; height: 14px; border: 1px solid #7892a2; border-radius: 4px; background: #ffffff;
}
QCheckBox::indicator:checked { background: #08685e; border-color: #08685e; }
QCheckBox::indicator:focus { border-color: #238d81; }
"""
