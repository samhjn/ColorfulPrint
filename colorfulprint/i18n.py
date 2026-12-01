"""Application messages use English source text as translation keys."""

import json
from functools import lru_cache
from importlib.resources import files

from PySide6.QtCore import QCoreApplication, QLibraryInfo, QLocale, QSettings, Qt, QTranslator

LANGUAGES = {
    "en": "English",
    "ja": "日本語",
    "zh_CN": "简体中文",
    "zh_TW": "繁體中文",
    "es": "Español",
    "fr": "Français",
}
_messages = {}
_qt_translator = None


def saved_preference():
    value = QSettings("ColorfulPrint", "ColorfulPrint").value("ui/language", "system")
    return value if value in LANGUAGES else "system"


def save_preference(value):
    QSettings("ColorfulPrint", "ColorfulPrint").setValue("ui/language", value)


def resolve_language(preference, ui_languages):
    if preference in LANGUAGES:
        return preference
    for tag in ui_languages:
        parts = tag.lower().replace("_", "-").split("-")
        if parts[0] == "zh":
            if "hant" in parts:
                return "zh_TW"
            if "hans" in parts:
                return "zh_CN"
            return "zh_TW" if {"tw", "hk", "mo"}.intersection(parts) else "zh_CN"
        if parts[0] in LANGUAGES:
            return parts[0]
    return "en"


@lru_cache(maxsize=len(LANGUAGES))
def catalog(language):
    if language == "en":
        return {}
    resource = files("colorfulprint").joinpath("locales", f"{language}.json")
    return json.loads(resource.read_text(encoding="utf-8"))


def set_language(preference):
    global _messages, _qt_translator
    system = QLocale.system()
    language = resolve_language(preference, system.uiLanguages())
    _messages = catalog(language)
    QLocale.setDefault(system if preference == "system" else QLocale(language))
    app = QCoreApplication.instance()
    if app is not None:
        # Native pickers use the OS language. Use Qt pickers for an explicit override.
        app.setAttribute(Qt.ApplicationAttribute.AA_DontUseNativeDialogs, preference in LANGUAGES)
        if _qt_translator is not None:
            app.removeTranslator(_qt_translator)
        _qt_translator = None
        if language != "en":
            translator = QTranslator()
            directory = QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)
            if translator.load(f"qtbase_{language}", directory):
                app.installTranslator(translator)
                _qt_translator = translator


def tr_noop(source):
    """Mark an English message for translation when its widget is displayed."""
    return source


def tr(source, **values):
    message = _messages.get(source, source)
    return message.format(**values) if values else message


class Message:
    """Keep the source and arguments of text that can outlive a language change."""

    def __init__(self, source, **values):
        self.source = source
        self.values = values

    def __str__(self):
        return tr(self.source, **self.values)


def error_text(exc):
    # Retain a translatable diagnostic without keeping worker traceback frames alive.
    if len(exc.args) == 1 and isinstance(exc.args[0], Message):
        return exc.args[0]
    return str(exc)
