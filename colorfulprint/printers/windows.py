"""Application-managed DeviceRGB through a job-local Windows printer DC."""

import ctypes as ct
import struct
from contextlib import contextmanager
from ctypes import wintypes as wt
from pathlib import Path

import pywintypes
import win32con as wc
import win32gui
import win32print
from PIL import Image

from ..i18n import tr
from ..layout import Page, Paper, PrintSettings, Rect, compose
from . import NATIVE_RASTER_FORMATS
from .winmode import DevMode, driver_mode, request_borderless


class DocInfo(ct.Structure):
    _fields_ = [("size", ct.c_int), ("name", wt.LPCWSTR), ("output", wt.LPCWSTR),
                ("datatype", wt.LPCWSTR), ("type", wt.DWORD)]


gdi = ct.WinDLL("gdi32", use_last_error=True)
create_dc = gdi.CreateDCW
create_dc.argtypes = [wt.LPCWSTR, wt.LPCWSTR, wt.LPCWSTR, ct.c_void_p]
create_dc.restype = wt.HDC


def _api(name, *arguments):
    fn = getattr(gdi, name)
    fn.argtypes = [wt.HDC, *arguments]
    fn.restype = ct.c_int
    return fn


get_cap = _api("GetDeviceCaps", ct.c_int)
set_icm = _api("SetICMMode", ct.c_int)
start_doc = _api("StartDocW", ct.POINTER(DocInfo))
end_doc = _api("EndDoc")
abort_doc = _api("AbortDoc")
start_page = _api("StartPage")
end_page = _api("EndPage")
set_stretch = _api("SetStretchBltMode", ct.c_int)
set_origin = _api("SetBrushOrgEx", ct.c_int, ct.c_int, ct.c_void_p)
stretch_dib = _api("StretchDIBits", *([ct.c_int] * 8), ct.c_void_p, ct.c_void_p,
                   wt.UINT, wt.DWORD)


def _success(code, action):
    if code <= 0:
        error = ct.get_last_error()
        raise OSError(tr("Operation failed: {action} (GDI {code}, Windows {error}).", action=action, code=code, error=error))
    return code


def queues() -> tuple[list[str], str]:
    flags = win32print.PRINTER_ENUM_LOCAL | win32print.PRINTER_ENUM_CONNECTIONS
    names = [p["pPrinterName"] for p in win32print.EnumPrinters(flags, None, 4)]
    try:
        default = win32print.GetDefaultPrinter()
    except (pywintypes.error, RuntimeError):
        default = ""
    return names, default


@contextmanager
def _printer_handle(name):
    handle = win32print.OpenPrinter(name)
    try:
        yield handle
    finally:
        win32print.ClosePrinter(handle)


@contextmanager
def _device_context(name, data):
    dc = create_dc("WINSPOOL", name, None, data)
    if not dc:
        raise ct.WinError(ct.get_last_error())
    try:
        yield dc
    finally:
        win32gui.DeleteDC(dc)


