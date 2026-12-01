import sys

from ..i18n import tr

# The native photo drivers consume device RGB. A RIP backend can advertise
# another lossless spool format per output mode, e.g. {"CMYK": "tiff"}.
NATIVE_RASTER_FORMATS = {"RGB": "bmp"}


def backend():
    if sys.platform == "win32":
        from . import windows
        return windows
    if sys.platform == "darwin":
        from . import macos
        return macos
    raise RuntimeError(tr("Direct printing is available on Windows and macOS."))
