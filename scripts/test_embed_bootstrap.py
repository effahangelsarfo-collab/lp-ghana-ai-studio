# -*- coding: utf-8 -*-
"""Headless validation of the in-process LP Ghana embedding path."""
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication  # noqa: E402
import lp_ghana_embed as embed  # noqa: E402

app = QApplication.instance() or QApplication([])
result = embed.bootstrap(ROOT, app, port=4316, enable_api=True)
print("EMBED_OK:", result.get("ok"))
print("EMBED_MSG:", result.get("message"))
if result.get("ok"):
    from openlp.core.common.registry import Registry
    live = Registry().get("live_controller")
    print("LIVE_CONTROLLER:", type(live).__name__ if live else None)
    print("API_PORT:", Registry().get("settings_thread").value("api/port"))
