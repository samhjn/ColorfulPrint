from dataclasses import dataclass
from functools import lru_cache
from itertools import pairwise, product
from pathlib import Path

from PIL import Image, ImageCms, ImageOps

from .i18n import Message, tr_noop
from .profiles import ColorError, Profile, read_profile, srgb, working_spaces

Intent = ImageCms.Intent
INTENTS = {
    tr_noop("Relative colorimetric"): Intent.RELATIVE_COLORIMETRIC,
    tr_noop("Perceptual"): Intent.PERCEPTUAL,
    tr_noop("Saturation"): Intent.SATURATION,
    tr_noop("Absolute colorimetric"): Intent.ABSOLUTE_COLORIMETRIC,
}


@dataclass(frozen=True)
class Curve:
    shadows: int = 64
    mids: int = 128
    highlights: int = 192

    def points(self):
        return ((0, 0), (64, self.shadows), (128, self.mids),
                (192, self.highlights), (255, 255))

    def lut(self) -> list[int]:
        points = self.points()
        values = []
        for (left, a), (right, b) in pairwise(points):
            values.extend(round(a + (b - a) * (i - left) / (right - left))
                          for i in range(left, right))
        return values + [255]


@dataclass(frozen=True)
class Recipe:
    fallback: Profile
    printer: Profile | None = None
    intent: Intent = Intent.RELATIVE_COLORIMETRIC
    bpc: bool = True
    paper_white: bool = False
    curve: Curve = Curve()

    def output(self) -> Profile:
        if not self.printer:
            raise ColorError(Message("Load an ICC profile for the printer and paper first."))
        self.printer.check_role("printer")
        return self.printer


@dataclass
class Source:
    pixels: Image.Image
    profile: Profile
    size: tuple[int, int]
    embedded: bool


def load_image(path: Path, fallback: Profile, max_edge: int | None = None) -> Source:
    with Image.open(path) as original:
        embedded = original.info.get("icc_profile")
        profile = read_profile(embedded) if embedded is not None else fallback
        profile.check_role("source")
        size = original.size
        if original.getexif().get(274, 1) in (5, 6, 7, 8):
            size = size[::-1]
        if max_edge:
            original.draft(original.mode, (max_edge, max_edge))
        image = ImageOps.exif_transpose(original)
    if image.mode == "P":
        image = image.convert("RGBA" if "transparency" in image.info else "RGB")
    if image.mode in ("RGBA", "LA") or "transparency" in image.info:
        base_mode = "L" if image.mode in ("L", "LA", "1") else "RGB"
        alpha = image.convert("RGBA").getchannel("A")
        base = image.convert(base_mode)
        image = Image.composite(base, Image.new(base_mode, base.size, "white"), alpha)
    if image.mode.startswith("I;16"):
        image = image.convert("I").point(lambda v: v / 257).convert("L")
    if image.mode == "1":
        image = image.convert("L")
    if image.mode == "L" and profile.space == "RGB":
        image = image.convert("RGB")
    if image.mode != profile.mode:
        label = Message("Embedded") if embedded is not None else Message("Fallback")
        raise ColorError(Message(
            "Image mode: {mode}. Source ICC ({label}): {space}. Choose a matching source profile.",
            mode=image.mode, label=label, space=profile.space))
    if max_edge:
        image.thumbnail((max_edge, max_edge), Image.Resampling.LANCZOS)
    return Source(image, profile, size, embedded is not None)


