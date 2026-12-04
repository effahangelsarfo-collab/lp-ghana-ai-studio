# -*- coding: utf-8 -*-
"""
LP Ghana AI -- Unified Control Application
=========================================

A single PySide6 window that brings every component of the LP Ghana AI project
together so you can test them as one system:

    scripture_parser.py      fuzzy scripture + intent (Command Gate) parser
    lp_dispatcher.py         LP Ghana Remote API v2 client (live/preview/cooldown)
    lp_ghana_listener.py     faster-whisper GPU ASR + microphone capture
    lp_ghana_unified.py      the ONE orchestrator: ASR -> parse -> LP Ghana LIVE
    lp_ghana_src/            LP Ghana itself (OpenLP rebrand), launched as a subprocess

The old ``LiveWorker``/``MasterPipeline`` GUI path has been removed: both the
"alongside" and "embedded" modes now go through :mod:`lp_ghana_unified`.

Tabs
----
    Dashboard      : one-click "launch LP Ghana", connection probe, "Run all tests".
    Manual Test    : type a phrase -> see parsed reference, intent, payload, API result.
    Live Listener  : start the real-time mic+GPU pipeline (or a safe mock replay).
    Unit Tests     : run the three offline suites (parser / dispatcher / listener).
    Integration    : run the full chain end-to-end and report one consolidated result.
    LP Ghana       : start/stop the LP Ghana subprocess and watch its console.

This is the "compile everything into one application" entry point. Every tab
exercises the same modules used by the standalone scripts, so what you see here
is exactly what the standalone ``lp_ghana_unified`` / ``lp_dispatcher`` /
``scripture_parser`` modules do.

Launch
------
    run_lp_ghana_ai_app.bat
    or:  .\\venv\\Scripts\\python.exe lp_ghana_ai_app.py
"""

from __future__ import annotations

# Qt/QtWebEngine driver workarounds must be set before PySide6 is imported.
import os as _os
_os.environ.setdefault("QTWEBENGINE_DISABLE_SANDBOX", "1")
_os.environ.setdefault(
    "QTWEBENGINE_CHROMIUM_FLAGS",
    "--disable-gpu --no-sandbox --disable-dev-shm-usage")
_os.environ.setdefault("QT_OPENGL", "software")

import io
import json
import logging
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Optional

# Install crash capture before Qt/OpenLP/faster-whisper imports. This writes
# Python thread exceptions and native fatal signals to crash_debug.log even
# when the app was launched by pythonw with no console attached.
_APP_ROOT = Path(__file__).resolve().parent
if str(_APP_ROOT) not in sys.path:
    sys.path.insert(0, str(_APP_ROOT))
import paths  # noqa: E402 - must be importable before diagnostics

_APP_ROOT = paths.bundled_dir()
if str(_APP_ROOT) not in sys.path:
    sys.path.insert(0, str(_APP_ROOT))
paths.prepare_user_data()
from studio_diagnostics import install_crash_diagnostics  # noqa: E402
_CRASH_LOG_PATH = install_crash_diagnostics(log_name="crash_debug.log")

# ---------------------------------------------------------------------------
# Global UTF-8 stdio reconfiguration (entry point)
# ---------------------------------------------------------------------------
# On Windows the console defaults to a legacy ANSI codepage (e.g. cp1252),
# which cannot encode Akan characters such as ɛ (U+025B) and ɔ (U+025C).
# Printing them raises ``UnicodeEncodeError: 'charmap' codec can't encode
# character ...``. Rewrapping stdout/stderr in UTF-8 TextIOWrappers here makes
# every print() across the whole app UTF-8 safe.
#
# IMPORTANT: we use ``stream.detach()`` (not ``stream.buffer``) to obtain the
# underlying binary buffer. Wrapping ``stream.buffer`` directly leaves the old
# TextIOWrapper owning that buffer; once it is garbage-collected it *closes*
# the shared buffer, which then breaks the new wrapper with
# "ValueError: I/O operation on closed file." ``detach()`` transfers ownership
# cleanly. We also keep a reference to the old wrappers so they are never
# collected prematurely.
#
# The loop is guarded so it never crashes:
#   * ``sys.stdout``/``sys.stderr`` are ``None`` in a windowed/frozen ``.exe``
#     (``--windowed`` PyInstaller builds have no console) -> skip.
#   * any failure is swallowed so the app always starts.
_OLD_STD_STREAMS = []
_UTF8_STREAMS_OK = set()


def _write_crash_log(kind: str, text: str) -> None:
    """Persist otherwise invisible failures in windowed/pythonw launches."""
    try:
        target = paths.log_path("studio_crash.log")
        with target.open("a", encoding="utf-8") as handle:
            handle.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {kind}\n{text}\n")
    except Exception:
        pass


_ORIGINAL_EXCEPTHOOK = sys.excepthook
_ORIGINAL_THREAD_EXCEPTHOOK = getattr(threading, "excepthook", None)


def _studio_excepthook(exc_type, exc_value, exc_tb):
    import traceback
    _write_crash_log("UNCAUGHT_EXCEPTION",
                     "".join(traceback.format_exception(exc_type, exc_value, exc_tb)))
    # Chain to studio_diagnostics' hook so crash_debug.log is also written.
    if callable(_ORIGINAL_EXCEPTHOOK):
        _ORIGINAL_EXCEPTHOOK(exc_type, exc_value, exc_tb)


sys.excepthook = _studio_excepthook
try:
    def _thread_excepthook(args):
        import traceback
        _write_crash_log("THREAD_EXCEPTION",
                         "".join(traceback.format_exception(args.exc_type,
                                                            args.exc_value,
                                                            args.exc_traceback)))
        # Never swallow the durable hook installed at startup.
        if callable(_ORIGINAL_THREAD_EXCEPTHOOK):
            _ORIGINAL_THREAD_EXCEPTHOOK(args)
    threading.excepthook = _thread_excepthook
except Exception:
    pass


