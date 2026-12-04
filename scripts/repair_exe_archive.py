# -*- coding: utf-8 -*-
"""Repair a corrupted PyInstaller onefile archive and inject the studio.

The existing LPGhanaAI.exe has 16 damaged CArchive entries (including
MSVCP140_ATOMIC_WAIT.dll) while its PYZ archive is intact. This script rebuilds
the CArchive from verified source files, injects the new studio modules into
the PYZ, and adds the bundled Bible text files. No PyInstaller Analysis pass is
needed, so it is not affected by the sandbox process kills.
"""
from __future__ import annotations

import marshal
import os
import py_compile
import struct
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("PYINSTALLER_ZLIB_COMPRESSION_LEVEL", "6")

from PyInstaller.archive.readers import CArchiveReader, ZlibArchiveReader
from PyInstaller.archive.writers import CArchiveWriter, ZlibArchiveWriter
from PyInstaller.loader.pyimod01_archive import (
    PYZ_ITEM_MODULE, PYZ_ITEM_NSPKG, PYZ_ITEM_PKG,
)

ROOT = Path(__file__).resolve().parent.parent
PYI = ROOT / "venv" / "Lib" / "site-packages" / "PyInstaller"
RTHOOKS = PYI / "hooks" / "rthooks"
LOADER = PYI / "loader"
STDLIB = Path(os.environ.get(
    "LP_STDLIB_DIR",
    r"C:\Users\DELL\.workbuddy-ai\binaries\python\versions\3.13.12\Lib",
))

# name -> (kind, source)
# kind: pyc = compile source to .pyc before adding as CArchive module 'm'
#       src = add source .py directly as script 's'
#       bin = copy raw bytes
REPLACEMENTS = {
    "struct": ("pyc", STDLIB / "struct.py"),
    "pyimod01_archive": ("pyc", LOADER / "pyimod01_archive.py"),
    "pyimod02_importers": ("pyc", LOADER / "pyimod02_importers.py"),
    "pyimod03_ctypes": ("pyc", LOADER / "pyimod03_ctypes.py"),
    "pyimod04_pywin32": ("pyc", LOADER / "pyimod04_pywin32.py"),
    "pyiboot01_bootstrap": ("src", LOADER / "pyiboot01_bootstrap.py"),
    "pyi_rth_inspect": ("src", RTHOOKS / "pyi_rth_inspect.py"),
    "pyi_rth_pyside6": ("src", RTHOOKS / "pyi_rth_pyside6.py"),
    "pyi_rth_pkgutil": ("src", RTHOOKS / "pyi_rth_pkgutil.py"),
    "pyi_rth_multiprocessing": ("src", RTHOOKS / "pyi_rth_multiprocessing.py"),
    "pyi_rth_setuptools": ("src", RTHOOKS / "pyi_rth_setuptools.py"),
    "lp_ghana_ai_app": ("src", ROOT / "lp_ghana_ai_app.py"),
    "MSVCP140_ATOMIC_WAIT.dll": ("bin", Path(r"C:\Windows\System32\MSVCP140_ATOMIC_WAIT.dll")),
    "PIL\\_avif.cp313-win_amd64.pyd": (
        "bin", ROOT / "venv" / "Lib" / "site-packages" / "PIL" / "_avif.cp313-win_amd64.pyd"),
}

INJECT_MODULES = {
    "lp_ghana_studio": ROOT / "lp_ghana_studio.py",
    "verse_lookup": ROOT / "verse_lookup.py",
}

DATA_FILES = {
    "data/akan_bibles/raw/KJV.zefania.xml":
        ROOT / "data" / "akan_bibles" / "raw" / "KJV.zefania.xml",
    "data/akan_bibles/processed/akan_verses.json":
        ROOT / "data" / "akan_bibles" / "processed" / "akan_verses.json",
    "data/akan_bibles/processed/akan_verses_akuapem.json":
        ROOT / "data" / "akan_bibles" / "processed" / "akan_verses_akuapem.json",
}


def pylib_name(exe: Path) -> str:
    data = exe.read_bytes()
    pos = data.rfind(b"MEI\014\013\012\013\016")
    if pos < 0:
        raise RuntimeError("CArchive cookie not found")
    cookie = struct.unpack("!8sIIII64s", data[pos:pos + 88])
    return cookie[5].rstrip(b"\0").decode("ascii")


