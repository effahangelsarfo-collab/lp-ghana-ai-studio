# -*- coding: utf-8 -*-
"""Delete Desktop LP Ghana .bat, copy verified exe to Desktop, write result log."""
import os, shutil, sys, time

LOG = r"C:\Users\DELL\WorkBuddy AI\2026-11-11-15-05-59\scripts\desktop_deploy_result.txt"
DESKTOP = r"C:\Users\DELL\Desktop"
SRC_EXE = r"C:\Users\DELL\WorkBuddy AI\2026-11-11-15-05-59\dist\LPGhanaAI.exe"
DST_EXE = os.path.join(DESKTOP, "LPGhanaAI.exe")

def log(msg):
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(msg + "\n")

# Clear previous log
open(LOG, "w", encoding="utf-8").close()
log(f"[{time.strftime('%H:%M:%S')}] desktop_deploy start")

# 1. Remove any LP Ghana .bat files on the Desktop
bat_names = ["LP Ghana App.bat", "lpghanaapp.bat"]
for name in bat_names:
    p = os.path.join(DESKTOP, name)
    if os.path.exists(p):
        try:
            os.remove(p)
            log(f"DELETED: {name}")
        except Exception as e:
            log(f"FAILED delete {name}: {e}")
    else:
        log(f"not present: {name}")

# 2. Copy the verified exe build to the Desktop (skip if already identical)
try:
    src_sz = os.path.getsize(SRC_EXE)
    if os.path.exists(DST_EXE) and os.path.getsize(DST_EXE) == src_sz:
        log(f"exe already present and same size ({src_sz} bytes) - skip copy")
    else:
        log(f"copying {src_sz} bytes ...")
        shutil.copy2(SRC_EXE, DST_EXE)
        dst_sz = os.path.getsize(DST_EXE)
        log(f"COPIED exe -> Desktop ({dst_sz} bytes)")
except Exception as e:
    log(f"FAILED copy exe: {e}")

# 3. Final listing
try:
    items = sorted(f for f in os.listdir(DESKTOP)
                   if any(k in f.lower() for k in ("lp", "ghana")))
    log("Desktop LP/Ghana items now: " + (", ".join(items) if items else "(none)"))
except Exception as e:
    log(f"listdir failed: {e}")

log(f"[{time.strftime('%H:%M:%S')}] desktop_deploy done")