def _apply_utf8_reconfigure() -> None:
    """Documented UTF-8 fix: reconfigure both streams at startup.

    ``sys.stdout.reconfigure(encoding='utf-8', errors='replace')`` (and the
    stderr equivalent) is the primary safety net for Akan characters. The
    detach-based wrapper below is kept as the fallback for frozen/windowed
    builds where reconfigure is unavailable or the streams are None.
    """
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    for _name in ("stdout", "stderr"):
        _stream = getattr(sys, _name, None)
        reconfigure = getattr(_stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
                _UTF8_STREAMS_OK.add(_name)
            except Exception:
                pass


def _reconfigure_stdio_to_utf8() -> None:
    """Rewrap only streams that ``reconfigure`` could not make UTF-8."""
    for _name in ("stdout", "stderr"):
        if _name in _UTF8_STREAMS_OK:
            continue
        _stream = getattr(sys, _name, None)
        if _stream is None:
            continue
        if not (hasattr(_stream, "detach") or hasattr(_stream, "buffer")):
            continue
        try:
            if hasattr(_stream, "detach"):
                _src = _stream.detach()
            else:
                _src = _stream.buffer
            _new = io.TextIOWrapper(_src, encoding="utf-8", errors="replace")
        except Exception:
            continue
        _OLD_STD_STREAMS.append(_stream)  # keep ref: avoid premature GC/close
        setattr(sys, _name, _new)


def _ensure_stdio_not_none() -> None:
    """A windowed/.exe build has no console, so stdout/stderr can be None.

    Give them a devnull sink so any ``print()`` (e.g. from LP Ghana's logging
    or our own test output) never raises ``AttributeError: 'NoneType' ...``.
    """
    for _name in ("stdout", "stderr"):
        if getattr(sys, _name, None) is None:
            try:
                _sink = io.TextIOWrapper(
                    open(os.devnull, "wb"), encoding="utf-8", errors="replace")
                _OLD_STD_STREAMS.append(_sink)
                setattr(sys, _name, _sink)
            except Exception:
                pass


_apply_utf8_reconfigure()
_reconfigure_stdio_to_utf8()
_ensure_stdio_not_none()

from PySide6.QtCore import (QCoreApplication, QObject, QThread, QTimer, Qt,
                            Signal)
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QApplication, QComboBox, QGroupBox, QHBoxLayout, QHeaderView, QLabel,
    QLineEdit, QMainWindow, QPlainTextEdit, QPushButton, QTabWidget, QTextEdit,
    QVBoxLayout, QWidget, QCheckBox, QSpinBox, QMessageBox,
)

import scripture_parser as parser_module
import lp_dispatcher as dispatcher_module
import lp_ghana_listener as listener_module
import lp_ghana_unified as unified_module
import lp_ghana_embed as embed_module

def find_project_root() -> Path:
    """Return the read-only bundle/project root via the central resolver."""
    return paths.bundled_dir()


PROJECT_DIR = find_project_root()
LP_GHANA_SRC = PROJECT_DIR / "lp_ghana_src"

# When frozen, make the bundled LP Ghana (OpenLP) source importable so the
# "LP Ghana" tab can launch it via this exe's own Python runtime. We bundle the
# whole lp_ghana_src folder as data, so openlp resolves to real on-disk files
# (its resource loading relies on the package directory being present on disk).
if getattr(sys, "frozen", False) and LP_GHANA_SRC.exists():
    if str(LP_GHANA_SRC) not in sys.path:
        sys.path.insert(0, str(LP_GHANA_SRC))


def find_venv_python() -> "str | None":
    if paths.is_frozen():
        return None  # the bundled runtime is the only interpreter
    cand = PROJECT_DIR / "venv" / "Scripts" / "python.exe"
    return str(cand) if cand.exists() else None


PY = find_venv_python()


def _self_cmd(*args: str) -> list:
    """Build a command that re-invokes this app.

    When frozen into an .exe, ``sys.executable`` *is* the app, so no script is
    needed. In normal execution we must pass the script path explicitly.
    """
    if getattr(sys, "frozen", False):
        return [sys.executable, *args]
    return [sys.executable, str(Path(__file__).resolve()), *args]


# Self-contained test runners: the frozen .exe re-invokes *itself* with these
# flags, so the unit/integration tabs need no external Python interpreter.
UNIT_TEST_CMDS = [
    _self_cmd("--run-suite", "scripture_parser"),
    _self_cmd("--run-suite", "lp_dispatcher"),
    _self_cmd("--run-suite", "listener"),
]
# The headless dual-slide (e2e) check needs the full dev environment (LP Ghana
# source + venv), so it is best-effort: included only when a venv Python is
# found alongside the app. The simulated-phrase check now exercises the SAME
# unified live-dispatch path used by the Start control.
INTEGRATION_CMDS = list(UNIT_TEST_CMDS)
INTEGRATION_CMDS.append(_self_cmd("--unified-check"))
if PY:
    INTEGRATION_CMDS += [
        [PY, "scripts/test_gui_e2e.py"],
    ]


# ---------------------------------------------------------------------------
# Workers
# ---------------------------------------------------------------------------
class SubprocessRunner(QThread):
    """Run a list of command lines, streaming their stdout to the GUI."""

    log = Signal(str)
    done = Signal(bool, str)

    def __init__(self, commands,
                 cwd=str(paths.user_data_root() if paths.is_frozen()
                         else PROJECT_DIR)):
        super().__init__()
        self.commands = commands
        self.cwd = cwd
        self._abort = threading.Event()

    def abort(self):
        self._abort.set()

    def run(self):
        total_ok = True
        summaries = []
        for cmd in self.commands:
            if self._abort.is_set():
                break
            self.log.emit(f"\n$ {' '.join(cmd)}\n" + "-" * 64)
            try:
                proc = subprocess.Popen(
                    cmd, cwd=self.cwd, stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT, text=True, bufsize=1,
                    encoding="utf-8", errors="replace",
                    env=os.environ.copy())
            except Exception as exc:  # pragma: no cover - environment issue
                self.log.emit(f"FAILED to start: {exc}")
                total_ok = False
                continue
            last_line = ""
            for raw in proc.stdout:
                line = raw.rstrip("\n")
                if line:
                    last_line = line
                self.log.emit(line)
                if self._abort.is_set():
                    proc.terminate()
                    break
            proc.wait()
            ok = proc.returncode == 0
            total_ok = total_ok and ok
            summaries.append(f"{'PASS' if ok else 'FAIL'} rc={proc.returncode}: "
                             f"{' '.join(cmd[1:])}")
            if last_line:
                self.log.emit(f"-> {last_line}")
        self.done.emit(total_ok, "\n".join(summaries))


class ManualWorker(QThread):
    """Parse one phrase and dispatch it (preview / live / dry-run)."""

    log = Signal(str)
    result = Signal(dict)

    def __init__(self, text, mode, dry_run, dialect, host, dual):
        super().__init__()
        self.text = text
        self.mode = mode
        self.dry_run = dry_run
        self.dialect = dialect
        self.host = host
        self.dual = dual

    def run(self):
        try:
            if self.mode == "live":
                # Manual live sends go through the SAME unified projection
                # path as a spoken verse (no second HTTP client).
                cfg = unified_module.UnifiedConfig.from_env(
                    host=self.host, dialect=self.dialect,
                    dry_run=self.dry_run, embedded=False,
                    verify_live=not self.dry_run)
                result = unified_module.project_phrase(
                    self.text, cfg,
                    lambda event: self.log.emit(event.line()))
                self.result.emit({"result": result})
                return
            dconfig = dispatcher_module.DispatcherConfig.from_env(host=self.host)
            disp = dispatcher_module.LPGhanaDispatcher(
                dconfig.host, token=dconfig.token, username=dconfig.username,
                password=dconfig.password, auth=dconfig.auth,
                timeout=dconfig.timeout, cooldown_seconds=dconfig.cooldown,
                dry_run=self.dry_run or dconfig.dry_run, dual=self.dual,
                english_bible=dconfig.english_bible, akan_bible=dconfig.akan_bible,
                console=lambda line: self.log.emit(line))
            state = disp.prepare()
            self.log.emit(f"[CONN] connected={state['connected']} "
                          f"auth_required={state['auth_required']} "
                          f"bibles_plugin={state['bibles_plugin']} "
                          f"target_supported={state.get('target_supported')}")

            match, intent = parser_module.parse_with_intent(
                self.text, dialect=self.dialect)
            if match is None:
                self.log.emit(f"[SKIP] no scripture reference in {self.text!r}")
                self.result.emit({"error": "no reference found"})
                return
            self.log.emit(f"[VERSE] {match.search_text} | {match.akan_display} | "
                          f"lang={match.language} dual={match.dual} score={match.score}")
            self.log.emit(f"[MODE ] {intent.mode} "
                          f"{'-> projector' if intent.auto_live else '-> preview only'}")

            force_mode = (dispatcher_module.MODE_LIVE if intent.auto_live
                          else dispatcher_module.MODE_PREVIEW)
            if self.mode != "auto":
                force_mode = self.mode
            res = disp.send(match, force_mode, dual=self.dual, ignore_cooldown=True)
            self.log.emit(f"[API  ] {force_mode.upper():7} {res.reference} -> {res.label} "
                          f"({res.latency_ms:.0f} ms)")
            self.result.emit({
                "match": match.to_dict(),
                "intent": intent.to_dict(),
                "payload": res.payload,
                "result": res.to_dict(),
            })
        except Exception as exc:
            self.log.emit(f"[ERROR] {exc}")
            self.result.emit({"error": str(exc)})


