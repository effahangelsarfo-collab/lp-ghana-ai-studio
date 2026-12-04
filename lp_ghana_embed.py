# -*- coding: utf-8 -*-
"""
In-process LP Ghana (OpenLP) embedding for the unified dashboard.

Instead of launching OpenLP as a second top-level process/window, this module
replicates the safe parts of ``openlp.core.app.main()`` / ``OpenLP.run()``
using the *existing* QApplication of the dashboard. The resulting OpenLP
``MainWindow`` is a normal Qt widget, so it can be added as a tab/dock inside
the single unified window. Its HTTP API v2 worker (port 4316 by default) is
started by OpenLP's own ``bootstrap_post_set_up`` hook, so the AI dispatcher
talks to the LP Ghana instance that is visually inside the same window.
"""
from __future__ import annotations

import logging
import sys
from pathlib import Path
from typing import Dict, Optional

import paths

log = logging.getLogger("lp_ghana_embed")


def _stage(message: str) -> None:
    """Write the current embedding stage so a native crash is diagnosable."""
    try:
        paths.log_path("embed_stage.log").write_text(
            f"{message}\n", encoding="utf-8")
    except Exception:
        pass


def prepare_source_path(project_root: Path) -> Path:
    """Put the bundled/source LP Ghana tree on sys.path (frozen-safe)."""
    src = Path(project_root) / "lp_ghana_src"
    if str(src) not in sys.path:
        sys.path.insert(0, str(src))
    try:
        import openlp.core.common.applocation as applocation

        # In a onefile build the source lives under _MEIPASS, while
        # get_frozen_path() would look next to the exe. Always prefer the
        # source-relative path (plugins/, i18n/, bibles_resources.sqlite).
        applocation.get_frozen_path = lambda frozen, non_frozen: non_frozen
    except Exception as exc:  # pragma: no cover - diagnostics only
        log.debug("frozen path patch skipped: %s", exc)
    return src


def bootstrap(project_root: Path, qapp, *, port: int = 4316,
              enable_api: bool = True) -> Dict[str, object]:
    """Build an embedded OpenLP MainWindow and start its Remote API.

    Returns ``{'ok': bool, 'window': MainWindow|None, 'message': str}``.
    Never raises: a failure is reported so the dashboard can fall back to the
    old subprocess mode without breaking the single-window launcher.
    """
    prepare_source_path(project_root)
    _stage("embed: source path ready")
    try:
        from PySide6 import QtCore, QtWidgets

        from openlp.core.app import OpenLP
        from openlp.core.api.deploy import check_for_remote_update  # noqa: F401
        from openlp.core.common.applocation import AppLocation
        from openlp.core.common.path import create_paths
        from openlp.core.common.registry import Registry
        from openlp.core.common.settings import Settings
        from openlp.core.display.screens import ScreenList
        from openlp.core.display.webengine import init_webview_custom_schemes
        from openlp.core.loader import loader
        from openlp.core.resources import qInitResources
        from openlp.core.state import State
        from openlp.core.ui.mainwindow import MainWindow
        _stage("embed: OpenLP imports done")
        # Settings must exist before any OpenLP singleton is created.
        QtWidgets.QApplication.setOrganizationName("LP Ghana")
        QtWidgets.QApplication.setApplicationName("LP Ghana")
        QtWidgets.QApplication.setOrganizationDomain("openlp.org")
        Registry.create()
        settings = Settings()
        # Avoid modal first-run dialogs taking over the unified window.
        if not settings.value("core/has run wizard"):
            settings.setValue("core/has run wizard", True)
        if enable_api:
            settings.setValue("api/port", int(port))
            settings.setValue("api/ip address", "127.0.0.1")
        Registry().register("settings", settings)
        Registry().register("settings_thread", Settings())

        app = OpenLP()
        app.settings = settings
        app.data_dir_lock = None
        Registry().register("application-qt", qapp)
        Registry().register("application", app)
        Registry().set_flag("no_web_server", not enable_api)

        qInitResources()
        create_paths(AppLocation.get_directory(AppLocation.CacheDir))
        try:
            ScreenList.create(qapp)
        except Exception as exc:
            log.debug("ScreenList.create failed (headless?): %s", exc)
        init_webview_custom_schemes()

        Registry().toggle_suppressing()
        _stage("embed: suppressing registry")
        loader()
        _stage("embed: after loader()")
        Registry().toggle_suppressing()
        _stage("embed: registry restored")
        State().flush_preconditions()
        _stage("embed: preconditions flushed")

        window = MainWindow()
        _stage("embed: MainWindow constructed")
        window.installEventFilter(window)
        # Make this widget hostable inside our QTabWidget instead of being a
        # separate top-level window.
        window.setWindowFlags(QtCore.Qt.WindowType.Widget)
        window.setAttribute(QtCore.Qt.WidgetAttribute.WA_DeleteOnClose, False)
        # MainWindow registers itself as 'main_window' in its constructor.

        Registry().execute("bootstrap_initialise")
        _stage("embed: bootstrap_initialise done")
        Registry().execute("bootstrap_post_set_up")   # starts HTTP API v2
        _stage("embed: bootstrap_post_set_up done")
        Registry().execute("bootstrap_completion")
        _stage("embed: bootstrap_completion done")
        return {"ok": True, "window": window,
                "message": "LP Ghana embedded in unified window; API v2 on "
                           f"port {port}" if enable_api else
                           "LP Ghana embedded in unified window"}
    except Exception as exc:
        _stage(f"embed: FAILED {type(exc).__name__}: {exc}")
        log.exception("LP Ghana embedding failed")
        return {"ok": False, "window": None, "message": f"{type(exc).__name__}: {exc}"}


def show_in_container(window, container) -> None:
    """Add an embedded OpenLP MainWindow widget to a Qt container layout."""
    from PySide6.QtWidgets import QLayout

    layout = container.layout()
    if layout is None:
        return
    if isinstance(layout, QLayout):
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
        layout.addWidget(window)
    window.show()
