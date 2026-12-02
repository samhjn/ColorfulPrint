"""CUPS media capabilities and lossless DeviceRGB PDF spooling on macOS."""

import ctypes as ct
import os
import re
import subprocess
from dataclasses import dataclass, replace
from pathlib import Path

from PIL import Image
from PySide6.QtCore import QMarginsF, QRectF, QSizeF
from PySide6.QtGui import QPageLayout, QPageSize, QPainter, QPdfWriter

from ..i18n import tr
from ..layout import Page, Paper, PrintSettings, compose
from ..widgets import as_qimage
from . import NATIVE_RASTER_FORMATS


def _command(*args) -> str:
    process = subprocess.run(args, check=False, capture_output=True, text=True, encoding="utf-8",
                             errors="replace", env={**os.environ, "LC_ALL": "C"}, timeout=60)
    if process.returncode:
        raise OSError(process.stderr.strip() or tr(
            "{command} exited with code {code}",
            command=Path(args[0]).name, code=process.returncode))
    return process.stdout.strip()


def queues() -> tuple[list[str], str]:
    names = _command("/usr/bin/lpstat", "-e").splitlines()
    try:
        default = _command("/usr/bin/lpstat", "-d").partition(":")[2].strip()
    except OSError:
        default = ""
    return names, default


@dataclass(frozen=True)
class CupsPaper(Paper):
    source: str = ""
    medium: str = ""


class _CupsOption(ct.Structure):
    _fields_ = [("name", ct.c_char_p), ("value", ct.c_char_p)]


class _CupsSize(ct.Structure):
    _fields_ = [("media", ct.c_char * 128)] + [(key, ct.c_int) for key in
                                               ("width", "length", "bottom", "left", "right", "top")]

    def paper(self, collection=""):
        name = self.media.decode("utf-8")
        fields = dict(re.findall(r'media-(source|type)="?([^ }"]+)', collection))
        return CupsPaper(name, name, self.width / 100, self.length / 100,
                         tuple(n / 100 for n in (self.left, self.top, self.right, self.bottom)),
                         fields.get("source", ""), fields.get("type", ""))


def _media(name: str):
    cups = ct.CDLL("/usr/lib/libcups.2.dylib")
    ptr = ct.c_void_p
    size_ptr = ct.POINTER(_CupsSize)
    options_ptr = ct.POINTER(_CupsOption)
    signatures = {
        "cupsGetNamedDest": (ptr, [ptr, ct.c_char_p, ct.c_char_p]),
        "cupsConnectDest": (ptr, [ptr, ct.c_uint, ct.c_int, ptr, ptr, ct.c_size_t, ptr, ptr]),
        "httpClose": (None, [ptr]),
        "cupsCopyDestInfo": (ptr, [ptr, ptr]),
        "cupsGetDestMediaCount": (ct.c_int, [ptr, ptr, ptr, ct.c_uint]),
        "cupsGetDestMediaByIndex": (ct.c_int, [ptr, ptr, ptr, ct.c_int, ct.c_uint, size_ptr]),
        "cupsGetDestMediaDefault": (ct.c_int, [ptr, ptr, ptr, ct.c_uint, size_ptr]),
        "cupsAddDestMediaOptions": (ct.c_int, [ptr, ptr, ptr, ct.c_uint, size_ptr, ct.c_int, ct.POINTER(options_ptr)]),
        "cupsFreeOptions": (None, [ct.c_int, options_ptr]),
        "cupsFindDestSupported": (ptr, [ptr, ptr, ptr, ct.c_char_p]),
        "ippGetCount": (ct.c_int, [ptr]),
        "ippGetString": (ct.c_char_p, [ptr, ct.c_int, ptr]),
        "cupsFreeDestInfo": (None, [ptr]),
        "cupsFreeDests": (None, [ct.c_int, ptr]),
    }
    for symbol, (result, args) in signatures.items():
        function = getattr(cups, symbol)
        function.restype, function.argtypes = result, args
    dest = cups.cupsGetNamedDest(None, name.encode(), None)
    if not dest:
        raise OSError(tr("CUPS queue {name} was not found.", name=name))
    http = info = None
    try:
        resource = ct.create_string_buffer(1024)
        http = cups.cupsConnectDest(dest, 0, 5000, None, resource, len(resource), None, None)
        if not http:
            raise OSError(tr("Could not connect to CUPS queue {name}.", name=name))
        info = cups.cupsCopyDestInfo(http, dest)
        if not info:
            raise OSError(tr("Could not read media information for {name}. Check the printer connection.", name=name))
        size = _CupsSize()
        papers = []
        for index in range(cups.cupsGetDestMediaCount(http, dest, info, 0)):
            found = cups.cupsGetDestMediaByIndex(http, dest, info, index, 0, ct.byref(size))
            if found and min(size.width, size.length) > 0:
                options = options_ptr()
                count = cups.cupsAddDestMediaOptions(http, dest, info, 0, ct.byref(size), 0, ct.byref(options))
                try:
                    collection = next((options[i].value.decode() for i in range(count)
                                       if options[i].name == b"media-col"), "")
                    papers.append(size.paper(collection))
                finally:
                    cups.cupsFreeOptions(count, options)
        default = ""
        if cups.cupsGetDestMediaDefault(http, dest, info, 0, ct.byref(size)):
            default = size.paper().key
        choices = {}
        for key in ("media-source", "media-type"):
            attr = cups.cupsFindDestSupported(http, dest, info, key.encode())
            if attr:
                choices[key] = [v.decode() for i in range(cups.ippGetCount(attr))
                                if (v := cups.ippGetString(attr, i, None))]
        return list(dict.fromkeys(papers)), default, choices
    finally:
        if info:
            cups.cupsFreeDestInfo(info)
        if http:
            cups.httpClose(http)
        cups.cupsFreeDests(1, dest)


