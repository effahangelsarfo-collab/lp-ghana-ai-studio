# -*- coding: utf-8 -*-
"""Static (non-executing) audit of the LP Ghana AI build.

Never imports the app modules (their import-time stdio.detach() breaks pipes).
Uses ast + importlib.util.find_spec + CArchiveReader TOC only.
Writes results incrementally so a hang is visible.
"""
import os, sys, ast, importlib.util, traceback

ROOT = r"C:\Users\DELL\WorkBuddy AI\2026-11-11-15-05-59"
SRC = os.path.join(ROOT, "lp_ghana_src")
EXE = os.path.join(ROOT, "dist", "LPGhanaAI.exe")
OUT = os.path.join(ROOT, "scripts", "build_audit_result.txt")

_f = open(OUT, "w", encoding="utf-8")
def emit(line):
    print(line, flush=True)
    _f.write(line + "\n"); _f.flush()

results = []
def ok(m):   results.append(("OK  ", m))
def warn(m): results.append(("WARN", m))
def fail(m): results.append(("FAIL", m))

emit("=== static build audit start ===")

# ---- 1. syntax check via ast.parse ---------------------------------------
crit = ["lp_ghana_ai_app.py","scripture_parser.py","lp_dispatcher.py",
        "lp_ghana_listener.py","run_lp_ghana_ai.py","rebrand.py",
        os.path.join("lp_ghana_src","openlp","__main__.py")]
for rel in crit:
    p = os.path.join(ROOT, rel)
    try:
        with open(p, "r", encoding="utf-8") as fh:
            ast.parse(fh.read(), filename=rel)
        ok(f"syntax OK: {rel}")
    except SyntaxError as e:
        fail(f"SYNTAX ERROR {rel}: {e}")
emit("syntax checks done")

# ---- 2. hidden imports resolvable (find_spec, no execution) --------------
hidden = ['sqlalchemy','alembic','flask','flask_cors','bs4','chardet','mako',
          'qrcode','qtawesome','qtpy','pygments','requests','waitress',
          'websocket','websockets','win32api','win32gui','win32con','win32com',
          'qdarkstyle','PIL','lxml','packaging','platformdirs','pyodbc','PySide6']
missing = []
for mod in hidden:
    try:
        if importlib.util.find_spec(mod) is None:
            missing.append(mod)
    except Exception as e:
        missing.append(f"{mod} ({e})")
if missing:
    for m in missing: fail(f"hiddenimport NOT found: {m}")
else:
    ok(f"all {len(hidden)} hiddenimports resolvable")
emit("hiddenimport checks done")

# ---- 3. entry point symbol via AST ---------------------------------------
try:
    with open(os.path.join(SRC,"openlp","__main__.py"),"r",encoding="utf-8") as fh:
        tree = ast.parse(fh.read())
    funcs = [n.name for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)]
    if "start" in funcs: ok("openlp.__main__.start() defined")
    else: fail("openlp.__main__.start() NOT defined")
except Exception as e:
    fail(f"openlp __main__ AST check: {e}")
emit("entry symbol check done")

# ---- 4. main() dispatch flags via AST ------------------------------------
try:
    with open(os.path.join(ROOT,"lp_ghana_ai_app.py"),"r",encoding="utf-8") as fh:
        src = fh.read()
    tree = ast.parse(src)
    main_fn = None
    for n in ast.walk(tree):
        if isinstance(n, ast.FunctionDef) and n.name == "main":
            main_fn = n
    if main_fn:
        strings = [n.value for n in ast.walk(main_fn)
                   if isinstance(n, ast.Constant) and isinstance(n.value, str)]
        for flag in ["--headless-check","--run-suite","--run-e2e","--run-lp-ghana"]:
            if flag in strings: ok(f"main() handles {flag}")
            else: fail(f"main() does NOT handle {flag}")
    else:
        fail("main() function not found via AST")

    # check find_project_root frozen branch & _MEIPASS
    if "sys._MEIPASS" in src and "frozen" in src:
        ok("find_project_root has frozen/_MEIPASS handling")
    else:
        fail("no frozen/_MEIPASS handling in app source")

    # check _reconfigure_stdio uses detach
    if ".detach()" in src:
        ok("stdio reconfigure uses detach()")
    else:
        warn("no .detach() found in app source")
except Exception as e:
    fail(f"main() AST check: {e}\n{traceback.format_exc()}")
emit("dispatch checks done")

# ---- 5. spec datas / hiddenimports ---------------------------------------
try:
    spec_path = os.path.join(ROOT,"LPGhanaAI.spec")
    with open(spec_path,"r",encoding="utf-8") as fh: s = fh.read()
    for key in ["('lp_ghana_src', 'lp_ghana_src')","akan_books.py","hiddenimports"]:
        if key in s: ok(f"spec contains {key}")
        else: fail(f"spec MISSING {key}")
except Exception as e:
    fail(f"spec check: {e}")
emit("spec checks done")

# ---- 6. CArchive TOC -----------------------------------------------------
try:
    from PyInstaller.archive.readers import CArchiveReader
    r = CArchiveReader(EXE)
    names = list(r.toc.keys()) if isinstance(r.toc, dict) else list(r.toc)
    j = "\n".join(names)
    for key in ["lp_ghana_ai_app","scripture_parser","akan_books.py"]:
        if key in j: ok(f"archive has {key}")
        else: fail(f"archive MISSING {key}")
    olp = [n for n in names if "openlp" in n.lower()]
    lpg = [n for n in names if "lp_ghana_src" in n]
    ok(f"archive total={len(names)} openlp={len(olp)} lp_ghana_src={len(lpg)}")
except Exception as e:
    fail(f"CArchive inspection failed: {e}\n{traceback.format_exc()}")
emit("archive checks done")

# ---- report --------------------------------------------------------------
nf = sum(1 for s,_ in results if s=="FAIL")
nw = sum(1 for s,_ in results if s=="WARN")
for s,m in results: emit(f"[{s}] {m}")
emit(f"FAILS={nf} WARNS={nw} TOTAL={len(results)}")
_f.close()
