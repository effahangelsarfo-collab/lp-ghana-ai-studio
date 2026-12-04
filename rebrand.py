#!/usr/bin/env python3
"""Rebrand OpenLP -> LP Ghana (display name only; module paths preserved)."""
import re
from pathlib import Path

ROOT = Path(r"C:/Users/DELL/WorkBuddy AI/2026-11-11-15-05-59/lp_ghana_src")
# Auto-generated compiled resource module: internal Qt resource prefixes must stay "OpenLP".
EXCLUDE_FILES = {ROOT / "openlp" / "core" / "resources.py"}
EXTS = {'.py', '.ui', '.ts', '.desktop', '.toml', '.cfg', '.rst', '.md',
        '.html', '.rc', '.pro', '.json', '.txt', '.qrc', '.xml', '.ini',
        '.css', '.js'}

# Standalone "OpenLP" token only: not preceded by word/dot, not followed by word char.
# This skips suffixed identifiers (OpenLPJSONEncoder, OpenLPToolbar, ...) and
# attribute access (self.OpenLP, UiStrings().OpenLP) which keep their code names.
pattern = re.compile(r'(?<![A-Za-z0-9_.])OpenLP(?![A-Za-z0-9_])')

total_files = 0
total_subs = 0
for p in ROOT.rglob('*'):
    if '.git' in p.parts or p in EXCLUDE_FILES:
        continue
    if p.is_file() and p.suffix in EXTS:
        try:
            data = p.read_text(encoding='utf-8')
        except (UnicodeDecodeError, ValueError):
            continue
        if 'OpenLP' not in data:
            continue
        new, n = pattern.subn('LP Ghana', data)
        if n:
            p.write_text(new, encoding='utf-8')
            total_files += 1
            total_subs += n

# --- Restore the 3 protected spots in app.py (Python identifiers / config path) ---
app_py = ROOT / 'openlp' / 'core' / 'app.py'
t = app_py.read_text(encoding='utf-8')
t = t.replace('class LP Ghana(QtCore.QObject, LogMixin):',
              'class OpenLP(QtCore.QObject, LogMixin):')
t = t.replace('    app = LP Ghana()', '    app = OpenLP()')
t = t.replace("portable_path / 'Data' / 'LP Ghana.ini'",
              "portable_path / 'Data' / 'OpenLP.ini'")
app_py.write_text(t, encoding='utf-8')

print(f"Rebranded {total_files} files with {total_subs} substitutions.")