class UnifiedLiveWorker(QThread):
    """The single listener control: ASR -> parser -> LP Ghana LIVE.

    This replaces the old ``LiveWorker`` + ``MasterPipeline`` path. Every
    detected verse is forced to MODE_LIVE by ``UnifiedProjector``; the intent
    gate is reported but can no longer downgrade a spoken verse to preview.
    """

    stage = Signal(str, str, str)  # stage, text, json data
    finished = Signal()

    def __init__(self, settings: dict):
        super().__init__()
        self.settings = settings
        self.listener = None

    def request_stop(self):
        if self.listener is not None:
            self.listener.stop()

    def run(self):
        try:
            dconfig = dispatcher_module.DispatcherConfig.from_env(
                host=self.settings.get("host"))
            cfg = unified_module.UnifiedConfig.from_env(
                backend=self.settings.get("backend", "whisper"),
                phrases=self.settings.get("phrases", []),
                model=self.settings.get("model", "small"),
                device=self.settings.get("asr_device", "cuda"),
                compute_type=self.settings.get("compute_type", "int8"),
                dialect=self.settings.get("dialect", "asante_twi"),
                host=dconfig.host,
                ws_url=self.settings.get("ws_url", "ws://localhost:9000"),
                token=dconfig.token, username=dconfig.username,
                password=dconfig.password, auth=dconfig.auth,
                english_bible=dconfig.english_bible,
                akan_bible=dconfig.akan_bible,
                dry_run=self.settings.get("dry_run", False),
                embedded=False,
                verify_live=not self.settings.get("dry_run", False),
            )

            def on_event(event):
                self.stage.emit(
                    event.stage, event.text,
                    json.dumps(event.data, ensure_ascii=False, default=str))

            self.listener = unified_module.UnifiedListener(cfg, on_event)
            self.listener.start()
        except Exception as exc:
            self.stage.emit(unified_module.ERROR, f"Live listener crashed: {exc}", "{}")
        finally:
            self.finished.emit()


class LpGhanaLauncher(QThread):
    """Start the LP Ghana subprocess and stream its console output."""

    log = Signal(str)
    state = Signal(str)  # "starting" | "running" | "stopped" | "error"

    def __init__(self, autostart: bool = False, status_file: str = "",
                 settings: Optional[dict] = None):
        super().__init__()
        self.proc = None
        self._stop = threading.Event()
        self.autostart = autostart
        self.status_file = status_file
        self.settings = settings or {}

    def run(self):
        if not LP_GHANA_SRC.exists():
            self.log.emit(f"LP Ghana source not found at {LP_GHANA_SRC}")
            self.state.emit("error")
            return
        self.log.emit(f"Launching LP Ghana from {LP_GHANA_SRC} ...")
        self.state.emit("starting")
        env = os.environ.copy()
        if self.autostart:
            # One configuration drives both the alongside and embedded modes.
            env.update(unified_module.embedded_environment(
                self.settings, self.status_file))
        try:
            if getattr(sys, "frozen", False):
                # The frozen exe re-invokes itself in a special mode that runs
                # OpenLP's main() using the bundled source + this exe's runtime.
                cmd = [sys.executable, "--run-lp-ghana"]
                if self.autostart:
                    cmd.append("--unified-autostart")
            else:
                cmd = [PY, "-m", "openlp"]
            self.proc = subprocess.Popen(
                cmd, cwd=str(LP_GHANA_SRC),
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, bufsize=1, encoding="utf-8", errors="replace",
                env=env)
        except Exception as exc:
            self.log.emit(f"Could not start LP Ghana: {exc}")
            self.state.emit("error")
            return
        self.state.emit("running")
        try:
            # A windowed frozen subprocess has no console, so stdout may be None.
            stream = self.proc.stdout
            if stream is not None:
                for raw in stream:
                    self.log.emit(raw.rstrip("\n"))
                    if self._stop.is_set():
                        break
            else:
                self.log.emit("(LP Ghana console output is not captured in this build)")
            self.proc.wait()
        except Exception as exc:
            self.log.emit(f"LP Ghana output stream ended: {exc}")
        finally:
            self.state.emit("stopped")

    def stop(self):
        self._stop.set()
        if self.proc is not None:
            try:
                self.proc.terminate()
                self.proc.wait(timeout=5)
            except Exception:
                try:
                    self.proc.kill()
                except Exception:
                    pass


# ---------------------------------------------------------------------------
# Theme -- refined dark / gold (matches lp_ghana_studio.apply_studio_theme)
# ---------------------------------------------------------------------------
LEMON_GREEN = "#D4AF37"     # legacy name, now warm gold
APP_BLACK = "#121417"
PANEL_BLACK = "#181B20"
WHITE = "#F3F4F6"
GOLD_LIGHT = "#E5C158"
BORDER = "#232833"
TEXT_MUTED = "#9CA3AF"


