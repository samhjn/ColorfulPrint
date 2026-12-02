"""ICC metadata and RGB working spaces. All pixel transforms go through LittleCMS."""

import os
import struct
import sys
from dataclasses import dataclass, field
from functools import lru_cache
from io import BytesIO
from pathlib import Path

from PIL import ImageCms
from PySide6.QtCore import QPointF
from PySide6.QtGui import QColorSpace

from .i18n import Message, tr, tr_noop


class ColorError(ValueError):
    pass


@dataclass(frozen=True)
class Tag:
    name: str
    kind: str
    size: int


@dataclass(frozen=True, eq=False)
class Profile:
    data: bytes = field(repr=False)
    cms: ImageCms.ImageCmsProfile = field(repr=False)
    description: str
    space: str
    device_class: str
    pcs: str
    version: str
    tags: tuple[Tag, ...]

    @property
    def name(self) -> str:
        return self.description or tr("Unnamed ICC profile")

    def __str__(self):
        return self.name

    @property
    def mode(self) -> str:
        modes = {"RGB": "RGB", "CMYK": "CMYK", "GRAY": "L", "Lab": "LAB"}
        if self.space not in modes:
            raise ColorError(Message("The conversion engine does not support the {space} pixel format.", space=self.space))
        return modes[self.space]

    def check_role(self, role: str) -> None:
        allowed = {
            "source": {"scnr", "mntr", "prtr", "spac"},
            "printer": {"prtr", "mntr", "spac"},
            "display": {"mntr", "spac"},
        }
        if self.device_class not in allowed[role] or self.pcs not in {"Lab", "XYZ"}:
            raise ColorError(Message(
                "Device class {device_class} or connection space {pcs} is unsupported for this use.",
                device_class=self.device_class, pcs=self.pcs))
        if role == "display" and self.space != "RGB":
            raise ColorError(Message("The display requires an RGB ICC profile."))
        if role == "printer" and self.space not in {"RGB", "CMYK"}:
            raise ColorError(Message("Soft proofing supports RGB and CMYK output profiles."))
        if role == "source":
            _ = self.mode


@lru_cache(maxsize=16)
def read_profile(data: bytes) -> Profile:
    if len(data) < 132 or data[36:40] != b"acsp":
        raise ColorError(Message("Invalid ICC profile header."))
    size = int.from_bytes(data[:4], "big")
    count = int.from_bytes(data[128:132], "big")
    table_end = 132 + 12 * count
    if not table_end <= size <= len(data):
        raise ColorError(Message("Invalid ICC profile length or tag table."))
    if data[8] not in (2, 4):
        raise ColorError(Message("ICC v2 and v4 are supported. This profile has major version {version}.", version=data[8]))
    data = data[:size]
    tags = []
    for idx in range(count):
        sig, offset, length = struct.unpack_from(">4sII", data, 132 + 12 * idx)
        if offset < table_end or length < 8 or offset + length > size:
            raise ColorError(Message("An ICC tag extends beyond the end of the file."))
        tags.append(Tag(sig.decode("ascii", "replace"),
                        data[offset:offset + 4].decode("ascii", "replace"), length))
    try:
        cms = ImageCms.ImageCmsProfile(BytesIO(data))
        p = cms.profile
        return Profile(data, cms, p.profile_description,
                       p.xcolor_space.strip(), p.device_class.strip(),
                       p.connection_space.strip(), f"{data[8]}.{data[9] >> 4}.{data[9] & 15}",
                       tuple(tags))
    except (OSError, ValueError, TypeError, ImageCms.PyCMSError) as exc:
        raise ColorError(Message("LittleCMS could not read this ICC profile: {exc}", exc=str(exc))) from exc


@lru_cache(maxsize=1)
def working_spaces() -> dict[str, Profile]:
    named = QColorSpace.NamedColorSpace
    spaces = {
        "sRGB": QColorSpace(named.SRgb),
        tr_noop("Adobe RGB (1998) compatible"): QColorSpace(named.AdobeRgb),
        "Display P3": QColorSpace(named.DisplayP3),
        "DCI-P3": QColorSpace(QPointF(.314, .351), QPointF(.680, .320),
                              QPointF(.265, .690), QPointF(.150, .060),
                              QColorSpace.TransferFunction.Gamma, 2.6),
        "NTSC 1953 (C, γ 2.2)": QColorSpace(QPointF(.31006, .31616), QPointF(.67, .33),
                                            QPointF(.21, .71), QPointF(.14, .08),
                                            QColorSpace.TransferFunction.Gamma, 2.2),
        "ProPhoto RGB": QColorSpace(named.ProPhotoRgb),
    }
    profiles = {}
    for name, space in spaces.items():
        if not space.description() or name.startswith(("NTSC", "DCI")):
            space.setDescription(name)
        profiles[name] = read_profile(bytes(space.iccProfile()))
        if space.primaries() == QColorSpace.Primaries.AdobeRgb:
            compatible = Path(__file__).with_name("assets") / "AdobeCompat-v2.icc"
            profiles[tr_noop("AdobeCompat v2 (Adobe RGB compatible)")] = read_profile(compatible.read_bytes())
    return profiles


def srgb() -> Profile:
    return working_spaces()["sRGB"]


def system_icc_directory() -> Path:
    if sys.platform == "win32":
        return Path(os.environ["SystemRoot"]) / "System32/spool/drivers/color"
    return Path("/Library/ColorSync/Profiles")


def window_display_profile(window_id: int, screen_name: str) -> Profile | None:
    """Read the profile for the actual Qt window surface on its current screen."""
    if sys.platform == "win32":
        import win32gui
        from PIL import ImageWin

        dc = win32gui.CreateDC("DISPLAY", screen_name, None)
        try:
            profile = ImageCms.get_display_profile(ImageWin.HDC(dc))
            return read_profile(profile.tobytes()) if profile else None
        finally:
            win32gui.DeleteDC(dc)
    if sys.platform == "darwin":
        import AppKit  # noqa: F401 -- register NSView and NSWindow with PyObjC.
        import objc

        view = objc.objc_object(c_void_p=window_id)
        window = view.window()
        for space in (window.colorSpace(), window.screen().colorSpace()):
            if space and (data := space.ICCProfileData()):
                return read_profile(bytes(data))
    return None
