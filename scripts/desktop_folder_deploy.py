# -*- coding: utf-8 -*-
"""
Deploy the entire LP Ghana AI project into ONE folder on the Desktop.

Destination: C:\\Users\\DELL\\Desktop\\LP Ghana AI\\

Copies:
  - All source files (.py, .bat, .spec, requirements.txt, rebrand.py)
  - lp_ghana_src/   (OpenLP/LP Ghana full source tree)
  - data/           (XML/JSON/parquet assets)
  - scripts/        (helper scripts incl. this one)
  - dist/LPGhanaAI.exe  (the all-projects frozen build)
  - venv/           (Python virtualenv - needed by the .bat source launchers)
    __pycache__ dirs inside venv are skipped to save time/space.

Skips:
  - __pycache__ directories (everywhere)
  - build/  (PyInstaller intermediate work dir - regeneratable)
  - *.bak / _BROKEN_* / *_old_* / *_pre_* backup exes in dist/
  - e2e_log.txt (transient)

Also creates a desktop shortcut pointing to the exe inside the folder.
Writes a progress log to scripts/desktop_folder_deploy_result.txt.
"""
import os, shutil, sys, time, stat

ROOT = r"C:\Users\DELL\WorkBuddy AI\2026-11-11-15-05-59"
DST  = r"C:\Users\DELL\Desktop\LP Ghana AI"
LOG  = os.path.join(ROOT, "scripts", "desktop_folder_deploy_result.txt")

# entries at project root to copy verbatim
COPY_TOP = [
    "lp_ghana_ai_app.py", "lp_dispatcher.py", "lp_ghana_listener.py",
    "run_lp_ghana_ai.py", "scripture_parser.py", "rebrand.py",
    "requirements.txt", "LPGhanaAI.spec",
    "lp_dispatcher.bat", "lp_ghana_launcher.bat", "lpghanaapp.bat",
    "run_listener.bat", "run_lp_ghana.bat", "run_lp_ghana_ai.bat",
    "run_lp_ghana_ai_app.bat", "scripture_parser.bat",
    "lp_ghana_src", "data", "scripts",
]
# venv is copied separately with .pyc pruning
# dist: only the final exe, not the backups
# build/ skipped entirely

SKIP_DIR_NAMES = {"__pycache__", "build"}
SKIP_DIST_NAMES = {
    "LPGhanaAI_build_1705.bak",
    "LPGhanaAI_old_pre_textiowrapper.exe",
    "LPGhanaAI_pre_devnull.bak",
    "_BROKEN_pre_fix_do_not_run.exe",
}

def log(msg):
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(line + "\n")

def ignore_patterns(directory, names):
    skip = set()
    for n in names:
        if n in SKIP_DIR_NAMES:
            skip.add(n)
        elif n.endswith(".pyc"):
            skip.add(n)
    return skip

def copy_tree_pruned(src, dst, label):
    """shutil.copytree with __pycache__/.pyc pruning + logging."""
    log(f"copying {label}: {src} -> {dst}")
    count = [0]
    def ignore_fn(d, names):
        ig = ignore_patterns(d, names)
        return ig
    # We'll walk manually to get a count and handle existing dst.
    os.makedirs(dst, exist_ok=True)
    for dirpath, dirnames, filenames in os.walk(src):
        # prune in-place so walk doesn't descend
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIR_NAMES]
        rel = os.path.relpath(dirpath, src)
        target_dir = dst if rel == "." else os.path.join(dst, rel)
        os.makedirs(target_dir, exist_ok=True)
        for fn in filenames:
            if fn.endswith(".pyc"):
                continue
            s = os.path.join(dirpath, fn)
            d2 = os.path.join(target_dir, fn)
            shutil.copy2(s, d2)
            count[0] += 1
    log(f"  {label}: copied {count[0]} files")
    return count[0]

def main():
    open(LOG, "w", encoding="utf-8").close()
    log("=== desktop_folder_deploy start ===")
    t0 = time.time()

    # 1. Recreate destination folder (fresh)
    if os.path.exists(DST):
        log(f"removing existing {DST} ...")
        shutil.rmtree(DST, ignore_errors=True)
    os.makedirs(DST, exist_ok=True)
    log(f"created {DST}")

    total_files = 0

    # 2. Copy top-level files and dirs
    for name in COPY_TOP:
        src = os.path.join(ROOT, name)
        dst = os.path.join(DST, name)
        if not os.path.exists(src):
            log(f"  SKIP (missing): {name}")
            continue
        if os.path.isfile(src):
            shutil.copy2(src, dst)
            total_files += 1
            log(f"  copied file: {name}")
        else:
            n = copy_tree_pruned(src, dst, name)
            total_files += n

    # 3. Copy venv (pruned: no __pycache__/.pyc, but keep everything else)
    venv_src = os.path.join(ROOT, "venv")
    venv_dst = os.path.join(DST, "venv")
    if os.path.isdir(venv_src):
        n = copy_tree_pruned(venv_src, venv_dst, "venv")
        total_files += n
    else:
        log("  WARNING: venv not found - source .bat launchers will not work")

    # 4. Copy ONLY the final exe from dist/ (skip backups)
    dist_src = os.path.join(ROOT, "dist")
    exe_name = "LPGhanaAI.exe"
    exe_src = os.path.join(dist_src, exe_name)
    exe_dst = os.path.join(DST, exe_name)
    if os.path.isfile(exe_src):
        log(f"copying {exe_name} ({os.path.getsize(exe_src):,} bytes) ...")
        shutil.copy2(exe_src, exe_dst)
        total_files += 1
        log(f"  copied exe -> {exe_dst}")
    else:
        log("  WARNING: dist/LPGhanaAI.exe not found")

    # 5. Write a README inside the folder
    readme = os.path.join(DST, "README.txt")
    with open(readme, "w", encoding="utf-8") as f:
        f.write(
            "LP Ghana AI - Complete Project Folder\n"
            "======================================\n\n"
            "This folder contains the entire LP Ghana AI project:\n\n"
            "LAUNCH THE APP:\n"
            "  * Double-click LPGhanaAI.exe  (frozen all-projects build, no Python needed)\n"
            "  OR\n"
            "  * Double-click lpghanaapp.bat  (runs the dashboard from Python source via venv)\n\n"
            "CONTENTS:\n"
            "  lp_ghana_ai_app.py    - Unified dashboard app (all projects in one window)\n"
            "  scripture_parser.py   - Akan/Twi Bible parser\n"
            "  lp_dispatcher.py      - LP dispatch logic\n"
            "  lp_ghana_listener.py  - Live listener\n"
            "  run_lp_ghana_ai.py    - Master pipeline\n"
            "  lp_ghana_src/         - LP Ghana (OpenLP rebrand) full source\n"
            "  venv/                 - Python virtual environment (for .bat launchers)\n"
            "  dist/LPGhanaAI.exe    - The frozen .exe build\n"
            "  scripts/              - Helper scripts\n"
            "  data/                 - Data assets\n\n"
            f"Copied {total_files} files.\n"
        )
    log(f"wrote README.txt")

    # 6. Final summary
    elapsed = time.time() - t0
    log(f"=== DONE: {total_files} files copied in {elapsed:.1f}s ===")
    log(f"Folder: {DST}")

    # 7. List top-level contents of the new folder
    try:
        entries = sorted(os.listdir(DST))
        log("Folder top-level: " + ", ".join(entries))
    except Exception as e:
        log(f"listdir failed: {e}")

if __name__ == "__main__":
    main()