def apply_theme(app: QApplication) -> None:
    """Legacy window theme - same palette as the Studio window."""
    app.setStyleSheet(f"""
        QWidget {{ background: {APP_BLACK}; color: {WHITE};
                  font-family: 'Segoe UI', 'Inter', sans-serif; font-size: 10pt; }}
        QMainWindow, QTabWidget::pane {{ background: {APP_BLACK}; }}
        QTabBar::tab {{ background: transparent; color: {TEXT_MUTED};
                       border: none; border-bottom: 2px solid transparent;
                       padding: 9px 18px; }}
        QTabBar::tab:selected {{ color: {WHITE}; font-weight: 600;
                                border-bottom: 2px solid {LEMON_GREEN}; }}
        QTabBar::tab:hover:!selected {{ color: {WHITE}; }}
        QPushButton {{ background: {PANEL_BLACK}; color: {WHITE};
                      border: 1px solid {BORDER}; border-radius: 7px;
                      padding: 6px 12px; min-height: 18px; }}
        QPushButton:hover {{ background: #20242C; border-color: #3A4150; }}
        QPushButton:disabled {{ color: #6B7280; border-color: #232833; }}
        QPushButton:checked {{ color: {GOLD_LIGHT}; border-color: {LEMON_GREEN}; }}
        QPushButton#lockLiveButton:checked {{
                      background: {LEMON_GREEN}; color: {APP_BLACK};
                      border: 1px solid {LEMON_GREEN}; font-weight: 700; }}
        QPushButton#restoreLastButton:disabled {{ color: #6B7280; }}
        QLineEdit, QPlainTextEdit, QTextEdit, QComboBox {{
                      background: {APP_BLACK}; color: {WHITE};
                      border: 1px solid {BORDER}; border-radius: 7px; padding: 6px; }}
        QGroupBox {{ background: {PANEL_BLACK}; border: none;
                    border-radius: 4px; margin-top: 12px; padding: 2px 4px 4px 4px; }}
        QGroupBox::title {{ color: {TEXT_MUTED}; font-size: 9.5pt; font-weight: 600; }}
        QLabel, QCheckBox {{ color: {TEXT_MUTED}; }}
        QCheckBox::indicator:checked {{ background: {LEMON_GREEN};
                                       border: 1px solid {WHITE}; }}
        QScrollBar:vertical {{ background: {APP_BLACK}; width: 9px; }}
        QScrollBar::handle:vertical {{ background: {BORDER}; border-radius: 4px; }}
    """)


