import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

from PIL import Image

from colorfulprint.color import Curve, Recipe, load_image, render_preview
from colorfulprint.jobs import Cancelled, export_proofs, print_batch
from colorfulprint.layout import (
    Page,
    Paper,
    PhotoLayout,
    PrintSettings,
    Rect,
    compose,
    placement,
)
from colorfulprint.profiles import ColorError, srgb, working_spaces


def progress(*args):
    pass


class JobTests(unittest.TestCase):
    def test_export_uses_original_resolution_srgb_and_unique_names(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            paths = []
            for name, color in (("first", "green"), ("second", "orange")):
                directory = root / name
                directory.mkdir()
                path = directory / "photo.png"
                Image.new("RGB", (127, 39), color).save(path)
                paths.append(path)
            existing = root / "photo-proof.png"
            existing.write_bytes(b"existing")
            recipe = Recipe(srgb(), working_spaces()["AdobeCompat v2 (Adobe RGB compatible)"], curve=Curve(63, 146, 193))
            report = export_proofs([paths[0], root / "bad.jpg", paths[1]], recipe, root, progress)
            self.assertEqual(existing.read_bytes(), b"existing")
            self.assertEqual([p.name for p in report.written], ["photo-proof-2.png", "photo-proof-3.png"])
            self.assertEqual(len(report.errors), 1)
            for source_path, output in zip(paths, report.written):
                with Image.open(output) as image:
                    self.assertEqual(image.info["icc_profile"], srgb().data)
                    self.assertEqual(image.size, (127, 39))
                    expected = render_preview(load_image(source_path, srgb()), recipe, srgb(), True)
                    self.assertEqual(image.tobytes(), expected.tobytes())
            self.assertFalse(list(root.glob("*.tmp")))

    def test_failed_or_cancelled_preparation_never_submits_a_partial_print_job(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            path = root / "ok.png"
            Image.new("RGB", (30, 20), "blue").save(path)
            device = Mock(raster_formats={"RGB": "bmp"})
            recipe = Recipe(srgb(), srgb())
            settings = PrintSettings(Paper("A4", "A4", 210, 297))
            with self.assertRaisesRegex(ColorError, "missing"):
                print_batch([path, root / "missing.jpg"], recipe, device, settings, progress)

            def cancel_after_one(index, total, note):
                if index == 1:
                    raise Cancelled()

            with self.assertRaises(Cancelled):
                print_batch([path, path], recipe, device, settings, cancel_after_one)
            device.submit.assert_not_called()
            report = export_proofs([path, path], recipe, root, cancel_after_one)
            self.assertTrue(report.cancelled)
            self.assertEqual(len(report.written), 1)

    def test_geometry_respects_physical_margins_fit_and_center_crop(self):
        paper = Paper("4x6", "4×6", 100, 150, (3, 4, 7, 8))
        page = Page.from_paper(paper, False)
        self.assertEqual(page.area(5), Rect(5, 5, 88, 137))
        self.assertEqual(Page.from_paper(paper, True).printable, Rect(4, 7, 138, 90))
        with self.assertRaises(ValueError):
            page.area(55)
        area = Rect(10, 15, 80, 120)
        fit, entire = placement((300, 150), area, False)
        self.assertEqual(fit, Rect(10, 55, 80, 40))
        self.assertEqual(entire, Rect(0, 0, 300, 150))
        filled, crop = placement((300, 150), area, True)
        self.assertEqual(filled, area)
        self.assertEqual(crop, Rect(100, 0, 100, 150))

    def test_rotation_zoom_and_drag_share_full_resolution_crop_coordinates(self):
        area = Rect(2, 3, 100, 200)
        fit = compose((240, 120), area, PhotoLayout(), False)
        self.assertEqual((fit.rotation, fit.size, fit.dest, fit.pixel_box), (90, (120, 240), area, (0, 0, 120, 240)))
        self.assertEqual(compose((240, 120), area, PhotoLayout(auto_clockwise=False), False).rotation, 270)
        self.assertEqual(compose((120, 240), area, PhotoLayout(auto_clockwise=False), False).rotation, 0)
        photo = PhotoLayout(fill=True, rotation=0, zoom=2, anchor_x=1, anchor_y=0)
        frame = compose((240, 120), area, photo, False)
        self.assertEqual(frame.pixel_box, (210, 0, 240, 60))
        self.assertEqual(frame.pan(photo, 350, -500), (0.5, 1))
        centered = compose((120, 120), Rect(0, 0, 20, 20), PhotoLayout(), True)
        self.assertEqual(centered.rotation, 0)
        self.assertEqual(centered.pan(PhotoLayout(), 30, 10), (0.5, 0.5))
        one_pixel = compose((1, 2), area, PhotoLayout(True, 0, 4, 1, 1), False)
        self.assertEqual(one_pixel.pixel_box, (0, 1, 1, 2))

    def test_zero_user_margin_and_requested_borderless_follow_driver_edges(self):
        paper = Paper("photo", "Photo", 100, 200, (2, 3, 4, 5))
        page = Page.from_paper(paper, True, landscape_top="right")
        self.assertEqual(page.margins, (5, 2, 3, 4))
        self.assertEqual(page.portrait_top, "right")
        self.assertEqual(PrintSettings(paper, margin=0).area(page), Rect(5, 2, 192, 94))
        with self.assertRaisesRegex(ValueError, "hardware margins"):
            PrintSettings(paper, borderless=True).area(page)
        overscan = Page(200, 100, Rect(-2, -1, 204, 103))
        self.assertEqual(PrintSettings(paper, margin=8, borderless=True).area(overscan), Rect(0, 0, 200, 100))
        settings = PrintSettings(paper, photos=(PhotoLayout(),))
        with self.assertRaisesRegex(ValueError, "number of layouts"):
            settings.check_count(2)
