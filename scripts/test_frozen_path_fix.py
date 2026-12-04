# -*- coding: utf-8 -*-
"""Verify the proposed frozen-path fix resolves all OpenLP dirs correctly."""
import os, sys
ROOT = r"C:\Users\DELL\WorkBuddy AI\2026-11-11-15-05-59"
SRC = os.path.join(ROOT, "lp_ghana_src")
EXE = os.path.join(ROOT, "dist", "LPGhanaAI.exe")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.frozen = True
sys._MEIPASS = ROOT
sys.argv = [EXE]
sys.path.insert(0, SRC)

import openlp
import openlp.core.common.applocation as apploc

# --- THE PROPOSED FIX ---
apploc.get_frozen_path = lambda frozen, non_frozen: non_frozen
# ------------------------

from openlp.core.common.applocation import AppLocation
print("AFTER FIX:")
allok = True
for name, const in [("AppDir", AppLocation.AppDir),
                    ("PluginsDir", AppLocation.PluginsDir),
                    ("LanguageDir", AppLocation.LanguageDir),
                    ("DataDir", AppLocation.DataDir),
                    ("CacheDir", AppLocation.CacheDir)]:
    p = AppLocation.get_directory(const)
    exists = p.exists()
    print(f"  {name:12} = {p}  exists={exists}")
    # AppDir/PluginsDir/LanguageDir must exist inside the bundle;
    # Data/Cache are APPDATA and are created on demand.
    if const in (AppLocation.AppDir, AppLocation.PluginsDir, AppLocation.LanguageDir) and not exists:
        allok = False

# bibles_resources.sqlite path (the concrete broken resource)
bibles = AppLocation.get_directory(AppLocation.PluginsDir) / 'bibles' / 'resources' / 'bibles_resources.sqlite'
print(f"  bibles_resources.sqlite = {bibles}")
print(f"     exists = {bibles.exists()}")
if not bibles.exists():
    allok = False

print("FIX RESULT:", "ALL_OK" if allok else "STILL_BROKEN")