# ---------------------------------------------------------------------------
# GUI
# ---------------------------------------------------------------------------
class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("LP Ghana AI - Unified Control")
        self.resize(960, 720)
        self.lp_launcher = None
        self.embed_state = None
        self.lp_host = None

        tabs = QTabWidget()
        self.setCentralWidget(tabs)
        self.tab_dashboard = self._build_dashboard()
        self.tab_manual = self._build_manual()
        self.tab_live = self._build_live()
        self.tab_units = self._build_units()
        self.tab_integration = self._build_integration()
        self.tab_lp = self._build_lp()
        tabs.addTab(self.tab_dashboard, "Dashboard")
        tabs.addTab(self.tab_manual, "Manual Test")
        tabs.addTab(self.tab_live, "Live Listener")
        tabs.addTab(self.tab_units, "Unit Tests")
        tabs.addTab(self.tab_integration, "Integration")
        tabs.addTab(self.tab_lp, "LP Ghana")

        self._live_worker = None
        self._runner = None
        self._embedded_status_file = paths.user_path(
            "data", "unified_live_status.jsonl")
        self._embedded_offset = 0
        self._status_timer = QTimer(self)
        self._status_timer.timeout.connect(self._poll_embedded_status)
        self._status_timer.start(1200)

    # ---- embedded status bridge -------------------------------------------
    def _poll_embedded_status(self):
        """Follow status JSON lines written by a listener inside LP Ghana."""
        if not getattr(self, "lp_embedded", None) or not self.lp_embedded.isChecked():
            return
        try:
            if not self._embedded_status_file.exists():
                return
            with self._embedded_status_file.open("r", encoding="utf-8") as handle:
                handle.seek(self._embedded_offset)
                new = handle.read()
                self._embedded_offset = handle.tell()
            for line in new.splitlines():
                try:
                    event = json.loads(line)
                except Exception:
                    continue
                stage = event.get("stage", unified_module.INFO)
                text = event.get("text", "")
                self.live_log.appendPlainText(f"[EMBED {stage:<5}] {text}")
                self._live_stage(stage, text, "{}")
        except Exception:
            pass

    # ---- Dashboard ---------------------------------------------------------
    def _build_dashboard(self):
        w = QWidget()
        v = QVBoxLayout(w)
        v.addWidget(QLabel("<h2>LP Ghana AI - Unified Control</h2>"))
        v.addWidget(QLabel(
            "This single window exercises every component of the project together: "
            "the scripture parser, the Remote API dispatcher, the live ASR listener, "
            "and LP Ghana itself."))

        self.dash_status = QTextEdit()
        self.dash_status.setReadOnly(True)
        self.dash_status.setHtml("<i>Status will appear here.</i>")
        v.addWidget(self.dash_status)

        h = QHBoxLayout()
        b_launch = QPushButton("Launch LP Ghana")
        b_launch.clicked.connect(self._launch_lp)
        b_check = QPushButton("Connection check")
        b_check.clicked.connect(self._dash_check)
        b_all = QPushButton("Run ALL tests (integration)")
        b_all.clicked.connect(lambda: self._run_commands(INTEGRATION_CMDS, self.dash_status))
        h.addWidget(b_launch)
        h.addWidget(b_check)
        h.addWidget(b_all)
        v.addLayout(h)

        self.dash_log = QPlainTextEdit()
        self.dash_log.setReadOnly(True)
        v.addWidget(QLabel("Activity log:"))
        v.addWidget(self.dash_log)
        return w

    def _dash_check(self):
        self.dash_log.appendPlainText("Running connection probe...")
        try:
            dconfig = dispatcher_module.DispatcherConfig.from_env()
            disp = dispatcher_module.LPGhanaDispatcher(dconfig.host)
            state = disp.prepare()
            line = (f"connected={state['connected']} auth_required="
                    f"{state['auth_required']} bibles_plugin={state['bibles_plugin']} "
                    f"target_supported={state.get('target_supported')}")
            self.dash_log.appendPlainText("[CONN] " + line)
            if not state["connected"]:
                self.dash_log.appendPlainText(
                    "[CONN] LP Ghana not reachable. Start LP Ghana (Remote plugin on "
                    "port 4316) or use the other tabs in dry-run mode.")
        except Exception as exc:
            self.dash_log.appendPlainText(f"[ERROR] {exc}")

    # ---- Manual Test -------------------------------------------------------
    def _build_manual(self):
        w = QWidget()
        v = QVBoxLayout(w)
        v.addWidget(QLabel("Type a spoken phrase (English, Akan/Twi, or code-switched) and "
                          "see it parsed, classified, and sent to LP Ghana."))

        self.manual_input = QLineEdit("Yenkan Yohane ti 3 nkyekyem 16")
        v.addWidget(self.manual_input)

        row = QHBoxLayout()
        self.manual_mode = QComboBox()
        self.manual_mode.addItems(["live", "preview"])
        self.manual_dry = QCheckBox("dry-run (no HTTP)")
        self.manual_dry.setChecked(False)
        self.manual_dialect = QComboBox()
        self.manual_dialect.addItems(list(parser_module.AKAN_DIALECTS))
        b_detect = QPushButton("Detect only")
        b_send = QPushButton("Detect + Send")
        row.addWidget(QLabel("mode:")); row.addWidget(self.manual_mode)
        row.addWidget(QLabel("dialect:")); row.addWidget(self.manual_dialect)
        row.addWidget(self.manual_dry)
        row.addWidget(b_detect); row.addWidget(b_send)
        v.addLayout(row)

        self.manual_out = QTextEdit()
        self.manual_out.setReadOnly(True)
        v.addWidget(self.manual_out)

        b_detect.clicked.connect(self._manual_detect)
        b_send.clicked.connect(self._manual_send)
        return w

    def _manual_detect(self):
        text = self.manual_input.text()
        try:
            match, intent = parser_module.parse_with_intent(
                text, dialect=self.manual_dialect.currentText())
        except Exception as exc:
            self.manual_out.setPlainText(f"[ERROR] {exc}")
            return
        if match is None:
            self.manual_out.setPlainText(f"No scripture reference found in:\n{text!r}")
            return
        self.manual_out.setPlainText(
            "PARSED REFERENCE\n" + json.dumps(match.to_dict(), ensure_ascii=False, indent=2)
            + "\n\nINTENT (Command Gate)\n"
            + json.dumps(intent.to_dict(), ensure_ascii=False, indent=2))

    def _manual_send(self):
        self.manual_out.setPlainText("Running...")
        worker = ManualWorker(
            self.manual_input.text(), self.manual_mode.currentText(),
            self.manual_dry.isChecked(), self.manual_dialect.currentText(),
            dispatcher_module.DispatcherConfig.from_env().host, dual=True)
        worker.log.connect(lambda s: self.manual_out.append(s))
        worker.result.connect(self._manual_result)
        worker.start()
        self._manual_worker = worker

    def _manual_result(self, data: dict):
        if "error" in data:
            self.manual_out.append(f"\n[ERROR] {data['error']}")
            return
        self.manual_out.append("\nAPI PAYLOAD\n" +
                              json.dumps(data["payload"], ensure_ascii=False, indent=2))
        self.manual_out.append("\nAPI RESULT\n" +
                              json.dumps(data["result"], ensure_ascii=False, indent=2))

    # ---- Live Listener -----------------------------------------------------
    def _build_live(self):
        w = QWidget()
        v = QVBoxLayout(w)
        v.addWidget(QLabel("<h2>Live Bible Listener &rarr; LP Ghana LIVE</h2>"))
        v.addWidget(QLabel(
            "One control starts the listener. Every spoken/detected verse is loaded "
            "into LP Ghana and pushed straight to the Live broadcast screen."))

        g = QGroupBox("Listener settings")
        gv = QVBoxLayout(g)
        r1 = QHBoxLayout()
        self.live_backend = QComboBox()
        self.live_backend.addItems(["whisper", "mock", "websocket"])
        self.live_dialect = QComboBox()
        self.live_dialect.addItems(list(parser_module.AKAN_DIALECTS))
        self.live_model = QLineEdit("small")
        self.live_model.setToolTip(
            "Use a locally cached model (small/tiny) for instant startup. "
            "large-v3 needs a ~3GB download and can stall the first launch.")
        self.live_device = QComboBox()
        self.live_device.addItems(["cuda", "auto", "cpu"])
        r1.addWidget(QLabel("backend:")); r1.addWidget(self.live_backend)
        r1.addWidget(QLabel("dialect:")); r1.addWidget(self.live_dialect)
        r1.addWidget(QLabel("model:")); r1.addWidget(self.live_model)
        r1.addWidget(QLabel("device:")); r1.addWidget(self.live_device)
        gv.addLayout(r1)

        r2 = QHBoxLayout()
        self.live_phrases = QLineEdit(
            "Yohane 3:16 | Yenkan Yohane ti 3 nkyekyem 16 | "
            "Brothers, turn to John 3:16 | Romafo 8:28")
        r2.addWidget(QLabel("mock phrases (| separated):")); r2.addWidget(self.live_phrases)
        gv.addLayout(r2)

        r3 = QHBoxLayout()
        self.live_dry = QCheckBox("dry-run (no HTTP / no projection)")
        self.live_autolaunch = QCheckBox("auto-launch LP Ghana if offline")
        self.live_autolaunch.setChecked(True)
        r3.addWidget(self.live_dry)
        r3.addWidget(self.live_autolaunch)
        r3.addWidget(QLabel("CUDA int8 falls back to CPU int8, then to scripted phrases."))
        gv.addLayout(r3)
        v.addWidget(g)

        ctrl = QHBoxLayout()
        self.live_toggle_btn = QPushButton("Start / Stop Live Listener")
        self.live_toggle_btn.setCheckable(True)
        ctrl.addWidget(self.live_toggle_btn)
        v.addLayout(ctrl)

        self.live_heard_label = QLabel("Heard phrase: -")
        self.live_parsed_label = QLabel("Parsed verse: -")
        self.live_sent_label = QLabel("Sent to LP Ghana Live: -")
        for label in (self.live_heard_label, self.live_parsed_label,
                      self.live_sent_label):
            v.addWidget(label)

        self.live_log = QPlainTextEdit()
        self.live_log.setReadOnly(True)
        v.addWidget(QLabel("Live log:"))
        v.addWidget(self.live_log)

        self.live_toggle_btn.toggled.connect(self._on_live_toggle)
        return w

    def _on_live_toggle(self, checked: bool):
        if checked:
            self._live_start()
        else:
            self._live_stop()

    def _live_settings(self) -> dict:
        """The single source of listener configuration for BOTH launch modes."""
        phrases = [p.strip() for p in self.live_phrases.text().split("|") if p.strip()]
        host = dispatcher_module.DispatcherConfig.from_env().host
        return {
            "backend": self.live_backend.currentText(),
            "dialect": self.live_dialect.currentText(),
            "model": self.live_model.text() or "small",
            "asr_device": self.live_device.currentText(),
            "compute_type": "int8",
            "dry_run": self.live_dry.isChecked(),
            "phrases": phrases,
            "host": host,
            "ws_url": os.environ.get("LP_GHANA_UNIFIED_WS_URL",
                                     "ws://localhost:9000"),
        }

    def _live_start(self):
        settings = self._live_settings()
        self.live_log.clear()
        self.live_heard_label.setText("Heard phrase: -")
        self.live_parsed_label.setText("Parsed verse: -")
        self.live_sent_label.setText("Sent to LP Ghana Live: -")

        if self.lp_embedded.isChecked():
            # Native mode: the listener runs inside the LP Ghana process and
            # projects through OpenLP's own live_controller.
            if not (self.lp_launcher and self.lp_launcher.isRunning()):
                self._launch_lp(autostart=True, settings=settings)
            self.live_log.appendPlainText(
                "[INFO ] Embedded listener started inside LP Ghana; status appears "
                "here automatically.")
            self.live_toggle_btn.setText("Stop Embedded Listener")
            return

        embedded_ok = bool((self.embed_state or {}).get("ok"))
        if (not settings["dry_run"] and self.live_autolaunch.isChecked()
                and not embedded_ok):
            if not unified_module.wait_for_api(settings["host"], timeout=2.0):
                self.live_log.appendPlainText(
                    "[INFO ] LP Ghana API offline - launching LP Ghana ...")
                # This launch is only an HTTP host for the alongside listener:
                # never start a second (embedded) listener in that process.
                self._launch_lp(autostart=False, settings=settings)

        self._live_worker = UnifiedLiveWorker(settings)
        self._live_worker.stage.connect(self._live_stage)
        self._live_worker.finished.connect(self._live_finished)
        self._live_worker.start()
        self.live_toggle_btn.setText("Stop Live Listener")

    def _live_stage(self, stage: str, text: str, data_json: str):
        self.live_log.appendPlainText(f"[{stage:<5}] {text}")
        if stage == unified_module.HEARD:
            self.live_heard_label.setText("Heard phrase: " + text.split('"')[1][:120]
                                          if '"' in text else "Heard phrase: " + text[:120])
        elif stage == unified_module.PARSED:
            self.live_parsed_label.setText("Parsed verse: " + text.split(": ", 1)[-1][:160])
        elif stage == unified_module.LIVE:
            self.live_sent_label.setText("Sent to LP Ghana Live: " +
                                         text.split(": ", 1)[-1][:160])
        elif stage == unified_module.ERROR:
            self.live_sent_label.setText("LP Ghana LIVE error: " +
                                         text.split(": ", 1)[-1][:160])

    def _live_stop(self):
        if self.lp_embedded.isChecked():
            if self.lp_launcher:
                self.lp_launcher.stop()
            self.live_toggle_btn.blockSignals(True)
            self.live_toggle_btn.setChecked(False)
            self.live_toggle_btn.setText("Start / Stop Live Listener")
            self.live_toggle_btn.blockSignals(False)
            return
        if self._live_worker is not None:
            self._live_worker.request_stop()
        self.live_toggle_btn.setText("Stopping ...")

    def _live_finished(self):
        self.live_toggle_btn.blockSignals(True)
        self.live_toggle_btn.setChecked(False)
        self.live_toggle_btn.setText("Start / Stop Live Listener")
        self.live_toggle_btn.blockSignals(False)

    # ---- Unit Tests --------------------------------------------------------
    def _build_units(self):
        w = QWidget()
        v = QVBoxLayout(w)
        v.addWidget(QLabel("Run the offline suites for each module. None of these need "
                          "LP Ghana, a microphone, or a GPU."))
        b = QPushButton("Run all unit tests")
        b.clicked.connect(lambda: self._run_commands(UNIT_TEST_CMDS, self.units_log))
        v.addWidget(b)
        self.units_log = QPlainTextEdit()
        self.units_log.setReadOnly(True)
        v.addWidget(self.units_log)
        return w

    # ---- Integration -------------------------------------------------------
    def _build_integration(self):
        w = QWidget()
        v = QVBoxLayout(w)
        v.addWidget(QLabel("End-to-end check of the whole stack: parser suite, dispatcher "
                           "suite, the headless dual-slide generator, and the unified "
                           "phrase -> LIVE dispatch self-check."))
        b = QPushButton("Run full integration")
        b.clicked.connect(lambda: self._run_commands(INTEGRATION_CMDS, self.integ_log))
        v.addWidget(b)
        self.integ_log = QPlainTextEdit()
        self.integ_log.setReadOnly(True)
        v.addWidget(self.integ_log)
        return w

    # ---- LP Ghana ----------------------------------------------------------
    def _build_lp(self):
        w = QWidget()
        v = QVBoxLayout(w)
        v.addWidget(QLabel(
            "LP Ghana (OpenLP) runs INSIDE this window as an integrated panel. "
            "Its Remote API v2 starts with it, so detected verses go straight "
            "to the Live projection controller."))
        host = QWidget()
        host.setLayout(QVBoxLayout())
        self.lp_host = host
        v.addWidget(QLabel("LP Ghana projection interface (embedded):"))
        v.addWidget(host, 1)
        ctrl = QHBoxLayout()
        b_start = QPushButton("Start LP Ghana")
        b_stop = QPushButton("Stop LP Ghana")
        b_stop.setEnabled(False)
        b_start.setEnabled(False)   # embedded instance starts with the launcher
        ctrl.addWidget(b_start); ctrl.addWidget(b_stop)
        v.addLayout(ctrl)
        self.lp_start_btn = b_start
        self.lp_stop_btn = b_stop
        self.lp_embedded = QCheckBox("Run AI listener inside LP Ghana (embedded LIVE)")
        v.addWidget(self.lp_embedded)
        self.lp_status = QLabel("status: starting embedded LP Ghana ...")
        v.addWidget(self.lp_status)
        self.lp_log = QPlainTextEdit()
        self.lp_log.setReadOnly(True)
        v.addWidget(self.lp_log)
        b_start.clicked.connect(self._launch_lp)
        b_stop.clicked.connect(self._stop_lp)
        return w

    def embed_lp_ghana(self) -> bool:
        """Start OpenLP in-process and place its MainWindow in this window."""
        try:
            result = embed_module.bootstrap(
                PROJECT_DIR, QApplication.instance(),
                port=int(os.environ.get("LP_GHANA_API_PORT", "4316")),
                enable_api=True)
        except Exception as exc:
            result = {"ok": False, "window": None, "message": str(exc)}
        self.embed_state = result
        if result.get("ok") and result.get("window") is not None:
            embed_module.show_in_container(result["window"], self.lp_host)
            self.lp_status.setText("status: embedded - API v2 on 4316")
            self.lp_log.appendPlainText("[EMBED] " + str(result.get("message")))
            self.dash_log.appendPlainText(
                "[OK] LP Ghana is embedded in this window; API v2 is running.")
            # The projection API is already in-process; keep exactly one
            # listener (the unified HTTP path) to avoid duplicate projection.
            self.lp_embedded.setChecked(False)
            self.lp_embedded.setEnabled(False)
            return True
        self.lp_status.setText("status: embedded mode unavailable")
        self.lp_log.appendPlainText("[ERROR] " + str(result.get("message")))
        self.lp_start_btn.setEnabled(True)
        self.lp_stop_btn.setEnabled(False)
        return False

    def _launch_lp(self, autostart: Optional[bool] = None,
                   settings: Optional[dict] = None):
        if self.lp_launcher and self.lp_launcher.isRunning():
            return
        if autostart is None:
            autostart = bool(self.lp_embedded.isChecked())
        settings = settings if settings is not None else self._live_settings()
        if autostart:
            try:
                self._embedded_status_file.parent.mkdir(parents=True, exist_ok=True)
                self._embedded_offset = self._embedded_status_file.stat().st_size \
                    if self._embedded_status_file.exists() else 0
            except Exception:
                self._embedded_offset = 0
        self.lp_launcher = LpGhanaLauncher(
            autostart=autostart, status_file=str(self._embedded_status_file),
            settings=settings)
        self.lp_launcher.log.connect(lambda s: (self.lp_log.appendPlainText(s),
                                                self.dash_log.appendPlainText("[LP Ghana] " + s)))
        self.lp_launcher.state.connect(self._lp_state)
        self.lp_launcher.start()
        self.lp_start_btn.setEnabled(False)
        self.lp_stop_btn.setEnabled(True)

    def _stop_lp(self):
        if self.lp_launcher:
            self.lp_launcher.stop()

    def _lp_state(self, state: str):
        self.lp_status.setText(f"status: {state}")
        if state in ("stopped", "error"):
            self.lp_start_btn.setEnabled(True)
            self.lp_stop_btn.setEnabled(False)

    # ---- shared runner -----------------------------------------------------
    def _run_commands(self, commands, widget: QPlainTextEdit):
        if self._runner and self._runner.isRunning():
            self._runner.abort()
        widget.clear()
        self._runner = SubprocessRunner(commands)
        self._runner.log.connect(lambda s: widget.appendPlainText(s))
        self._runner.done.connect(
            lambda ok, summary: widget.appendPlainText(
                f"\n=== {'ALL PASSED' if ok else 'SOME FAILED'} ===\n{summary}"))
        self._runner.start()


