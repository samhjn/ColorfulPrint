import sys
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication

from .i18n import saved_preference, set_language
from .widgets import STYLE
from .window import MainWindow


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("ColorfulPrint")
    app.setOrganizationName("ColorfulPrint")
    app.setStyle("Fusion")
    font = QFont()
    font.setFamilies(["Inter", app.font().family(), "sans-serif"])
    app.setFont(font)
    app.setStyleSheet(STYLE)
    set_language(saved_preference())
    window = MainWindow()
    window.show()
    window.attach_screen()
    paths = [Path(arg) for arg in app.arguments()[1:]]
    if paths:
        QTimer.singleShot(0, lambda: window.add_paths(paths))
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
