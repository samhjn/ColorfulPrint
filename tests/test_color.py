import struct
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image, ImageCms

from colorfulprint.color import (
    Curve,
    Intent,
    Recipe,
    Source,
    gamut_projection,
    load_image,
    neutral_lightness,
    render_device,
    render_preview,
)
from colorfulprint.profiles import ColorError, read_profile, srgb, working_spaces


class ColorTests(unittest.TestCase):
    def test_real_v2_and_v4_working_spaces_and_metadata(self):
        spaces = working_spaces()
        v2 = spaces["AdobeCompat v2 (Adobe RGB compatible)"]
        self.assertTrue(v2.version.startswith("2."))
        self.assertTrue(srgb().version.startswith("4."))
        self.assertIn("rTRC", {tag.name for tag in v2.tags})
        colors = Image.new("RGB", (1, 1), (110, 170, 60))
        results = set()
        for space in spaces.values():
            source = Source(colors, space, colors.size, True)
            results.add(render_preview(source, Recipe(v2), srgb(), False).getpixel((0, 0)))
        self.assertGreaterEqual(len(results), 5)
        self.assertNotEqual(gamut_projection(spaces["Display P3"]), gamut_projection(srgb()))
        curve = neutral_lightness(v2)
        self.assertAlmostEqual(curve[0], 0, delta=1)
        self.assertAlmostEqual(curve[255], 100, delta=1)
        self.assertLess(curve[64], curve[192])

    def test_bad_tag_bounds_or_unsupported_version(self):
        data = bytearray(srgb().data)
        struct.pack_into(">I", data, 136, len(data) + 4)
        with self.assertRaisesRegex(ColorError, "tag"):
            read_profile(bytes(data))
        data = bytearray(srgb().data)
        data[8] = 5
        with self.assertRaisesRegex(ColorError, "version"):
            read_profile(bytes(data))
        with self.assertRaises(ColorError):
            read_profile(srgb().data[:-10])

    def test_embedded_precedence_orientation_and_white_transparency(self):
        p3 = working_spaces()["Display P3"]
        with TemporaryDirectory() as temp:
            root = Path(temp)
            image = Image.new("RGB", (48, 32), (55, 116, 70))
            exif = Image.Exif()
            exif[274] = 6
            image.save(root / "oriented.jpg", exif=exif, icc_profile=p3.data)
            source = load_image(root / "oriented.jpg", srgb(), max_edge=24)
            self.assertTrue(source.embedded)
            self.assertEqual(source.size, (32, 48))
            self.assertEqual(source.pixels.size, (16, 24))
            self.assertEqual(source.profile.data, p3.data)
            Image.new("RGBA", (1, 1), (15, 0, 0, 0)).save(root / "alpha.png")
            source = load_image(root / "alpha.png", p3)
            self.assertIs(source.profile, p3)
            self.assertFalse(source.embedded)
            self.assertEqual(source.pixels.getpixel((0, 0)), (255, 255, 255))

    def test_source_errors_do_not_silently_reassign_srgb(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "ink.tif"
            Image.new("CMYK", (2, 1), (0, 20, 50, 0)).save(path)
            with self.assertRaisesRegex(ColorError, "CMYK"):
                load_image(path, srgb())
            path = Path(temp) / "bad.png"
            Image.new("RGB", (1, 1)).save(path, icc_profile=b"broken")
            with self.assertRaises(ColorError):
                load_image(path, srgb())

    def test_proof_and_print_follow_separate_lcms_transforms(self):
        p3 = working_spaces()["Display P3"]
        printer = working_spaces()["AdobeCompat v2 (Adobe RGB compatible)"]
        pixels = Image.new("RGB", (4, 1))
        pixels.putdata([(0, 240, 80), (191, 121, 35), (92, 131, 168), (25, 30, 32)])
        source = Source(pixels, p3, pixels.size, True)
        self.assertEqual(Curve().lut(), list(range(256)))
        curve = Curve(71, 144, 204)
        adjusted = pixels.point(curve.lut() * 3)
        for intent in Intent:
            recipe = Recipe(srgb(), printer, intent, True, True, curve)
            flags = ImageCms.Flags.BLACKPOINTCOMPENSATION | ImageCms.Flags.NOCACHE
            direct = ImageCms.buildTransform(p3.cms, printer.cms, "RGB", "RGB", intent, flags)
            proof = ImageCms.buildProofTransform(p3.cms, srgb().cms, printer.cms, "RGB", "RGB",
                                                 intent, Intent.ABSOLUTE_COLORIMETRIC,
                                                 flags | ImageCms.Flags.SOFTPROOFING)
            actual_device = render_device(source, recipe).tobytes()
            actual_proof = render_preview(source, recipe, srgb(), True).tobytes()
            self.assertEqual(actual_device, ImageCms.applyTransform(adjusted, direct).tobytes())
            self.assertEqual(actual_proof, ImageCms.applyTransform(adjusted, proof).tobytes())
            self.assertNotEqual(actual_device, actual_proof)
            self.assertEqual(actual_device, render_device(source, replace(recipe, paper_white=False)).tobytes())
