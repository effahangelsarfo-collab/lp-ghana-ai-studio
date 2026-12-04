# -*- coding: utf-8 -*-
"""Offline audience / second-screen themes for LP Ghana AI Studio.

This module never styles the operator cockpit. It only:

* builds second-screen background images with Qt + NumPy (no network, no
  downloaded assets),
* writes OpenLP v2 theme JSON so the projected scripture uses those images,
* validates/copies a locally chosen church or Bible picture,
* applies a readability scrim, and
* wraps repeated phrases in OpenLP formatting tags for projected emphasis.

The generated themes are ordinary OpenLP themes, so both the embedded display
and an external LP Ghana instance can use them through the existing Remote API
``/controller/theme`` endpoint.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np
import paths
from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPixmap

CUSTOM_KEY = "custom"
DEFAULT_PRESET = "classic_sanctuary"

# Five built-in presets. ``stops`` are vertical RGB gradient stops; ``glow`` is
# a soft radial highlight in RGBA. All rendering is local and deterministic.
PRESETS: Dict[str, dict] = {
    "classic_sanctuary": {
        "label": "Classic Sanctuary Dark",
        "description": "Deep charcoal-navy gradient with a warm gold glow.",
        "kind": "dark",
        "swatch": ("qlineargradient(x1:0, y1:0, x2:1, y2:1, "
                   "stop:0 #070B18, stop:0.62 #151B2B, stop:1 #2B2314)"),
        "swatch_text": "#F7E9BE",
        "stops": ((0.0, (7, 11, 24)), (0.62, (21, 27, 43)),
                  (1.0, (43, 35, 20))),
        "glow": ((212, 175, 55), 0.20, 0.42, 0.55),
        "texture": 2.6,
        "text": "#FFF7E6",
        "shadow": "#000000",
        "emphasis": "y",
        "scrim_alpha": 92,
    },
    "open_bible_parchment": {
        "label": "Open Bible Parchment",
        "description": "Warm textured cream parchment with dark sepia text.",
        "kind": "light",
        "swatch": ("qlineargradient(x1:0, y1:0, x2:1, y2:1, "
                   "stop:0 #F6ECD4, stop:0.55 #EFE1C0, stop:1 #D9C69B)"),
        "swatch_text": "#3B2B18",
        "stops": ((0.0, (248, 239, 217)), (0.55, (239, 225, 192)),
                  (1.0, (216, 198, 154))),
        "glow": ((255, 250, 232), 0.16, 0.50, 0.45),
        "texture": 4.2,
        "text": "#2B2118",
        "shadow": "#FFF9E8",
        "emphasis": "r",
        "scrim_alpha": 20,
    },
    "cathedral_royal_blue": {
        "label": "Cathedral Royal Blue",
        "description": "Midnight sanctuary blue with soft light rays.",
        "kind": "dark",
        "swatch": ("qlineargradient(x1:0, y1:0, x2:1, y2:1, "
                   "stop:0 #020817, stop:0.52 #0B1F4D, stop:1 #153A7A)"),
        "swatch_text": "#EAF2FF",
        "stops": ((0.0, (2, 8, 23)), (0.52, (11, 31, 77)),
                  (1.0, (21, 58, 122))),
        "glow": ((176, 205, 255), 0.24, 0.50, 0.32),
        "texture": 2.0,
        "text": "#F4F8FF",
        "shadow": "#000814",
        "emphasis": "y",
        "scrim_alpha": 112,
    },
    "warm_worship_amber": {
        "label": "Warm Worship Amber",
        "description": "Rich bronze and amber stage glow.",
        "kind": "dark",
        "swatch": ("qlineargradient(x1:0, y1:0, x2:1, y2:1, "
                   "stop:0 #1B0F06, stop:0.50 #5A2E0B, stop:1 #A35C12)"),
        "swatch_text": "#FFF1D0",
        "stops": ((0.0, (27, 15, 6)), (0.50, (90, 46, 11)),
                  (1.0, (163, 92, 18))),
        "glow": ((255, 186, 78), 0.34, 0.50, 0.40),
        "texture": 2.8,
        "text": "#FFF6E2",
        "shadow": "#1A0C03",
        "emphasis": "w",
        "scrim_alpha": 96,
    },
    "pure_high_contrast_black": {
        "label": "Pure High-Contrast Black",
        "description": "Solid black for clean stage and LED walls.",
        "kind": "dark",
        "swatch": "#000000",
        "swatch_text": "#FFFFFF",
        "stops": ((0.0, (0, 0, 0)), (1.0, (0, 0, 0))),
        "glow": None,
        "texture": 0.0,
        "text": "#FFFFFF",
        "shadow": "#000000",
        "emphasis": "y",
        "scrim_alpha": 0,
    },
}

CUSTOM_PRESET: dict = {
    "label": "Custom Church / Bible Image",
    "description": "Local picture with an automatic readability scrim.",
    "kind": "dark",
    "swatch": ("qlineargradient(x1:0, y1:0, x2:1, y2:1, "
               "stop:0 #2B3A45, stop:0.5 #6B5838, stop:1 #1A1C20)"),
    "swatch_text": "#FFFFFF",
    "stops": ((0.0, (30, 42, 52)), (1.0, (24, 24, 26))),
    "glow": None,
    "texture": 0.0,
    "text": "#FFFFFF",
    "shadow": "#000000",
    "emphasis": "y",
    "scrim_alpha": 128,
}

# Lower Third uses built-in themes only. The transparent option is separate
# from the five Full Screen presets so existing preset tests stay unchanged.
LOWER_THIRD_THEME_KEY = "lower_third_theme"
TRANSPARENT_KEY = "transparent"
TRANSPARENT_PRESET: dict = {
    "label": "Transparent (NDI Alpha)",
    "description": "Alpha-only lower third for OBS / vMix overlays.",
    "kind": "alpha",
    "swatch": ("repeating-linear-gradient(45deg, #1F2430 0 8px, "
               "#2C3342 8px 16px)"),
    "swatch_text": "#FFFFFF",
    "stops": ((0.0, (0, 0, 0)), (1.0, (0, 0, 0))),
    "glow": None,
    "texture": 0.0,
    "text": "#FFFFFF",
    "shadow": "#000000",
    "emphasis": "y",
    "scrim_alpha": 0,
}


def lower_third_theme_choices() -> List[Tuple[str, str]]:
    """Keys/labels shown by the Lower Third theme selector."""
    choices = [(TRANSPARENT_KEY, TRANSPARENT_PRESET["label"])]
    choices.extend((key, spec["label"]) for key, spec in PRESETS.items())
    return choices


def normalise_lower_third_theme(value: object) -> str:
    requested = str(value or "").strip().casefold()
    return (TRANSPARENT_KEY if requested == TRANSPARENT_KEY
            else normalise_preset(requested))


def lower_third_spec(key: object) -> dict:
    """Return a built-in Lower Third spec; never an imported image."""
    value = str(key or "").strip().casefold()
    if value == TRANSPARENT_KEY:
        return dict(TRANSPARENT_PRESET)
    return preset(value)


def resolve_lower_third_selection(prefs: dict, *, project_root=None
                                  ) -> Dict[str, object]:
    """Build a Lower Third selection with no custom/pool image attached."""
    values = prefs if isinstance(prefs, dict) else {}
    key = normalise_lower_third_theme(
        values.get(LOWER_THIRD_THEME_KEY, TRANSPARENT_KEY))
    spec = lower_third_spec(key)
    return {
        "key": key,
        "label": spec["label"],
        "spec": spec,
        "image": None,
        "image_entry": None,
        "missing_custom": False,
        "preset_key": key,
        "placement": "bottom",
        "effective_placement": "bottom",
        "pool": [],
        "pool_index": None,
        "pool_size": 0,
        "pool_active": False,
        "lower_third": True,
    }


IMAGE_SUFFIXES = (".jpg", ".jpeg", ".png", ".webp")
OPENLP_TAG_CHARS = frozenset("rbgypokw")

# Persistent image-pool keys. They are stored in the existing Studio settings
# JSON alongside the original single-image keys, so older installations keep
# working and can be migrated without deleting anything.
POOL_IMAGE_KEY = "audience_image_pool"
POOL_INDEX_KEY = "audience_image_index"
POOL_ACTIVE_KEY = "audience_pool_active"
PLACEMENT_KEY = "audience_placement"
PLACEMENT_MODES = ("auto", "top", "bottom", "center")
PLACEMENT_VALUES = {"top": 0, "center": 1, "middle": 1, "bottom": 2}
PLACEMENT_ALIASES = {"middle": "center"}

# Import-time downscale target and a deliberately small in-memory pixmap cache.
# Raw photos are never kept in RAM: only these cached, scaled copies are.
IMPORT_MAX_SIZE = (1920, 1080)
PIXMAP_CACHE_LIMIT = 4
POOL_CACHE_FILE_LIMIT = 16
ANALYSIS_SIZE = (320, 180)

_PIXMAP_CACHE: "OrderedDict[str, QPixmap]" = OrderedDict()
_PIXMAP_LOCK = threading.Lock()


def normalise_preset(value: object) -> str:
    """Return a known preset key, defaulting safely to Classic Sanctuary."""
    key = str(value or "").strip().casefold().replace(" ", "_").replace("-", "_")
    aliases = {
        "classic": "classic_sanctuary",
        "classic_sanctuary_dark": "classic_sanctuary",
        "parchment": "open_bible_parchment",
        "bible_parchment": "open_bible_parchment",
        "royal_blue": "cathedral_royal_blue",
        "amber": "warm_worship_amber",
        "black": "pure_high_contrast_black",
        "pure_black": "pure_high_contrast_black",
    }
    key = aliases.get(key, key)
    return key if key in PRESETS else DEFAULT_PRESET


def preset(key: object) -> dict:
    """Return a copy of one built-in preset spec."""
    return dict(PRESETS[normalise_preset(key)])


def validate_custom_image(path: object) -> Optional[Path]:
    """Return an existing local image Path, or None for invalid input."""
    try:
        candidate = Path(str(path or "").strip().strip('"')).expanduser()
    except (TypeError, ValueError, OSError):
        return None
    if not candidate.is_file() or candidate.suffix.casefold() not in IMAGE_SUFFIXES:
        return None
    try:
        if candidate.stat().st_size <= 0:
            return None
    except OSError:
        return None
    return candidate.resolve()


def normalise_placement(value: object) -> str:
    """Return one of ``auto`` / ``top`` / ``bottom`` / ``center``."""
    key = str(value or "").strip().casefold()
    key = PLACEMENT_ALIASES.get(key, key)
    return key if key in PLACEMENT_MODES else "auto"


def normalise_pool_index(value: object, pool_size: int) -> Optional[int]:
    """Return a safe zero-based pool index, or ``None`` when the pool is empty."""
    if pool_size <= 0:
        return None
    try:
        index = int(value)
    except (TypeError, ValueError):
        return 0
    return index if 0 <= index < pool_size else 0


def analyse_placement(image: QImage) -> Dict[str, object]:
    """Find the calmest of Top/Center/Bottom using one small thumbnail.

    Brightness and edge/detail variance are measured once, offline, when an
    image is imported. The result is stored in the pool entry, so live verse
    updates never run image analysis.
    """
    thumbnail = image.convertToFormat(QImage.Format.Format_RGB888)
    if thumbnail.width() > ANALYSIS_SIZE[0] or thumbnail.height() > ANALYSIS_SIZE[1]:
        thumbnail = thumbnail.scaled(
            QSize(*ANALYSIS_SIZE), Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation)
    width, height = max(1, thumbnail.width()), max(1, thumbnail.height())
    pixels = np.zeros((height, width, 3), dtype=np.float32)
    for y in range(height):
        for x in range(width):
            color = thumbnail.pixelColor(x, y)
            pixels[y, x] = (color.red(), color.green(), color.blue())
    luma = (pixels[:, :, 0] * 0.299 + pixels[:, :, 1] * 0.587
            + pixels[:, :, 2] * 0.114)
    zones = {
        "top": (0.06, 0.04, 0.88, 0.34),
        "center": (0.06, 0.33, 0.88, 0.34),
        "bottom": (0.06, 0.62, 0.88, 0.34),
    }
    scores = {}
    for name, (x0, y0, w, h) in zones.items():
        left = int(width * x0)
        top = int(height * y0)
        right = min(width, left + int(width * w))
        bottom = min(height, top + int(height * h))
        zone = luma[top:bottom, left:right]
        if zone.size < 4:
            scores[name] = 999.0
            continue
        dx = float(np.abs(zone[:, 1:] - zone[:, :-1]).mean())
        dy = float(np.abs(zone[1:, :] - zone[:-1, :]).mean())
        detail = (dx + dy) / 2.0
        brightness = float(zone.mean())
        # Calm, slightly darker zones score best for bright scripture text.
        scores[name] = round(detail * 0.8 + abs(brightness - 96.0) * 0.2, 3)
    preference = ("center", "top", "bottom")
    best = min(preference, key=lambda name: scores[name])
    return {"zone": best, "scores": scores}


def _analysis_path(cached: Path) -> Path:
    """Sidecar holding the one-time placement result for a cached image."""
    return cached.with_suffix(".json")


def _read_analysis(cached: Path) -> Optional[Dict[str, object]]:
    """Read a previously stored placement result, if still valid."""
    path = _analysis_path(cached)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        zone = normalise_placement(data.get("zone"))
        scores = data.get("scores")
        if zone not in ("top", "bottom", "center") or not isinstance(scores, dict):
            return None
        return {"zone": zone, "scores": scores}
    except (OSError, TypeError, ValueError, json.JSONDecodeError):
        return None


def _store_analysis(cached: Path, analysis: Dict[str, object]) -> None:
    """Persist a placement result so later loads never re-analyse a photo."""
    try:
        _analysis_path(cached).write_text(
            json.dumps(analysis, ensure_ascii=False, sort_keys=True),
            encoding="utf-8")
    except OSError:
        pass


def prepare_pool_image(path: object, project_root: Optional[Path] = None,
                       *, force: bool = False) -> Optional[Dict[str, object]]:
    """Validate, downscale once and analyse one pool image.

    The original file is never re-decoded during live projection: a scaled
    PNG is written to the local cache and reused by both OpenLP and the direct
    projection window. Its placement score is stored in a sidecar file, so
    restarting Studio or reopening the Theme dialog never repeats analysis.
    """
    source = validate_custom_image(path)
    if source is None:
        return None
    try:
        stat = source.stat()
    except OSError:
        return None
    key = hashlib.sha256(
        f"{source}|{stat.st_size}|{int(stat.st_mtime)}|{IMPORT_MAX_SIZE}"
        .encode("utf-8")).hexdigest()[:16]
    directory = cache_dir(project_root) / "pool"
    directory.mkdir(parents=True, exist_ok=True)
    cached = directory / f"{key}.png"
    if force or not cached.is_file():
        original = QImage(str(source))
        if original.isNull():
            return None
        scaled = original.scaled(
            QSize(*IMPORT_MAX_SIZE), Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation)
        if not scaled.save(str(cached), "PNG"):
            return None
    cached_image = QImage(str(cached))
    if cached_image.isNull():
        return None
    analysis = None if force else _read_analysis(cached)
    if analysis is None:
        analysis = analyse_placement(cached_image)
        _store_analysis(cached, analysis)
    return {
        "path": str(source),
        "cache": cached.name,
        "cache_key": key,
        "width": cached_image.width(),
        "height": cached_image.height(),
        "detected_zone": analysis["zone"],
        "scores": analysis["scores"],
    }


def prune_pool_cache(project_root: Optional[Path] = None,
                     keep=()) -> None:
    """Remove old scaled thumbnails that are no longer referenced by a pool."""
    keep_names = {str(name) for name in keep if name}
    directory = cache_dir(project_root) / "pool"
    if not directory.is_dir():
        return
    candidates = [path for path in directory.glob("*.png")
                  if path.name not in keep_names]
    candidates.sort(key=lambda path: path.stat().st_mtime, reverse=True)
    for stale in candidates[POOL_CACHE_FILE_LIMIT:]:
        for path in (stale, _analysis_path(stale)):
            try:
                path.unlink()
            except OSError:
                pass


def pool_cache_path(entry: dict, project_root: Optional[Path] = None
                    ) -> Optional[Path]:
    """Path of the scaled cached image for one pool entry."""
    cache_name = str((entry or {}).get("cache") or "")
    if cache_name:
        candidate = cache_dir(project_root) / "pool" / cache_name
        return candidate if candidate.is_file() else None
    prepared = prepare_pool_image((entry or {}).get("path"), project_root)
    if prepared is None:
        return None
    candidate = cache_dir(project_root) / "pool" / str(prepared["cache"])
    return candidate if candidate.is_file() else None


def cached_pool_pixmap(entry: dict, project_root: Optional[Path] = None
                       ) -> QPixmap:
    """Return a bounded, LRU-cached QPixmap for a scaled pool image."""
    path = pool_cache_path(entry, project_root)
    if path is None:
        return QPixmap()
    key = str((entry or {}).get("cache_key") or path.name)
    with _PIXMAP_LOCK:
        pixmap = _PIXMAP_CACHE.get(key)
        if pixmap is not None:
            _PIXMAP_CACHE.move_to_end(key)
            return pixmap
    image = QImage(str(path))
    if image.isNull():
        return QPixmap()
    pixmap = QPixmap.fromImage(image)
    with _PIXMAP_LOCK:
        _PIXMAP_CACHE[key] = pixmap
        _PIXMAP_CACHE.move_to_end(key)
        while len(_PIXMAP_CACHE) > PIXMAP_CACHE_LIMIT:
            _PIXMAP_CACHE.popitem(last=False)
    return pixmap


def normalise_pool(prefs: dict, project_root: Optional[Path] = None
                   ) -> List[Dict[str, object]]:
    """Return valid pool entries, skipping moved/missing files safely."""
    values = prefs if isinstance(prefs, dict) else {}
    raw = values.get(POOL_IMAGE_KEY) or []
    if isinstance(raw, (str, bytes)) or not isinstance(raw, (list, tuple)):
        raw = []
    entries: List[Dict[str, object]] = []
    seen = set()
    for item in raw:
        if isinstance(item, str):
            item = {"path": item}
        if not isinstance(item, dict):
            continue
        source = validate_custom_image(item.get("path"))
        if source is None:
            continue
        identity = str(source).casefold()
        if identity in seen:
            continue
        seen.add(identity)
        entry = dict(item)
        entry["path"] = str(source)
        cached = None
        if entry.get("cache"):
            candidate = cache_dir(project_root) / "pool" / str(entry["cache"])
            cached = candidate if candidate.is_file() else None
        if cached is None or not entry.get("detected_zone"):
            prepared = prepare_pool_image(source, project_root)
            if prepared is None:
                continue
            entry.update(prepared)
        entries.append(entry)
    return entries


def effective_placement(value) -> str:
    """Resolve ``auto`` to an entry's stored zone without analysing images."""
    if isinstance(value, dict):
        mode = normalise_placement(value.get("placement"))
        if mode != "auto":
            return mode
        entry = value.get("image_entry") or {}
        zone = normalise_placement(entry.get("detected_zone"))
        return zone if zone in ("top", "bottom", "center") else "center"
    return "center" if normalise_placement(value) == "auto" else normalise_placement(value)


