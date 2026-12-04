# -*- coding: utf-8 -*-
"""Smoke-test LP Ghana embedding inside the studio window."""
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication  # noqa: E402
from lp_ghana_studio import StudioWindow, apply_studio_theme  # noqa: E402

app = QApplication.instance() or QApplication([])
apply_studio_theme(app)
window = StudioWindow()
result = window.embed_lp_ghana()
print("EMBED_RESULT", result, flush=True)
print("EMBED_SMOKE: DONE", flush=True)
