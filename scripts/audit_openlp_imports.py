"""Find third-party modules imported by OpenLP source that are missing from the bundle.

OpenLP is bundled as datas (not analyzed by PyInstaller), so PyInstaller cannot see
its imports. This scan finds every third-party top-level + submodule import in the
OpenLP tree and reports which are (a) installed in the venv and (b) absent from the
built exe's PYZ/CArchive. Report is written to openlp_import_audit.txt.
"""
import ast, os, sys, sysconfig, importlib.util
from pathlib import Path
from PyInstaller.archive.readers import CArchiveReader, ZlibArchiveReader

ROOT = Path(r"C:\Users\DELL\WorkBuddy AI\2026-11-11-15-05-59")
SRC = ROOT / "lp_ghana_src" / "openlp"
EXE = ROOT / "dist_verify" / "LPGhanaAI.exe"
REPORT = ROOT / "scripts" / "openlp_import_audit.txt"

out = []
def w(s=""):
    out.append(str(s))

# --- collect imports from OpenLP source via AST ---
imports = set()
submodule_imports = set()
for p in SRC.rglob("*.py"):
    try:
        tree = ast.parse(p.read_text(encoding="utf-8", errors="ignore"))
    except Exception:
        continue
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imports.add(alias.name.split(".")[0])
                if "." in alias.name:
                    submodule_imports.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0 and node.module:
                imports.add(node.module.split(".")[0])
                submodule_imports.add(node.module)

# stdlib + local packages to ignore
stdlib = set(sys.stdlib_module_names) | {"__future__"}
local = {"openlp", "lp_ghana_src", "scripts", "tests"}

third_party = sorted(m for m in imports if m not in stdlib and m not in local)

# --- bundle contents ---
r = CArchiveReader(str(EXE))
carchive_names = set(r.toc.keys())
pyzdata = r.extract("PYZ.pyz")
tmppyz = ROOT / "scripts" / "_audit.pyz"
tmppyz.write_bytes(pyzdata)
z = ZlibArchiveReader(str(tmppyz))
ztoc = z.toc
pyz_names = set(ztoc.keys()) if isinstance(ztoc, dict) else {t[0] for t in ztoc}
bundle = carchive_names | pyz_names

w("=" * 72)
w("OPENLP THIRD-PARTY IMPORT AUDIT")
w("=" * 72)
w(f"OpenLP .py files scanned : {sum(1 for _ in SRC.rglob('*.py'))}")
w(f"Distinct top-level imports: {len(imports)}")
w(f"Third-party top-level     : {len(third_party)}")
w(f"Bundle entries (PYZ+CArch): {len(bundle)}")
w()
w("--- third-party top-level packages: installed / in bundle ---")
missing_top = []
for m in third_party:
    installed = bool(importlib.util.find_spec(m)) if m.isidentifier() else False
    inb = m in bundle or any(n == m or n.startswith(m + ".") for n in bundle)
    status = "OK" if inb else ("MISSING" if installed else "not-installed")
    if status == "MISSING":
        missing_top.append(m)
    w(f"  {m:28s} installed={str(installed):5s} bundle={str(inb):5s} {status}")

w()
w("--- explicit submodule imports (dotted) absent from bundle but installed ---")
missing_sub = []
for sm in sorted(submodule_imports):
    top = sm.split(".")[0]
    if top in stdlib or top in local:
        continue
    if sm in bundle:
        continue
    # check the full dotted module is importable in venv
    try:
        spec = importlib.util.find_spec(sm)
    except Exception:
        spec = None
    if spec is not None:
        missing_sub.append(sm)
        w(f"  {sm}")

w()
w("=== MISSING TOP-LEVEL: " + ", ".join(missing_top) + " ===")
w("=== MISSING SUBMODULES: " + ", ".join(missing_sub) + " ===")

try:
    tmppyz.unlink()
except Exception:
    pass

REPORT.write_text("\n".join(out), encoding="utf-8")
print("\n".join(out[-80:]))
