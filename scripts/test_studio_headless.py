# -*- coding: utf-8 -*-
"""Offscreen smoke test for the one-window studio layout."""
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
print("TITLE:", window.windowTitle())
print("MODES:", [window.mode_tabs.tabText(i) for i in range(window.mode_tabs.count())])
print("BOOKS:", window.book_combo.count())
print("VERSES:", window.verse_list.count())
print("PAGES:", window.stack.count())
print("STUDIO_SMOKE: PASSED")