# ---------------------------------------------------------------------------
# Headless self-check (used by --headless-check, no GUI event loop)
# ---------------------------------------------------------------------------
def run_headless_check() -> int:
    print("LP Ghana AI -- unified app headless check")
    print("=" * 64)
    ok = True

    print("\n[1] Manual parse + dispatch (dry-run) on two phrases")
    for phrase in ["Yenkan Yohane ti 3 nkyekyem 16", "Turn to John 3:16"]:
        match, intent = parser_module.parse_with_intent(phrase)
        if match is None:
            print(f"  FAIL: no reference parsed from {phrase!r}")
            ok = False
            continue
        print(f"  OK: {phrase!r} -> {match.search_text} "
              f"(lang={match.language}, mode={intent.mode})")

    print("\n[2] Subprocess unit-test suites")
    for cmd in UNIT_TEST_CMDS:
        print(f"\n$ {' '.join(cmd)}\n" + "-" * 64)
        proc = subprocess.run(
            cmd, cwd=str(paths.user_data_root() if paths.is_frozen()
                         else PROJECT_DIR), capture_output=True,
                               text=True, encoding="utf-8", errors="replace")
        tail = [ln for ln in proc.stdout.splitlines()
                if "checks PASSED" in ln or "SELF_TEST_PASSED" in ln or "FAILED" in ln]
        for ln in tail[-3:]:
            print("  " + ln)
        if proc.returncode != 0:
            ok = False

    print("\n" + "=" * 64)
    print("HEADLESS CHECK:", "PASSED" if ok else "FAILED")
    return 0 if ok else 1


