import ast
import os
import unittest
from pathlib import Path
from string import Formatter
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PIL import Image
from PySide6.QtCore import QLocale, QSettings, Qt
from PySide6.QtWidgets import QApplication

from colorfulprint.color import Intent
from colorfulprint.i18n import LANGUAGES, catalog, resolve_language, saved_preference, set_language, tr
from colorfulprint.layout import PhotoLayout
from colorfulprint.profiles import ColorError, read_profile, srgb
from colorfulprint.window import MainWindow


class LanguageTests(unittest.TestCase):
    def test_system_language_order_and_chinese_scripts(self):
        for tags, expected in [
            (["de-DE", "fr-CA", "es"], "fr"), (["es-MX"], "es"),
            (["zh-Hant-CN"], "zh_TW"), (["zh-Hans-TW"], "zh_CN"),
            (["zh_HK"], "zh_TW"), (["zh-MO"], "zh_TW"), (["zh-TW"], "zh_TW"),
            (["zh-SG"], "zh_CN"), (["zh"], "zh_CN"), (["ja-JP"], "ja"),
            (["de-DE"], "en"), ([], "en"),
        ]:
            with self.subTest(tags=tags):
                self.assertEqual(resolve_language("system", tags), expected)
        self.assertEqual(resolve_language("ja", ["es-MX"]), "ja")
        self.assertEqual(resolve_language("obsolete", ["fr-FR"]), "fr")

    def test_catalogs_cover_source_messages_and_preserve_format_fields(self):
        directory = Path(__file__).resolve().parents[1] / "colorfulprint"
        sources = set()
        # TextBindings retains these keys until a language is selected or changed.
        binding_args = {"label": 0, "button": 0, "bind": 1, "item": 1}
        for path in directory.rglob("*.py"):
            for call in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if not isinstance(call, ast.Call):
                    continue
                func = call.func
                if isinstance(func, ast.Name) and func.id in {"tr", "tr_noop", "Message"}:
                    arg = call.args[0]
                elif (isinstance(func, ast.Attribute) and func.attr in binding_args
                      and ast.unparse(func.value) in {"texts", "self.texts"}):
                    arg = call.args[binding_args[func.attr]]
                else:
                    continue
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                    self.assertNotRegex(arg.value, r"[\u3400-\u9fff]", f"{path.name}:{call.lineno}")
                    sources.add(arg.value)

        formatter = Formatter()

        def fields(message):
            return sorted((name, spec, conversion) for _, name, spec, conversion in formatter.parse(message)
                          if name is not None)

        for language in LANGUAGES.keys() - {"en"}:
            messages = catalog(language)
            with self.subTest(language=language):
                self.assertEqual(sources, set(messages))
                for source, translated in messages.items():
                    self.assertTrue(translated.strip(), source)
                    self.assertEqual(fields(source), fields(translated), source)

    def test_english_is_the_source_and_fallback(self):
        self.assertEqual(catalog("en"), {})
        message = "Missing profile for {printer}"
        with patch("colorfulprint.i18n._messages", catalog("ja")):
            self.assertNotIn(message, catalog("ja"))
            self.assertEqual(tr(message, printer="Studio"), "Missing profile for Studio")

    def test_explicit_fallback_language_uses_translated_qt_dialogs(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        app = QApplication.instance() or QApplication([])
        attribute = Qt.ApplicationAttribute.AA_DontUseNativeDialogs
        self.addCleanup(app.setAttribute, attribute, app.testAttribute(attribute))
        self.addCleanup(QLocale.setDefault, QLocale())
        self.addCleanup(set_language, "en")
        german = QLocale("de_DE")
        with patch("colorfulprint.i18n.QLocale", wraps=QLocale) as locales:
            locales.system.return_value = german
            set_language("en")
            self.assertTrue(app.testAttribute(attribute))
            set_language("system")
            self.assertFalse(app.testAttribute(attribute))

    def test_switch_language_in_place_and_restore_preference(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        app = QApplication.instance() or QApplication([])
        previous_locale = QLocale()
        self.addCleanup(QLocale.setDefault, previous_locale)
        self.addCleanup(set_language, "en")
        with TemporaryDirectory() as tmp:
            settings = QSettings(str(Path(tmp) / "test.ini"), QSettings.Format.IniFormat)
            with patch("colorfulprint.i18n.QSettings", return_value=settings):
                set_language("en")
                window = MainWindow()
                try:
                    path = Path(tmp) / "photo.png"
                    Image.new("RGB", (8, 8)).save(path)
                    window.add_paths([path])
                    window.use_profile("printer", Path(tmp) / "paper.icc", srgb())
                    window.intent.setCurrentIndex(window.intent.findData(int(Intent.SATURATION)))
                    window.photo_layouts[path.resolve()] = PhotoLayout(rotation=90)
                    for language, button in [
                        ("es", "Imprimir…"), ("ja", "印刷…"), ("zh_TW", "列印…"),
                        ("fr", "Imprimer…"), ("zh_CN", "打印…"), ("en", "Print…"),
                    ]:
                        with self.subTest(language=language):
                            window.language.setCurrentIndex(window.language.findData(language))
                            self.assertEqual(saved_preference(), language)
                            self.assertEqual(window.print_btn.text(), button)
                            self.assertEqual(window.counter.text(),
                                             tr("Images: {total}  ·  Selected: {count}", total=1, count=1))
                            self.assertEqual(window.checked_paths(), [path.resolve()])
                            self.assertEqual(window.photo_layouts[path.resolve()].rotation, 90)
                            self.assertEqual(window.recipe().intent, Intent.SATURATION)
                            self.assertIs(window.recipe().output(), srgb())
                            with self.assertRaises(ColorError) as caught:
                                read_profile(b"")
                            self.assertEqual(str(caught.exception), tr("Invalid ICC profile header."))
                    window.language.setCurrentIndex(window.language.findData("system"))
                    self.assertEqual(saved_preference(), "system")
                    app.processEvents()
                finally:
                    window.close()
