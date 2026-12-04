# -*- coding: utf-8 -*-
"""List CArchive entries and report decompression failures with metadata."""
import sys
from pathlib import Path
from PyInstaller.archive.readers import CArchiveReader

for raw in sys.argv[1:]:
    exe = Path(raw)
    print("EXE", exe, flush=True)
    reader = CArchiveReader(str(exe))
    failures = []
    for name, entry in reader.toc.items():
        try:
            reader.extract(name)
        except Exception as exc:
            failures.append((name, entry[-1], entry[3], entry[1], entry[2], str(exc)))
    print("ENTRIES", len(reader.toc), "FAIL", len(failures), flush=True)
    for row in failures:
        print("FAIL", row, flush=True)
