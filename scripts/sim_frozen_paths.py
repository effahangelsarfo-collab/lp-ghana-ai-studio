# -*- coding: utf-8 -*-
"""Simulate the frozen OpenLP environment to verify path resolution.

Mimics what --run-lp-ghana does: sys.frozen=True, sys.argv[0]=exe path,
openlp imported from the bundled lp_ghana_src. Then prints what AppLocation
resolves for AppDir/PluginsDir/LanguageDir and whether those paths exist.
"""
import os, sys
ROOT = r"C:\Users\DELL\WorkBuddy AI\2026-11-11-15-05-59"
SRC = os.path.join(ROOT, "lp_ghana_src")
EXE = os.path.join(ROOT, "dist", "LPGhanaAI.exe")   # pretend exe path
SIM_MEIPASS = ROOT                                   # pretend bundle root ~ project root

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("APPDATA", os.path.join(os.environ.get("USERPROFILE", "C:\\Users\\DELL"), "AppData", "Roaming"))

# Simulate frozen
sys.frozen = True
sys._MEIPASS = SIM_MEIPASS
sys.argv = [EXE]   # --run-lp-ghana sets sys.argv=[sys.argv[0]]

sys.path.insert(0, SRC)
try:
    import openlp
    # Force openlp.__file__ to appear as the bundled location (already true via SRC import)
    from openlp.core.common.applocation import AppLocation, FROZEN_APP_PATH, APP_PATH
    print("openlp.__file__      =", openlp.__file__)
    print("FROZEN_APP_PATH      =", FROZEN_APP_PATH)
    print("APP_PATH             =", APP_PATH)
    for name, const in [("AppDir", AppLocation.AppDir),
                        ("PluginsDir", AppLocation.PluginsDir),
                        ("LanguageDir", AppLocation.LanguageDir),
                        ("DataDir", AppLocation.DataDir),
                        ("CacheDir", AppLocation.CacheDir)]:
        try:
            p = AppLocation.get_directory(const)
            print(f"{name:12} = {p}  exists={p.exists()}")
        except Exception as e:
            print(f"{name:12} ERROR: {type(e).__name__}: {e}")
except Exception as e:
    import traceback
    print("IMPORT/CHECK FAILED:", e)
    traceback.print_exc()