def resolve_selection(prefs: dict, *, project_root: Optional[Path] = None
                      ) -> Dict[str, object]:
    """Resolve persisted prefs into the active audience theme selection.

    A missing custom image never blanks the screen: it safely falls back to
    the persisted preset (Classic Sanctuary Dark by default) and reports the
    fallback through ``missing_custom``.
    """
    values = prefs if isinstance(prefs, dict) else {}
    preset_key = normalise_preset(values.get("audience_theme", DEFAULT_PRESET))
    placement_mode = normalise_placement(values.get(PLACEMENT_KEY, "auto"))
    raw_custom = str(values.get("audience_image", "") or "").strip()
    active_value = values.get(POOL_ACTIVE_KEY, True)
    if isinstance(active_value, str):
        pool_active = active_value.strip().casefold() not in (
            "", "0", "false", "no", "off")
    else:
        pool_active = bool(active_value)
    # Selecting a preset deactivates the pool without deleting it. Adding or
    # stepping through images switches the pool back on. The full stored pool
    # is still returned so the Theme dialog can show retained images.
    stored_pool = normalise_pool(values, project_root)
    pool = stored_pool if pool_active else []
    index = normalise_pool_index(values.get(POOL_INDEX_KEY, 0), len(pool))
    entry = pool[index] if index is not None and index < len(pool) else None
    if entry is None:
        # Migrate the original single-image setting into an in-memory pool.
        legacy = validate_custom_image(raw_custom)
        prepared = prepare_pool_image(legacy, project_root) if legacy else None
        if prepared is not None:
            pool = [prepared]
            stored_pool = [prepared]
            index = 0
            entry = prepared
    if entry is not None:
        spec = dict(CUSTOM_PRESET)
        selection = {
            "key": CUSTOM_KEY,
            "label": spec["label"],
            "spec": spec,
            "image": Path(str(entry["path"])),
            "image_entry": entry,
            "missing_custom": False,
            "preset_key": preset_key,
            "placement": placement_mode,
            "pool": stored_pool,
            "pool_index": index,
            "pool_size": len(pool),
            "pool_active": pool_active,
        }
        selection["effective_placement"] = effective_placement(selection)
        return selection
    spec = preset(preset_key)
    return {
        "key": preset_key,
        "label": spec["label"],
        "spec": spec,
        "image": None,
        "image_entry": None,
        "missing_custom": bool(
            raw_custom or (pool_active and values.get(POOL_IMAGE_KEY))),
        "preset_key": preset_key,
        "placement": placement_mode,
        "effective_placement": placement_mode if placement_mode != "auto" else "center",
        "pool": stored_pool,
        "pool_index": None,
        "pool_size": len(pool),
        "pool_active": pool_active,
    }


