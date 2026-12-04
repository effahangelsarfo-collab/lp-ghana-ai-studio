# -*- coding: utf-8 -*-
"""Central path resolver for LP Ghana AI Studio.

This module has deliberately no Qt, NumPy or application imports: it must be
safe to import from the entry point before Qt, OpenLP, Whisper or crash
diagnostics are initialised.

Development mode
----------------
Paths stay exactly where the current source tree expects them.  That keeps all
existing tests, Desktop/workspace separation and operator workflows intact.

Frozen mode (PyInstaller ``--onedir``)
--------------------------------------
* Read-only resources (icons, built-in themes, Bible data, speech models,
  OpenLP source) resolve from ``sys._MEIPASS`` when present, otherwise from the
  directory containing the executable.
* Writable data (songs, slides, settings, logs, generated backgrounds and
  imported-image caches) resolves under ``%APPDATA%\\LP_Ghana_AI_Studio`` so a
  program installed in ``C:\\Program Files`` never needs write permission.
* Starter templates bundled with the application are copied on first run.
"""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path
from typing import Optional, Union

PathLike = Union[str, os.PathLike]

APP_DIRNAME = "LP_Ghana_AI_Studio"
DEV_ROOT = Path(__file__).resolve().parent

# Directories created under the frozen user-data root on first run.
_USER_DIRS = (
    "config",
    "logs",
    "songs",
    "slides",
    "data/audience_themes",
)

# Bundled starter files copied to the writable root when missing.  The key is
# the destination relative to the user-data root; the value is relative to the
# bundled resource root.
_STARTER_FILES = (
    ("songs/songs.json", "songs/songs.json"),
    ("slides_decks.json", "slides_decks.json"),
    ("studio_view_prefs.json", "studio_view_prefs.json"),
    ("config/settings.json", "config/settings.json"),
)


def is_frozen() -> bool:
    """Return True only when running from a PyInstaller-frozen executable."""
    return bool(getattr(sys, "frozen", False))


def bundled_root() -> Path:
    """Read-only resource root for the current execution mode."""
    if is_frozen():
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            return Path(meipass).resolve()
        return Path(sys.executable).resolve().parent
    return DEV_ROOT


def bundled_path(*parts: PathLike) -> Path:
    """Resolve a read-only bundled file or directory."""
    path = bundled_root()
    for part in parts:
        path /= str(part)
    return path


def bundled_dir(*parts: PathLike) -> Path:
    """Alias for :func:`bundled_path` used by modules that expect a root."""
    return bundled_path(*parts)


def user_data_root() -> Path:
    """Writable application-data root."""
    if not is_frozen():
        return DEV_ROOT
    appdata = os.environ.get("APPDATA")
    if appdata:
        return Path(appdata) / APP_DIRNAME
    return Path.home() / APP_DIRNAME


def user_path(*parts: PathLike) -> Path:
    """Resolve a writable file/directory path without creating it."""
    path = user_data_root()
    for part in parts:
        path /= str(part)
    return path


def _copy_if_missing(source: Path, target: Path) -> None:
    if not source.exists() or target.exists():
        return
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        if source.is_dir():
            shutil.copytree(source, target, dirs_exist_ok=True)
        else:
            shutil.copy2(source, target)
    except Exception:
        # Never block startup because an optional starter file is unavailable
        # or locked.  Application defaults are generated in code.
        pass


def user_file(relative: PathLike, *, seed: Optional[PathLike] = None) -> Path:
    """Resolve a writable file, optionally copying a bundled starter first.

    ``relative`` is interpreted below :func:`user_data_root`; ``seed`` is
    interpreted below :func:`bundled_root` and is used only in frozen mode.
    """
    target = user_path(relative)
    if is_frozen() and seed is not None:
        _copy_if_missing(bundled_path(seed), target)
    return target


def user_dir(relative: PathLike, *, seed: Optional[PathLike] = None) -> Path:
    """Resolve a writable directory, creating it and optionally seeding it."""
    target = user_path(relative)
    if is_frozen() and seed is not None:
        _copy_if_missing(bundled_path(seed), target)
    try:
        target.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    return target


def config_path(name: PathLike) -> Path:
    """Writable configuration file; bundled config is copied on first run.

    Development builds keep config files at the project root for backwards
    compatibility; frozen builds use ``<user-data>/config``.
    """
    if not is_frozen():
        return DEV_ROOT / str(name)
    relative = Path("config") / str(name)
    return user_file(relative, seed=relative)


def log_path(name: PathLike) -> Path:
    """Writable diagnostic log path.

    Development logs remain next to the source for backwards compatibility;
    frozen builds write to ``<user-data>/logs``.
    """
    if is_frozen():
        return user_path("logs") / str(name)
    return DEV_ROOT / str(name)


def prepare_user_data() -> Path:
    """Create writable directories and seed starter files on first run."""
    root = user_data_root()
    if not is_frozen():
        return root
    for relative in _USER_DIRS:
        try:
            (root / relative).mkdir(parents=True, exist_ok=True)
        except Exception:
            pass
    for destination, source in _STARTER_FILES:
        _copy_if_missing(bundled_path(source), root / destination)
    return root