def _fix_stdio_encoding() -> None:
    """Force UTF-8 stdio so Akan text (ɛ/ɔ) does not crash on Windows consoles.

    The frozen .exe inherits the ANSI console codepage (cp1252), which cannot
    encode Akan characters (ɛ U+025B / ɔ U+025C); reconfiguring to UTF-8 prevents
    ``UnicodeEncodeError`` when the unit/integration suites print verse text.
    ``PYTHONIOENCODING`` is also exported so child processes (the self-contained
    ``--run-suite`` re-invocations) inherit UTF-8 at startup.
    """
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def _find_bundled_akan_books() -> "str | None":
    """When frozen, locate the bundled ``akan_books.py`` for the listener self-test."""
    if not getattr(sys, "frozen", False):
        return None
    base = getattr(sys, "_MEIPASS", None)
    if not base:
        return None
    import glob
    hits = glob.glob(os.path.join(base, "**", "akan_books.py"), recursive=True)
    return hits[0] if hits else None


def run_suite(name: str) -> int:
    """Run one module's offline test suite in-process (used by the .exe)."""
    _fix_stdio_encoding()
    print(f"=== suite: {name} ===")
    if name == "scripture_parser":
        ok = parser_module.test_suite()
    elif name == "lp_dispatcher":
        ok = dispatcher_module.test_suite()
    elif name == "listener":
        akan_path = _find_bundled_akan_books()
        akan = listener_module._load_akan_module(akan_path)
        listener_module.self_test(akan, parser_module.DEFAULT_DIALECT)
        ok = True  # self_test prints SELF_TEST_PASSED and raises on failure
    else:
        print(f"unknown suite: {name}")
        return 2
    return 0 if ok else 1


