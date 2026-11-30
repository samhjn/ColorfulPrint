import sys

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
    raise RuntimeError("直接打印支持 Windows 和 macOS。")