def themes_root(project_root: Optional[Path] = None,
                theme_manager: object = None) -> Path:
    """Locate OpenLP's theme directory; never depend on network access."""
    manager_path = getattr(theme_manager, "theme_path", None)
    if manager_path:
        return Path(manager_path)
    try:
        from openlp.core.common.registry import Registry

        settings = Registry().get("settings")
        custom = settings.value("advanced/data path") if settings else None
        if custom:
            return Path(str(custom)) / "themes"
    except Exception:
        pass
    appdata = os.environ.get("APPDATA") if os.name == "nt" else None
    if appdata:
        return Path(appdata) / "openlp" / "data" / "themes"
    if os.name == "darwin":
        return Path.home() / "Library" / "Application Support" / "openlp" / "data" / "themes"
    return Path.home() / ".local" / "share" / "openlp" / "data" / "themes"


def cache_dir(project_root: Optional[Path] = None) -> Path:
    """Where generated audience backgrounds live.

    Frozen builds always use the writable user-data directory; callers may keep
    passing the bundled root for backwards compatibility.
    """
    if paths.is_frozen():
        return paths.user_dir("data/audience_themes")
    root = Path(project_root) if project_root else paths.bundled_dir()
    path = root / "data" / "audience_themes"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _qimage_from_array(array: np.ndarray) -> QImage:
    height, width, _channels = array.shape
    image = QImage(width, height, QImage.Format.Format_RGB888)
    data = np.clip(array, 0, 255).astype(np.uint8)
    for row in range(height):
        view = memoryview(image.scanLine(row))
        view[:width * 3] = data[row].tobytes()
    return image


