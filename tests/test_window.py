import os
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image, ImageDraw
from PySide6.QtCore import QEventLoop, QPoint, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QTabWidget

from colorfulprint.color import Recipe, load_image, render_preview
from colorfulprint.layout import Page, Paper, PhotoLayout
from colorfulprint.printdialog import PrintDialog
from colorfulprint.profiles import srgb, working_spaces
from colorfulprint.window import MainWindow


class WindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def wait_for(self, condition):
        deadline = monotonic() + 10
        while not condition() and monotonic() < deadline:
            loop = QEventLoop()
            QTimer.singleShot(15, loop.quit)
            loop.exec()
        self.assertTrue(condition())

    def test_active_proof_tracks_selection_and_export_uses_checked_rows(self):
        window = MainWindow()
        self.addCleanup(window.close)
        with TemporaryDirectory() as temp:
            folder = Path(temp).resolve()
            paths = [folder / "one.png", folder / "two.png"]
            Image.new("RGB", (160, 100), (34, 165, 200)).save(paths[0])
            p3 = working_spaces()["Display P3"]
            Image.new("RGB", (31, 19), (171, 51, 89)).save(paths[1], icc_profile=p3.data)
            window.add_paths(paths)
            self.assertFalse(window.print_btn.isEnabled())
            device = working_spaces()["AdobeCompat v2 (Adobe RGB compatible)"]
            window.use_profile("printer", folder / "output.icc", device)
            window.queue.setCurrentRow(1)
            window.sliders[1].setValue(155)
            window.queue.item(0).setCheckState(Qt.CheckState.Unchecked)
            self.wait_for(lambda: not window.reload_timer.isActive() and window.current_source is p3
                          and all(not i.icon().isNull() for i in window.items.values()))
            self.assertEqual(window.checked_paths(), paths[1:])
            self.assertTrue(window.proof_btn.isChecked())
            self.assertTrue(window.print_btn.isEnabled())
            source = load_image(paths[1], srgb())
            expected = render_preview(source, window.recipe(), srgb(), True)
            preview = window.view.canvas.items()[0].pixmap().toImage()
            self.assertEqual(preview.pixelColor(0, 0).getRgb()[:3], expected.getpixel((0, 0)))
            with patch.object(QFileDialog, "getExistingDirectory", return_value=str(folder)):
                window.start_export()
            self.assertFalse((folder / "one-proof.png").exists())
            with Image.open(folder / "two-proof.png") as saved:
                self.assertEqual(saved.size, (31, 19))
                self.assertEqual(saved.tobytes(), expected.tobytes())
                self.assertEqual(saved.info["icc_profile"], srgb().data)

    def test_print_dialog_per_photo_crop_drag_and_borderless_preflight(self):
        paper = Paper("photo", "相纸", 100, 150, (3, 4, 3, 5))
        class Printer:
            name = "Photo"
            papers, default_paper = [paper], paper.key
            default_landscape = False
            default_source, default_medium = 1, "plain"
            sources = [(1, "纸盒"), (2, "后端托盘")]
            media_types = [("plain", "普通纸"), ("glossy", "光面相纸")]
            file_port = False

            def geometry(self, settings):
                selected = settings.paper
                if settings.borderless and settings.source == 2 and settings.media_type == "glossy":
                    selected = replace(selected, margins=(0, 0, 0, 0))
                return Page.from_paper(selected, settings.landscape)

        backend = SimpleNamespace(Printer=lambda _: Printer(), queues=lambda: (["Photo"], "Photo"))
        with TemporaryDirectory() as temp, patch("colorfulprint.printdialog.backend", return_value=backend):
            folder = Path(temp)
            paths = [folder / "wide.png", folder / "tall.png"]
            image = Image.new("RGB", (240, 120), (200, 30, 20))
            ImageDraw.Draw(image).rectangle((120, 0, 239, 119), fill=(10, 81, 210))
            image.save(paths[0])
            image.transpose(Image.Transpose.ROTATE_270).save(paths[1])
            dialog = PrintDialog(None, paths, Recipe(srgb(), srgb()), srgb())
            try:
                dialog.show()
                self.wait_for(dialog.send.isEnabled)
                self.assertEqual(dialog.sheet.frame().rotation, 90)
                self.assertIn("Left 3.0", dialog.edge_info.text())
                dialog.margin.setValue(0)
                self.assertEqual(dialog.sheet.area, dialog.page.printable)
                dialog.borderless.setChecked(True)
                self.wait_for(lambda: dialog.page is not None and "hardware margins" in dialog.notice.text())
                self.assertFalse(dialog.send.isEnabled())
                dialog.source.setCurrentIndex(dialog.source.findData(2))
                dialog.medium.setCurrentIndex(dialog.medium.findData("glossy"))
                self.wait_for(dialog.send.isEnabled)
                self.assertTrue(dialog.page.borderless)
                self.assertEqual(dialog.settings().source, 2)
                dialog.findChild(QTabWidget).setCurrentIndex(1)
                dialog.mode.setCurrentIndex(2)
                dialog.rotation.setCurrentIndex(dialog.rotation.findData(0))
                dialog.zoom.setValue(200)
                dialog.anchor_x.setValue(100)
                dialog.anchor_y.setValue(0)
                frame = dialog.sheet.frame()
                self.assertEqual(frame.pixel_box, (200, 0, 240, 60))
                center = dialog.sheet.rect().center()
                actual = dialog.sheet.grab().toImage().pixelColor(center).getRgb()[:3]
                self.assertLessEqual(max(abs(a - b) for a, b in zip(actual, (10, 81, 210))), 2)
                # Dragging the print and dragging the overview are inverse gestures.
                QTest.mousePress(dialog.sheet, Qt.MouseButton.LeftButton, pos=center)
                QTest.mouseRelease(dialog.sheet, Qt.MouseButton.LeftButton, pos=center + QPoint(60, 0))
                anchor = dialog.settings().photos[0].anchor_x
                self.assertLess(anchor, 1)
                overview, _ = dialog.crop_map.boxes(dialog.sheet.frame())
                QTest.mouseClick(dialog.crop_map, Qt.MouseButton.LeftButton, pos=overview.topLeft().toPoint() + QPoint(1, 1))
                self.assertAlmostEqual(dialog.settings().photos[0].anchor_x, 0)
                actual = dialog.sheet.grab().toImage().pixelColor(center).getRgb()[:3]
                self.assertLessEqual(max(abs(a - b) for a, b in zip(actual, (200, 30, 20))), 2)
                saved = dialog.settings().photos[0]
                dialog.next_btn.click()
                self.wait_for(dialog.send.isEnabled)
                self.assertEqual(dialog.sheet.frame().rotation, 0)
                self.assertEqual(dialog.settings().photos[1], PhotoLayout())
                dialog.rotation.setCurrentIndex(dialog.rotation.findData(180))
                dialog.mode.setCurrentIndex(1)
                self.assertFalse(dialog.zoom.isEnabled())
                second = dialog.settings().photos[1]
                dialog.prev_btn.click()
                self.wait_for(dialog.send.isEnabled)
                self.assertEqual(dialog.zoom.value(), 200)
                self.assertEqual(dialog.settings().photos, (saved, second))
                dialog.apply_btn.click()
                self.assertEqual(dialog.settings().photos, (saved, saved))
                dialog.apply_btn.click()
                self.assertEqual(dialog.settings().photos, (saved, second))
                dialog.borderless.setChecked(False)
                self.wait_for(dialog.send.isEnabled)
                self.assertEqual(dialog.margin.value(), 0)
            finally:
                dialog.reject()
