"""Deep-diagnose CArchive corruption: entry metadata, raw headers, copy diff."""
import os, hashlib, struct, zlib, inspect
from PyInstaller.archive.readers import CArchiveReader

DIST = r"C:\Users\DELL\WorkBuddy AI\2026-11-11-15-05-59\dist\LPGhanaAI.exe"
DESK = r"C:\Users\DELL\Desktop\LP Ghana AI\LPGhanaAI.exe"

def sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()

print("=== hash stability (read twice) ===")
for p in (DIST, DESK):
    print(os.path.basename(os.path.dirname(p)), sha(p), sha(p))

print("\n=== byte diff between copies ===")
diffs = 0
first = None
with open(DIST, "rb") as a, open(DESK, "rb") as b:
    off = 0
    while True:
        ba = a.read(1 << 20)
        bb = b.read(1 << 20)
        if not ba and not bb:
            break
        if ba != bb:
            for i, (x, y) in enumerate(zip(ba, bb)):
                if x != y:
                    diffs += 1
                    if first is None:
                        first = off + i
        off += len(ba)
print("differing bytes:", diffs, "first offset:", first)

print("\n=== CArchiveReader.extract source ===")
print(inspect.getsource(CArchiveReader.extract))

print("\n=== failing entry metadata ===")
r = CArchiveReader(DIST)
toc = r.toc
print("toc entry type:", type(toc))
sample_key = list(toc.keys())[0] if isinstance(toc, dict) else None
print("sample key:", sample_key, "value:", toc[sample_key] if sample_key else toc[0])

names_of_interest = [
    "struct", "pyimod01_archive", "lp_ghana_ai_app",
    "MSVCP140_ATOMIC_WAIT.dll", "PIL\\_avif.cp313-win_amd64.pyd",
]
allnames = list(toc.keys()) if isinstance(toc, dict) else [t[0] for t in toc]
for n in names_of_interest:
    if n not in toc:
        print(n, "NOT IN TOC")
        continue
    e = toc[n]
    print("\n", n, "->", e)
    # raw bytes at entry offset
    try:
        start = r.start if hasattr(r, "start") else 0
        with open(DIST, "rb") as f:
            f.seek(start + e.offset)
            raw = f.read(min(e.length, 16))
        print("  first 16 raw bytes:", raw.hex(), repr(raw))
        print("  looks like zlib header:", raw[:2].hex() in ("789c", "78da", "7801", "785e"))
    except Exception as ex:
        print("  raw read error:", type(ex).__name__, ex)

print("\n=== archive cookie ===")
try:
    print(r.cookie)
except Exception as ex:
    print("no cookie attr:", ex)
