"""Job-local DEVMODEW and PrintTicket conversion, including driver-private bytes."""

import ctypes as ct
from contextlib import ExitStack
from ctypes import wintypes as wt

import win32con as wc

from ..i18n import tr


class DevMode(ct.Structure):
    # Printer branch of the public DEVMODEW, through dmMediaType.
    _fields_ = ([("DeviceName", ct.c_wchar * 32)]
                + [(k, wt.WORD) for k in ("SpecVersion", "DriverVersion", "Size", "DriverExtra")]
                + [("Fields", wt.DWORD)]
                + [(k, ct.c_short) for k in ("Orientation", "PaperSize", "PaperLength", "PaperWidth",
                                             "Scale", "Copies", "DefaultSource", "PrintQuality", "Color",
                                             "Duplex", "YResolution", "TTOption", "Collate")]
                + [("FormName", ct.c_wchar * 32), ("LogPixels", wt.WORD)]
                + [(k, wt.DWORD) for k in ("BitsPerPel", "PelsWidth", "PelsHeight", "DisplayFlags",
                                            "DisplayFrequency", "ICMMethod", "ICMIntent", "MediaType")])


def _function(dll, name, result, *args):
    fn = getattr(dll, name)
    fn.restype, fn.argtypes = result, args
    return fn


_ptr = ct.c_void_p
_ptr_out = ct.POINTER(_ptr)
_doc_properties = _function(ct.WinDLL("winspool.drv"), "DocumentPropertiesW", wt.LONG,
                            wt.HWND, wt.HANDLE, wt.LPCWSTR, _ptr, _ptr, wt.DWORD)


def driver_mode(handle, name, data=None, *, prompt=None):
    """Ask the driver to initialize, validate or interactively edit a complete mode."""
    handle = int(handle)
    size = _doc_properties(0, handle, name, None, None, 0)
    if size < ct.sizeof(DevMode):
        raise OSError(tr("The driver did not provide a usable DEVMODE."))
    out = ct.create_string_buffer(size)
    flags = wc.DM_OUT_BUFFER | (wc.DM_IN_BUFFER if data else 0)
    if prompt is not None:
        flags |= wc.DM_IN_PROMPT
    result = _doc_properties(prompt or 0, handle, name, out, data, flags)
    if result == wc.IDCANCEL and prompt is not None:
        return None
    if result != wc.IDOK:
        raise OSError(tr("Printer driver configuration failed ({result}).", result=result))
    header = DevMode.from_buffer(out)
    length = header.Size + header.DriverExtra
    if not ct.sizeof(DevMode) <= header.Size <= length <= size:
        raise OSError(tr("The driver returned an invalid DEVMODE length."))
    return out.raw[:length]


_BORDERLESS_TICKET = b'''<psf:PrintTicket version="1"
 xmlns:psf="http://schemas.microsoft.com/windows/2003/08/printing/printschemaframework"
 xmlns:psk="http://schemas.microsoft.com/windows/2003/08/printing/printschemakeywords">
 <psf:Feature name="psk:PageBorderless"><psf:Option name="psk:Borderless"/></psf:Feature>
</psf:PrintTicket>'''


def request_borderless(name: str, mode: bytes) -> bytes:
    # OleDLL checks failing HRESULTs. Open and close the provider on this thread.
    pt = ct.OleDLL("prntvpt")
    shell = ct.WinDLL("shlwapi")
    ole = ct.WinDLL("ole32")
    stream = _function(shell, "SHCreateMemStream", _ptr, _ptr, wt.UINT)
    release = _function(shell, "IUnknown_AtomicRelease", None, _ptr_out)
    rewind = _function(ct.OleDLL("shlwapi"), "IStream_Reset", ct.HRESULT, _ptr)
    open_provider = _function(pt, "PTOpenProvider", ct.HRESULT, wt.LPCWSTR, wt.DWORD, _ptr_out)
    mode_to_ticket = _function(pt, "PTConvertDevModeToPrintTicket", ct.HRESULT,
                               _ptr, wt.ULONG, _ptr, ct.c_int, _ptr)
    merge = _function(pt, "PTMergeAndValidatePrintTicket", ct.HRESULT,
                      _ptr, _ptr, _ptr, ct.c_int, _ptr, _ptr)
    ticket_to_mode = _function(pt, "PTConvertPrintTicketToDevMode", ct.HRESULT,
                               _ptr, _ptr, ct.c_int, ct.c_int, ct.POINTER(wt.ULONG), _ptr_out, _ptr)
    with ExitStack() as resources:
        initialized = ole.CoInitializeEx(None, 2)
        if initialized in (0, 1):
            resources.callback(ole.CoUninitialize)
        elif initialized != -2147417850:  # RPC_E_CHANGED_MODE means COM is already initialized.
            raise OSError(tr("Could not initialize the Print Ticket service ({initialized}).", initialized=initialized))
        provider = _ptr()
        open_provider(name, 1, ct.byref(provider))
        resources.callback(_function(pt, "PTCloseProvider", ct.HRESULT, _ptr), provider)

        def memory_stream(data=b""):
            handle = _ptr(stream(data or None, len(data)))
            if not handle:
                raise OSError(tr("Could not create the Print Ticket stream."))
            resources.callback(release, ct.byref(handle))
            return handle

        base, delta, result = memory_stream(), memory_stream(_BORDERLESS_TICKET), memory_stream()
        job_scope = 2
        mode_to_ticket(provider, len(mode), mode, job_scope, base)
        rewind(base)
        merge(provider, base, delta, job_scope, result, None)
        rewind(result)
        length, output = wt.ULONG(), _ptr()
        ticket_to_mode(provider, result, 0, job_scope, ct.byref(length), ct.byref(output), None)
        resources.callback(_function(pt, "PTReleaseMemory", ct.HRESULT, _ptr), output)
        return ct.string_at(output, length.value)