class Printer:
    raster_formats = NATIVE_RASTER_FORMATS

    def __init__(self, name: str):
        self.name = name
        with _printer_handle(name) as handle:
            info = win32print.GetPrinter(handle, 2)
            self.mode = driver_mode(handle, name)
        self.port = info["pPortName"]
        self.file_port = self.port.upper() in {"PORTPROMPT:", "FILE:"}
        keys, names, sizes = [win32print.DeviceCapabilities(name, self.port, field)
                              for field in (wc.DC_PAPERS, wc.DC_PAPERNAMES, wc.DC_PAPERSIZE)]
        self.papers = [Paper(key, label.strip(), size["x"] / 10, size["y"] / 10)
                       for key, label, size in zip(keys, names, sizes) if min(size.values()) > 0]
        self.sources = self._choices(wc.DC_BINS, wc.DC_BINNAMES)
        self.media_types = self._choices(wc.DC_MEDIATYPES, wc.DC_MEDIATYPENAMES)
        try:
            self.landscape_rotation = win32print.DeviceCapabilities(name, self.port, wc.DC_ORIENTATION)
        except pywintypes.error:
            self.landscape_rotation = 0
        self._read_defaults()

    def _choices(self, ids, labels):
        try:
            keys = win32print.DeviceCapabilities(self.name, self.port, ids)
            names = win32print.DeviceCapabilities(self.name, self.port, labels)
        except pywintypes.error:
            return []
        if not isinstance(keys, (tuple, list)) or not isinstance(names, (tuple, list)):
            return []
        return [(key, name.strip()) for key, name in zip(keys, names) if name.strip()]

    def _read_defaults(self):
        mode = DevMode.from_buffer_copy(self.mode)
        self.default_paper = mode.PaperSize
        self.default_landscape = mode.Orientation == wc.DMORIENT_LANDSCAPE
        self.default_source = mode.DefaultSource
        self.default_medium = mode.MediaType

    def restore_preferences(self, previous):
        fresh, old = (DevMode.from_buffer_copy(m) for m in (self.mode, previous.mode))
        if (fresh.DeviceName, fresh.DriverVersion, fresh.DriverExtra) == (old.DeviceName, old.DriverVersion, old.DriverExtra):
            with _printer_handle(self.name) as handle:
                self.mode = driver_mode(handle, self.name, previous.mode)
            self._read_defaults()

    def preferences(self, hwnd: int, settings: PrintSettings) -> bool:
        with _printer_handle(self.name) as handle:
            # Allow the user to fix a conflicting combination inside the driver dialog.
            base = self._configured_mode(handle, settings, check=False)
            if settings.borderless:
                base = self._borderless_mode(handle, settings, base)
            edited = driver_mode(handle, self.name, base, prompt=hwnd)
        if edited is None:
            return False
        self.mode = edited
        self._read_defaults()
        return True

    def _configured_mode(self, handle, settings, *, check=True):
        data = bytearray(self.mode)
        mode = DevMode.from_buffer(data)
        if mode.PaperSize != settings.paper.key:
            mode.Fields &= ~(wc.DM_PAPERLENGTH | wc.DM_PAPERWIDTH | wc.DM_FORMNAME)
        mode.Fields |= wc.DM_ORIENTATION | wc.DM_PAPERSIZE | wc.DM_ICMMETHOD
        mode.Orientation = wc.DMORIENT_LANDSCAPE if settings.landscape else wc.DMORIENT_PORTRAIT
        mode.PaperSize = settings.paper.key
        mode.ICMMethod = wc.DMICMMETHOD_NONE
        for flag, field, value in ((wc.DM_COPIES, "Copies", 1), (wc.DM_SCALE, "Scale", 100),
                                   (wc.DM_DUPLEX, "Duplex", wc.DMDUP_SIMPLEX),
                                   (wc.DM_COLOR, "Color", wc.DMCOLOR_COLOR)):
            if mode.Fields & flag:
                setattr(mode, field, value)
        for flag, field, value in ((wc.DM_DEFAULTSOURCE, "DefaultSource", settings.source),
                                   (wc.DM_MEDIATYPE, "MediaType", settings.media_type)):
            if value != "":
                mode.Fields |= flag
                setattr(mode, field, value)
        validated = driver_mode(handle, self.name, bytes(data))
        actual = DevMode.from_buffer_copy(validated)
        if check and (actual.PaperSize != mode.PaperSize or actual.Orientation != mode.Orientation
                      or (settings.source != "" and actual.DefaultSource != settings.source)
                      or (settings.media_type != "" and actual.MediaType != settings.media_type)):
            raise ValueError(tr("The driver rejected the paper, source, media type or orientation. Check driver properties."))
        return validated

    def _borderless_mode(self, handle, settings, base):
        try:
            with _device_context(self.name, base) as dc:
                if self._metrics(dc, settings.landscape)[0].borderless:
                    return base
            candidate = driver_mode(handle, self.name, request_borderless(self.name, base))
        except (OSError, ValueError):
            return base  # Vendor-private drivers can enable borderless in their properties.
        old, new = (DevMode.from_buffer_copy(m) for m in (base, candidate))
        fields = ("PaperSize", "Orientation", "DefaultSource", "MediaType", "PrintQuality", "YResolution",
                  "Color", "Duplex", "Scale", "Copies", "ICMMethod", "ICMIntent")
        return candidate if all(getattr(old, f) == getattr(new, f) for f in fields) else base

    @contextmanager
    def _dc(self, settings: PrintSettings):
        with _printer_handle(self.name) as handle:
            mode = self._configured_mode(handle, settings)
            if settings.borderless:
                mode = self._borderless_mode(handle, settings, mode)
        with _device_context(self.name, mode) as dc:
            yield dc

    def _metrics(self, dc, landscape):
        dx, dy = get_cap(dc, wc.LOGPIXELSX) / 25.4, get_cap(dc, wc.LOGPIXELSY) / 25.4
        if min(dx, dy) <= 0:
            raise OSError(tr("The driver did not report a valid device resolution."))
        rect = Rect(get_cap(dc, wc.PHYSICALOFFSETX) / dx, get_cap(dc, wc.PHYSICALOFFSETY) / dy,
                    get_cap(dc, wc.HORZRES) / dx, get_cap(dc, wc.VERTRES) / dy)
        edge = {270: "left", 90: "right"}.get(self.landscape_rotation) if landscape else "top"
        return Page(get_cap(dc, wc.PHYSICALWIDTH) / dx, get_cap(dc, wc.PHYSICALHEIGHT) / dy, rect, edge), dx, dy

    def geometry(self, settings):
        with self._dc(settings) as dc:
            return self._metrics(dc, settings.landscape)[0]

    @staticmethod
    def _draw(dc, path, area, photo, fill, printable, dx, dy):
        with Image.open(path) as image:
            frame = compose(image.size, area, photo, fill)
            dest = frame.dest
            image = frame.raster(image)
            width, height = image.size
            stride = (3 * width + 3) & ~3
            pixels = image.tobytes("raw", "BGR", stride, -1)
        header = struct.pack("<IiiHHIIiiII", 40, width, height, 1, 24, 0, len(pixels), 0, 0, 0, 0)
        set_stretch(dc, wc.HALFTONE)
        set_origin(dc, 0, 0, None)
        left, top = round((dest.x - printable.x) * dx), round((dest.y - printable.y) * dy)
        right = round((dest.x + dest.width - printable.x) * dx)
        bottom = round((dest.y + dest.height - printable.y) * dy)
        count = stretch_dib(dc, left, top, max(1, right - left), max(1, bottom - top),
                            0, 0, width, height, pixels, header, 0, wc.SRCCOPY)
        _success(count, tr("Transfer print pixels"))

    def submit(self, rasters: list[Path], settings, progress, output_file=None) -> str:
        settings.check_count(len(rasters))
        with self._dc(settings) as dc:
            page, dx, dy = self._metrics(dc, settings.landscape)
            area = settings.area(page)
            doc = DocInfo(ct.sizeof(DocInfo), "ColorfulPrint", str(output_file) if output_file else None, None, 0)
            job = _success(start_doc(dc, ct.byref(doc)), tr("Create print job"))
            try:
                total = len(rasters) * settings.copies
                for index in range(total):
                    progress(index, total, tr("Submitting page {page} of {total}", page=index + 1, total=total))
                    _success(start_page(dc), tr("Start printed page"))
                    # ICM_DONE_OUTSIDEDC tells GDI these pixels already match this device.
                    if not set_icm(dc, 4) and not set_icm(dc, 1) and get_cap(dc, wc.COLORMGMTCAPS):
                        raise OSError(tr("The driver would not disable system color conversion."))
                    photo_index = index % len(rasters)
                    self._draw(dc, rasters[photo_index], area, settings.photo(photo_index),
                               settings.fill, page.printable, dx, dy)
                    _success(end_page(dc), tr("End printed page"))
                _success(end_doc(dc), tr("Submit print job"))
            except BaseException:
                abort_doc(dc)
                raise
        return tr("{printer} · Job {job}", printer=self.name, job=job)