@lru_cache(maxsize=24)
def _transform(source: Profile, target: Profile, intent: Intent, bpc: bool,
               proof: Profile | None = None, paper_white: bool = False):
    # Cached transforms can be used by independent preview and job workers.
    flags = ImageCms.Flags.NOCACHE
    if bpc:
        flags |= ImageCms.Flags.BLACKPOINTCOMPENSATION
    try:
        if proof:
            return ImageCms.buildProofTransform(
                source.cms, target.cms, proof.cms, source.mode, target.mode,
                intent, Intent.ABSOLUTE_COLORIMETRIC if paper_white else Intent.RELATIVE_COLORIMETRIC,
                flags | ImageCms.Flags.SOFTPROOFING)
        return ImageCms.buildTransform(source.cms, target.cms, source.mode, target.mode,
                                       intent, flags)
    except (ValueError, ImageCms.PyCMSError) as exc:
        proof_label = Message(" (proof: {proof})", proof=proof) if proof else ""
        raise ColorError(Message(
            "Could not build the ICC transform {input_name} → {output_name}{proof}. "
            "Check that the profiles contain tables for the required direction.",
            input_name=source, output_name=target, proof=proof_label)) from exc


def _adjust(source: Source, recipe: Recipe) -> tuple[Image.Image, Profile]:
    image, profile = source.pixels, source.profile
    if recipe.curve == Curve():
        return image, profile
    if image.mode != "RGB":
        work = working_spaces()["ProPhoto RGB"]
        image = ImageCms.applyTransform(image, _transform(profile, work, recipe.intent, recipe.bpc))
        profile = work
    return image.point(recipe.curve.lut() * 3), profile


def render_preview(source: Source, recipe: Recipe, display: Profile, proof: bool) -> Image.Image:
    display.check_role("display")
    image, profile = _adjust(source, recipe)
    conversion = _transform(profile, display, recipe.intent, recipe.bpc,
                            recipe.output() if proof else None, recipe.paper_white if proof else False)
    return ImageCms.applyTransform(image, conversion)


def render_device(source: Source, recipe: Recipe) -> Image.Image:
    image, profile = _adjust(source, recipe)
    return ImageCms.applyTransform(image, _transform(profile, recipe.output(), recipe.intent, recipe.bpc))


@lru_cache(maxsize=1)
def _lab() -> Profile:
    return read_profile(ImageCms.ImageCmsProfile(ImageCms.createProfile("LAB")).tobytes())


def neutral_lightness(profile: Profile) -> list[float]:
    """Sample the profile's forward transform along RGB gray or the black ink axis."""
    mode = profile.mode
    if mode not in ("L", "RGB", "CMYK") or profile.device_class not in {"prtr", "mntr", "scnr", "spac"}:
        raise ColorError(Message("This profile has no gray axis to sample."))
    ramp = Image.linear_gradient("L").rotate(90)
    ramp = ramp.crop((0, 0, 256, 1))
    if mode == "CMYK":
        blank = Image.new("L", ramp.size)
        ramp = Image.merge("CMYK", (blank, blank, blank, ImageOps.invert(ramp)))
    else:
        ramp = ramp.convert(mode)
    lab = ImageCms.applyTransform(ramp, _transform(profile, _lab(), Intent.RELATIVE_COLORIMETRIC, False))
    return [lab.getpixel((i, 0))[0] * 100 / 255 for i in range(256)]


@lru_cache(maxsize=4)
def gamut_projection(profile: Profile) -> list[tuple[int, int, tuple[int, int, int]]]:
    """Project a regular device grid into the D50 PCS a*b* plane."""
    if profile.space not in {"RGB", "CMYK"} or profile.device_class not in {"prtr", "mntr", "scnr", "spac"}:
        raise ColorError(Message("Gamut projection requires an RGB or CMYK profile with a forward transform."))
    channels = len(profile.mode)
    steps = 8 if channels == 3 else 4
    levels = [round(255 * i / steps) for i in range(steps + 1)]
    samples = Image.new(profile.mode, (len(levels) ** channels, 1))
    samples.putdata(list(product(levels, repeat=channels)))
    lab = ImageCms.applyTransform(samples, _transform(profile, _lab(), Intent.RELATIVE_COLORIMETRIC, False))
    colors = ImageCms.applyTransform(lab, _transform(_lab(), srgb(), Intent.RELATIVE_COLORIMETRIC, False))
    points = []
    for x in range(samples.width):
        _, a, b = lab.getpixel((x, 0))
        points.append((a - 128, b - 128, colors.getpixel((x, 0))))
    return points
