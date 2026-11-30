import sys
from pathlib import Path

from PySide6.QtCore import QLibraryInfo, QLocale, QTimer, QTranslator
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication

from .widgets import STYLE
from .window import MainWindow


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("ColorfulPrint")
    app.setOrganizationName("ColorfulPrint")
    app.setStyle("Fusion")
    font = QFont()
    font.setFamilies(["Inter", "Microsoft YaHei UI", "PingFang SC", "sans-serif"])
    app.setFont(font)
    app.setStyleSheet(STYLE)
    translator = QTranslator(app)
    if translator.load(QLocale("zh_CN"), "qtbase", "_", QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)):
        app.installTranslator(translator)
    window = MainWindow()
    window.show()
    window.attach_screen()
    paths = [Path(arg) for arg in app.arguments()[1:]]
    if paths:
        QTimer.singleShot(0, lambda: window.add_paths(paths))
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
