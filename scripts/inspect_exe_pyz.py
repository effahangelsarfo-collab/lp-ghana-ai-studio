# -*- coding: utf-8 -*-
"""Inspect the PYZ archive inside an existing onefile exe."""
import sys
from pathlib import Path
from PyInstaller.archive.readers import CArchiveReader, ZlibArchiveReader

exe = Path(sys.argv[1])
reader = CArchiveReader(str(exe))
pyz_name = next(name for name, entry in reader.toc.items() if entry[-1] == 'z')
data = reader.extract(pyz_name)
tmp = exe.parent / '_inspect_pyz.pyz'
tmp.write_bytes(data)
pyz = ZlibArchiveReader(str(tmp))
names = list(pyz.toc)
print('PYZ', pyz_name, len(data), 'MODULES', len(names))
for wanted in ('lp_ghana_ai_app', 'lp_ghana_studio', 'verse_lookup',
               'lp_ghana_unified', 'lp_ghana_embed', 'scripture_parser',
               'lp_dispatcher', 'lp_ghana_listener'):
    print(wanted, wanted in names)
tmp.unlink(missing_ok=True)
