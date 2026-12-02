import os
import sys
import unittest
from contextlib import nullcontext
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import pypdfium2 as pdfium
from PIL import Image, ImageDraw
from pypdf import PdfReader
from PySide6.QtWidgets import QApplication

from colorfulprint.color import Recipe, load_image, render_device
from colorfulprint.jobs import print_batch
from colorfulprint.layout import Page, Paper, PhotoLayout, PrintSettings
from colorfulprint.printers import macos
from colorfulprint.profiles import srgb, working_spaces


class PrintBackendTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def test_cups_spool_contains_lossless_device_pixels_and_one_page_per_image(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            colors = [(8, 120, 210), (193, 45, 119)]
            rasters = []
            for i, rgb in enumerate(colors):
                path = root / f"{i}.bmp"
                Image.new("RGB", (42, 28), rgb).save(path)
                rasters.append(path)
            settings = PrintSettings(Paper("iso_a4_210x297mm", "A4", 210, 297),
                                     landscape=True, copies=2, media_type="Glossy", source="Rear")
            options = "MediaType/Media: Plain *Glossy\nInputSlot/Source: *Auto Rear"
            with patch.object(macos, "_media", return_value=([settings.paper], settings.paper.key, {})), \
                 patch.object(macos, "_command", side_effect=[options, "queue-42"]) as command:
                printer = macos.Printer("photo")
                self.assertEqual(printer.media_types, [("Plain", "Plain"), ("Glossy", "Glossy")])
                receipt = printer.submit(rasters, settings, lambda *args: None)
                self.assertEqual(receipt, "queue-42")
            args = command.call_args.args
            self.assertIn("AP_ColorMatchingMode=AP_ApplicationColorMatching", args)
            self.assertIn("media=iso_a4_210x297mm", args)
            self.assertIn("MediaType=Glossy", args)
            self.assertIn("InputSlot=Rear", args)
            self.assertIn("orientation-requested=3", args)
            self.assertEqual(args[args.index("-n") + 1], "2")
            reader = PdfReader(args[-1])
            self.assertEqual(len(reader.pages), 2)
            for page, rgb in zip(reader.pages, colors):
                self.assertLess(page.mediabox.width, page.mediabox.height)
                xobjects = page["/Resources"]["/XObject"].get_object()
                ximage = next(ref.get_object() for ref in xobjects.values() if ref.get_object()["/Subtype"] == "/Image")
                self.assertEqual(ximage["/ColorSpace"], "/DeviceRGB")
                self.assertEqual(ximage["/Filter"], "/FlateDecode")
                self.assertEqual(ximage.get_data(), bytes(rgb) * (42 * 28))

    def make_photos(self, root):
        image = Image.new("RGB", (120, 60), "white")
        draw = ImageDraw.Draw(image)
        self.quads = ((220, 32, 45), (35, 181, 65), (24, 60, 197), (228, 197, 30))
        for xy, color in zip(((0, 0, 59, 29), (60, 0, 119, 29), (0, 30, 59, 59), (60, 30, 119, 59)), self.quads):
            draw.rectangle(xy, fill=color)
        first, second = root / "exif.png", root / "landscape.png"
        exif = Image.Exif()
        exif[274] = 6
        image.save(first, exif=exif)
        image.save(second)
        return [first, second]

    def assert_quadrants(self, pdf, page_no, colors):
        page = pdf[page_no]
        bitmap = page.render()
        try:
            image = bitmap.to_pil().convert("RGB")
            for (x, y), rgb in zip(((.25, .25), (.75, .25), (.25, .75), (.75, .75)), colors):
                pixel = image.getpixel((int(image.width * x), int(image.height * y)))
                self.assertLessEqual(max(abs(a - b) for a, b in zip(pixel, rgb)), 6, (page_no, x, y, pixel, rgb))
        finally:
            bitmap.close()
            page.close()

    def test_cups_borderless_tray_crop_and_physical_feed_orientation(self):
        regular = macos.CupsPaper("4x8", "4×8", 100, 200, (2, 3, 4, 5))
        full = macos.CupsPaper("4x8.photo", "4×8", 100, 200, source="rear", medium="photographic-glossy")
        caps = ([regular, full], regular.key, {"media-source": ["main", "rear"], "media-type": ["photographic-glossy"]})
        layouts = (PhotoLayout(), PhotoLayout(True, 0, 2, 1, 0))
        settings = PrintSettings(regular, landscape=True, fill=True, source="rear", media_type="photographic-glossy",
                                 borderless=True, photos=layouts)
        with TemporaryDirectory() as temp, patch.object(macos, "_media", return_value=caps), \
             patch.object(macos, "_command", side_effect=["", "queue-42"]) as command:
            printer = macos.Printer("photo")
            self.assertTrue(printer.geometry(settings).borderless)
            paths = self.make_photos(Path(temp))
            # Copy the staged PDF before print_batch cleans up its job directory.
            pdf = Path(temp) / "job.pdf"
            def lp(*args):
                pdf.write_bytes(Path(args[-1]).read_bytes())
                return "queue-42"
            command.side_effect = lp
            print_batch(paths, Recipe(srgb(), srgb()), printer, settings, lambda *args: None)
            collection = next(arg for arg in command.call_args.args if arg.startswith("media-col="))
            for member in ("x-dimension=10000", "y-dimension=20000", "media-source=rear",
                           "media-type=photographic-glossy", "media-bottom-margin=0", "media-top-margin=0",
                           "media-left-margin=0", "media-right-margin=0"):
                self.assertIn(member, collection)
            a, b, c, d = self.quads
            with pdfium.PdfDocument(str(pdf)) as doc:
                # EXIF + auto rotates twice clockwise in the logical view, then
                # the fixed landscape mount rotates counterclockwise onto the sheet.
                self.assert_quadrants(doc, 0, (c, a, d, b))
                self.assert_quadrants(doc, 1, (b, b, b, b))
            before = command.call_count
            with self.assertRaisesRegex(ValueError, "hardware margins"):
                printer.submit(paths, replace(settings, source="main"), lambda *args: None)
            self.assertEqual(command.call_count, before)

    @unittest.skipUnless(sys.platform == "win32", "Windows GDI")
    def test_windows_borderless_conflict_preserves_quality_and_stops_before_startdoc(self):
        from colorfulprint.printers import windows
        from colorfulprint.printers.winmode import DevMode

        paper = Paper("photo", "Photo", 100, 150, (3, 4, 3, 5))
        settings = PrintSettings(paper, borderless=True)
        metrics = (Page.from_paper(paper, False), 24, 24)
        printer = windows.Printer.__new__(windows.Printer)
        printer.name = "Photo"
        mode = DevMode()
        mode.PrintQuality = -4
        base = bytes(mode)
        mode.PrintQuality = -3
        with patch.object(windows, "_device_context", return_value=nullcontext(1)), \
             patch.object(printer, "_metrics", return_value=metrics), \
             patch.object(windows, "request_borderless", return_value=bytes(mode)), \
             patch.object(windows, "driver_mode", return_value=bytes(mode)):
            self.assertEqual(printer._borderless_mode(None, settings, base), base)
        with patch.object(printer, "_dc", return_value=nullcontext(1)), \
             patch.object(printer, "_metrics", return_value=metrics), patch.object(windows, "start_doc") as start:
            with self.assertRaisesRegex(ValueError, "hardware margins"):
                printer.submit([Path("unused.bmp")], settings, lambda *args: None)
            start.assert_not_called()

    @unittest.skipUnless(sys.platform == "win32", "Windows GDI")
    def test_windows_per_photo_crop_survives_collated_copies(self):
        from colorfulprint.printers import windows

        name = "Microsoft Print to PDF"
        if name not in windows.queues()[0]:
            self.skipTest("Microsoft Print to PDF is not installed")
        printer = windows.Printer(name)
        paper = next(p for p in printer.papers if p.key == printer.default_paper)
        layouts = (PhotoLayout(), PhotoLayout(True, 0, 3, 1, 0))
        settings = PrintSettings(paper, landscape=True, fill=True, borderless=True, copies=2, photos=layouts)
        with TemporaryDirectory() as temp:
            paths = self.make_photos(Path(temp))
            output = Path(temp) / "output.pdf"
            print_batch(paths, Recipe(srgb(), srgb()), printer, settings, lambda *args: None, output)
            a, b, c, d = self.quads
            with pdfium.PdfDocument(str(output)) as doc:
                self.assertEqual(len(doc), 4)
                for i in (0, 2):
                    self.assert_quadrants(doc, i, (d, c, b, a))
                    self.assert_quadrants(doc, i + 1, (b, b, b, b))

    @unittest.skipUnless(sys.platform == "win32", "Windows GDI")
    def test_windows_virtual_printer_accepts_a_collated_job(self):
        from colorfulprint.printers import windows

        name = "Microsoft Print to PDF"
        if name not in windows.queues()[0]:
            self.skipTest("Microsoft Print to PDF is not installed")
        printer = windows.Printer(name)
        paper = next((p for p in printer.papers if p.key == printer.default_paper), printer.papers[0])
        settings = PrintSettings(paper, landscape=True, margin=8, copies=2)
        recipe = Recipe(srgb(), working_spaces()["AdobeCompat v2 (Adobe RGB compatible)"])
        with TemporaryDirectory() as temp:
            root = Path(temp)
            paths, expected = [], []
            for i, rgb in enumerate(((20, 60, 195), (95, 175, 52))):
                path = root / f"input{i}.png"
                Image.new("RGB", (101, 69), rgb).save(path)
                paths.append(path)
                expected.append(render_device(load_image(path, srgb()), recipe).getpixel((0, 0)))
            pdf = root / "virtual.pdf"
            receipt = print_batch(paths, recipe, printer, settings, lambda *args: None, pdf)
            self.assertIn(name, receipt)
            reader = PdfReader(pdf)
            self.assertEqual(len(reader.pages), 4)
            for page, rgb in zip(reader.pages, expected * 2):
                self.assertGreater(page.mediabox.width, page.mediabox.height)
                bitmap = page.images[0].image
                self.assertEqual(bitmap.size, (101, 69))
                actual = bitmap.getpixel((50, 34))
                # Microsoft's virtual driver may re-encode this image as JPEG.
                self.assertLessEqual(max(abs(a - b) for a, b in zip(actual, rgb)), 5)
