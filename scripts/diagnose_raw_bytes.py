"""Inspect raw compressed bytes of failing entries in both exe copies."""
import os, zlib
from PyInstaller.archive.readers import CArchiveReader

FILES = [
    ("DIST", r"C:\Users\DELL\WorkBuddy AI\2026-11-11-15-05-59\dist\LPGhanaAI.exe"),
    ("DESKTOP", r"C:\Users\DELL\Desktop\LP Ghana AI\LPGhanaAI.exe"),
]
NAMES = ["struct", "pyimod01_archive", "lp_ghana_ai_app",
         "MSVCP140_ATOMIC_WAIT.dll", "PIL\\_avif.cp313-win_amd64.pyd", "PYTHONDLL"]

for label, path in FILES:
    print("=" * 66)
    print(label, path)
    r = CArchiveReader(path)
    print("  _start_offset:", getattr(r, "_start_offset", "?"))
    toc = r.toc
    with open(path, "rb") as f:
        for n in NAMES:
            if n not in toc:
                print(" ", n, "not in TOC")
                continue
            off, dlen, ulen, cflag, typ = toc[n]
            f.seek(r._start_offset + off)
            raw = f.read(min(dlen, 32))
            hdr = raw[:2].hex()
            valid = hdr in ("789c", "78da", "7801", "785e")
            print(f"  {n}: off={off} dlen={dlen} ulen={ulen} cflag={cflag} typ={typ}")
            print(f"     raw[:16]={raw[:16].hex()}  zlib_hdr_ok={valid if cflag else 'N/A(uncompressed)'}")
            if cflag:
                try:
                    full = f.read(dlen - min(dlen,32))
                    out = zlib.decompress(raw + full)
                    print(f"     DECOMPRESS OK -> {len(out)} bytes (expected {ulen})")
                except Exception as e:
                    print(f"     DECOMPRESS FAIL: {e}")