def replacement_bytes(name: str, work: Path, counter: list) -> tuple[str, Path]:
    """Return (kind_for_writer, path) for a damaged entry."""
    if name not in REPLACEMENTS:
        # Older PyInstaller runtime hooks no longer shipped in 6.x.
        if name.startswith("pyi_rth_"):
            src = work / f"empty_{name}.py"
            src.write_text("# no-op runtime hook\n", encoding="utf-8")
            return "src", src
        raise RuntimeError(f"No replacement mapping for {name}")
    kind, src = REPLACEMENTS[name]
    if not src.exists():
        if name in ("pyi_rth_pywintypes", "pyi_rth_pythoncom"):
            src = work / f"empty_{name}.py"
            src.write_text("# no-op runtime hook\n", encoding="utf-8")
        else:
            # Older PyInstaller runtime hooks no longer shipped in 6.x.
            if name.startswith("pyi_rth_"):
                src = work / f"empty_{name}.py"
                src.write_text("# no-op runtime hook\n", encoding="utf-8")
            else:
                raise FileNotFoundError(f"Replacement missing for {name}: {src}")
    if kind == "pyc":
        out = work / f"repair_{counter[0]}.pyc"
        counter[0] += 1
        py_compile.compile(str(src), cfile=str(out), doraise=True)
        return "pyc", out
    return kind, src


def build_new_pyz(old_pyz: Path, work: Path) -> Path:
    no_inject = os.environ.get("LP_REPAIR_NO_INJECT") == "1"
    reader = ZlibArchiveReader(str(old_pyz))
    code_dict = {}
    entries = []
    for name, (typecode, _offset, _length) in reader.toc.items():
        if typecode == PYZ_ITEM_NSPKG:
            continue
        code_dict[name] = reader.extract(name)
        if typecode == PYZ_ITEM_PKG:
            src = name.replace(".", "/") + "/__init__.py"
        else:
            src = name.replace(".", "/") + ".py"
        entries.append((name, src, "PYMODULE"))
    if not no_inject:
        for name, src in INJECT_MODULES.items():
            code = compile(src.read_text(encoding="utf-8"), str(src), "exec")
            code_dict[name] = code
            entries.append((name, src.name, "PYMODULE"))
            print(f"INJECT PYZ: {name} <- {src}", flush=True)
    out = work / "PYZ-studio.pyz"
    ZlibArchiveWriter(str(out), entries, code_dict)
    print(f"NEW PYZ: {out.stat().st_size} bytes", flush=True)
    return out


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) != 2:
        print(__doc__)
        return 2
    old_exe, new_exe = Path(argv[0]).resolve(), Path(argv[1]).resolve()
    work = Path(tempfile.mkdtemp(prefix="lp_repair_exe_"))
    print(f"WORK: {work}", flush=True)
    reader = CArchiveReader(str(old_exe))
    prefix_len = reader._start_offset
    pyz_name = next(n for n, e in reader.toc.items() if e[-1] == "z")

    # Extract the intact PYZ before touching the CArchive.
    old_pyz = work / "PYZ-original.pyz"
    old_pyz.write_bytes(reader.extract(pyz_name))
    new_pyz = build_new_pyz(old_pyz, work)

    entries = []
    counter = [0]
    repaired = []
    for name, (offset, length, ulen, flag, typecode) in reader.toc.items():
        try:
            data = reader.extract(name)
        except Exception:
            if name not in REPLACEMENTS and not name.startswith("pyi_rth_"):
                raise RuntimeError(f"Unexpected corrupt entry: {name}")
            kind, src = replacement_bytes(name, work, counter)
            repaired.append(name)
            if kind == "pyc":
                src_path = src
                entry_type = "m"
            elif kind == "src":
                src_path = src
                entry_type = "s"
            else:
                src_path = src
                entry_type = typecode
            entries.append((name, str(src_path), True, entry_type))
            continue
        path = work / f"entry_{len(entries)}"
        path.write_bytes(data)
        if name == pyz_name:
            path = new_pyz
        entries.append((name, str(path), bool(flag), typecode))

    if os.environ.get("LP_REPAIR_NO_INJECT") != "1":
        for name, src in DATA_FILES.items():
            if not src.exists():
                raise FileNotFoundError(src)
            entries.append((name, str(src), True, "x"))
            print(f"ADD DATA: {name}", flush=True)

    for option in reader.options:
        entries.append((option, "", False, "o"))

    new_pkg = work / "PKG-repaired"
    CArchiveWriter(str(new_pkg), entries, pylib_name(old_exe))
    print(f"NEW PKG: {new_pkg.stat().st_size} bytes", flush=True)

    with old_exe.open("rb") as fsrc, new_pkg.open("rb") as fpkg, new_exe.open("wb") as fout:
        fout.write(fsrc.read(prefix_len))
        while True:
            chunk = fpkg.read(4 * 1024 * 1024)
            if not chunk:
                break
            fout.write(chunk)
    print(f"REPAIRED: {name} / {len(repaired)} entries", repaired, flush=True)
    print(f"NEW EXE: {new_exe} ({new_exe.stat().st_size} bytes)", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