def _draw_overlay(image: QImage, color: Tuple[int, int, int], alpha: int) -> QImage:
    """Composite a translucent scrim onto a copy of ``image``."""
    if alpha <= 0:
        return image
    overlay = QImage(image.size(), QImage.Format.Format_ARGB32)
    overlay.fill(QColor(color[0], color[1], color[2], min(255, int(alpha))))
    painter = QPainter(image)
    try:
        painter.setCompositionMode(
            QPainter.CompositionMode.CompositionMode_SourceOver)
        painter.drawImage(0, 0, overlay)
    finally:
        painter.end()
    return image


def placement_rect(width: int, height: int, placement: str) -> QRect:
    """Screen-space zone used for the text scrim and OpenLP alignment."""
    zone = effective_placement(placement)
    if zone == "top":
        return QRect(int(width * 0.07), int(height * 0.03),
                     int(width * 0.86), int(height * 0.34))
    if zone == "bottom":
        return QRect(int(width * 0.07), int(height * 0.63),
                     int(width * 0.86), int(height * 0.34))
    return QRect(int(width * 0.07), int(height * 0.33),
                 int(width * 0.86), int(height * 0.34))


def _draw_text_scrim(image: QImage, placement: str, spec: dict) -> QImage:
    """Paint a soft, translucent readability panel behind projected text."""
    rect = placement_rect(image.width(), image.height(), placement)
    rect.adjust(-12, -10, 12, 10)
    light = str(spec.get("kind", "dark")).casefold() == "light"
    color = QColor(255, 252, 240, 26 if light else 58)
    painter = QPainter(image)
    try:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color)
        painter.drawRoundedRect(rect, 18, 18)
    finally:
        painter.end()
    return image


