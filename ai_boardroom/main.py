import sys

from PyQt6.QtGui import QIcon
from PyQt6.QtWidgets import QApplication

from .ui.main_window import APP_ICON, MainWindow, WINDOWS_APP_ID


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
