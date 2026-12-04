# -*- coding: utf-8 -*-
"""Verify PyInstaller onefile archive integrity and selected contents."""
import sys
from pathlib import Path

from PyInstaller.archive.readers import CArchiveReader

for raw in sys.argv[1:]:
    exe = Path(raw)
    print("EXE", exe, exe.stat().st_size if exe.exists() else "MISSING", flush=True)
    if not exe.exists():
        continue
    reader = CArchiveReader(str(exe))
    bad = []
    for name in reader.toc:
        try:
            if reader.extract(name) is None:
                bad.append(name)
        except Exception as exc:
            bad.append(f"{name}: {exc}")
    print("ENTRIES", len(reader.toc), "BAD", len(bad), flush=True)
    if bad:
        print("FIRST_BAD", bad[:5], flush=True)
    sample = [name for name in reader.toc if "KJV" in name or "akan_verses" in name]
    print("VERSE_DATA_ENTRIES", sample[:8], flush=True)
