# -*- coding: utf-8 -*-
"""Investigate the 3 audit FAILs precisely."""
import os, sys, importlib.util, traceback
ROOT = r"C:\Users\DELL\WorkBuddy AI\2026-11-11-15-05-59"
SRC = os.path.join(ROOT, "lp_ghana_src")
EXE = os.path.join(ROOT, "dist", "LPGhanaAI.exe")

# A) Are pygments / pyodbc really missing, or just not importable by name?
for mod in ("pygments", "pyodbc"):
    try:
        spec = importlib.util.find_spec(mod)
        print(f"[A] {mod}: find_spec={spec}")
    except Exception as e:
        print(f"[A] {mod}: find_spec raised {type(e).__name__}: {e}")

# B) Does openlp import pygments / pyodbc at import time (startup critical)?
import ast, os
hits = {m: [] for m in ("pygments", "pyodbc")}
for dirpath, dirs, files in os.walk(SRC):
    dirs[:] = [d for d in dirs if d != "__pycache__"]
    for fn in files:
        if not fn.endswith(".py"):
            continue
        p = os.path.join(dirpath, fn)
        try:
            with open(p, "r", encoding="utf-8", errors="ignore") as fh:
                txt = fh.read()
        except Exception:
            continue
        for m in hits:
            if m in txt:
                rel = os.path.relpath(p, SRC)
                for i, ln in enumerate(txt.splitlines(), 1):
                    if m in ln and ("import" in ln or "import_module" in ln):
                        hits[m].append(f"{rel}:{i}: {ln.strip()}")
for m, lst in hits.items():
    print(f"[B] {m} referenced in openlp source ({len(lst)} import lines):")
    for x in lst[:15]:
        print("     ", x)

# C) Is scripture_parser inside the PYZ (not the CArchive TOC)?
try:
    from PyInstaller.archive.readers import CArchiveReader, ZlibArchiveReader
    r = CArchiveReader(EXE)
    toc = r.toc
    names = list(toc.keys()) if isinstance(toc, dict) else [t[0] for t in toc]
    pyz = [n for n in names if "PYZ" in n]
    print(f"[C] CArchive PYZ entries: {pyz}")
    # find the PYZ file inside the archive and list its TOC
    for n in pyz:
        try:
            data = r.extract(n)
            tmp = os.path.join(ROOT, "scripts", "_tmp_pyz.pyz")
            with open(tmp, "wb") as fh:
                fh.write(data)
            zr = ZlibArchiveReader(tmp)
            ztoc = zr.toc
            znames = list(ztoc.keys()) if isinstance(ztoc, dict) else [t[0] for t in ztoc]
            print(f"[C] PYZ {n}: total={len(znames)} entries")
            for key in ("scripture_parser", "lp_dispatcher", "lp_ghana_listener",
                        "run_lp_ghana_ai", "lp_ghana_ai_app"):
                print(f"[C]   {key}: {'PRESENT' if key in znames else 'MISSING'}")
            os.remove(tmp)
        except Exception as e:
            print(f"[C] PYZ {n} inspect failed: {e}")
except Exception as e:
    print(f"[C] failed: {e}\n{traceback.format_exc()}")
