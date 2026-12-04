# -*- coding: utf-8 -*-
"""Crash diagnostics for LP Ghana AI Studio.

The Studio is often launched with ``pythonw`` from a Desktop shortcut, so an
unhandled exception or a native fault would otherwise disappear without a
trace.  This module installs once, very early in startup, and records:

* Python exceptions that escape the main thread (``sys.excepthook``);
* exceptions raised inside ordinary ``threading.Thread`` workers
  (``threading.excepthook``);
* native fatal signals (``faulthandler`` with all thread stacks).

Everything is appended to a single local ``crash_debug.log``.  Installation is
idempotent and preserves any earlier hook so the older ``studio_crash.log`` /
``studio_fatal.log`` diagnostics keep working.
"""
from __future__ import annotations

import faulthandler
import signal
import sys
import threading
import time
import traceback
from pathlib import Path
from typing import Optional

import paths

_INSTALL_LOCK = threading.Lock()
_INSTALLED = False
_LOG_PATH: Optional[Path] = None
_FAULT_FILE = None
_ORIGINAL_EXCEPTHOOK = None
_ORIGINAL_THREAD_EXCEPTHOOK = None


def crash_log_path() -> Optional[Path]:
    """Path currently used by the installed hooks (``None`` before install)."""
    return _LOG_PATH


def write_crash_event(kind: str, text: object) -> None:
    """Append one diagnostic block; never raise from inside an exception hook."""
    target = _LOG_PATH or paths.log_path("crash_debug.log")
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("a", encoding="utf-8") as handle:
            handle.write(
                f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {kind}\n"
                f"{str(text).rstrip()}\n\n")
            handle.flush()
    except Exception:
        pass


def format_exception(exc_type, exc_value, exc_tb) -> str:
    """Format a Python exception tuple without depending on a live stream."""
    try:
        return "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
    except Exception as exc:  # pragma: no cover - defensive
        return f"<could not format exception: {exc}>"


def install_crash_diagnostics(project_root=None,
                              log_name: str = "crash_debug.log") -> Path:
    """Install all hooks once and return the log path.

    ``project_root`` should be the Studio directory.  Passing it from both the
    app entry point and the Studio module is safe: the second call is a no-op.
    """
    global _INSTALLED, _LOG_PATH, _FAULT_FILE
    global _ORIGINAL_EXCEPTHOOK, _ORIGINAL_THREAD_EXCEPTHOOK
    with _INSTALL_LOCK:
        if _INSTALLED and _LOG_PATH is not None:
            return _LOG_PATH
        try:
            _LOG_PATH = (Path(project_root) / log_name
                         if project_root is not None
                         else paths.log_path(log_name))
        except Exception:
            _LOG_PATH = paths.log_path(log_name)
        try:
            _LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
            # Keep this file object alive: faulthandler writes to it directly.
            _FAULT_FILE = _LOG_PATH.open("a", encoding="utf-8")
            faulthandler.enable(file=_FAULT_FILE, all_threads=True)
            for signal_name in ("SIGSEGV", "SIGABRT", "SIGILL", "SIGFPE",
                                "SIGBUS"):
                fatal_signal = getattr(signal, signal_name, None)
                if fatal_signal is None:
                    continue
                try:
                    faulthandler.register(
                        fatal_signal, file=_FAULT_FILE, all_threads=True)
                except (ValueError, OSError, RuntimeError):
                    # Signal may already be owned by Qt/OpenLP; that is fine.
                    pass
        except Exception:
            _FAULT_FILE = None

        _ORIGINAL_EXCEPTHOOK = sys.excepthook

        def _main_thread_hook(exc_type, exc_value, exc_tb):
            write_crash_event(
                "UNCAUGHT_EXCEPTION",
                format_exception(exc_type, exc_value, exc_tb))
            previous = _ORIGINAL_EXCEPTHOOK
            if callable(previous):
                try:
                    previous(exc_type, exc_value, exc_tb)
                except Exception:
                    pass

        sys.excepthook = _main_thread_hook

        _ORIGINAL_THREAD_EXCEPTHOOK = getattr(threading, "excepthook", None)

        def _thread_hook(args):
            thread = getattr(args, "thread", None)
            name = getattr(thread, "name", "<unknown thread>")
            text = (f"Thread: {name}\n"
                    + format_exception(args.exc_type, args.exc_value,
                                       args.exc_traceback))
            write_crash_event("THREAD_EXCEPTION", text)
            previous = _ORIGINAL_THREAD_EXCEPTHOOK
            if callable(previous):
                try:
                    previous(args)
                except Exception:
                    pass

        try:
            threading.excepthook = _thread_hook
        except Exception:  # pragma: no cover - very old Python builds
            pass
        _INSTALLED = True
    return _LOG_PATH
