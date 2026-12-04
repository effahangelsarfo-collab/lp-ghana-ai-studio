# -*- coding: utf-8 -*-
"""Comprehensive static audit of the LP Ghana AI frozen build.

Checks:
  1. py_compile every build-critical source file
  2. import every hiddenimport declared in the spec
  3. verify key entry-point symbols exist (openlp.__main__.start, etc.)
  4. simulate frozen mode (sys.frozen + sys._MEIPASS) and exercise find_project_root
  5. inspect the built exe's CArchive TOC for required bundled entries
  6. verify argparse dispatch flags handled in main()
"""
import os, sys, py_compile, importlib, traceback

ROOT = r"C:\Users\DELL\WorkBuddy AI\2026-11-11-15-05-59"
SRC = os.path.join(ROOT, "lp_ghana_src")
EXE = os.path.join(ROOT, "dist", "LPGhanaAI.exe")

results = []
def ok(msg):    results.append(("OK  ", msg))
def warn(msg):  results.append(("WARN", msg))
def fail(msg):  results.append(("FAIL", msg))

# ---- 1. py_compile -------------------------------------------------------
crit = [
    "lp_ghana_ai_app.py", "scripture_parser.py", "lp_dispatcher.py",
    "lp_ghana_listener.py", "run_lp_ghana_ai.py", "rebrand.py",
]
for rel in crit:
    p = os.path.join(ROOT, rel)
    try:
        py_compile.compile(p, doraise=True)
        ok(f"py_compile {rel}")
    except Exception as e:
        fail(f"py_compile {rel}: {e}")

openlp_main = os.path.join(SRC, "openlp", "__main__.py")
try:
    py_compile.compile(openlp_main, doraise=True)
    ok("py_compile openlp/__main__.py")
except Exception as e:
    fail(f"py_compile openlp/__main__.py: {e}")

# ---- 2. hidden imports ---------------------------------------------------
hidden = ['sqlalchemy','alembic','flask','flask_cors','bs4','chardet','mako',
          'qrcode','qtawesome','qtpy','pygments','requests','waitress',
          'websocket','websockets','win32api','win32gui','win32con','win32com',
          'qdarkstyle','PIL','lxml','packaging','platformdirs','pyodbc',
          'PySide6']
missing = []
for mod in hidden:
    try:
        importlib.import_module(mod)
    except Exception as e:
        missing.append(f"{mod}: {e}")
if missing:
    for m in missing:
        fail(f"hiddenimport NOT importable: {m}")
else:
    ok(f"all {len(hidden)} hiddenimport modules import OK")

# ---- 3. entry point symbols ---------------------------------------------
sys.path.insert(0, SRC)
try:
    import openlp.__main__ as m
    if hasattr(m, "start") and callable(m.start):
        ok("openlp.__main__.start() present and callable")
    else:
        fail("openlp.__main__.start() missing/not callable")
except Exception as e:
    fail(f"import openlp.__main__ failed: {e}")

# ---- 4. frozen-mode simulation ------------------------------------------
try:
    import lp_ghana_ai_app as app
    orig_frozen = getattr(sys, "frozen", False)
    orig_meipass = getattr(sys, "_MEIPASS", None)
    sys.frozen = True
    sys._MEIPASS = SRC  # point at the source root which has lp_ghana_src? no: SRC already has openlp
    # find_project_root returns _MEIPASS in frozen mode; verify it doesn't crash
    root = app.find_project_root()
    ok(f"frozen find_project_root() -> {root}")
    # restore
    if orig_frozen: sys.frozen = orig_frozen
    else: delattr(sys, "frozen")
    if orig_meipass is not None: sys._MEIPASS = orig_meipass
    elif hasattr(sys, "_MEIPASS"): delattr(sys, "_MEIPASS")
except Exception as e:
    fail(f"frozen-mode simulation failed: {e}\n{traceback.format_exc()}")

# ---- 5. dispatch flags in main() ----------------------------------------
try:
    import inspect
    src = inspect.getsource(app.main)
    for flag in ["--headless-check", "--run-suite", "--run-e2e", "--run-lp-ghana"]:
        if flag in src:
            ok(f"main() handles {flag}")
        else:
            fail(f"main() does NOT handle {flag}")
except Exception as e:
    fail(f"could not inspect main(): {e}")

# ---- 6. CArchive TOC inspection -----------------------------------------
try:
    from PyInstaller.archive.readers import CArchiveReader
    r = CArchiveReader(EXE)
    names = list(r.toc.keys()) if isinstance(r.toc, dict) else list(r.toc)
    joined = "\n".join(names)
    required = [
        "lp_ghana_ai_app", "scripture_parser", "lp_dispatcher",
        "lp_ghana_listener", "run_lp_ghana_ai",
        "akan_books.py",
    ]
    for key in required:
        if key in joined:
            ok(f"archive contains {key}")
        else:
            fail(f"archive MISSING {key}")
    olp = [n for n in names if "openlp" in n.lower()]
    lpg = [n for n in names if "lp_ghana_src" in n]
    ok(f"archive entries: total={len(names)}, openlp={len(olp)}, lp_ghana_src={len(lpg)}")
    # check openlp/__main__ present
    if any("openlp" in n and "__main__" in n for n in names):
        ok("archive contains openlp __main__")
    else:
        warn("archive: openlp __main__ not obvious in TOC (may be inside PYZ)")
except Exception as e:
    fail(f"CArchive inspection failed: {e}\n{traceback.format_exc()}")

# ---- report --------------------------------------------------------------
print("\n" + "=" * 78)
print("BUILD STATIC AUDIT RESULTS")
print("=" * 78)
n_fail = n_warn = 0
for status, msg in results:
    print(f"[{status}] {msg}")
    if status == "FAIL": n_fail += 1
    elif status == "WARN": n_warn += 1
print("=" * 78)
print(f"FAILS={n_fail}  WARNS={n_warn}  TOTAL={len(results)}")
with open(os.path.join(ROOT, "scripts", "build_audit_result.txt"), "w", encoding="utf-8") as f:
    f.write("\n".join(f"[{s}] {m}" for s, m in results))
    f.write(f"\nFAILS={n_fail} WARNS={n_warn}\n")
