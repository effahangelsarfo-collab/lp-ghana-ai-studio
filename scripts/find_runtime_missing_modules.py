"""Find ALL modules loaded by the OpenLP import chain that are absent from the bundle.

Strategy: import the exact same graph the LP Ghana tab uses in source mode, capture
set(sys.modules), then compare those module names against the built exe's PYZ +
CArchive contents. Any pure-python module present at runtime but absent from the
bundle would raise ModuleNotFoundError in the frozen build.
"""
import sys, os
from pathlib import Path
from PyInstaller.archive.readers import CArchiveReader, ZlibArchiveReader

ROOT = Path(r"C:\Users\DELL\WorkBuddy AI\2026-11-11-15-05-59")
SRC = ROOT / "lp_ghana_src"
EXE = ROOT / "dist_chardet" / "LPGhanaAI.exe"
sys.path.insert(0, str(SRC))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import openlp.core.common.applocation as apploc
apploc.get_frozen_path = lambda frozen, non_frozen: non_frozen
import openlp.__main__
import chardet.universaldetector

loaded = set(sys.modules.keys())

r = CArchiveReader(str(EXE))
carchive = set(r.toc.keys())
data = r.extract("PYZ.pyz")
tmp = ROOT / "scripts" / "_modcheck.pyz"
tmp.write_bytes(data)
z = ZlibArchiveReader(str(tmp))
toc = z.toc
pyz = set(toc.keys()) if isinstance(toc, dict) else {t[0] for t in toc}
tmp.unlink()
bundle = pyz | carchive

# extension modules like win32api are stored as win32\win32api.pyd
def is_in_bundle(mod):
    if mod in bundle:
        return True
    leaf = mod.split(".")[-1]
    for n in carchive:
        if n.lower().endswith(f"{leaf}.pyd") or n.lower().endswith(f"{leaf}.dll"):
            return True
    return False

missing = sorted(m for m in loaded if m and "." not in m and not is_in_bundle(m))
missing_sub = sorted(m for m in loaded if m and "." in m and not is_in_bundle(m)
                     and m.split(".")[0] not in {"encodings", "importlib"})

print("modules loaded at runtime:", len(loaded))
print("bundle entries:", len(bundle))
print()
print("=== MISSING TOP-LEVEL MODULES ===")
for m in missing:
    print("  ", m)
print()
print("=== MISSING SUBMODULES (first 120) ===")
for m in missing_sub[:120]:
    print("  ", m)
print("  ... total:", len(missing_sub))