def run_e2e() -> int:
    """Run the headless dual-slide integration test in a fresh offscreen Qt app."""
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    import importlib.util
    path = paths.bundled_path("scripts", "test_gui_e2e.py")
    if not path.exists():
        print(f"e2e test not found at {path}")
        return 2
    spec = importlib.util.spec_from_file_location("test_gui_e2e", str(path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.main() if hasattr(mod, "main") else 1


def _check_lp_ghana_imports() -> int:
    """Import the same OpenLP chain the LP Ghana tab uses, without starting Qt.

    In a windowed frozen build an ImportError is shown in a modal dialog and the
    process appears to "stay alive", which makes a plain GUI launch test unable
    to distinguish success from failure. This mode imports the exact same
    module graph and exits with a clear pass/fail code, so it can be used to
    verify that all OpenLP runtime dependencies were bundled.
    """
    if LP_GHANA_SRC.exists() and str(LP_GHANA_SRC) not in sys.path:
        sys.path.insert(0, str(LP_GHANA_SRC))
    try:
        import openlp.core.common.applocation as _apploc
        _apploc.get_frozen_path = lambda frozen, non_frozen: non_frozen
    except Exception:
        pass  # source mode: original behaviour is already correct
    try:
        import openlp.__main__ as _olp_main  # noqa: F401
        import chardet.universaldetector  # noqa: F401
    except Exception as exc:
        import traceback
        traceback.print_exc()
        print(f"LP GHANA IMPORT CHECK: FAILED - {type(exc).__name__}: {exc}")
        return 1
    print("LP GHANA IMPORT CHECK: PASSED")
    return 0


def main(argv=None) -> int:
    _fix_stdio_encoding()
    # Capture native fatal signals (access violation / abort) with a Python
    # stack trace. Without this a hard exit during OpenLP plugin loading leaves
    # no diagnostic at all in studio_stderr.log.
    try:
        import faulthandler
        global _FATAL_LOG
        _FATAL_LOG = paths.log_path("studio_fatal.log").open(
            "a", encoding="utf-8")
        faulthandler.enable(file=_FATAL_LOG, all_threads=True)
    except Exception:
        pass
    args = argv if argv is not None else sys.argv[1:]
    if "--unified-check" in args:
        return unified_module.main(["--check"])
    if "--unified-run" in args:
        return unified_module.main(
            ["--mock"] if "--whisper" not in args else ["--whisper"])
    if "--check-lp-ghana-imports" in args:
        return _check_lp_ghana_imports()
    if "--headless-check" in args:
        return run_headless_check()
    if "--run-suite" in args:
        idx = args.index("--run-suite")
        return run_suite(args[idx + 1])
    if "--run-e2e" in args:
        return run_e2e()
    if "--run-lp-ghana" in args:
        if LP_GHANA_SRC.exists() and str(LP_GHANA_SRC) not in sys.path:
            sys.path.insert(0, str(LP_GHANA_SRC))
        # Launched by the "LP Ghana" tab of the frozen exe. Run OpenLP's main
        # using the bundled source (already on sys.path) + this exe's runtime.
        #
        # Frozen-path fix: in a onefile build the whole lp_ghana_src tree is
        # extracted under sys._MEIPASS, but OpenLP's get_frozen_path() returns
        # paths relative to sys.argv[0] (the exe's folder). That makes OpenLP
        # look for plugins/, i18n/ and bibles_resources.sqlite next to the exe,
        # where they do not exist -> the Bibles plugin fails to load. The
        # "non-frozen" source-relative options already point inside the bundle
        # (APP_PATH = <_MEIPASS>/lp_ghana_src/openlp), so make get_frozen_path
        # return those. Data/Cache dirs are APPDATA and stay writable.
        try:
            import openlp.core.common.applocation as _apploc
            _apploc.get_frozen_path = lambda frozen, non_frozen: non_frozen
        except Exception:
            pass  # source mode: original behaviour is already correct

        # Embedded mode: install the SAME listener inside the LP Ghana process.
        # It starts at bootstrap_completion (after live_controller and the
        # Bibles plugin are registered) and projects via direct internal
        # controller calls instead of a network round trip.
        if "--unified-autostart" in args or os.environ.get(
                "LP_GHANA_UNIFIED_AUTOSTART", "").lower() in ("1", "true", "yes"):
            try:
                unified_module.install_embedded_listener()
            except Exception as exc:
                print(f"[ERROR] embedded listener install failed: {exc}")

        import openlp.__main__ as _olp_main
        sys.argv = [sys.argv[0]]
        _olp_main.start()
        return 0
    os.environ.setdefault("QT_QPA_PLATFORM", os.environ.get("QT_QPA_PLATFORM", ""))
    # OpenLP's QtWebEngine display expects this switch. It is harmless for the
    # rest of the dashboard and avoids a second QApplication in the same
    # process when LP Ghana is embedded.
    if "--disable-web-security" not in sys.argv:
        sys.argv.append("--disable-web-security")
    stage_log = paths.log_path("studio_app_started.log")

    def _stage(message: str) -> None:
        try:
            stage_log.write_text(f"{message}\n", encoding="utf-8")
        except Exception:
            pass

    _stage("studio startup reached GUI path")
    # QtWebEngine (embedded by OpenLP) needs OpenGL contexts shared with the
    # host QApplication; setting this after QApplication is created is ignored.
    QCoreApplication.setAttribute(
        Qt.ApplicationAttribute.AA_ShareOpenGLContexts, True)
    app = QApplication(sys.argv)

    # ---- Shutdown forensics -------------------------------------------------
    # The window vanishes after ~1 min with no traceback, no WER report and an
    # empty faulthandler log.  That means a CLEAN exit: either Qt was told to
    # quit (window closed) or an external agent terminated the process.  These
    # hooks record which one fired, with timestamps, so it can be pinpointed.
    import atexit as _atexit
    import datetime as _sdt
    _shutdown_log = paths.log_path("studio_shutdown.log")

    def _log_shutdown(reason: str) -> None:
        try:
            with _shutdown_log.open("a", encoding="utf-8") as fh:
                fh.write(f"{_sdt.datetime.now().isoformat()} {reason}\n")
        except Exception:
            pass

    app.aboutToQuit.connect(lambda: _log_shutdown("aboutToQuit"))
    _atexit.register(lambda: _log_shutdown("atexit"))
    # ---- end shutdown forensics --------------------------------------------

    # Heartbeat makes a delayed crash diagnosable: the last timestamp shows
    # how long the GUI survived and whether the event loop was still running.
    try:
        import datetime as _dt
        global _HEARTBEAT_TIMER, _HEARTBEAT_COUNT
        _HEARTBEAT_COUNT = 0

        def _beat():
            global _HEARTBEAT_COUNT
            _HEARTBEAT_COUNT += 1
            try:
                with paths.log_path("studio_heartbeat.log").open(
                        "a", encoding="utf-8") as h:
                    h.write(f"{_dt.datetime.now().isoformat()} "
                            f"tick={_HEARTBEAT_COUNT}\n")
            except Exception:
                pass

        _HEARTBEAT_TIMER = QTimer()
        _HEARTBEAT_TIMER.timeout.connect(_beat)
        _HEARTBEAT_TIMER.start(5000)
    except Exception:
        pass
    icon_path = paths.bundled_path("assets", "lp_ghana_icon.ico")
    if not icon_path.is_file():
        icon_path = icon_path.with_suffix(".png")
    if icon_path.is_file():
        app.setWindowIcon(QIcon(str(icon_path)))
    _stage("QApplication created")
    # The studio is the one and only GUI: all panes plus embedded LP Ghana.
    from lp_ghana_studio import StudioWindow
    _stage("studio module imported")
    # Operator Dark/Light mode is applied inside StudioWindow to operator
    # widgets only. Never call QApplication.setStyleSheet here: embedded
    # OpenLP and the second-screen audience output share this QApplication.
    window = StudioWindow()
    _stage("studio window constructed (operator theme applied)")
    # Show first: OpenLP bootstrap can take several seconds. If we embed
    # before showing, the user sees nothing and assumes the exe failed.
    window.show()
    app.processEvents()
    _stage("studio window shown")
    # OpenLP embeds QtWebEngine. Initialising it before the Qt event loop is
    # running can hard-crash the process with no traceback. Schedule the embed
    # for the first event-loop tick so the window is alive and Qt is ready.
    # OpenLP embedding is the component that hard-crashes on this machine.
    # Keep the Studio usable by default; set LP_GHANA_FORCE_EMBED=1 to retry it.
    force_embed = os.environ.get(
        "LP_GHANA_FORCE_EMBED", "").strip().lower() in ("1", "true", "yes", "on")
    skip_embed = os.environ.get(
        "LP_GHANA_NO_EMBED", "").strip().lower() in ("1", "true", "yes", "on")
    if skip_embed or not force_embed:
        _stage("LP Ghana embed skipped (safe mode)")
    else:
        QTimer.singleShot(0, window.embed_lp_ghana)
        _stage("LP Ghana embed scheduled")
    # Audience themes live in OpenLP's own theme folder, so restoring the
    # saved selection also covers an external LP Ghana on port 4316.
    QTimer.singleShot(1500, window.apply_saved_audience_theme)
    _stage("audience theme restore scheduled")
    # The studio window opens immediately. The listener is deliberately NOT
    # auto-started: faster-whisper can stall for minutes while downloading a
    # large model (large-v3), which looks like a crash. Press "Start English
    # listener" to load the configured model, or set LP_GHANA_AUTOSTART_LISTENER=1 /
    # pass --autostart-listener to restore automatic start.
    autostart_listener = (
        "--autostart-listener" in args
        or str(os.environ.get("LP_GHANA_AUTOSTART_LISTENER", "")).strip().lower()
        in ("1", "true", "yes", "on"))
    if autostart_listener and "--no-autostart-listener" not in args:
        window.listen_button.blockSignals(True)
        window.listen_button.setChecked(True)
        window.listen_button.blockSignals(False)
        window.start_listening()
    _log_shutdown("event loop starting")
    _exit_code = app.exec()
    _log_shutdown(f"event loop returned code={_exit_code}")
    return _exit_code


if __name__ == "__main__":
    raise SystemExit(main())
