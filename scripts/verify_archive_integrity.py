"""Verify every CArchive entry can be decompressed. Run with venv python."""
import sys, os, hashlib, zlib
from PyInstaller.archive.readers import CArchiveReader

TARGETS = [
    r"C:\Users\DELL\WorkBuddy AI\2026-11-11-15-05-59\dist\LPGhanaAI.exe",
    r"C:\Users\DELL\Desktop\LP Ghana AI\LPGhanaAI.exe",
]
CHUNK = 1024 * 1024

def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(CHUNK)
            if not b:
                break
            h.update(b)
    return h.hexdigest()

for path in TARGETS:
    print("=" * 70)
    print("EXE:", path)
    if not os.path.exists(path):
        print("  MISSING")
        continue
    print("  size:", os.path.getsize(path))
    print("  sha256:", sha256(path))
    try:
        r = CArchiveReader(path)
        toc = r.toc
        names = list(toc.keys()) if isinstance(toc, dict) else [t[0] for t in toc]
        print("  entries:", len(names))
    except Exception as e:
        print("  CANNOT OPEN ARCHIVE:", type(e).__name__, e)
        continue

    ok = 0
    fails = []
    for i, name in enumerate(names):
        try:
            data = r.extract(name)
            if data is None:
                fails.append((name, "returned None"))
            else:
                ok += 1
        except Exception as e:
            fails.append((name, f"{type(e).__name__}: {e}"))
        if (i + 1) % 1000 == 0:
            print(f"  ...checked {i+1}/{len(names)}")
    print(f"  decompressed OK: {ok}/{len(names)}")
    print(f"  FAILURES: {len(fails)}")
    for name, err in fails[:40]:
        print("    FAIL:", name, "->", err)
    print("  MSVCP140_ATOMIC_WAIT entry present:",
          any("MSVCP140_ATOMIC_WAIT" in n for n in names))
    for n in names:
        if "MSVCP140_ATOMIC_WAIT" in n:
            print("    entry:", n)
            try:
                d = r.extract(n)
                print("    extract OK, bytes:", len(d) if d else None)
            except Exception as e:
                print("    extract FAILED:", type(e).__name__, e)
