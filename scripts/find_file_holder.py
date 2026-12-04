# -*- coding: utf-8 -*-
"""Report processes holding any handle to paths containing the given text."""
import ctypes
import sys
from ctypes import wintypes

ntdll = ctypes.WinDLL("ntdll")
kernel32 = ctypes.WinDLL("kernel32")


class HANDLE_ENTRY(ctypes.Structure):
    _fields_ = [
        ("Object", ctypes.c_void_p),
        ("UniqueProcessId", ctypes.c_size_t),
        ("HandleValue", ctypes.c_size_t),
        ("GrantedAccess", wintypes.ULONG),
        ("CreatorBackTraceIndex", wintypes.USHORT),
        ("ObjectTypeIndex", wintypes.USHORT),
        ("HandleAttributes", wintypes.ULONG),
        ("Reserved", wintypes.ULONG),
    ]


class HANDLE_INFO(ctypes.Structure):
    _fields_ = [("NumberOfHandles", ctypes.c_size_t),
                ("Reserved", ctypes.c_size_t),
                ("Handles", HANDLE_ENTRY * 1)]


kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.DuplicateHandle.argtypes = [
    wintypes.HANDLE, wintypes.HANDLE, wintypes.HANDLE,
    ctypes.POINTER(wintypes.HANDLE), wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.DuplicateHandle.restype = wintypes.BOOL
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.CloseHandle.restype = wintypes.BOOL
kernel32.GetFinalPathNameByHandleW.argtypes = [
    wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD]
kernel32.GetFinalPathNameByHandleW.restype = wintypes.DWORD

needle = (sys.argv[1] if len(sys.argv) > 1 else "LPGhana").lower()
size = 0x20000
for _ in range(8):
    buf = ctypes.create_string_buffer(size)
    status = ntdll.NtQuerySystemInformation(64, buf, size, None)
    if status == 0:
        break
    size *= 2
else:
    raise SystemExit(f"query failed: {status:x}")

info = ctypes.cast(buf, ctypes.POINTER(HANDLE_INFO)).contents
entries = ctypes.cast(ctypes.addressof(info.Handles), ctypes.POINTER(HANDLE_ENTRY))
print("SCANNED", info.NumberOfHandles, flush=True)
seen = set()
for i in range(info.NumberOfHandles):
    e = entries[i]
    if not e.UniqueProcessId:
        continue
    proc = kernel32.OpenProcess(0x40, False, e.UniqueProcessId)
    if not proc:
        continue
    dup = wintypes.HANDLE()
    ok = kernel32.DuplicateHandle(proc, wintypes.HANDLE(e.HandleValue),
                                  kernel32.GetCurrentProcess(), ctypes.byref(dup),
                                  0, False, 0x2)
    kernel32.CloseHandle(proc)
    if not ok:
        continue
    out = ctypes.create_unicode_buffer(2048)
    length = kernel32.GetFinalPathNameByHandleW(dup, out, len(out), 0)
    kernel32.CloseHandle(dup)
    if not length:
        continue
    path = out.value
    if needle in path.lower():
        key = (e.UniqueProcessId, path)
        if key not in seen:
            seen.add(key)
            print("HOLDER", e.UniqueProcessId, repr(path), flush=True)
print("DONE", len(seen), flush=True)
