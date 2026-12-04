# -*- mode: python ; coding: utf-8 -*-
"""Commercial one-dir build spec for LP Ghana AI Studio.

Build from the project root::

    venv\\Scripts\\python.exe -m PyInstaller --noconfirm --clean LP_Ghana_AI_Studio.spec

The output is ``dist\\LP_Ghana_AI_Studio\\`` and is consumed by installer.iss.

Set ``DEBUG_CONSOLE = True`` for the first build on a new machine so missing
DLLs remain visible, then switch it back to ``False`` for the release build.
Optional packages (PyQt6, cyndilib, soundfile, pyaudio) are collected only when
they are actually installed in the build environment.
"""
import importlib.util
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_data_files, collect_dynamic_libs

ROOT = Path(SPECPATH).resolve()

# ---------------------------------------------------------------------------
# Release / debug toggle
# ---------------------------------------------------------------------------
DEBUG_CONSOLE = False

APP_NAME = "LP Ghana AI Studio"
APP_ICON = None
for _icon_name in ("assets/app.ico", "assets/lp_ghana_icon.ico"):
    _icon = ROOT / _icon_name
    if _icon.is_file():
        APP_ICON = str(_icon)
        break


def available(module_name):
    """True when a module can be imported in the build environment."""
    try:
        return importlib.util.find_spec(module_name) is not None
    except (ImportError, ValueError):
        return False


# ---------------------------------------------------------------------------
# Hidden imports
# ---------------------------------------------------------------------------
hiddenimports = [
    # Local modules that are imported dynamically or by embedded OpenLP paths.
    "paths",
    "songs_data",
    "slides_data",
    "ndi_output",
    "audience_themes",
    "studio_diagnostics",
    "lp_ghana_embed",
    "lp_ghana_unified",
    "lp_ghana_listener",
    "lp_dispatcher",
    "scripture_parser",
    "verse_lookup",
    "akan_bible_bridge",
    "asr_decode",
    "akan_whisper",
    # Qt (the operator UI is PySide6; PyQt6 is supported if installed).
    "PySide6.QtCore",
    "PySide6.QtGui",
    "PySide6.QtWidgets",
    "PySide6.QtNetwork",
    "PySide6.QtMultimedia",
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineWidgets",
    # Offline ASR / Bible import stack.
    "faster_whisper",
    "ctranslate2",
    "tokenizers",
    "huggingface_hub",
    "onnxruntime",
    "numpy",
    "requests",
    "rapidfuzz",
    "openpyxl",
    "openpyxl.reader.excel",
    "openpyxl.styles",
    "openpyxl.worksheet.worksheet",
    "sounddevice",
    "yaml",
    "packaging",
]

OPTIONAL_HIDDEN = [
    "PyQt6",
    "PyQt6.QtCore",
    "PyQt6.QtGui",
    "PyQt6.QtWidgets",
    "cyndilib",
    "cyndilib.fourcc",
    "cyndilib.sender",
    "cyndilib.wrapper",
    "soundfile",
    "pyaudio",
]
hiddenimports.extend(name for name in OPTIONAL_HIDDEN if available(name))

# ---------------------------------------------------------------------------
# Data and binaries
# ---------------------------------------------------------------------------
datas = []
binaries = []

for _module in ("faster_whisper", "ctranslate2", "openpyxl", "sounddevice",
                "tokenizers", "huggingface_hub", "yaml"):
    if not available(_module):
        continue
    _module_datas, _module_binaries, _module_hidden = collect_all(_module)
    datas.extend(_module_datas)
    binaries.extend(_module_binaries)
    hiddenimports.extend(h for h in _module_hidden if h not in hiddenimports)

for _module in ("PyQt6", "cyndilib", "soundfile", "pyaudio"):
    if not available(_module):
        continue
    _module_datas, _module_binaries, _module_hidden = collect_all(_module)
    datas.extend(_module_datas)
    binaries.extend(_module_binaries)
    hiddenimports.extend(h for h in _module_hidden if h not in hiddenimports)

for _module in ("ctranslate2", "faster_whisper", "onnxruntime", "sounddevice"):
    if available(_module):
        binaries.extend(collect_dynamic_libs(_module))


def add_tree(source, destination):
    """Bundle a project directory/file only when it exists."""
    candidate = ROOT / source
    if candidate.exists():
        datas.append((str(candidate), destination))


# Read-only resources. paths.py resolves these from _MEIPASS/exe folder.
add_tree("assets", "assets")
add_tree("lp_ghana_src", "lp_ghana_src")
add_tree("data", "data")
add_tree("models", "models")
add_tree("scripts", "scripts")
add_tree("songs", "songs")
add_tree("slides_decks.json", ".")
add_tree("studio_view_prefs.json", ".")
add_tree(".env.example", ".")
add_tree("requirements.txt", ".")
add_tree("README.txt", ".")
for _icon_name in ("assets/app.ico", "assets/lp_ghana_icon.ico"):
    if (ROOT / _icon_name).is_file():
        add_tree(_icon_name, "assets")

# Avoid bundling unrelated heavyweight stacks; faster-whisper uses CTranslate2.
excludes = [
    "tkinter",
    "matplotlib",
    "torch",
    "tensorflow",
    "pytest",
    "IPython",
    "jupyter",
    "notebook",
]

a = Analysis(
    ["lp_ghana_ai_app.py"],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=APP_NAME,
    icon=APP_ICON,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=DEBUG_CONSOLE,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="LP_Ghana_AI_Studio",
)
