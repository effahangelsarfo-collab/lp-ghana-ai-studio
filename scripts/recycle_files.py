# -*- coding: utf-8 -*-
"""Send files to the Windows Recycle Bin (no permanent delete)."""
import sys
from ctypes import (Structure, byref, c_int, c_uint, c_ushort, c_void_p,
                    c_wchar_p, cast, create_unicode_buffer, windll)


class SHFILEOPSTRUCTW(Structure):
    _fields_ = [
        ("hwnd", c_void_p),
        ("wFunc", c_uint),
        ("pFrom", c_wchar_p),
        ("pTo", c_wchar_p),
        ("fFlags", c_ushort),
        ("fAnyOperationsAborted", c_int),
        ("hNameMappings", c_void_p),
        ("lpszProgressTitle", c_wchar_p),
    ]


FO_DELETE = 3
FOF_ALLOWUNDO = 0x40
FOF_NOCONFIRMATION = 0x10
FOF_SILENT = 0x4

paths = [p for p in sys.argv[1:] if p]
if not paths:
    raise SystemExit("no paths")
raw = "\0".join(paths) + "\0\0"
buffer = create_unicode_buffer(raw)
op = SHFILEOPSTRUCTW()
op.wFunc = FO_DELETE
op.pFrom = cast(buffer, c_wchar_p)
op.fFlags = FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT
result = windll.shell32.SHFileOperationW(0, byref(op))
print("RECYCLE_RC", result, "ABORTED", op.fAnyOperationsAborted)
