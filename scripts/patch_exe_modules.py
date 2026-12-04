# -*- coding: utf-8 -*-
"""Patch Python modules inside an existing PyInstaller onefile exe.

Used when PyInstaller's Analysis child process cannot run in this environment:
we inject freshly compiled code objects into the exe's PYZ archive and rebuild
the CArchive from the existing entries, preserving native binaries and data.

Usage:
    python scripts/patch_exe_modules.py OLD.exe NEW.exe module.py [module.py ...]
"""
from __future__ import annotations

import os
import struct
import sys
import tempfile
from pathlib import Path

from PyInstaller.archive.readers import CArchiveReader
from PyInstaller.archive.writers import CArchiveWriter, ZlibArchiveWriter
from PyInstaller.loader.pyimod01_archive import (
    PYZ_ITEM_MODULE, PYZ_ITEM_NSPKG, PYZ_ITEM_PKG, ZlibArchiveReader,
)


MODULE_NAMES = {
    "lp_ghana_ai_app.py": "lp_ghana_ai_app",
    "lp_ghana_unified.py": "lp_ghana_unified",
    "lp_ghana_embed.py": "lp_ghana_embed",
    "scripture_parser.py": "scripture_parser",
    "lp_dispatcher.py": "lp_dispatcher",
    "lp_ghana_listener.py": "lp_ghana_listener",
    "run_lp_ghana_ai.py": "run_lp_ghana_ai",
}


def _pylib_name(exe: Path) -> str:
    magic = b"MEI\014\013\012\013\016"
    data = exe.read_bytes()
    pos = data.rfind(magic)
    if pos < 0:
        raise RuntimeError("CArchive cookie not found")
    cookie = struct.unpack("!8sIIII64s", data[pos:pos + 88])
    return cookie[5].rstrip(b"\0").decode("ascii")


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) < 3:
        print(__doc__)
        return 2
    old_exe, new_exe = Path(argv[0]).resolve(), Path(argv[1]).resolve()
    sources = [Path(p).resolve() for p in argv[2:]]
    pylib = _pylib_name(old_exe)
    work = Path(tempfile.mkdtemp(prefix="lp_patch_exe_"))
    print(f"work dir: {work}")

    reader = CArchiveReader(str(old_exe))
    prefix_len = reader._start_offset
    extracted = {}
    for name, (offset, length, ulen, flag, typecode) in reader.toc.items():
        data = reader.extract(name)
        if data is None:
            data = b""
        if isinstance(data, str):
            data = data.encode("utf-8")
        path = work / ("entry_" + str(len(extracted)))
        path.write_bytes(data)
        extracted[name] = (path, bool(flag), typecode)
    options = list(reader.options)
    pyz_name = next((n for n, (_, _, tc) in extracted.items() if tc == "z"), None)
    if not pyz_name:
        raise RuntimeError("PYZ archive not found in CArchive")
    pyz_path = extracted[pyz_name][0]
    print(f"PYZ entry: {pyz_name} ({pyz_path.stat().st_size} bytes), pylib={pylib}")

    pyz = ZlibArchiveReader(str(pyz_path))
    code_dict = {}
    entries = []
    for name, (typecode, _offset, _length) in pyz.toc.items():
        code = pyz.extract(name)
        if typecode == PYZ_ITEM_NSPKG:
            continue
        code_dict[name] = code
        if typecode == PYZ_ITEM_PKG:
            src = name.replace(".", "/") + "/__init__.py"
        else:
            src = name.replace(".", "/") + ".py"
        entries.append((name, src, "PYMODULE"))

    for source in sources:
        module = MODULE_NAMES.get(source.name)
        if not module:
            raise RuntimeError(f"Unknown module file: {source}")
        code = compile(source.read_text(encoding="utf-8"), str(source), "exec")
        if module not in code_dict:
            entries.append((module, source.name, "PYMODULE"))
        code_dict[module] = code
        print(f"injected: {module} <- {source}")

    new_pyz = work / "PYZ-00.pyz"
    ZlibArchiveWriter(str(new_pyz), entries, code_dict)
    print(f"new PYZ: {new_pyz.stat().st_size} bytes")

    new_pkg = work / "PKG"
    c_entries = []
    for name, (path, compress, typecode) in extracted.items():
        src = str(path)
        if typecode == "d":
            src = name.split(":", 1)[0]
        c_entries.append((name if typecode != "d" else name.split(":", 1)[1],
                          src, compress, typecode))
    for option in options:
        c_entries.append((option, "", False, "o"))
    # Replace the PYZ payload with the patched archive.
    for item in c_entries:
        if item[3] == "z":
            item[1] = str(new_pyz)
    CArchiveWriter(str(new_pkg), c_entries, pylib)
    print(f"new PKG: {new_pkg.stat().st_size} bytes")

    tmp = Path(str(new_exe) + ".tmp")
    with old_exe.open("rb") as fsrc, new_pkg.open("rb") as fpkg, tmp.open("wb") as fout:
        fout.write(fsrc.read(prefix_len))
        while True:
            chunk = fpkg.read(4 * 1024 * 1024)
            if not chunk:
                break
            fout.write(chunk)

    verify = CArchiveReader(str(tmp))
    missing = []
    for name in reader.toc:
        try:
            if verify.extract(name) is None:
                missing.append(name)
        except Exception as exc:
            missing.append(f"{name}: {exc}")
    if missing:
        print("VERIFY FAILED:", missing[:10])
        return 1
    tmp.replace(new_exe)
    print(f"OK: {new_exe} ({new_exe.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