def spool_pdf(target: Path, rasters: list[Path], settings: PrintSettings, progress):
    settings.check_count(len(rasters))
    paper = settings.paper
    page = Page.from_paper(paper, settings.landscape, landscape_top="right")
    area = settings.area(page)
    writer = QPdfWriter(str(target))
    writer.setTitle("ColorfulPrint")
    writer.setColorModel(QPdfWriter.ColorModel.RGB)
    # 254 units per inch gives 10 painter units per millimetre.
    writer.setResolution(254)
    # The spool page always follows the physical feed. Mount landscape artwork once here.
    size = QPageSize(QSizeF(paper.width, paper.height), QPageSize.Unit.Millimeter,
                     "ColorfulPrint", QPageSize.SizeMatchPolicy.ExactMatch)
    writer.setPageLayout(QPageLayout(size, QPageLayout.Orientation.Portrait, QMarginsF(),
                                     QPageLayout.Unit.Millimeter))
    painter = QPainter()
    if not painter.begin(writer):
        raise OSError(tr("Could not create the temporary print file."))
    try:
        painter.setRenderHint(QPainter.RenderHint.LosslessImageRendering)
        for index, path in enumerate(rasters):
            progress(index, len(rasters), tr("Laying out page {page} of {total}", page=index + 1, total=len(rasters)))
            if index and not writer.newPage():
                raise OSError(tr("Could not write the next page."))
            with Image.open(path) as image:
                frame = compose(image.size, area, settings.photo(index), settings.fill)
                pixels = as_qimage(frame.raster(image))
            dest = frame.dest
            painter.save()
            painter.scale(writer.width() / paper.width, writer.height() / paper.height)
            if settings.landscape:
                painter.translate(0, paper.height)
                painter.rotate(-90)
            painter.drawImage(QRectF(dest.x, dest.y, dest.width, dest.height), pixels)
            painter.restore()
    finally:
        if not painter.end():
            raise OSError(tr("Could not finish the temporary print file."))


class Printer:
    raster_formats = NATIVE_RASTER_FORMATS
    file_port = False
    default_landscape = False
    default_source = default_medium = ""

    def __init__(self, name: str):
        self.name = name
        self.papers, self.default_paper, ipp_choices = _media(name)
        try:
            options = _command("/usr/bin/lpoptions", "-p", name, "-l")
        except OSError:
            options = ""
        ppd_choices = {}
        for line in options.splitlines():
            header, _, values = line.partition(":")
            ppd_choices[header.partition("/")[0]] = [v.lstrip("*") for v in values.split()]

        def choices(ipp, ppd):
            if ipp_choices.get(ipp):
                return ipp, [(v, v) for v in ipp_choices[ipp]]
            return ppd, [(v, v) for v in ppd_choices.get(ppd, [])]

        self.source_option, self.sources = choices("media-source", "InputSlot")
        self.medium_option, self.media_types = choices("media-type", "MediaType")

    def _paper(self, settings, papers):
        selected = settings.paper
        matches = [p for p in papers if (p.width, p.height) == (selected.width, selected.height)]
        for option, field, value in ((self.source_option, "source", settings.source),
                                     (self.medium_option, "medium", settings.media_type)):
            if option.startswith("media-") and value and value != "auto":
                matches = [p for p in matches if getattr(p, field, "") in ("", "auto", value)]
        if not matches:
            raise ValueError(tr("CUPS reported no paper for the selected media type and source."))
        if settings.borderless:
            matches = [p for p in matches if not any(p.margins)] or matches
        return next((p for p in matches if p == selected), next((p for p in matches if p.key == selected.key), matches[0]))

    def geometry(self, settings):
        return Page.from_paper(self._paper(settings, self.papers), settings.landscape, landscape_top="right")

    def submit(self, rasters, settings, progress, output_file=None) -> str:
        papers = _media(self.name)[0] if settings.borderless else self.papers
        paper = self._paper(settings, papers)
        settings = replace(settings, paper=paper)
        pdf = rasters[0].parent / "print.pdf"
        spool_pdf(pdf, rasters, settings, progress)
        progress(len(rasters), len(rasters), tr("Submitting to CUPS"))
        args = ["/usr/bin/lp", "-d", self.name, "-n", str(settings.copies), "-t", "ColorfulPrint",
                "-o", "print-scaling=none", "-o", "orientation-requested=3", "-o", "number-up=1",
                "-o", "sides=one-sided", "-o", "Collate=True", "-o", "print-color-mode=color",
                "-o", "AP_ColorMatchingMode=AP_ApplicationColorMatching", "-o", "cm-calibration=true"]
        if settings.borderless:
            # A media name alone can select the bordered variant of the very same size.
            members = [f"media-size={{x-dimension={round(paper.width * 100)} y-dimension={round(paper.height * 100)}}}",
                       "media-left-margin=0", "media-top-margin=0", "media-right-margin=0", "media-bottom-margin=0"]
            for key, option, selected, fallback in (("media-source", self.source_option, settings.source, "source"),
                                                   ("media-type", self.medium_option, settings.media_type, "medium")):
                value = (selected if option == key else "") or getattr(paper, fallback, "")
                if value:
                    members.append(f"{key}={value}")
            args.extend(["-o", "media-col={" + " ".join(members) + "}", "-o", "ipp-attribute-fidelity=true"])
        else:
            args.extend(["-o", f"media={paper.key}"])
        for option, value in ((self.source_option, settings.source), (self.medium_option, settings.media_type)):
            if value and not (settings.borderless and option.startswith("media-")):
                args.extend(["-o", f"{option}={value}"])
        return _command(*args, "--", str(pdf))
