"""Sheet coordinates are millimetres. Photo coordinates follow EXIF correction."""

from dataclasses import dataclass
from math import isfinite

from PIL import Image

from .i18n import tr


@dataclass(frozen=True)
class Paper:
    key: int | str
    label: str
    width: float
    height: float
    margins: tuple[float, float, float, float] = (0, 0, 0, 0)


@dataclass(frozen=True)
class Rect:
    x: float
    y: float
    width: float
    height: float


@dataclass(frozen=True)
class Page:
    width: float
    height: float
    printable: Rect
    portrait_top: str | None = "top"

    def __post_init__(self):
        p = self.printable
        if (not all(isfinite(v) for v in (self.width, self.height, p.x, p.y, p.width, p.height))
                or min(self.width, self.height) <= 0 or min(self.width, p.x + p.width) <= max(0, p.x)
                or min(self.height, p.y + p.height) <= max(0, p.y)):
            raise ValueError(tr("The driver did not report a valid paper size or printable area."))

    @classmethod
    def from_paper(cls, paper: Paper, landscape: bool, *, landscape_top="left"):
        width, height = paper.width, paper.height
        left, top, right, bottom = paper.margins
        if landscape:
            width, height = height, width
            if landscape_top == "right":
                left, top, right, bottom = bottom, left, top, right
            else:
                left, top, right, bottom = top, right, bottom, left
        return cls(width, height, Rect(left, top, width - left - right, height - top - bottom),
                   landscape_top if landscape else "top")

    @property
    def margins(self):
        p = self.printable
        return tuple(max(0.0, v) for v in (p.x, p.y, self.width - p.x - p.width,
                                             self.height - p.y - p.height))

    @property
    def borderless(self):
        # Absorb floating point noise in the conversion from driver units to mm.
        return max(self.margins) < 0.001

    def area(self, margin: float) -> Rect:
        p = self.printable
        left, top = max(margin, p.x), max(margin, p.y)
        right = min(self.width - margin, p.x + p.width)
        bottom = min(self.height - margin, p.y + p.height)
        if right <= left or bottom <= top:
            raise ValueError(tr("The margins leave no printable area."))
        return Rect(left, top, right - left, bottom - top)


@dataclass(frozen=True)
class PhotoLayout:
    # None follows the batch fit/fill policy. Rotation is clockwise, None is automatic.
    fill: bool | None = None
    rotation: int | None = None
    zoom: float = 1.0
    anchor_x: float = 0.5
    anchor_y: float = 0.5
    auto_clockwise: bool = True

    def __post_init__(self):
        if self.rotation not in (None, 0, 90, 180, 270):
            raise ValueError(tr("Photo rotation must be a multiple of 90°."))
        if not isfinite(self.zoom) or self.zoom < 1:
            raise ValueError(tr("Crop zoom must be at least 100%."))
        if not (0 <= self.anchor_x <= 1 and 0 <= self.anchor_y <= 1):
            raise ValueError(tr("The crop position must be within the image."))


@dataclass(frozen=True)
class PrintSettings:
    paper: Paper
    landscape: bool = False
    margin: float = 5
    fill: bool = False
    copies: int = 1
    media_type: str | int = ""
    source: str | int = ""
    borderless: bool = False
    photos: tuple[PhotoLayout, ...] = ()

    def photo(self, index: int):
        return self.photos[index] if self.photos else PhotoLayout(rotation=0)

    def check_count(self, count: int):
        if self.photos and len(self.photos) != count:
            raise ValueError(tr("The number of layouts does not match the print queue. Reopen print settings."))

    def area(self, page: Page):
        if self.borderless and not page.borderless:
            raise ValueError(tr(
                "The selected paper, media and feed settings leave hardware margins. "
                "Choose a borderless combination or turn off borderless printing."))
        return page.area(0 if self.borderless else self.margin)


@dataclass(frozen=True)
class PhotoFrame:
    rotation: int
    size: tuple[int, int]  # After the quarter-turn.
    dest: Rect
    crop: Rect

    @property
    def pixel_box(self):
        """Use the very same full-resolution pixel boundaries at all preview sizes."""
        w, h = self.size
        c = self.crop
        x, y = min(w - 1, round(c.x)), min(h - 1, round(c.y))
        return x, y, min(w, max(x + 1, round(c.x + c.width))), min(h, max(y + 1, round(c.y + c.height)))

    def raster(self, image: Image.Image) -> Image.Image:
        turns = {90: Image.Transpose.ROTATE_270, 180: Image.Transpose.ROTATE_180, 270: Image.Transpose.ROTATE_90}
        if self.rotation:
            image = image.transpose(turns[self.rotation])
        if self.pixel_box != (0, 0, *self.size):
            image = image.crop(self.pixel_box)
        return image

    def pan(self, photo: PhotoLayout, dx: float, dy: float):
        """Map a drag of the printed image in mm to a normalized crop position."""
        def moved(anchor, delta, extent, crop, dest):
            travel = (extent - crop) * dest / crop
            return max(0., min(1., anchor - delta / travel)) if travel > 1e-8 else anchor

        return (moved(photo.anchor_x, dx, self.size[0], self.crop.width, self.dest.width),
                moved(photo.anchor_y, dy, self.size[1], self.crop.height, self.dest.height))


def compose(size: tuple[int, int], area: Rect, photo: PhotoLayout, default_fill: bool) -> PhotoFrame:
    w, h = size
    rotation = photo.rotation
    if rotation is None:
        mismatch = (w - h) * (area.width - area.height) < 0
        rotation = (90 if photo.auto_clockwise else 270) if mismatch else 0
    if rotation in (90, 270):
        w, h = h, w
    sx, sy = area.width / w, area.height / h
    fill = default_fill if photo.fill is None else photo.fill
    if fill:
        scale = max(sx, sy) * photo.zoom
        cw, ch = min(w, area.width / scale), min(h, area.height / scale)
        crop = Rect((w - cw) * photo.anchor_x, (h - ch) * photo.anchor_y, cw, ch)
        return PhotoFrame(rotation, (w, h), area, crop)
    scale = min(sx, sy)
    dw, dh = w * scale, h * scale
    dest = Rect(area.x + (area.width - dw) / 2, area.y + (area.height - dh) / 2, dw, dh)
    return PhotoFrame(rotation, (w, h), dest, Rect(0, 0, w, h))


def placement(size: tuple[int, int], area: Rect, fill: bool) -> tuple[Rect, Rect]:
    frame = compose(size, area, PhotoLayout(rotation=0), fill)
    return frame.dest, frame.crop