def build_background(selection: dict, *, size: Tuple[int, int] = (1920, 1080),
                     scrim: bool = True,
                     project_root: Optional[Path] = None) -> QImage:
    """Render an offline second-screen background image.

    Presets use deterministic gradients, a soft glow and fine texture. A custom
    local photo is centre-cropped from its one-time scaled cache and receives
    both the global scrim and a local panel in the chosen text zone.
    """
    width, height = (max(320, int(size[0])), max(180, int(size[1])))
    spec = selection.get("spec") or preset(DEFAULT_PRESET)
    source = selection.get("image")

    if source is not None:
        entry = selection.get("image_entry") or {}
        cached = pool_cache_path(entry, project_root) if entry else None
        original = QImage(str(cached or source))
        if original.isNull():
            raise ValueError(f"Cannot read custom audience image: {source}")
        scaled = original.scaled(
            QSize(width, height), Qt.AspectRatioMode.KeepAspectRatioByExpanding,
            Qt.TransformationMode.SmoothTransformation)
        image = QImage(width, height, QImage.Format.Format_RGB888)
        painter = QPainter(image)
        try:
            target_rect = image.rect()
            left = max(0, (scaled.width() - width) // 2)
            top = max(0, (scaled.height() - height) // 2)
            source_rect = scaled.rect()
            source_rect.setLeft(left)
            source_rect.setTop(top)
            source_rect.setWidth(min(width, scaled.width() - left))
            source_rect.setHeight(min(height, scaled.height() - top))
            painter.drawImage(target_rect, scaled, source_rect)
        finally:
            painter.end()
    else:
        y = np.linspace(0.0, 1.0, height, dtype=np.float32)[:, None, None]
        stops = spec.get("stops") or preset(DEFAULT_PRESET)["stops"]
        array = np.zeros((height, width, 3), dtype=np.float32)
        for index in range(len(stops) - 1):
            start, start_rgb = stops[index]
            end, end_rgb = stops[index + 1]
            if end <= start:
                continue
            factor = np.clip((y - start) / (end - start), 0.0, 1.0)
            amount = np.where((y >= start) & (y <= end), factor,
                              np.where(y > end, 1.0, 0.0))
            band = (np.array(start_rgb, dtype=np.float32)
                    + (np.array(end_rgb, dtype=np.float32)
                       - np.array(start_rgb, dtype=np.float32)) * amount)
            if index == 0:
                array = band
            else:
                array = np.where((y >= start) & (y <= end), band, array)
        glow = spec.get("glow")
        if glow:
            rgb, strength, cy, radius = glow
            xs = np.linspace(-1.0, 1.0, width, dtype=np.float32)[None, :]
            ys = np.linspace(-0.25, 1.75, height, dtype=np.float32)[:, None]
            falloff = np.exp(-(((xs / float(radius)) ** 2)
                               + (((ys - float(cy)) / 0.30) ** 2)))
            falloff = falloff[:, :, None] * float(strength)
            array = (array * (1.0 - falloff)
                     + np.array(rgb, dtype=np.float32) * falloff)
        texture = float(spec.get("texture") or 0.0)
        if texture:
            rng = np.random.default_rng(20261126)
            noise = rng.normal(0.0, texture, (height, width, 1)).astype(np.float32)
            array = array + noise
        image = _qimage_from_array(array)

    if scrim:
        if spec.get("kind") == "light":
            overlay_rgb, alpha = (255, 250, 236), int(spec.get("scrim_alpha", 20))
        else:
            overlay_rgb, alpha = (0, 0, 0), int(spec.get("scrim_alpha", 100))
        image = _draw_overlay(image, overlay_rgb, alpha)
        if source is not None:
            image = _draw_text_scrim(
                image, effective_placement(selection), spec)
    return image


def _cache_key(selection: dict, scrim: bool) -> str:
    placement = effective_placement(selection)
    base = (f"{selection.get('key', DEFAULT_PRESET)}|"
            f"{'scrim' if scrim else 'plain'}|{placement}")
    entry = selection.get("image_entry") or {}
    if entry.get("cache_key"):
        base += f"|{entry['cache_key']}"
    source = selection.get("image")
    if source is not None:
        try:
            stat = source.stat()
            base += f"|{source}|{stat.st_size}|{int(stat.st_mtime)}"
        except OSError:
            base += f"|{source}"
    return hashlib.sha256(base.encode("utf-8")).hexdigest()[:18]


def ensure_background(selection: dict, project_root: Optional[Path] = None,
                      *, scrim: bool = True,
                      size: Tuple[int, int] = (1920, 1080)) -> Path:
    """Return a cached background image, generating it only when needed."""
    directory = cache_dir(project_root)
    target = directory / f"audience_{_cache_key(selection, scrim)}.png"
    if not target.is_file():
        build_background(selection, size=size, scrim=scrim,
                         project_root=project_root).save(str(target), "PNG")
    return target


def preview_pixmap(selection: dict, project_root: Optional[Path] = None,
                   *, scrim: bool = True,
                   size: Tuple[int, int] = (320, 180)) -> QPixmap:
    """Small local thumbnail for the Theme dialog; never shown on cockpit panes."""
    image = build_background(selection, size=size, scrim=scrim,
                             project_root=project_root)
    return QPixmap.fromImage(image)


def openlp_theme_name(selection: dict) -> str:
    """Stable OpenLP theme name for this selection."""
    key = str(selection.get("key", DEFAULT_PRESET))
    return f"LPGHANA-AI-{key}"


def _path_json(path: Path) -> dict:
    """OpenLP JSON representation of a relative Path object."""
    return {
        "json_meta": {"class": "Path", "version": 1},
        "parts": [path.name],
    }


def theme_payload(theme_name: str, background: Path, spec: dict,
                  placement: str = "center") -> dict:
    """Build an OpenLP v2 theme JSON document for a projected background."""
    zone = effective_placement(placement)
    vertical = PLACEMENT_VALUES.get(zone, 1)
    main = {
        "bold": True,
        "color": spec.get("text", "#FFFFFF"),
        "height": 690,
        "italics": False,
        "line_adjustment": 0,
        "letter_adjustment": 0,
        "location": "",
        "name": "Arial",
        "outline": False,
        "outline_color": spec.get("shadow", "#000000"),
        "outline_size": 2,
        "override": False,
        "shadow": True,
        "shadow_color": spec.get("shadow", "#000000"),
        "shadow_size": 6,
        "size": 64,
        "width": 1004,
        "wrap": False,
        "x": 10,
        "y": 10,
    }
    footer = dict(main)
    footer.update({"bold": False, "size": 18, "height": 90, "y": 690})
    if zone == "top":
        main.update({"height": 300, "y": 12, "size": 56})
    elif zone == "bottom":
        main.update({"height": 300, "y": 410, "size": 56})
    return {
        "background": {
            "border_color": "#000000",
            "color": "#000000",
            "direction": "vertical",
            "end_color": "#000000",
            "filename": _path_json(background),
            "start_color": "#000000",
            "type": "image",
        },
        "display": {
            "horizontal_align": 2,
            "horizontal_align_footer": 2,
            "slide_transition": False,
            "slide_transition_type": 0,
            "slide_transition_speed": 0,
            "slide_transition_direction": 0,
            "slide_transition_reverse": False,
            "vertical_align": vertical,
            "vertical_align_footer": 2,
        },
        "font": {"footer": footer, "main": main},
        "theme_name": theme_name,
        "version": 2,
    }


def install_theme(selection: dict, background: Path,
                  project_root: Optional[Path] = None,
                  *, theme_manager: object = None,
                  scrim: bool = True) -> str:
    """Write/copy an OpenLP theme and reload the manager when available."""
    name = openlp_theme_name(selection)
    root = themes_root(project_root, theme_manager)
    root.mkdir(parents=True, exist_ok=True)
    theme_dir = root / name
    theme_dir.mkdir(parents=True, exist_ok=True)

    image_name = background.name
    if not image_name.startswith("audience_"):
        image_name = f"audience_{image_name}"
    destination = root / image_name
    if background.resolve() != destination.resolve():
        shutil.copyfile(str(background), str(destination))

    payload = theme_payload(name, destination,
                            selection.get("spec") or preset(DEFAULT_PRESET),
                            placement=effective_placement(selection))
    theme_file = theme_dir / f"{name}.json"
    theme_file.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    if theme_manager is not None and hasattr(theme_manager, "load_themes"):
        try:
            theme_manager.load_themes()
        except Exception:
            pass
    return name


def emphasis_tag(selection: dict) -> str:
    """OpenLP formatting tag that stays readable on this audience theme."""
    tag = str((selection.get("spec") or {}).get("emphasis", "y") or "y")
    return tag if tag in OPENLP_TAG_CHARS else "y"


def wrap_projection_emphasis(text: object, highlights, tag: str = "y") -> str:
    """Wrap repeated phrases in OpenLP tags for the second screen.

    ``{st}`` is OpenLP's built-in bold tag. Colour tags are the protected
    formatting tags already shipped with LP Ghana, so no custom format tag or
    network asset is required.
    """
    clean_tag = tag if tag in OPENLP_TAG_CHARS else "y"
    source = str(text or "")
    terms: List[str] = []
    for term in highlights or ():
        token = " ".join(str(term or "").split())
        if token and token.casefold() not in [t.casefold() for t in terms]:
            terms.append(token)
    if not source or not terms:
        return source
    terms.sort(key=len, reverse=True)
    pattern = re.compile(
        "|".join(r"(?<!\w)" + re.escape(term) + r"(?!\w)" for term in terms),
        re.IGNORECASE | re.UNICODE)
    opening = "{" + clean_tag + "}{st}"
    closing = "{/st}{/" + clean_tag + "}"
    return pattern.sub(lambda match: opening + match.group(0) + closing, source)
