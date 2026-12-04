# -*- coding: utf-8 -*-
"""Robust launch-ready executable for the LP Ghana AI Studio.

The full one-file build (OpenLP + Whisper) is very large. This launcher starts
the studio from the project's bundled venv so one double-click opens the single
unified window without a console or a second LP Ghana window.

Startup hardening:
* removes a hostile injected PYTHONPATH (WorkBuddy's CLI shim) from the child
  environment - that shim can terminate Python with exit code 3;
* starts pythonw detached so closing this process cannot kill the GUI;
* retries up to three times when the app exits immediately, which covers the
  intermittent native-import abort seen on this machine;
* writes a log beside the app so launch failures remain diagnosable.
"""
from __future__ import annotations

import datetime
import os
import subprocess
import sys
import time
from pathlib import Path


def _exe_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def _base_dir() -> Path:
    """Find the project folder whether the exe sits in it or on the Desktop."""
    exe_dir = _exe_dir()
    for candidate in (exe_dir, exe_dir / "LP Ghana AI", exe_dir.parent / "LP Ghana AI"):
        if (candidate / "lp_ghana_ai_app.py").is_file():
            return candidate
    return exe_dir


def main() -> int:
    base = _base_dir()
    app = base / "lp_ghana_ai_app.py"
    venv_python = base / "venv" / "Scripts" / "pythonw.exe"
    if not venv_python.is_file():
        venv_python = base / "venv" / "Scripts" / "python.exe"
    log_path = base / "studio_launcher.log"

    def log(message: str) -> None:
        stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        try:
            with log_path.open("a", encoding="utf-8") as handle:
                handle.write(f"[{stamp}] {message}\n")
        except Exception:
            pass

    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    # The WorkBuddy shell injects a CLI shim through PYTHONPATH.  It randomly
    # aborts Python with exit code 3 during native imports.  The deployed app
    # needs only its own folder, so drop the shim entirely.
    injected = env.pop("PYTHONPATH", "")
    if injected:
        log(f"REMOVED injected PYTHONPATH={injected!r}")
    env.pop("PYTHONHOME", None)
    # QtWebEngine's Chromium backend can hard-crash on this Quadro driver when
    # it initialises GPU/sandbox at startup.  Disable those paths; the Akan
    # Whisper CUDA setting is independent of QtWebEngine rendering.
    env["QTWEBENGINE_DISABLE_SANDBOX"] = "1"
    env["QTWEBENGINE_CHROMIUM_FLAGS"] = (
        "--disable-gpu --no-sandbox --disable-dev-shm-usage")

    if venv_python.is_file():
        python = str(venv_python)
    else:
        python = sys.executable if not getattr(sys, "frozen", False) else "python"

    log(f"START exe={sys.executable} python={python} app={app} args={sys.argv[1:]}")

    if not app.is_file():
        message = f"Studio entry point not found: {app}"
        log(message)
        if os.name == "nt":
            import ctypes
            ctypes.windll.user32.MessageBoxW(0, message, "LP Ghana AI Studio", 0x10)
        return 2

    extra_args = [a for a in sys.argv[1:] if a != "--unified-all"]
    args = [python, str(app), "--unified-all", *extra_args]
    flags = 0
    if os.name == "nt":
        flags = (getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) |
                 getattr(subprocess, "DETACHED_PROCESS", 0))

    last_code = None
    for attempt in range(1, 4):
        # Attempt 1 uses the full embedded OpenLP UI. If it dies immediately,
        # later attempts run in safe mode so the Studio window at least stays
        # open while the QtWebEngine crash is investigated.
        attempt_env = env.copy()
        if attempt > 1:
            attempt_env["LP_GHANA_NO_EMBED"] = "1"
        log(f"SPAWN attempt={attempt} safe_mode={attempt > 1} {python} {args}")
        try:
            with (base / "studio_stdout.log").open("a", encoding="utf-8") as out, \
                    (base / "studio_stderr.log").open("a", encoding="utf-8") as err:
                proc = subprocess.Popen(
                    args, cwd=str(base), env=attempt_env, creationflags=flags,
                    stdout=out, stderr=err)
            log(f"SPAWNED_PID {proc.pid}")
        except Exception as exc:
            message = f"Failed to start studio: {type(exc).__name__}: {exc}"
            log(message)
            if os.name == "nt":
                import ctypes
                ctypes.windll.user32.MessageBoxW(0, message, "LP Ghana AI Studio", 0x10)
            return 3

        # Give Qt/OpenLP time to create the window.  A process that is still
        # alive here has started successfully; only early exits are retried.
        time.sleep(5)
        code = proc.poll()
        if code is None:
            log(f"RUNNING attempt={attempt} pid={proc.pid}")
            return 0
        last_code = code
        log(f"EARLY_EXIT attempt={attempt} pid={proc.pid} code={code}")
        time.sleep(1)

    message = (f"Studio exited immediately on all 3 attempts "
               f"(last code {last_code}). See studio_stderr.log.")
    log(message)
    if os.name == "nt":
        import ctypes
        ctypes.windll.user32.MessageBoxW(0, message, "LP Ghana AI Studio", 0x10)
    return 4


if __name__ == "__main__":
    raise SystemExit(main())
