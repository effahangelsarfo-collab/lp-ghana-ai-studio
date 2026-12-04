# -*- coding: utf-8 -*-
"""LP Ghana AI Studio - one window, every pane together.

Layout:
    top bar      Scriptures | Slides | Songs     status / outputs / theme /
                                                studio / remote / settings
    left column  Scripture browser & search (narrow / portrait)
    right side   Live display | Preview (two big landscape panes)
                 underneath: Live transcript + Queue | Recent detections |
                             Spoken Scripture detected

The old separate Preview pane and the "Full Bible verse (staged - not Live)"
group were removed: the former "Main output / LIVE OUTPUT - LP Ghana" pane is
now the one big Preview, and spoken verses show only their reference in the
Spoken Scripture list (the full passage is kept for staging/projection).
Every detected or manually presented verse is dispatched to
LP Ghana's LIVE controller through :mod:`lp_ghana_unified`; LP Ghana itself is
embedded in the Slides page so there is never a second top-level window.
"""
from __future__ import annotations

import html
import json
import os
import re
import sys
import copy
import threading
import time
from collections import Counter, OrderedDict, deque
from pathlib import Path
from types import SimpleNamespace
from typing import List, Optional, Tuple
import weakref

# Install diagnostics before Qt/OpenLP workers can raise. Importing Studio
# directly (for example from tests or a custom launcher) must be covered too.
_STUDIO_ROOT = Path(__file__).resolve().parent
if str(_STUDIO_ROOT) not in sys.path:
    sys.path.insert(0, str(_STUDIO_ROOT))
from studio_diagnostics import install_crash_diagnostics  # noqa: E402
_CRASH_LOG_PATH = install_crash_diagnostics(_STUDIO_ROOT)

from PySide6.QtCore import QEvent, QRect, QThread, QTimer, Qt, Signal
from PySide6.QtGui import (
    QColor, QFont, QFontDatabase, QGuiApplication, QIcon, QImage, QPainter,
    QPixmap, QTextDocument,
)
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QButtonGroup, QCheckBox, QComboBox, QDialog,
    QFileDialog, QFrame, QGraphicsDropShadowEffect, QGroupBox, QHBoxLayout,
    QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMenu,
    QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QSpinBox,
    QStackedWidget, QTabBar, QTabWidget, QTextBrowser, QVBoxLayout, QWidget,
    QWidgetAction,
)

import lp_dispatcher as dispatcher_module
import lp_ghana_embed as embed_module
import lp_ghana_unified as unified_module
import scripture_parser as parser_module
import verse_lookup
import audience_themes as audience_module
import ndi_output as ndi_module
import paths
import slides_data
import songs_data
from akan_bible_bridge import parse_verse_id

# Read-only resources stay in the bundle (_MEIPASS / exe folder / source tree).
PROJECT_DIR = paths.bundled_dir()
# Writable settings/persistence stay in %APPDATA% for frozen installs.
paths.prepare_user_data()

ICON_PATH = paths.bundled_path("assets", "lp_ghana_icon.ico")
if not ICON_PATH.is_file():
    ICON_PATH = paths.bundled_path("assets", "lp_ghana_icon.png")

# Optional panel visibility. Defaults keep the main projection workspace
# spacious: transcript on, queue and detection cards off until asked for.
VIEW_PREFS_FILE = paths.config_path("studio_view_prefs.json")
DEFAULT_VIEW_PREFS = {
    "live_transcript": True,
    "queue": False,
    "recent_detections": False,
}


def load_view_prefs() -> dict:
    """Read panel preferences; missing or corrupt files fall back to defaults."""
    prefs = dict(DEFAULT_VIEW_PREFS)
    try:
        if VIEW_PREFS_FILE.is_file():
            data = json.loads(VIEW_PREFS_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                for key in prefs:
                    if key in data:
                        prefs[key] = bool(data[key])
    except Exception:
        pass
    return prefs


def save_view_prefs(prefs: dict) -> None:
    """Persist panel preferences without ever blocking the GUI.

    The same JSON file also stores the operator theme, so merge with whatever
    is already on disk instead of replacing the whole document.
    """
    try:
        data = {}
        if VIEW_PREFS_FILE.is_file():
            loaded = json.loads(VIEW_PREFS_FILE.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data.update(loaded)
        data.update(prefs)
        VIEW_PREFS_FILE.write_text(
            json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")
    except Exception:
        pass


# Operator cockpit theme preference. It lives in the existing view-prefs JSON
# so no new settings file is introduced. Projection/second-screen styling never
# reads this value.
OPERATOR_THEME_KEY = "operator_mode"
DEFAULT_OPERATOR_THEME = "dark"


def normalise_operator_theme(value: object) -> str:
    """Return ``'dark'`` or ``'light'`` for any user-facing theme name."""
    key = str(value or "").strip().casefold()
    if key in ("light", "daylight", "day"):
        return "light"
    return "dark"


def load_operator_theme() -> str:
    """Read the persisted Operator Mode; missing/corrupt data means dark."""
    try:
        if VIEW_PREFS_FILE.is_file():
            data = json.loads(VIEW_PREFS_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return normalise_operator_theme(
                    data.get(OPERATOR_THEME_KEY, DEFAULT_OPERATOR_THEME))
    except Exception:
        pass
    return DEFAULT_OPERATOR_THEME


def save_operator_theme(mode: object) -> str:
    """Persist Operator Mode alongside the Views panel preferences."""
    theme = normalise_operator_theme(mode)
    data = {}
    try:
        if VIEW_PREFS_FILE.is_file():
            loaded = json.loads(VIEW_PREFS_FILE.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data.update(loaded)
    except Exception:
        pass
    data[OPERATOR_THEME_KEY] = theme
    try:
        VIEW_PREFS_FILE.write_text(
            json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")
    except Exception:
        pass
    return theme


# Audience projection preference keys. They share the existing JSON settings
# file with Views and Operator Mode, but are never read by operator styling.
AUDIENCE_THEME_KEY = "audience_theme"
AUDIENCE_IMAGE_KEY = "audience_image"
AUDIENCE_SCRIM_KEY = "audience_scrim"
AUDIENCE_IMAGE_POOL_KEY = audience_module.POOL_IMAGE_KEY
AUDIENCE_POOL_INDEX_KEY = audience_module.POOL_INDEX_KEY
AUDIENCE_POOL_ACTIVE_KEY = audience_module.POOL_ACTIVE_KEY
AUDIENCE_PLACEMENT_KEY = audience_module.PLACEMENT_KEY


def load_audience_prefs() -> dict:
    """Read audience-screen settings with safe inline defaults."""
    defaults = {
        AUDIENCE_THEME_KEY: audience_module.DEFAULT_PRESET,
        AUDIENCE_IMAGE_KEY: "",
        AUDIENCE_SCRIM_KEY: True,
        AUDIENCE_IMAGE_POOL_KEY: [],
        AUDIENCE_POOL_INDEX_KEY: 0,
        AUDIENCE_POOL_ACTIVE_KEY: True,
        AUDIENCE_PLACEMENT_KEY: "auto",
    }
    try:
        if VIEW_PREFS_FILE.is_file():
            data = json.loads(VIEW_PREFS_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                for key in defaults:
                    if key in data:
                        defaults[key] = data[key]
    except Exception:
        pass
    defaults[AUDIENCE_SCRIM_KEY] = bool(defaults[AUDIENCE_SCRIM_KEY])
    if not isinstance(defaults[AUDIENCE_IMAGE_POOL_KEY], list):
        defaults[AUDIENCE_IMAGE_POOL_KEY] = []
    try:
        defaults[AUDIENCE_POOL_INDEX_KEY] = int(
            defaults[AUDIENCE_POOL_INDEX_KEY] or 0)
    except (TypeError, ValueError):
        defaults[AUDIENCE_POOL_INDEX_KEY] = 0
    active = defaults[AUDIENCE_POOL_ACTIVE_KEY]
    if isinstance(active, str):
        defaults[AUDIENCE_POOL_ACTIVE_KEY] = active.strip().casefold() not in (
            "", "0", "false", "no", "off")
    else:
        defaults[AUDIENCE_POOL_ACTIVE_KEY] = bool(active)
    defaults[AUDIENCE_PLACEMENT_KEY] = audience_module.normalise_placement(
        defaults[AUDIENCE_PLACEMENT_KEY])
    return defaults


def save_audience_prefs(patch: dict) -> dict:
    """Merge and persist audience-screen settings without losing other keys."""
    current = load_audience_prefs()
    if isinstance(patch, dict):
        for key in (AUDIENCE_THEME_KEY, AUDIENCE_IMAGE_KEY, AUDIENCE_SCRIM_KEY,
                    AUDIENCE_IMAGE_POOL_KEY, AUDIENCE_POOL_INDEX_KEY,
                    AUDIENCE_POOL_ACTIVE_KEY, AUDIENCE_PLACEMENT_KEY):
            if key in patch:
                current[key] = patch[key]
    current[AUDIENCE_PLACEMENT_KEY] = audience_module.normalise_placement(
        current.get(AUDIENCE_PLACEMENT_KEY))
    save_view_prefs(current)
    return current


# Direct local-monitor output assignments. They share the existing settings
# JSON with Views / Operator Mode / Audience Themes, but the output windows
# never read the operator palette: each one installs its own explicit colours.
DIRECT_LIVE_SCREEN_KEY = "direct_live_screen"
DIRECT_PREVIEW_SCREEN_KEY = "direct_preview_screen"
OUTPUT_SCREEN_KEYS = ("live", "preview")

# Optional NDI sender + stage-output preferences. They share the same settings
# JSON but never change operator styling.
NDI_ENABLED_KEY = "ndi_enabled"
LAYOUT_MODE_KEY = "layout_mode"
LOWER_THIRD_THEME_KEY = audience_module.LOWER_THIRD_THEME_KEY
OUTPUT_RESOLUTION_KEY = "output_resolution"
OUTPUT_TEXT_SIZE_KEY = "output_text_size"
FONT_FAMILY_KEY = "scripture_font_family"
FONT_STYLE_KEY = "scripture_font_style"
DEFAULT_FONT_FAMILY = "Segoe UI"
FONT_STYLES = ("regular", "bold", "italic", "bold italic")
FONT_STYLE_LABELS = {
    "regular": "Regular",
    "bold": "Bold",
    "italic": "Italic",
    "bold italic": "Bold Italic",
}
REMOTE_OFFLINE_READOUT = "API offline - auth=false, bibles=false"
ASR_ENDPOINT_READOUT = "http://localhost:4316/api/v2/asr?model=small&punc=int8"
VERSE_PUSH_NOTE = "Detected/presented verses are sent to LP Ghana Live"
LAYOUT_MODES = ("full", "lower")
OUTPUT_RESOLUTION_PRESETS = ("auto", "1920x1080", "1280x720",
                             "1366x768", "1024x768")


def normalise_font_family(value: object) -> str:
    """Return a safe, CSS-friendly font family name."""
    text = str(value or "").strip()
    if not text:
        return DEFAULT_FONT_FAMILY
    # CSS string delimiters and HTML/JS metacharacters cannot be allowed in a
    # family name that is embedded into scripture markup.
    text = re.sub(r"[\\<>'\"{};]", "", text).strip()
    return text[:80] or DEFAULT_FONT_FAMILY


def normalise_font_style(value: object) -> str:
    """Map UI aliases to one of the four supported scripture styles."""
    key = re.sub(r"\s+", " ", str(value or "").strip().casefold())
    if key in ("", "default", "auto"):
        return "bold"
    if key in ("regular", "normal", "plain", "400"):
        return "regular"
    if key in ("bold", "b", "700", "strong"):
        return "bold"
    if key in ("italic", "italics", "i", "oblique"):
        return "italic"
    if key in ("bold italic", "italic bold", "bold-italic", "bi", "ib"):
        return "bold italic"
    return "bold"


def font_css(font_style: object) -> Tuple[str, str]:
    """Return ``(font-weight, font-style)`` CSS for a normalised style."""
    style = normalise_font_style(font_style)
    weight = "700" if "bold" in style else "400"
    italic = "italic" if "italic" in style else "normal"
    return weight, italic


def font_family_css(font_family: object) -> str:
    """Return a quoted CSS family stack with broad Unicode coverage fallbacks."""
    family = normalise_font_family(font_family)
    return (f"'{family}', 'Segoe UI', 'DejaVu Sans', "
            f"'Arial Unicode MS', sans-serif")


def available_font_families() -> List[str]:
    """System fonts plus a clean default; ordered for Akan/Twi readability."""
    families = [DEFAULT_FONT_FAMILY]
    preferred = ("DejaVu Sans", "Noto Sans", "Arial Unicode MS",
                 "Microsoft YaHei", "Calibri", "Arial", "Tahoma")
    try:
        installed = list(QFontDatabase.families())
    except Exception:
        installed = []
    for name in preferred:
        if any(name.casefold() == item.casefold() for item in installed):
            families.append(name)
    for name in sorted(installed, key=str.casefold):
        if any(name.casefold() == item.casefold() for item in families):
            continue
        families.append(name)
    return families


def normalise_layout_mode(value: object) -> str:
    key = str(value or "").strip().casefold()
    if key in ("lower", "lower_third", "lower-third", "lower third"):
        return "lower"
    return "full"


def normalise_output_resolution(value: object) -> str:
    """Return ``auto`` or a clamped ``WxH`` string."""
    if value is None:
        return "auto"
    if isinstance(value, (tuple, list)) and len(value) >= 2:
        numbers = [value[0], value[1]]
    else:
        text = str(value).strip().casefold()
        if text in ("", "auto"):
            return "auto"
        numbers = re.findall(r"\d+", text)
    if len(numbers) < 2:
        return "auto"
    try:
        width = max(320, min(4096, int(numbers[0])))
        height = max(240, min(2160, int(numbers[1])))
    except (TypeError, ValueError):
        return "auto"
    return f"{width}x{height}"


def resolution_tuple(value: object) -> Optional[Tuple[int, int]]:
    """Return ``(width, height)`` for a normalised resolution, or None."""
    normal = normalise_output_resolution(value)
    if normal == "auto":
        return None
    width, height = normal.split("x", 1)
    return int(width), int(height)


def normalise_text_size(value: object):
    """Return ``auto`` or a clamped manual font point size."""
    text = str(value or "").strip().casefold()
    if text in ("", "auto", "none"):
        return "auto"
    try:
        return max(20, min(96, int(round(float(text)))))
    except (TypeError, ValueError):
        return "auto"


def normalise_output_screen(value: object, screen_count: Optional[int] = None) -> Optional[int]:
    """Return a valid zero-based screen index, or ``None`` when unset.

    ``False``/empty strings mean "no output". An index beyond the currently
    connected monitors is dropped so a saved assignment from a removed screen
    cannot create an off-screen window on the next launch.
    """
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, str) and not value.strip():
        return None
    try:
        index = int(value)
    except (TypeError, ValueError):
        return None
    if index < 0:
        return None
    if screen_count is not None and index >= int(screen_count):
        return None
    return index


def load_output_prefs() -> dict:
    """Read direct screens, NDI, layout, resolution and text-size prefs."""
    defaults = {
        DIRECT_LIVE_SCREEN_KEY: None,
        DIRECT_PREVIEW_SCREEN_KEY: None,
        NDI_ENABLED_KEY: False,
        LAYOUT_MODE_KEY: "full",
        LOWER_THIRD_THEME_KEY: audience_module.TRANSPARENT_KEY,
        OUTPUT_RESOLUTION_KEY: "auto",
        OUTPUT_TEXT_SIZE_KEY: "auto",
        FONT_FAMILY_KEY: DEFAULT_FONT_FAMILY,
        FONT_STYLE_KEY: "bold",
    }
    try:
        if VIEW_PREFS_FILE.is_file():
            data = json.loads(VIEW_PREFS_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                for key in defaults:
                    if key not in data:
                        continue
                    value = data[key]
                    if key in (DIRECT_LIVE_SCREEN_KEY, DIRECT_PREVIEW_SCREEN_KEY):
                        defaults[key] = normalise_output_screen(value)
                    elif key == NDI_ENABLED_KEY:
                        defaults[key] = bool(value)
                    elif key == LAYOUT_MODE_KEY:
                        defaults[key] = normalise_layout_mode(value)
                    elif key == LOWER_THIRD_THEME_KEY:
                        defaults[key] = audience_module.normalise_lower_third_theme(
                            value)
                    elif key == OUTPUT_RESOLUTION_KEY:
                        defaults[key] = normalise_output_resolution(value)
                    elif key == OUTPUT_TEXT_SIZE_KEY:
                        defaults[key] = normalise_text_size(value)
                    elif key == FONT_FAMILY_KEY:
                        defaults[key] = normalise_font_family(value)
                    elif key == FONT_STYLE_KEY:
                        defaults[key] = normalise_font_style(value)
    except Exception:
        pass
    return defaults


def save_output_prefs(patch: dict) -> dict:
    """Persist output settings alongside all other studio preferences."""
    current = load_output_prefs()
    if isinstance(patch, dict):
        for key, value in patch.items():
            if key in (DIRECT_LIVE_SCREEN_KEY, DIRECT_PREVIEW_SCREEN_KEY):
                current[key] = normalise_output_screen(value)
            elif key == NDI_ENABLED_KEY:
                current[key] = bool(value)
            elif key == LAYOUT_MODE_KEY:
                current[key] = normalise_layout_mode(value)
            elif key == LOWER_THIRD_THEME_KEY:
                current[key] = audience_module.normalise_lower_third_theme(value)
            elif key == OUTPUT_RESOLUTION_KEY:
                current[key] = normalise_output_resolution(value)
            elif key == OUTPUT_TEXT_SIZE_KEY:
                current[key] = normalise_text_size(value)
            elif key == FONT_FAMILY_KEY:
                current[key] = normalise_font_family(value)
            elif key == FONT_STYLE_KEY:
                current[key] = normalise_font_style(value)
    save_view_prefs(current)
    return current


def output_screen_entries(screens=None, primary=None) -> List[dict]:
    """Describe connected monitors for menus and tests.

    Labels are stable numbers (Screen 1, Screen 2, ...) rather than driver
    names, with ``(Primary)`` on the OS primary monitor. ``screens`` and
    ``primary`` are injectable so the menu can be verified offscreen.
    """
    try:
        screens = list(screens if screens is not None
                       else QGuiApplication.screens())
        primary = primary if primary is not None else QGuiApplication.primaryScreen()
    except Exception:
        screens, primary = [], None
    entries = []
    for index, screen in enumerate(screens):
        label = f"Screen {index + 1}"
        if primary is not None and screen is primary:
            label += " (Primary)"
        entries.append({"index": index, "label": label, "screen": screen})
    return entries


# Refined dark studio palette, flat and readable in a dimly lit room.
# Warm gold is reserved for active tabs, primary "Push live" actions and key
# highlights. The only emerald in the whole UI is the small live-output dot.
CANVAS = "#121417"          # page background
CARD = "#181B20"            # quiet surface: shade alone separates sections
CARD_RAISED = "#20242C"     # hover / subtle elevation
BORDER = "#232833"          # ultra-thin hairline, used sparingly
BORDER_SOFT = "#1E222A"
TEXT_PRIMARY = "#F3F4F6"    # crisp off-white
TEXT_MUTED = "#9CA3AF"      # cool-gray secondary labels
TEXT_FAINT = "#6B7280"      # status bar
GOLD = "#D4AF37"
GOLD_LIGHT = "#E5C158"
GOLD_DEEP = "#B8972E"
EMERALD = "#10B981"         # live-output badge only

# Legacy names kept as aliases: scripture HTML and status helpers keep using
# them, so no projection logic needs to change for the redesign.
LEMON = GOLD
LEMON_HOVER = GOLD_DEEP
LEMON_LIGHT = GOLD_LIGHT
BLACK = CANVAS
BLACK_0A = CANVAS
BLACK_12 = CANVAS
WHITE = TEXT_PRIMARY
GRAY = TEXT_MUTED

# ---------------------------------------------------------------------------
# Operator-only palettes. The dark palette is byte-for-byte the existing
# charcoal/gold look. Light mode is a high-contrast daylight palette, still
# using warm gold for active controls. These colours are used by operator
# widgets only; OpenLP's projection display never reads them.
# ---------------------------------------------------------------------------
STUDIO_PALETTES = {
    "dark": {
        "CANVAS": "#121417",
        "CARD": "#181B20",
        "CARD_RAISED": "#20242C",
        "BORDER": "#232833",
        "BORDER_SOFT": "#1E222A",
        "TEXT_PRIMARY": "#F3F4F6",
        "TEXT_MUTED": "#9CA3AF",
        "TEXT_FAINT": "#6B7280",
        "GOLD": "#D4AF37",
        "GOLD_LIGHT": "#E5C158",
        # Verse references sit on the page background, not on a dark button.
        # Keep the bright gold in Dark Mode; use the darker gold in Daylight
        # so the reference stays legible on the off-white surface.
        "REFERENCE_GOLD": "#E5C158",
        "GOLD_DEEP": "#B8972E",
        "EMERALD": "#10B981",
        "HOVER_BORDER": "#3A4150",
        "PRESSED": "#171A1F",
        "ALT_ROW": "#16191E",
        "SELECTED": "#262B34",
        "HIGHLIGHT_BG": "#3B3117",
    },
    "light": {
        "CANVAS": "#F4F5F7",
        "CARD": "#FFFFFF",
        "CARD_RAISED": "#ECEFF3",
        "BORDER": "#D8DCE3",
        "BORDER_SOFT": "#E5E9EF",
        "TEXT_PRIMARY": "#1A1D21",
        "TEXT_MUTED": "#4B5563",
        "TEXT_FAINT": "#6B7280",
        "GOLD": "#B8860B",
        "GOLD_LIGHT": "#D4AF37",
        "GOLD_DEEP": "#946A08",
        "REFERENCE_GOLD": "#B8860B",
        "EMERALD": "#0F9D6E",
        "HOVER_BORDER": "#B8860B",
        "PRESSED": "#DEE3EA",
        "ALT_ROW": "#F8F9FB",
        "SELECTED": "#E8DFC6",
        "HIGHLIGHT_BG": "#FFF2C2",
    },
}

_ACTIVE_OPERATOR_THEME = load_operator_theme()


def active_operator_theme() -> str:
    """Theme currently applied to the operator cockpit."""
    return _ACTIVE_OPERATOR_THEME


def operator_palette(mode: object = None) -> dict:
    """Return a copy of the palette for ``mode`` (or the active mode)."""
    key = normalise_operator_theme(
        mode if mode is not None else _ACTIVE_OPERATOR_THEME)
    return dict(STUDIO_PALETTES[key])


def set_active_operator_theme(mode: object) -> str:
    """Update the module-level palette used by scripture HTML rendering."""
    global _ACTIVE_OPERATOR_THEME
    _ACTIVE_OPERATOR_THEME = normalise_operator_theme(mode)
    return _ACTIVE_OPERATOR_THEME


def _html(text: object) -> str:
    """Escape resolved Bible text before putting it into a QTextBrowser."""
    return html.escape(str(text or "")).replace("\n", "<br>")


# Scripture must read as one large, bold block - never as tiny subscript or
# superscript. These sizes are deliberately big enough to dominate a pane.
SCRIPTURE_TEXT_PT = 34
SCRIPTURE_REFERENCE_PT = 20
SCRIPTURE_STATUS_PT = 18

# OpenLP formatting toggles and HTML sub/sup tags shrink text. Strip them so
# the passage is always rendered at full size in the Studio panes.
_FORMAT_STRIP = (
    ("{su}", ""), ("{/su}", ""), ("{sb}", ""), ("{/sb}", ""),
    ("{br}", " "), ("<sup>", ""), ("</sup>", ""), ("<sub>", ""),
    ("</sub>", ""),
)


def _scripture_plain(text: object) -> str:
    """Return clean passage text with no sub/sup or OpenLP formatting tags."""
    clean = str(text or "")
    for token, replacement in _FORMAT_STRIP:
        clean = clean.replace(token, replacement)
    clean = re.sub(r"</?(?:sub|sup)\b[^>]*>", "", clean, flags=re.I)
    # Collapse only excessive blank lines; keep real verse line breaks.
    clean = re.sub(r"[ \t]+\n", "\n", clean)
    return clean.strip()


# ---------------------------------------------------------------------------
# Voice verse navigation
# ---------------------------------------------------------------------------
# Only explicit, verse-scoped commands may move the active chapter. Ordinary
# phrases such as "go forward" or "go back" never match because every pattern
# requires the word ``verse`` (or its Twi marker) in the same utterance.
_VOICE_NEXT_RE = re.compile(
    r"\b(?:go to |read |jump to )?(?:the )?(?:next|following) verse\b")
_VOICE_PREV_RE = re.compile(
    r"\b(?:go to |read )?(?:the )?(?:previous|preceding|last) verse\b"
    r"|\bgo back (?:to )?(?:the )?(?:previous|preceding|last) verse\b"
    r"|\bbring back (?:the )?(?:previous|preceding|last) verse\b"
    r"|\b(?:go back|back|bring back) (?:one|a) verse\b")
_VOICE_DIRECT_RE = re.compile(
    r"\b(?:go to |read |jump to |open |show |display )?"
    r"(?:the )?(?:verses?|nkyekyem(?:u|e)?|v|vs)\s+"
    r"(?:number |no )?([a-z0-9]+(?:\s+[a-z0-9]+){0,4})\b")


def parse_voice_verse_command(text: object) -> Optional[dict]:
    """Parse an intentional verse command from live speech.

    Returns ``{"action": "next"|"previous"|"jump", "number": int}`` or
    ``None``. Spoken number words are handled by the existing scripture
    parser, so English and Twi numerals work without a second word list.
    """
    norm = parser_module.normalize(str(text or ""))
    if not norm:
        return None
    if _VOICE_NEXT_RE.search(norm):
        return {"action": "next"}
    if _VOICE_PREV_RE.search(norm):
        return {"action": "previous"}
    match = _VOICE_DIRECT_RE.search(norm)
    if match is None:
        return None
    number = parser_module.number_from_phrase(match.group(1))
    if number is None or not 1 <= number <= 999:
        return None
    return {"action": "jump", "number": number}


# Contextual chapter navigation. A chapter command is only accepted when it
# carries an explicit chapter marker (or ``chapter:verse`` shorthand) and does
# NOT name a book; a named book is left to the normal full-reference parser.
_CHAPTER_TOKEN_RE = re.compile(
    r"\b(?:chapters?|chap|ch|ti|tiri|tsitsir)\b")
_CHAPTER_BOOK_TOKENS = frozenset(
    token
    for book in getattr(parser_module, "BOOKS", {}).values()
    for name in (getattr(book, "english", ""), getattr(book, "abbr", ""),
                 getattr(book, "asante_twi", ""),
                 getattr(book, "akuapem_twi", ""), getattr(book, "fante", ""))
    for token in [parser_module.normalize(name)]
    if len(token) >= 2)
_CHAPTER_SHORTHAND_RE = re.compile(r"\b\d{1,3}\s*[:.]\s*\d{1,3}\b")


def _chapter_command_names_book(norm: str) -> bool:
    padded = f" {norm} "
    return any(f" {token} " in padded for token in _CHAPTER_BOOK_TOKENS)


def parse_voice_chapter_command(text: object) -> Optional[dict]:
    """Parse a standalone chapter / chapter+verse command.

    Returns ``{"action": "chapter", "chapter": int, "verse": int}``. Chapter
    only implies verse 1. English and Twi markers and number words are handled
    by the shared scripture parser, so no second numeral table is needed.
    """
    norm = parser_module.normalize(str(text or ""))
    if not norm or _chapter_command_names_book(norm):
        return None
    if (_CHAPTER_TOKEN_RE.search(norm) is None
            and _CHAPTER_SHORTHAND_RE.search(str(text or "")) is None):
        return None
    parsed = parser_module.extract_chapter_verse(str(text or ""))
    if parsed is None:
        return None
    chapter, verse, _end, _inferred = parsed
    if not (1 <= int(chapter) <= 150 and 1 <= int(verse) <= 999):
        return None
    return {"action": "chapter", "chapter": int(chapter), "verse": int(verse)}


# Translation cues are also strict: a bare "tree" or "Twi" never switches the
# Bible. ASR often writes Twi as "Twee"/"Tree", so those spellings are accepted
# only inside one of the cue phrases below.
_VOICE_TWI_RE = re.compile(
    r"\b(?:in|into)\s+(?:twi|twee|tree|akan)\b"
    r"|\b(?:the\s+)?(?:twi|twee|tree|akan)\s+(?:says|say|version)\b"
    r"|\bread\s+(?:it\s+)?in\s+(?:twi|twee|tree|akan)\b"
    r"|\b(?:switch|change)\s+(?:to\s+)?(?:twi|twee|tree|akan)\b")
_VOICE_ENGLISH_RE = re.compile(
    r"\b(?:in|into)\s+english\b"
    r"|\b(?:the\s+)?english\s+(?:says|say|version)\b"
    r"|\bread\s+(?:it\s+)?in\s+english\b"
    r"|\b(?:switch|change)\s+(?:to\s+)?english\b")


def parse_voice_translation_command(text: object) -> Optional[str]:
    """Return ``'ak'`` / ``'en'`` for an explicit translation cue, else None."""
    norm = parser_module.normalize(str(text or ""))
    if not norm:
        return None
    found = []
    for code, pattern in (("en", _VOICE_ENGLISH_RE), ("ak", _VOICE_TWI_RE)):
        match = pattern.search(norm)
        if match is not None:
            found.append((match.start(), code))
    return min(found)[1] if found else None


# Emphasis: the preacher often lingers on a phrase by repeating it. We watch a
# rolling transcript window and highlight terms repeated inside that window,
# but only when the same term actually occurs in the displayed verse.
EMPHASIS_WINDOW_SECONDS = 14.0
EMPHASIS_STOP_WORDS = frozenset(
    "the and of to in that for is a an it on with as at be by from this "
    "i you he she they we not but his her its their our was were are am".split())
_EMPHASIS_WORD_RE = re.compile(r"[^\W\d_]+(?:['’-][^\W\d_]+)*", re.UNICODE)
_EMPHASIS_GOLD_BG = "#3B3117"       # subtle dark-gold pill behind gold text


def _emphasis_words(text: object) -> List[str]:
    """Case-folded word tokens, keeping Unicode Twi letters intact."""
    return [word.casefold()
            for word in _EMPHASIS_WORD_RE.findall(str(text or ""))]


class RepetitionTracker:
    """Find words / phrases repeated within a short rolling time window.

    Kept dependency-free and side-effect-free so it can be unit tested and
    called directly from the Qt GUI thread. Longest phrases win over their own
    sub-phrases so the verse is not covered in overlapping highlights.
    """

    def __init__(self, window: float = EMPHASIS_WINDOW_SECONDS):
        self.window = float(window)
        self._events = deque()  # (monotonic timestamp, token tuple)

    def clear(self) -> None:
        self._events.clear()

    def observe(self, text: object) -> List[str]:
        tokens = tuple(_emphasis_words(text))
        if not tokens:
            return []
        now = time.monotonic()
        self._events = [(stamp, words) for stamp, words in self._events
                        if now - stamp <= self.window]
        self._events.append((now, tokens))

        words_seen = Counter()
        phrases_seen = Counter()
        for _stamp, words in self._events:
            words_seen.update(words)
            for size in (2, 3, 4):
                for start in range(len(words) - size + 1):
                    phrase = words[start:start + size]
                    if any(word not in EMPHASIS_STOP_WORDS and len(word) >= 3
                           for word in phrase):
                        phrases_seen[phrase] += 1

        found = []
        for phrase, count in phrases_seen.items():
            if count >= 2:
                found.append((" ".join(phrase), count, len(phrase)))
        for word, count in words_seen.items():
            if len(word) >= 4 and word not in EMPHASIS_STOP_WORDS and count >= 2:
                found.append((word, count, 1))
        found.sort(key=lambda item: (-item[2], -item[1], item[0]))

        kept = []
        for term, count, size in found:
            # Only phrases shadow their own sub-phrases. A repeated single
            # word stays available even when a longer phrase contains it.
            if size > 1 and any(
                    term != other and term in other
                    for other, _n, other_size in kept if other_size > 1):
                continue
            kept.append((term, count, size))
        return [term for term, _count, _size in kept]


def _highlighted_verse(line: str, highlights) -> str:
    """Escape a verse line, wrapping matched emphasis terms in gold spans."""
    terms = []
    for term in highlights or ():
        token = " ".join(str(term or "").split())
        if token and token not in terms:
            terms.append(token)
    if not terms:
        return _html(line)
    terms.sort(key=len, reverse=True)
    pattern = re.compile(
        "|".join(r"(?<!\w)" + re.escape(term) + r"(?!\w)" for term in terms),
        re.IGNORECASE)
    palette = operator_palette()
    parts = []
    last = 0
    for match in pattern.finditer(line):
        parts.append(_html(line[last:match.start()]))
        parts.append(
            f'<span style="color:{palette["GOLD"]}; '
            f'background-color:{palette["HIGHLIGHT_BG"]}; '
            f'font-weight:800;">{_html(match.group(0))}</span>')
        last = match.end()
    parts.append(_html(line[last:]))
    return "".join(parts)


def _scripture_html(reference: object, text: object, *,
                    show_reference: bool = True,
                    text_pt: int = SCRIPTURE_TEXT_PT,
                    reference_pt: Optional[int] = None,
                    highlights=()) -> str:
    """Render a scripture block as large bold HTML that fills its pane.

    A 100% height/width table with ``valign=middle`` centres the passage in
    the available space. No ``<sub>``/``<sup>`` markup is emitted and every
    font size is explicitly large, so the passage can never look like a
    footnote or a superscript. ``text_pt`` is chosen by the auto-fit widget to
    make one whole verse fit inside the pane. ``highlights`` are matched
    case-insensitively against the verse body and wrapped in gold accent spans.
    """
    if reference_pt is None:
        reference_pt = max(11, round(text_pt * SCRIPTURE_REFERENCE_PT /
                                     SCRIPTURE_TEXT_PT))
    palette = operator_palette()
    gap = max(4, round(text_pt * 0.4))
    padding = max(4, round(text_pt * 0.3))
    clean = _scripture_plain(text)
    ref_html = ""
    if show_reference and str(reference or "").strip():
        ref_html = (
            f'<p align="center" style="color:{palette["REFERENCE_GOLD"]}; '
            f'font-size:{reference_pt}pt; font-weight:700; '
            f'line-height:120%; margin:0 0 {gap}px 0;">'
            f'{_html(reference)}</p>')
    body = "<br>".join(_highlighted_verse(line, highlights)
                       for line in clean.split("\n") if line.strip())
    if not body:
        body = "-"
    verse_html = (
        f'<p align="center" style="color:{palette["TEXT_PRIMARY"]}; '
        f'font-size:{text_pt}pt; font-weight:700; '
        f'line-height:135%; margin:0;">{body}</p>')
    return (
        f'<table width="100%" height="100%" border="0" '
        f'cellspacing="0" cellpadding="{padding}">'
        f'<tr><td valign="middle" align="center" '
        f'style="background:{palette["CANVAS"]};">'
        f'{ref_html}{verse_html}</td></tr></table>')


class ScriptureBrowser(QTextBrowser):
    """QTextBrowser that auto-fits a complete passage into its viewport.

    The largest font size at which the whole verse still fits is selected
    whenever the passage or the pane size changes. Short verses therefore
    fill the pane, while long passages shrink instead of being clipped.
    """

    MIN_PT = 10
    MAX_PT = 64

    def __init__(self, parent=None):
        super().__init__(parent)
        self._reference = ""
        self._passage = ""
        self._show_reference = True
        self._highlights: List[str] = []
        self._fitting = False
        self.fitted_pt = SCRIPTURE_TEXT_PT

    @property
    def active_highlights(self) -> List[str]:
        return list(self._highlights)

    def set_passage(self, reference: object, text: object, *,
                    show_reference: bool = True) -> None:
        """Store and render a passage, choosing the best font size.

        Emphasis belongs to one verse only: switching to a different verse
        drops every active highlight automatically.
        """
        new_reference = str(reference or "")
        new_passage = _scripture_plain(text)
        if new_reference != self._reference or new_passage != self._passage:
            self._highlights = []
        self._reference = new_reference
        self._passage = new_passage
        self._show_reference = bool(show_reference)
        self.refit()

    def set_highlights(self, terms) -> bool:
        """Highlight only terms that occur in this verse; True if changed."""
        wanted = []
        for term in terms or ():
            token = " ".join(str(term or "").split())
            if (token and token not in wanted and
                    token.casefold() in self._passage.casefold()):
                wanted.append(token)
        if wanted == self._highlights:
            return False
        self._highlights = wanted
        self.refit()
        return True

    def clear_highlights(self) -> bool:
        """Remove all emphasis from this pane; True if anything was removed."""
        if not self._highlights:
            return False
        self._highlights = []
        self.refit()
        return True

    def refit(self) -> None:
        """Re-render at the largest font size that still fits the pane."""
        if self._fitting:
            return
        self._fitting = True
        try:
            self.fitted_pt = self._best_point_size()
            self.setHtml(_scripture_html(
                self._reference, self._passage,
                show_reference=self._show_reference,
                text_pt=self.fitted_pt, highlights=self._highlights))
        finally:
            self._fitting = False

    def _markup_for(self, point_size: int) -> str:
        return _scripture_html(
            self._reference, self._passage,
            show_reference=self._show_reference, text_pt=point_size,
            highlights=self._highlights)

    def _document_height(self, point_size: int, width: int) -> int:
        doc = QTextDocument(self)
        doc.setHtml(self._markup_for(point_size))
        doc.setTextWidth(width)
        return int(doc.size().height())

    def _best_point_size(self) -> int:
        viewport = self.viewport()
        width = max(viewport.width() - 12, 80)
        height = max(viewport.height() - 12, 40)
        low, high, best = self.MIN_PT, self.MAX_PT, self.MIN_PT
        while low <= high:
            middle = (low + high) // 2
            if self._document_height(middle, width) <= height:
                best = middle
                low = middle + 1
            else:
                high = middle - 1
        return best

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self._passage:
            self.refit()


def studio_stylesheet(mode: object = None) -> str:
    """Build the full operator-cockpit stylesheet for dark or daylight mode.

    This stylesheet is intentionally returned, not installed globally. The
    caller applies it only to operator page widgets, never to ``QApplication``
    and never to the embedded OpenLP / second-screen widget tree.
    """
    p = operator_palette(mode)
    CANVAS = p["CANVAS"]
    CARD = p["CARD"]
    CARD_RAISED = p["CARD_RAISED"]
    BORDER = p["BORDER"]
    BORDER_SOFT = p["BORDER_SOFT"]
    TEXT_PRIMARY = p["TEXT_PRIMARY"]
    TEXT_MUTED = p["TEXT_MUTED"]
    TEXT_FAINT = p["TEXT_FAINT"]
    GOLD = p["GOLD"]
    GOLD_LIGHT = p["GOLD_LIGHT"]
    GOLD_DEEP = p["GOLD_DEEP"]
    HOVER_BORDER = p["HOVER_BORDER"]
    PRESSED = p["PRESSED"]
    ALT_ROW = p["ALT_ROW"]
    SELECTED = p["SELECTED"]
    return f"""
        QWidget {{
            background: {CANVAS}; color: {TEXT_PRIMARY};
            font-family: 'Segoe UI', 'Inter', 'Helvetica Neue', sans-serif;
            font-size: 10pt;
        }}
        QMainWindow, QFrame {{ background: {CANVAS}; }}
        QFrame#stanzaCard {{
            background: {CARD}; color: {TEXT_PRIMARY};
            border: 1px solid {BORDER_SOFT}; border-radius: 3px;
        }}
        QFrame#stanzaCard:hover {{ border: 1px solid {GOLD}; }}
        QFrame#activeStanzaCard {{
            background: {SELECTED}; color: {TEXT_PRIMARY};
            border: 1px solid {GOLD}; border-left: 3px solid {GOLD};
            border-radius: 3px;
        }}

        /* Cards: shade-separated surfaces, no outer bezel */
        QGroupBox {{
            background: {CARD};
            border: none;
            border-radius: 4px;
            margin-top: 12px;
            padding: 2px 4px 4px 4px;
        }}
        QGroupBox::title {{
            subcontrol-origin: margin;
            subcontrol-position: top left;
            left: 6px; top: 1px;
            padding: 0 3px;
            color: {TEXT_MUTED};
            font-size: 9.5pt;
            font-weight: 600;
        }}
        QGroupBox#previewCard {{ margin-top: 0px; padding: 2px 4px 4px 4px; }}

        /* Minimal underline tabs: gold only on the active tab */
        QTabBar::tab {{
            background: transparent;
            color: {TEXT_MUTED};
            border: none;
            border-bottom: 2px solid transparent;
            padding: 6px 14px;
            margin-right: 2px;
            font-size: 10pt;
        }}
        QTabBar::tab:selected {{
            color: {TEXT_PRIMARY};
            border-bottom: 2px solid {GOLD};
            font-weight: 600;
        }}
        QTabBar::tab:hover:!selected {{ color: {TEXT_PRIMARY}; }}

        /* Quiet dark buttons by default; gold only for primary actions */
        QPushButton {{
            background: {CARD};
            color: {TEXT_PRIMARY};
            border: 1px solid {BORDER};
            border-radius: 4px;
            padding: 4px 8px;
            min-height: 14px;
            font-size: 10pt;
        }}
        QPushButton:hover {{ background: {CARD_RAISED}; border-color: {HOVER_BORDER}; }}
        QPushButton:pressed {{ background: {PRESSED}; }}
        QPushButton:disabled {{ color: {TEXT_FAINT}; border-color: {BORDER_SOFT}; }}
        QPushButton:checked {{ color: {GOLD_LIGHT}; border-color: {GOLD}; }}
        QPushButton#primaryButton {{
            background: {GOLD}; color: {CANVAS};
            border: 1px solid {GOLD}; font-weight: 700;
        }}
        QPushButton#primaryButton:hover {{
            background: {GOLD_LIGHT}; border-color: {GOLD_LIGHT};
        }}
        QPushButton#primaryButton:pressed {{ background: {GOLD_DEEP}; }}
        QPushButton#utilityButton {{
            padding: 3px 8px; font-size: 9.5pt; min-height: 12px;
        }}
        QPushButton#clearHighlightButton {{
            padding: 1px 6px; font-size: 9pt; min-height: 10px;
            color: {TEXT_MUTED};
        }}
        QPushButton#clearHighlightButton:hover {{ color: {GOLD_LIGHT}; }}
        /* Live safety controls: checked Lock Live is unmistakably amber. */
        QPushButton#lockLiveButton {{ font-weight: 600; }}
        QPushButton#lockLiveButton:checked {{
            background: {GOLD}; color: {CANVAS};
            border: 1px solid {GOLD}; font-weight: 700;
        }}
        QPushButton#lockLiveButton:checked:hover {{
            background: {GOLD_LIGHT}; border-color: {GOLD_LIGHT};
        }}
        QPushButton#restoreLastButton {{
            padding: 3px 8px; font-size: 9.5pt; min-height: 12px;
        }}
        QPushButton#restoreLastButton:disabled {{ color: {TEXT_FAINT}; }}
        /* Stage output controls stay quiet until Clear Text is armed. */
        QPushButton#clearTextButton {{
            padding: 3px 7px; font-size: 9.5pt; min-height: 12px;
        }}
        QPushButton#clearTextButton:checked {{
            background: {GOLD}; color: {CANVAS}; font-weight: 700;
        }}
        /* EN / TWI segmented pill: one hairline, no heavy bezel */
        QFrame#translationPill {{
            background: {CANVAS}; border: 1px solid {BORDER};
            border-radius: 6px;
        }}
        QPushButton#translationEnButton, QPushButton#translationTwiButton {{
            background: transparent; color: {TEXT_MUTED};
            border: none; border-radius: 4px;
            padding: 1px 6px; font-size: 9pt; min-height: 10px;
        }}
        QPushButton#translationEnButton:checked,
        QPushButton#translationTwiButton:checked {{
            background: {GOLD}; color: {CANVAS}; font-weight: 700;
        }}
        QPushButton::menu-indicator {{ image: none; width: 0px; }}

        /* Inputs and lists */
        QLineEdit, QSpinBox, QComboBox, QPlainTextEdit, QTextBrowser,
        QListWidget {{
            background: {CANVAS}; color: {TEXT_PRIMARY};
            border: 1px solid {BORDER}; border-radius: 4px;
            padding: 4px 6px;
            selection-background-color: {GOLD};
            selection-color: {CANVAS};
        }}
        QLineEdit:focus, QSpinBox:focus, QComboBox:focus,
        QPlainTextEdit:focus, QTextBrowser:focus, QListWidget:focus {{
            border-color: {GOLD};
        }}
        QComboBox::drop-down {{ border: none; width: 18px; }}
        QComboBox::down-arrow {{ width: 8px; height: 8px; }}
        QComboBox QAbstractItemView {{
            background: {CARD}; color: {TEXT_PRIMARY};
            border: 1px solid {BORDER}; border-radius: 4px;
            selection-background-color: {GOLD}; selection-color: {CANVAS};
            padding: 3px;
        }}
        QListWidget::item {{ padding: 4px 6px; border-left: 2px solid transparent; }}
        QListWidget::item:alternate {{ background: {ALT_ROW}; }}
        QListWidget::item:hover {{ background: {CARD_RAISED}; }}
        QListWidget::item:selected {{
            background: {SELECTED}; color: {TEXT_PRIMARY};
            border-left: 2px solid {GOLD};
        }}
        QTextBrowser#stageCanvas {{ border: none; padding: 4px; }}

        /* Text hierarchy */
        QLabel {{ color: {TEXT_MUTED}; }}
        QLabel#panelHeading {{ color: {TEXT_PRIMARY}; font-size: 11pt; font-weight: 600; }}
        QLabel#verseReference {{ color: {GOLD_LIGHT}; font-size: 15pt; font-weight: 600; }}
        QLabel#statusBar {{ color: {TEXT_FAINT}; font-size: 9pt; padding: 2px 4px; }}
        QLabel#liveBadge {{ color: {TEXT_MUTED}; font-size: 9.5pt; }}
        /* Compact inline metadata in the Preview title row, never on stage */
        QLabel#metaBadge, QLabel#metaBadgeGold {{
            font-size: 11px; color: {TEXT_MUTED};
            border: 1px solid {BORDER}; border-radius: 6px;
            padding: 1px 6px;
        }}
        QLabel#metaBadgeGold {{ color: {GOLD_LIGHT}; }}
        QLabel#pill {{
            color: {TEXT_MUTED}; font-size: 9pt;
            border: 1px solid {BORDER}; border-radius: 8px;
            padding: 2px 8px; margin-left: 2px;
        }}

        QMenu {{ background: {CARD}; color: {TEXT_PRIMARY}; border: 1px solid {BORDER}; }}
        QMenu::item {{ padding: 6px 20px; }}
        QMenu::item:selected {{ background: {CARD_RAISED}; }}
        QMenu::item:checked {{ color: {GOLD_LIGHT}; }}
        QMenu::indicator {{ width: 12px; height: 12px; }}
        QMenu::indicator:checked {{ background: {GOLD}; border: 1px solid {GOLD}; }}
        QMenu::indicator:unchecked {{ background: transparent; border: 1px solid {BORDER}; }}
        QToolTip {{ background: {CARD}; color: {TEXT_PRIMARY};
                    border: 1px solid {BORDER}; padding: 4px; }}

        QScrollBar:vertical {{ background: {CANVAS}; width: 9px; margin: 0; }}
        QScrollBar::handle:vertical {{
            background: {BORDER}; border-radius: 4px; min-height: 24px;
        }}
        QScrollBar::handle:vertical:hover {{ background: {HOVER_BORDER}; }}
        QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
        QScrollBar:horizontal {{ background: {CANVAS}; height: 9px; }}
        QScrollBar::handle:horizontal {{
            background: {BORDER}; border-radius: 4px; min-width: 24px;
        }}
        QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0; }}
    """


def apply_studio_theme(target=None, mode: object = None) -> str:
    """Apply Operator Mode to a StudioWindow and return the QSS used.

    ``target`` may be a :class:`StudioWindow` or a ``QApplication`` (legacy
    callers). In every case the stylesheet is installed on operator widgets
    only. ``QApplication.setStyleSheet`` is never called: that would leak the
    operator palette into embedded OpenLP and the second-screen projection.
    """
    window = None
    if isinstance(target, QWidget):
        while target is not None and not isinstance(target, StudioWindow):
            target = target.parentWidget()
        window = target
    elif isinstance(target, QApplication):
        for candidate in target.topLevelWidgets():
            if isinstance(candidate, StudioWindow):
                window = candidate
                break
    if window is not None:
        return window.set_operator_theme(
            mode if mode is not None else window.operator_theme)
    if mode is not None:
        set_active_operator_theme(mode)
    return studio_stylesheet(mode)


class StudioActionWorker(QThread):
    """Run one blocking projector/API action off the GUI thread."""

    done = Signal(str, object)

    def __init__(self, action: str, function, *args, **kwargs):
        super().__init__()
        self.action = action
        self.function = function
        self.args = args
        self.kwargs = kwargs

    def run(self):
        try:
            result = self.function(*self.args, **self.kwargs)
            self.done.emit(self.action, result)
        except Exception as exc:
            self.done.emit(self.action, {"ok": False, "message": str(exc)})


class StudioListenerWorker(QThread):
    """Runs the unified listener and forwards its events as Qt signals."""

    stage = Signal(str, str, str)
    finished = Signal()

    def __init__(self, settings: dict, projector):
        super().__init__()
        self.settings = settings
        self.projector = projector
        self.listener = None
        self._stop_requested = False

    def request_stop(self) -> None:
        # Set the flag first: stop() can be requested before run() has created
        # the UnifiedListener (e.g. the Akan button was clicked immediately).
        self._stop_requested = True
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
                compute_type="int8",
                dialect=self.settings.get("dialect", parser_module.DEFAULT_DIALECT),
                host=dconfig.host, token=dconfig.token,
                username=dconfig.username, password=dconfig.password,
                auth=dconfig.auth, english_bible=dconfig.english_bible,
                akan_bible=dconfig.akan_bible, embedded=False,
                dry_run=self.settings.get("dry_run", False),
                cooldown=self.settings.get("cooldown", 4.0),
                dual=self.settings.get("dual", False),
                verify_live=not self.settings.get("dry_run", False))

            def emit(event):
                self.stage.emit(event.stage, event.text,
                                json.dumps(event.data, ensure_ascii=False,
                                           default=str))

            listener = unified_module.UnifiedListener(cfg, emit)
            listener.projector = self.projector
            self.listener = listener
            if self._stop_requested:
                # Superseded before the model finished loading: never start.
                return
            listener.start()
        except Exception as exc:
            self.stage.emit(unified_module.ERROR,
                            f"Live listener stopped: {exc}", "{}")
        finally:
            self.finished.emit()


class LiveProjectionGate:
    """Freeze every LIVE projection entry point without touching Preview.

    The listener thread and the GUI action workers both call ``project`` on
    this wrapper. While locked, no transport is contacted and no PARSED/LIVE
    event is emitted, so neither LP Ghana nor the on-screen Live display can
    be overwritten. Preview staging is a separate path and stays available.
    """

    def __init__(self, projector, is_locked, on_blocked=None):
        self._projector = projector
        self._is_locked = is_locked
        self._on_blocked = on_blocked

    def project(self, match, intent=None, passage_text=None, **kwargs):
        if self._is_locked():
            if self._on_blocked is not None:
                self._on_blocked(match)
            return {"ok": False, "locked": True, "mode": "live",
                    "reference": getattr(match, "search_text", ""),
                    "message": "Live output is locked"}
        return self._projector.project(
            match, intent, passage_text=passage_text, **kwargs)

    def prepare(self, *args, **kwargs):
        return self._projector.prepare(*args, **kwargs)

    def __getattr__(self, name):
        return getattr(self._projector, name)


def _row_widget(text: str, buttons: Tuple[Tuple[str, object], ...], *,
                wrap: bool = False) -> QWidget:
    """A list row with a label and compact action buttons."""
    widget = QWidget()
    layout = QHBoxLayout(widget)
    layout.setContentsMargins(4, 2, 4, 2)
    label = QLabel(text)
    label.setWordWrap(wrap)
    if wrap:
        label.setMinimumHeight(52)
    layout.addWidget(label, 1)
    for caption, callback in buttons:
        button = QPushButton(caption)
        button.setMaximumWidth(110)
        button.clicked.connect(callback)
        layout.addWidget(button)
    return widget


class AudienceThemeDialog(QDialog):
    """Theme-panel dialog for offline audience / second-screen backgrounds.

    The dialog is operator UI only. Its swatches are drawn with Qt stylesheets
    and its preview is a tiny local QPixmap; no background image is ever placed
    behind a cockpit pane. The image pool is manual-only: nothing in this dialog
    installs a rotation timer.
    """

    presetSelected = Signal(str)
    customRequested = Signal()
    customCleared = Signal()
    scrimToggled = Signal(bool)
    imageRemoved = Signal(int)
    poolCleared = Signal()
    placementChanged = Signal(str)
    previousRequested = Signal()
    nextRequested = Signal()

    def __init__(self, parent=None, project_root=None):
        super().__init__(parent)
        self.project_root = project_root or PROJECT_DIR
        self.setWindowTitle("Audience / Second-Screen Themes")
        self.resize(760, 560)
        self.preset_buttons = {}
        self._active_index = -1
        p = operator_palette()

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(8)
        heading = QLabel("Audience Screen Theme")
        heading.setObjectName("panelHeading")
        root.addWidget(heading)
        note = QLabel(
            "These themes affect only the second-screen congregation display. "
            "The operator cockpit keeps its own Dark / Light mode. Background "
            "images change only when you press Prev Image or Next Image.")
        note.setWordWrap(True)
        root.addWidget(note)

        swatch_row = QHBoxLayout()
        swatch_row.setSpacing(6)
        group = QButtonGroup(self)
        group.setExclusive(True)
        self.preset_group = group
        for key, spec in audience_module.PRESETS.items():
            button = QPushButton(spec["label"])
            button.setObjectName("audienceSwatch")
            button.setCheckable(True)
            button.setMinimumSize(128, 78)
            button.setToolTip(spec["description"])
            button.setStyleSheet(
                f"QPushButton#audienceSwatch {{ background: {spec['swatch']}; "
                f"color: {spec['swatch_text']}; border: 1px solid #6B7280; "
                f"border-radius: 6px; font-weight: 700; padding: 6px; }}"
                f"QPushButton#audienceSwatch:hover {{ border: 2px solid {p['GOLD']}; }}"
                f"QPushButton#audienceSwatch:checked {{ "
                f"border: 2px solid {p['GOLD']}; }}")
            button.clicked.connect(
                lambda _checked=False, k=key: self.presetSelected.emit(k))
            group.addButton(button)
            swatch_row.addWidget(button)
            self.preset_buttons[key] = button
        root.addLayout(swatch_row)

        body = QHBoxLayout()
        body.setSpacing(10)
        self.preview_label = QLabel()
        self.preview_label.setObjectName("audiencePreview")
        self.preview_label.setFixedSize(320, 180)
        self.preview_label.setScaledContents(True)
        self.preview_label.setStyleSheet(
            f"border: 1px solid {p['BORDER']}; border-radius: 4px;")
        body.addWidget(self.preview_label)

        side = QVBoxLayout()
        side.setSpacing(5)
        self.active_label = QLabel("Active theme")
        self.active_label.setObjectName("panelHeading")
        side.addWidget(self.active_label)
        self.custom_note = QLabel("")
        self.custom_note.setWordWrap(True)
        side.addWidget(self.custom_note)

        self.add_images_button = QPushButton("Add Images...")
        self.add_images_button.setToolTip(
            "Select several local .jpg, .jpeg, .png or .webp images at once")
        self.add_images_button.clicked.connect(
            lambda *_a: self.customRequested.emit())
        side.addWidget(self.add_images_button)

        placement_row = QHBoxLayout()
        placement_row.addWidget(QLabel("Text placement"))
        self.placement_combo = QComboBox()
        for label, value in (
                ("Auto (Smart Space)", "auto"),
                ("Top", "top"),
                ("Bottom", "bottom"),
                ("Center", "center")):
            self.placement_combo.addItem(label, value)
        self.placement_combo.setToolTip(
            "Auto uses the calm zone detected once when each image was added")
        self.placement_combo.currentIndexChanged.connect(
            self._emit_placement)
        placement_row.addWidget(self.placement_combo, 1)
        side.addLayout(placement_row)

        rotation_row = QHBoxLayout()
        self.previous_image_button = QPushButton("Prev Image")
        self.previous_image_button.clicked.connect(
            lambda *_a: self.previousRequested.emit())
        self.pool_index_label = QLabel("BG 0/0")
        self.pool_index_label.setObjectName("metaBadgeGold")
        self.next_image_button = QPushButton("Next Image")
        self.next_image_button.clicked.connect(
            lambda *_a: self.nextRequested.emit())
        rotation_row.addWidget(self.previous_image_button)
        rotation_row.addWidget(self.pool_index_label)
        rotation_row.addWidget(self.next_image_button)
        side.addLayout(rotation_row)

        pool_actions = QHBoxLayout()
        self.remove_image_button = QPushButton("Remove Selected")
        self.remove_image_button.clicked.connect(self._emit_remove)
        self.clear_pool_button = QPushButton("Clear Pool")
        self.clear_pool_button.clicked.connect(
            lambda *_a: self.poolCleared.emit())
        pool_actions.addWidget(self.remove_image_button)
        pool_actions.addWidget(self.clear_pool_button)
        side.addLayout(pool_actions)

        self.scrim_check = QCheckBox("Automatic readability scrim")
        self.scrim_check.setToolTip(
            "Dark translucent tint over photos and dark themes; parchment "
            "contrast on light themes. A local scrim follows the text zone.")
        self.scrim_check.toggled.connect(
            lambda checked: self.scrimToggled.emit(bool(checked)))
        side.addWidget(self.scrim_check)
        side.addStretch(1)
        body.addLayout(side, 1)
        root.addLayout(body)

        pool_heading = QHBoxLayout()
        pool_heading.addWidget(QLabel("Audience Image Pool"))
        pool_heading.addStretch(1)
        pool_heading.addWidget(QLabel("No automatic rotation"))
        root.addLayout(pool_heading)
        self.pool_list = QListWidget()
        self.pool_list.setMaximumHeight(110)
        self.pool_list.setAlternatingRowColors(True)
        root.addWidget(self.pool_list)

        close = QPushButton("Close")
        close.clicked.connect(self.accept)
        root.addWidget(close, 0, Qt.AlignmentFlag.AlignRight)

    def _emit_placement(self, _index: int) -> None:
        value = self.placement_combo.currentData()
        if value is not None:
            self.placementChanged.emit(str(value))

    def _emit_remove(self) -> None:
        row = self.pool_list.currentRow()
        if row < 0:
            row = self._active_index
        if row >= 0:
            self.imageRemoved.emit(int(row))

    def set_selection(self, selection: dict, prefs: dict) -> None:
        """Refresh presets, pool list, placement override and preview."""
        selection = selection or {}
        key = str(selection.get("key", ""))
        for preset_key, button in self.preset_buttons.items():
            button.setChecked(preset_key == key)
        self.active_label.setText(f"Active: {selection.get('label', '')}")

        pool = list(selection.get("pool") or [])
        index = selection.get("pool_index")
        try:
            index = int(index)
        except (TypeError, ValueError):
            index = -1
        self._active_index = index if 0 <= index < len(pool) else -1

        self.pool_list.clear()
        for position, entry in enumerate(pool):
            path = str(entry.get("path") or "")
            name = Path(path).name if path else "(missing)"
            zone = audience_module.normalise_placement(
                entry.get("detected_zone"))
            marker = " *" if position == self._active_index else ""
            self.pool_list.addItem(
                QListWidgetItem(f"{position + 1}. {name} - smart: {zone}{marker}"))
        if self._active_index >= 0:
            self.pool_list.setCurrentRow(self._active_index)

        has_pool = bool(pool)
        self.previous_image_button.setEnabled(has_pool)
        self.next_image_button.setEnabled(has_pool)
        self.remove_image_button.setEnabled(has_pool)
        self.clear_pool_button.setEnabled(has_pool)
        self.pool_index_label.setText(
            f"BG {self._active_index + 1}/{len(pool)}" if has_pool
            else "BG 0/0")

        mode = audience_module.normalise_placement(
            prefs.get(AUDIENCE_PLACEMENT_KEY, "auto"))
        self.placement_combo.blockSignals(True)
        for row in range(self.placement_combo.count()):
            if self.placement_combo.itemData(row) == mode:
                self.placement_combo.setCurrentIndex(row)
                break
        self.placement_combo.blockSignals(False)

        if selection.get("missing_custom"):
            self.custom_note.setText(
                "Some pooled images are missing or were moved. They were "
                "skipped safely; the saved preset is shown instead.")
        elif key == audience_module.CUSTOM_KEY:
            source = Path(str(selection.get("image") or ""))
            entry = selection.get("image_entry") or {}
            detected = audience_module.normalise_placement(
                entry.get("detected_zone"))
            shown = audience_module.effective_placement(selection)
            source_text = source.name if source.name else str(source)
            self.custom_note.setText(
                f"Active image: {source_text}\n"
                f"Detected open space: {detected}; "
                f"showing scripture: {shown}")
        else:
            self.custom_note.setText(str(
                (selection.get("spec") or {}).get("description", "")))

        self.scrim_check.blockSignals(True)
        self.scrim_check.setChecked(bool(prefs.get(AUDIENCE_SCRIM_KEY, True)))
        self.scrim_check.blockSignals(False)
        try:
            pixmap = audience_module.preview_pixmap(
                selection, self.project_root,
                scrim=bool(prefs.get(AUDIENCE_SCRIM_KEY, True)))
            self.preview_label.setPixmap(pixmap)
        except Exception:
            self.preview_label.clear()


# ---------------------------------------------------------------------------
# Direct local-monitor projection
#
# These classes are top-level windows with their own explicit palette. They do
# not inherit the operator cockpit stylesheet and they never call OpenLP's
# styling code. The Live window paints the selected offline audience theme
# (including its readability scrim); the Stage Preview window uses a fixed,
# clean dark surface so a stage monitor sees only the queued scripture.
# ---------------------------------------------------------------------------
def _projection_highlighted_verse(line: str, highlights, highlight_color: str,
                                  highlight_bg: str) -> str:
    """Escape one verse line and paint emphasis with projection-safe colours."""
    terms = []
    for term in highlights or ():
        token = " ".join(str(term or "").split())
        if token and token not in terms:
            terms.append(token)
    if not terms:
        return _html(line)
    terms.sort(key=len, reverse=True)
    pattern = re.compile(
        "|".join(r"(?<!\w)" + re.escape(term) + r"(?!\w)" for term in terms),
        re.IGNORECASE)
    parts = []
    last = 0
    for match in pattern.finditer(line):
        parts.append(_html(line[last:match.start()]))
        parts.append(
            f'<span style="color:{highlight_color}; '
            f'background-color:{highlight_bg}; font-weight:800;">'
            f'{_html(match.group(0))}</span>')
        last = match.end()
    parts.append(_html(line[last:]))
    return "".join(parts)


def _projection_html(reference: object, text: object, *,
                     highlights=(), text_pt: int = 64,
                     reference_pt: Optional[int] = None,
                     text_color: str = "#FFFFFF",
                     reference_color: str = "#E5C158",
                     highlight_color: str = "#FFF3C4",
                     highlight_bg: str = "#6B5415",
                     show_reference: bool = True,
                     placement: str = "center",
                     font_family: object = DEFAULT_FONT_FAMILY,
                     font_style: object = "bold") -> str:
    """Build transparent HTML for scripture stages and NDI output."""
    if reference_pt is None:
        reference_pt = max(18, round(text_pt * 0.55))
    zone = audience_module.effective_placement(placement)
    valign = {"top": "top", "bottom": "bottom"}.get(zone, "middle")
    family = font_family_css(font_family)
    weight, italic = font_css(font_style)
    clean = _scripture_plain(text)
    ref_html = ""
    if show_reference and str(reference or "").strip():
        ref_html = (
            f'<p align="center" style="font-family:{family}; '
            f'color:{reference_color}; '
            f'font-size:{reference_pt}pt; font-weight:700; font-style:{italic}; '
            f'line-height:120%; margin:0 0 {max(8, text_pt // 4)}px 0;">'
            f'{_html(reference)}</p>')
    body = "<br>".join(
        _projection_highlighted_verse(line, highlights, highlight_color,
                                      highlight_bg)
        for line in clean.split("\n") if line.strip())
    if not body:
        body = "-"
    return (
        f'<table width="100%" height="100%" border="0" cellspacing="0" '
        f'cellpadding="{max(8, text_pt // 5)}">'
        f'<tr><td valign="{valign}" align="center">{ref_html}'
        f'<p align="center" style="font-family:{family}; '
        f'color:{text_color}; font-size:{text_pt}pt; '
        f'font-weight:{weight}; font-style:{italic}; '
        f'line-height:135%; margin:0;">{body}</p>'
        f'</td></tr></table>')


# Lower Third scripture is confined to a bottom broadcast-safe band. The same
# geometry drives the operator Live pane, the Audience Live window and the NDI
# frame, so a verse can never drift into the middle of the screen.
LOWER_BAND_RATIO = 0.28


def lower_band_geometry(width: int, height: int) -> Tuple[QRect, QRect]:
    """Return ``(band, text_rect)`` inside the bottom Lower Third band."""
    width = max(320, int(width))
    height = max(180, int(height))
    band_height = max(96, int(round(height * LOWER_BAND_RATIO)))
    band_height = min(band_height, max(64, height - 24))
    band = QRect(0, height - band_height, width, band_height)
    margin_x = max(18, int(round(width * 0.04)))
    margin_top = max(8, int(round(band_height * 0.08)))
    margin_bottom = max(10, int(round(band_height * 0.10)))
    available_height = band_height - margin_top - margin_bottom
    if available_height < 40:
        margin_top = margin_bottom = 4
        available_height = band_height - 8
    text_rect = QRect(band.x() + margin_x, band.y() + margin_top,
                      max(80, width - 2 * margin_x),
                      max(36, available_height))
    # Defensive clamp: never publish a rect outside the band or the frame.
    text_rect = text_rect.intersected(band).intersected(
        QRect(0, 0, width, height))
    return band, text_rect


def audience_projection_colors(selection: dict) -> dict:
    """Contrast colours shared by direct projection and operator stage panes."""
    spec = dict((selection or {}).get("spec")
                or audience_module.preset(audience_module.DEFAULT_PRESET))
    light = str(spec.get("kind", "dark")).casefold() == "light"
    if light:
        return {
            "text": spec.get("text", "#2B2118"),
            "reference": "#7A4E00",
            "highlight": "#3B2410",
            "highlight_bg": "#F0D98C",
            "shadow": "#FFFFFF",
        }
    return {
        "text": spec.get("text", "#FFF7E6"),
        "reference": "#F2C75C",
        "highlight": "#FFF3C4",
        "highlight_bg": "#6B5415",
        "shadow": "#000000",
    }


_STAGE_PIXMAP_CACHE: "OrderedDict[str, QPixmap]" = OrderedDict()
_STAGE_PIXMAP_LOCK = threading.Lock()
_STAGE_PIXMAP_LIMIT = 4


def stage_background_pixmap(selection: dict, *, scrim: bool,
                            project_root=None) -> QPixmap:
    """Return one shared QPixmap for the generated audience background.

    ``ensure_background()`` owns the PNG cache; this helper only keeps a small
    bounded set of decoded pixmaps so repainting or switching Operator Mode
    never re-decodes a photo on the GUI thread.
    """
    background = audience_module.ensure_background(
        selection or {}, project_root or PROJECT_DIR, scrim=bool(scrim))
    try:
        stamp = background.stat().st_mtime_ns
    except OSError:
        stamp = 0
    key = f"{background}|{stamp}"
    with _STAGE_PIXMAP_LOCK:
        cached = _STAGE_PIXMAP_CACHE.get(key)
        if cached is not None:
            _STAGE_PIXMAP_CACHE.move_to_end(key)
            return cached
    pixmap = QPixmap(str(background))
    if pixmap.isNull():
        return QPixmap()
    with _STAGE_PIXMAP_LOCK:
        _STAGE_PIXMAP_CACHE[key] = pixmap
        _STAGE_PIXMAP_CACHE.move_to_end(key)
        while len(_STAGE_PIXMAP_CACHE) > _STAGE_PIXMAP_LIMIT:
            _STAGE_PIXMAP_CACHE.popitem(last=False)
    return pixmap


class StanzaCard(QFrame):
    """Selectable section card: click stages, double-click pushes Live."""

    clicked = Signal(int)
    doubleClicked = Signal(int)

    def __init__(self, label: str, preview: str, index: int):
        super().__init__()
        self.setObjectName("stanzaCard")
        self.stanza_index = int(index)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(
            "Click to stage in Preview; double-click to push Live; "
            "right-click to rename this section")
        row = QHBoxLayout(self)
        row.setContentsMargins(8, 5, 8, 5)
        row.setSpacing(8)
        name = QLabel(f"<b>{html.escape(label)}</b>")
        name.setObjectName("panelHeading")
        name.setMinimumWidth(110)
        text = QLabel(html.escape(preview))
        text.setWordWrap(True)
        row.addWidget(name)
        row.addWidget(text, 1)

    def mousePressEvent(self, event) -> None:
        self.clicked.emit(self.stanza_index)
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:
        self.doubleClicked.emit(self.stanza_index)
        super().mouseDoubleClickEvent(event)


class SongEditorDialog(QDialog):
    """Create/edit one song. Stanzas are derived when the dialog is accepted."""

    def __init__(self, song: object = None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Song Editor")
        self.resize(620, 560)
        self.song = songs_data.normalise_song(song) if song else {}
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(6)

        form = QHBoxLayout()
        form.addWidget(QLabel("Title"))
        self.title_edit = QLineEdit()
        self.title_edit.setText(str(self.song.get("title", "")))
        form.addWidget(self.title_edit, 1)
        form.addWidget(QLabel("Category / Language"))
        self.category_combo = QComboBox()
        self.category_combo.setEditable(True)
        for label in ("General", "English", "Akan/Twi", "Hymns", "Worship"):
            self.category_combo.addItem(label)
        category = str(self.song.get("category", songs_data.DEFAULT_CATEGORY))
        index = self.category_combo.findText(category)
        if index >= 0:
            self.category_combo.setCurrentIndex(index)
        else:
            self.category_combo.setEditText(category)
        form.addWidget(self.category_combo, 1)
        root.addLayout(form)

        root.addWidget(QLabel("Lyrics - separate stanzas with blank lines or "
                              "[Verse 1] / [Chorus] / [Bridge] tags"))
        self.lyrics_edit = QPlainTextEdit()
        self.lyrics_edit.setPlainText(songs_data.format_lyrics(self.song))
        root.addWidget(self.lyrics_edit, 1)
        self.stanza_hint = QLabel("0 stanzas detected")
        root.addWidget(self.stanza_hint)
        self.lyrics_edit.textChanged.connect(self._update_hint)
        self._update_hint()

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = QPushButton("Cancel")
        accept = QPushButton("Save Song")
        accept.setObjectName("pushButton")
        cancel.clicked.connect(self.reject)
        accept.clicked.connect(self.accept)
        buttons.addWidget(cancel)
        buttons.addWidget(accept)
        root.addLayout(buttons)

    def _update_hint(self) -> None:
        count = len(songs_data.parse_lyrics(self.lyrics_edit.toPlainText()))
        self.stanza_hint.setText(f"{count} stanza(s) detected")

    def values(self) -> dict:
        """Return a normalised song built from the current editor fields."""
        return songs_data.normalise_song({
            "title": self.title_edit.text(),
            "category": self.category_combo.currentText(),
            "lyrics": self.lyrics_edit.toPlainText(),
        })


class AudienceStageBrowser(ScriptureBrowser):
    """Operator Preview/Live pane that mirrors the audience theme locally.

    This is still an operator widget: its surrounding card, header and buttons
    follow Operator Dark/Light mode. Only this text surface paints the offline
    audience background, readability scrim and stored text placement so the
    operator sees the same composition as the second screen. All theme work is
    done explicitly on the GUI thread; paint events only blit cached pixmaps.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("stageCanvas")
        self.setAutoFillBackground(False)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.viewport().setAutoFillBackground(False)
        self.viewport().setStyleSheet("background: transparent;")
        self._audience_selection: dict = {}
        self._audience_spec = audience_module.preset(
            audience_module.DEFAULT_PRESET)
        self._placement = "center"
        self._layout_mode = "full"
        self._font_family = DEFAULT_FONT_FAMILY
        self._font_style = "bold"
        self._manual_size: Optional[int] = None
        self._colors = audience_projection_colors({})
        self._scrim = True
        self._background = QPixmap()
        self._background_key = ""
        self._scaled_background = QPixmap()
        self._scaled_key = ""
        self._apply_surface_style()

    def _apply_surface_style(self) -> None:
        """Explicit stage QSS survives Operator Light/Dark page restyles."""
        self.setStyleSheet(
            f"QTextBrowser#stageCanvas {{ background: transparent; "
            f"border: none; padding: 2px; "
            f"color: {self._colors['text']}; }}")
        self.viewport().setStyleSheet("background: transparent;")

    def set_audience_theme(self, selection: dict, *, scrim: bool,
                           project_root=None, layout_mode: str = "full") -> None:
        """Bind the same theme/placement/image used by the audience screen."""
        self._layout_mode = normalise_layout_mode(layout_mode)
        self._audience_selection = dict(selection or {})
        self._audience_spec = dict(self._audience_selection.get("spec")
                                   or audience_module.preset(
                                       audience_module.DEFAULT_PRESET))
        self._colors = audience_projection_colors(self._audience_selection)
        self._placement = ("bottom" if self._layout_mode == "lower"
                           else audience_module.effective_placement(
                               self._audience_selection))
        self._scrim = bool(scrim)
        self._apply_surface_style()
        transparent = (self._layout_mode == "lower"
                       and str(self._audience_spec.get("kind", "")).casefold()
                       == "alpha")
        try:
            self._background = (QPixmap() if transparent else
                                stage_background_pixmap(
                                    self._audience_selection, scrim=self._scrim,
                                    project_root=project_root))
        except Exception:
            self._background = QPixmap()
        self._background_key = str(
            self._audience_selection.get("image") or
            self._audience_selection.get("key") or "")
        self._scaled_background = QPixmap()
        self._scaled_key = ""
        self._apply_viewport_constraints()
        self.refit()
        self.update()

    def _lower_text_rect(self) -> QRect:
        """The only area allowed to hold scripture in Lower Third mode."""
        return lower_band_geometry(self.width(), self.height())[1]

    def _apply_viewport_constraints(self) -> None:
        """Clip the text viewport to the Lower Third band on the GUI thread."""
        if getattr(self, "_layout_mode", "full") == "lower":
            rect = self._lower_text_rect()
            self.setViewportMargins(
                rect.x(), rect.y(),
                max(0, self.width() - (rect.x() + rect.width())),
                max(0, self.height() - (rect.y() + rect.height())))
        else:
            self.setViewportMargins(0, 0, 0, 0)

    def _fit_point_size(self, width: int, height: int,
                        *, min_pt: int = 8) -> int:
        """Largest point size whose full markup fits inside a given rect."""
        low, high, best = max(5, int(min_pt)), self.MAX_PT, max(5, int(min_pt))
        while low <= high:
            middle = (low + high) // 2
            if self._document_height(middle, max(80, int(width))) <= max(
                    36, int(height)):
                best = middle
                low = middle + 1
            else:
                high = middle - 1
        return best

    @property
    def audience_placement(self) -> str:
        return self._placement

    @property
    def layout_mode(self) -> str:
        return self._layout_mode

    @property
    def background_pixmap(self) -> QPixmap:
        return self._background

    def set_typography(self, font_family: object, font_style: object,
                       *, size: object = None) -> None:
        """Apply scripture-only typography on the GUI thread."""
        family = normalise_font_family(font_family)
        style = normalise_font_style(font_style)
        manual = normalise_text_size(size)
        manual_size = None if manual == "auto" else int(manual)
        if (family == self._font_family and style == self._font_style
                and manual_size == self._manual_size):
            return
        self._font_family = family
        self._font_style = style
        self._manual_size = manual_size
        self.refit()

    def _markup_for(self, point_size: int) -> str:
        return _projection_html(
            self._reference, self._passage,
            highlights=self._highlights, text_pt=point_size,
            reference_pt=max(9, round(point_size * 0.55)),
            text_color=self._colors["text"],
            reference_color=self._colors["reference"],
            highlight_color=self._colors["highlight"],
            highlight_bg=self._colors["highlight_bg"],
            show_reference=self._show_reference,
            placement=self._placement,
            font_family=self._font_family,
            font_style=self._font_style)

    def refit(self) -> None:
        """Render audience markup fitted to the active band, not the palette."""
        if self._fitting:
            return
        self._fitting = True
        try:
            self._apply_viewport_constraints()
            if getattr(self, "_layout_mode", "full") == "lower":
                rect = self._lower_text_rect()
                fitted = self._fit_point_size(
                    rect.width(), rect.height(), min_pt=5)
            else:
                fitted = self._best_point_size()
            self.fitted_pt = (fitted if self._manual_size is None
                              else min(int(self._manual_size), fitted))
            self.setHtml(self._markup_for(self.fitted_pt))
        finally:
            self._fitting = False

    def resizeEvent(self, event) -> None:
        self._apply_viewport_constraints()
        super().resizeEvent(event)

    def _scaled_surface(self) -> QPixmap:
        """Scale once per widget size/theme; paint events only draw the result."""
        if self._background.isNull():
            return QPixmap()
        key = (self.width(), self.height(), self._background_key)
        if key != self._scaled_key or self._scaled_background.isNull():
            self._scaled_background = self._background.scaled(
                self.size(), Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation)
            self._scaled_key = key
        return self._scaled_background

    def _paint_lower_surface(self, painter: QPainter, rect: QRect) -> None:
        """Paint only the lower band; everything above stays alpha 0."""
        painter.fillRect(rect, QColor(0, 0, 0, 0))
        band, _text_rect = lower_band_geometry(rect.width(), rect.height())
        band.translate(rect.topLeft())
        painter.save()
        painter.setClipRect(band)
        if self._background.isNull():
            painter.fillRect(band, QColor("#1B2533"))
        else:
            scaled = self._background.scaled(
                band.size(), Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation)
            x = band.x() + (band.width() - scaled.width()) // 2
            y = band.y() + (band.height() - scaled.height()) // 2
            painter.drawPixmap(x, y, scaled)
        painter.fillRect(band, QColor(0, 0, 0, 72))
        painter.restore()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        try:
            if self._layout_mode == "lower":
                self._paint_lower_surface(painter, self.rect())
            else:
                surface = self._scaled_surface()
                if surface.isNull():
                    painter.fillRect(self.rect(), QColor("#10141C"))
                else:
                    x = (self.width() - surface.width()) // 2
                    y = (self.height() - surface.height()) // 2
                    painter.drawPixmap(x, y, surface)
                # Compact boxes need a slightly stronger scrim than the stage.
                light = (str(self._audience_spec.get("kind", "dark")).casefold()
                         == "light")
                tint = QColor(255, 250, 236, 30) if light else QColor(0, 0, 0, 52)
                painter.fillRect(self.rect(), tint)
        finally:
            painter.end()
        super().paintEvent(event)


class ProjectionBrowser(QTextBrowser):
    """Transparent auto-fitting scripture surface for a projection window."""

    MIN_PT = 20
    MAX_PT = 96

    def __init__(self, parent=None):
        super().__init__(parent)
        self._reference = ""
        self._passage = ""
        self._highlights: List[str] = []
        self._fitting = False
        self._placement = "center"
        self._text_visible = True
        self._manual_size: Optional[int] = None
        self._lower_band = False
        self._font_family = DEFAULT_FONT_FAMILY
        self._font_style = "bold"
        self._colors = {
            "text": "#FFFFFF",
            "reference": "#E5C158",
            "highlight": "#FFF3C4",
            "highlight_bg": "#6B5415",
            "shadow": "#000000",
        }
        self.setStyleSheet(
            "QTextBrowser { background: transparent; border: none; padding: 0px; }")
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        self.setOpenExternalLinks(False)

    def set_colors(self, colors: dict) -> None:
        wanted = dict(self._colors)
        if isinstance(colors, dict):
            for key in wanted:
                if colors.get(key):
                    wanted[key] = str(colors[key])
        if wanted != self._colors:
            self._colors = wanted
            self.refit()

    def set_placement(self, value: object) -> None:
        """Align projected text with the image's stored open-space zone."""
        zone = audience_module.effective_placement(value)
        if zone != self._placement:
            self._placement = zone
            self.refit()

    def set_text_visible(self, visible: bool) -> None:
        """Clear Text hides projection text without losing the loaded verse."""
        wanted = bool(visible)
        if wanted != self._text_visible:
            self._text_visible = wanted
            self.refit()

    def set_lower_band(self, active: bool) -> None:
        """Allow smaller auto-fit sizes when text lives in a bottom band."""
        wanted = bool(active)
        if wanted != self._lower_band:
            self._lower_band = wanted
            self.refit()

    def set_typography(self, font_family: object, font_style: object) -> None:
        """Apply scripture-only font family/style to this output surface."""
        family = normalise_font_family(font_family)
        style = normalise_font_style(font_style)
        if family != self._font_family or style != self._font_style:
            self._font_family = family
            self._font_style = style
            self.refit()

    def set_manual_size(self, value) -> None:
        """Set a fixed point size, or ``None`` to restore Auto fitting."""
        wanted = normalise_text_size(value)
        wanted = None if wanted == "auto" else int(wanted)
        if wanted != self._manual_size:
            self._manual_size = wanted
            self.refit()

    @property
    def text_visible(self) -> bool:
        return self._text_visible

    @property
    def manual_size(self) -> Optional[int]:
        return self._manual_size

    @property
    def active_highlights(self) -> List[str]:
        return list(self._highlights)

    def set_passage(self, reference: object, text: object,
                    highlights=()) -> None:
        new_reference = str(reference or "")
        new_passage = _scripture_plain(text)
        changed = (new_reference != self._reference or
                   new_passage != self._passage)
        self._reference = new_reference
        self._passage = new_passage
        if changed:
            self._highlights = []
        wanted = []
        for term in highlights or ():
            token = " ".join(str(term or "").split())
            if (token and token not in wanted and
                    token.casefold() in new_passage.casefold()):
                wanted.append(token)
        self._highlights = wanted
        self.refit()

    def _markup_for(self, point_size: int) -> str:
        if not self._text_visible:
            return ""
        return _projection_html(
            self._reference, self._passage,
            highlights=self._highlights, text_pt=point_size,
            text_color=self._colors["text"],
            reference_color=self._colors["reference"],
            highlight_color=self._colors["highlight"],
            highlight_bg=self._colors["highlight_bg"],
            placement=self._placement,
            font_family=self._font_family,
            font_style=self._font_style)

    def auto_point_size_for(self, width: int, height: int) -> int:
        """Largest size at which the complete markup fits the given rect."""
        floor = 5 if getattr(self, "_lower_band", False) else self.MIN_PT
        low, high, best = floor, self.MAX_PT, floor
        while low <= high:
            middle = (low + high) // 2
            doc = QTextDocument(self)
            doc.setHtml(self._markup_for(middle))
            doc.setTextWidth(max(120, int(width)))
            if int(doc.size().height()) <= max(36, int(height)):
                best = middle
                low = middle + 1
            else:
                high = middle - 1
        return best

    def point_size_for(self, width: int, height: int) -> int:
        """Manual Text Size is a cap: it can never overflow the band."""
        fitted = self.auto_point_size_for(width, height)
        if self._manual_size is None:
            return fitted
        return min(int(self._manual_size), fitted)

    def refit(self) -> None:
        if self._fitting:
            return
        self._fitting = True
        try:
            viewport = self.viewport()
            width = max(viewport.width() - 12, 120)
            height = max(viewport.height() - 12, 80)
            best = self.point_size_for(width, height)
            self.setHtml(self._markup_for(best))
        finally:
            self._fitting = False

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self._passage:
            self.refit()


class DirectProjectionWindow(QWidget):
    """Borderless full-screen output bound to one connected monitor."""

    escapePressed = Signal()

    def __init__(self, role: str):
        super().__init__(None)
        self.role = str(role or "").strip().casefold()
        if self.role not in OUTPUT_SCREEN_KEYS:
            self.role = "preview"
        self.setWindowTitle(
            "LP Ghana - Audience Live" if self.role == "live"
            else "LP Ghana - Stage Preview")
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowStaysOnTopHint)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAutoFillBackground(False)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self._background = QPixmap()
        self._fallback_color = "#0B0D10"
        self._layout_mode = "full"
        self._clear_text = False
        self._text_size = "auto"
        self._output_size: Optional[Tuple[int, int]] = None
        self._audience_selection: dict = {}
        self._scrim = True
        self._project_root = None
        self._transparent_lower = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(48, 32, 48, 32)
        self.browser = ProjectionBrowser(self)
        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(14)
        shadow.setOffset(0, 2)
        shadow.setColor(QColor("#000000"))
        self.browser.setGraphicsEffect(shadow)
        layout.addWidget(self.browser, 1)
        self.set_clean_theme()

    def set_clean_theme(self) -> None:
        """Neutral stage-monitor styling, independent of operator Dark/Light."""
        self._background = QPixmap()
        self._fallback_color = "#080A0D"
        self._layout_mode = "full"
        self._clear_text = False
        self._text_size = "auto"
        self._transparent_lower = False
        self.browser.set_text_visible(True)
        self.browser.set_manual_size(None)
        self.browser.set_lower_band(False)
        self.browser.set_colors({
            "text": "#FFFFFF",
            "reference": "#E5C158",
            "highlight": "#FFF3C4",
            "highlight_bg": "#6B5415",
            "shadow": "#000000",
        })
        # Stage Preview is intentionally a fixed, uncluttered centre surface.
        self.browser.set_placement("center")
        self._set_shadow("#000000")
        self._layout_browser()
        self.update()

    def _layout_browser(self) -> None:
        """Confine the visible browser to the Lower Third text rect."""
        layout = self.layout()
        if layout is None or self.browser is None:
            return
        self.browser.set_lower_band(self._layout_mode == "lower")
        if self._layout_mode == "lower":
            _band, text = lower_band_geometry(self.width(), self.height())
            layout.setContentsMargins(
                text.x(), text.y(),
                max(0, self.width() - (text.x() + text.width())),
                max(0, self.height() - (text.y() + text.height())))
        else:
            layout.setContentsMargins(48, 32, 48, 32)

    def set_audience_theme(self, selection: dict, *, scrim: bool,
                           project_root=None, layout_mode: str = "full",
                           clear_text: bool = False,
                           text_size="auto") -> None:
        """Paint the same offline audience background used by OpenLP/NDI."""
        self._layout_mode = normalise_layout_mode(layout_mode)
        self._audience_selection = dict(selection or {})
        self._scrim = bool(scrim)
        self._project_root = project_root or PROJECT_DIR
        self._clear_text = bool(clear_text)
        self._text_size = normalise_text_size(text_size)
        spec = dict(self._audience_selection.get("spec") or {})
        if not spec:
            key = self._audience_selection.get("preset_key")
            spec = audience_module.preset(key)
        colors = audience_projection_colors(self._audience_selection)
        self.browser.set_colors(colors)
        # Lower Third is always a bottom band; Full Screen uses open-space.
        self.browser.set_placement(
            "bottom" if self._layout_mode == "lower"
            else audience_module.effective_placement(self._audience_selection))
        self.browser.set_text_visible(not self._clear_text)
        self.browser.set_manual_size(self._text_size)
        self._set_shadow(colors["shadow"])
        self._transparent_lower = False
        self._fallback_color = "#000000" if "black" in str(
            spec.get("label", "")).casefold() else "#10141C"
        transparent = (self._layout_mode == "lower"
                       and str(spec.get("kind", "")).casefold() == "alpha")
        self._transparent_lower = transparent
        try:
            if transparent:
                self._background = QPixmap()
            else:
                background = audience_module.ensure_background(
                    self._audience_selection, self._project_root,
                    scrim=self._scrim, size=(1920, 1080))
                candidate = QPixmap(str(background))
                self._background = (candidate if not candidate.isNull()
                                    else QPixmap())
        except Exception:
            self._background = QPixmap()
        self._layout_browser()
        self.update()

    def _set_shadow(self, color: str) -> None:
        effect = self.browser.graphicsEffect()
        if isinstance(effect, QGraphicsDropShadowEffect):
            effect.setColor(QColor(str(color or "#000000")))

    def set_passage(self, reference: object, text: object,
                    highlights=()) -> None:
        self.browser.set_passage(reference, text, highlights=highlights)

    def set_clear_text(self, clear: bool) -> None:
        """Hide the verse on this output only; the Studio keeps it loaded."""
        wanted = bool(clear)
        if wanted != self._clear_text:
            self._clear_text = wanted
            self.browser.set_text_visible(not wanted)
            self.update()

    def set_text_size(self, value) -> None:
        """Force a point size on this output, or restore auto-fitting."""
        wanted = normalise_text_size(value)
        if wanted != self._text_size:
            self._text_size = wanted
            self.browser.set_manual_size(wanted)
            self.update()

    @property
    def clear_text(self) -> bool:
        return bool(self._clear_text)

    @property
    def text_size(self):
        return self._text_size

    def set_output_resolution(self, value) -> None:
        """Pin the Live window to an explicit size; ``auto`` restores full."""
        self._output_size = resolution_tuple(value)

    def _lower_band(self, width: int, height: int) -> QRect:
        band, _text_rect = lower_band_geometry(width, height)
        return band

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._layout_browser()
        self.browser.refit()

    def _paint_surface(self, painter: QPainter, rect: QRect) -> None:
        """Paint background/scrim only; text is drawn separately for NDI."""
        if self._layout_mode == "lower":
            painter.fillRect(rect, QColor(0, 0, 0, 0))
            band = self._lower_band(rect.width(), rect.height())
            band.translate(rect.topLeft())
            if self._transparent_lower:
                # Transparent (NDI Alpha) must leave every pixel outside the
                # scripture untouched so OBS/vMix can key it over a camera.
                return
            painter.save()
            painter.setClipRect(band)
            if self._background.isNull():
                painter.fillRect(band, QColor(18, 24, 34, 220))
            else:
                scaled = self._background.scaled(
                    band.size(), Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                    Qt.TransformationMode.SmoothTransformation)
                x = band.x() + (band.width() - scaled.width()) // 2
                y = band.y() + (band.height() - scaled.height()) // 2
                painter.drawPixmap(x, y, scaled)
                painter.fillRect(band, QColor(0, 0, 0, 62))
            painter.restore()
            return
        painter.fillRect(rect, QColor(self._fallback_color))
        if self._background.isNull():
            return
        scaled = self._background.scaled(
            rect.size(), Qt.AspectRatioMode.KeepAspectRatioByExpanding,
            Qt.TransformationMode.SmoothTransformation)
        x = rect.x() + (rect.width() - scaled.width()) // 2
        y = rect.y() + (rect.height() - scaled.height()) // 2
        painter.drawPixmap(x, y, scaled)

    def render_frame(self, size=None) -> QImage:
        """Render one RGBA frame offscreen; callable only on the GUI thread."""
        if size is None:
            size = self._output_size or (self.width(), self.height())
        width = max(320, int(size[0]))
        height = max(240, int(size[1]))
        image = QImage(width, height, QImage.Format.Format_RGBA8888)
        image.fill(QColor(0, 0, 0, 0))
        painter = QPainter(image)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            full = QRect(0, 0, width, height)
            self._paint_surface(painter, full)
            if not self._text_visible():
                return image
            if self._layout_mode == "lower":
                _band, text_rect = lower_band_geometry(width, height)
            else:
                margin_x = max(24, int(width * 0.03))
                text_rect = QRect(margin_x, max(32, int(height * 0.04)),
                                  width - 2 * margin_x,
                                  height - max(64, int(height * 0.08)))
            point_size = self.browser.point_size_for(
                text_rect.width(), text_rect.height())
            document = QTextDocument()
            document.setHtml(self.browser._markup_for(point_size))
            document.setTextWidth(max(120, text_rect.width()))
            zone = self.browser._placement
            doc_height = int(document.size().height())
            # Never let the document start above the band, even if a manual
            # Text Size override asks for more than the band can hold.
            if doc_height >= text_rect.height():
                top = text_rect.y()
            elif zone == "top":
                top = text_rect.y()
            elif zone == "bottom":
                top = text_rect.y() + text_rect.height() - doc_height
            else:
                top = text_rect.y() + (text_rect.height() - doc_height) // 2
            painter.save()
            painter.translate(text_rect.x(), top)
            document.drawContents(painter)
            painter.restore()
        finally:
            painter.end()
        return image

    def _text_visible(self) -> bool:
        return bool(self.browser.text_visible and self.browser._passage.strip())

    def show_on_screen(self, screen) -> None:
        """Move to a monitor and show borderless, honouring size overrides."""
        if screen is not None and hasattr(screen, "geometry"):
            geometry = screen.geometry()
            if self._output_size is not None:
                geometry = QRect(geometry.x(), geometry.y(),
                                 self._output_size[0], self._output_size[1])
            self.setGeometry(geometry)
        if self._output_size is not None:
            self.showNormal()
        else:
            self.showFullScreen()
        self.raise_()
        self.activateWindow()

    def keyPressEvent(self, event) -> None:
        if event is not None and event.key() == Qt.Key.Key_Escape:
            self.escapePressed.emit()
            event.accept()
            return
        super().keyPressEvent(event)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        try:
            self._paint_surface(painter, self.rect())
        finally:
            painter.end()
        super().paintEvent(event)


class StudioWindow(QWidget):
    """The single application window: all studio panes and LP Ghana together."""

    projectorStage = Signal(str, str, str)
    consoleLine = Signal(str)               # worker thread -> GUI transcript
    bridgeTranscript = Signal(str)          # Akan bridge: from worker -> GUI
    bridgeMatch = Signal(object)            # Akan bridge: match dict -> GUI
    bridgeReady = Signal(object, str)       # bridge instance, status message

    def closeEvent(self, event):
        # Record who closes the window.  An external agent (antivirus / session
        # manager) sending WM_CLOSE looks identical to the user clicking X;
        # this log distinguishes an app-initiated shutdown from outside.
        try:
            import datetime as _dt
            log_path = paths.log_path("studio_shutdown.log")
            with log_path.open("a", encoding="utf-8") as fh:
                fh.write(f"{_dt.datetime.now().isoformat()} "
                         f"closeEvent reason={event.spontaneous()}\n")
        except Exception:
            pass
        # Release the NDI sender before Qt tears down its frame resources.
        try:
            timer = getattr(self, "_ndi_keepalive", None)
            if timer is not None:
                timer.stop()
            manager = getattr(self, "ndi", None)
            if manager is not None:
                manager.stop()
        except Exception:
            pass
        # Direct projection windows are separate top-level windows; hiding
        # them here prevents an orphan full-screen window after Studio exits.
        for attribute in ("direct_live_window", "direct_preview_window"):
            try:
                window = getattr(self, attribute, None)
                if window is not None:
                    window.hide()
            except Exception:
                pass
        super().closeEvent(event)

    def __init__(self):
        super().__init__()
        self.projectorStage.connect(self._on_stage)
        # Explicit queued connection: dispatcher/network workers emit this
        # from background threads and must never touch a QTextEdit directly.
        self.consoleLine.connect(self._append_transcript,
                                 Qt.ConnectionType.QueuedConnection)
        self.bridgeTranscript.connect(self._on_bridge_transcript)
        self.bridgeMatch.connect(self._on_bridge_match)
        self.bridgeReady.connect(self._on_bridge_ready)
        self.akan_bridge = None
        # Incremented on every Akan start AND whenever the English listener
        # takes over. A stale bridge-load worker is then discarded instead of
        # grabbing the microphone after English has already started.
        self._akan_start_token = 0
        self.bridge_worker = None
        self.setWindowTitle("LP Ghana AI Studio - Unified Live Projection")
        # Root styling uses this object name only. No generic QWidget rule is
        # ever installed on the top-level window, so embedded OpenLP (and its
        # second-screen output) cannot inherit operator colours.
        self.setObjectName("operatorRoot")
        if ICON_PATH.is_file():
            self.setWindowIcon(QIcon(str(ICON_PATH)))
        self.resize(1380, 820)
        self.setMinimumSize(1120, 700)

        dconfig = dispatcher_module.DispatcherConfig.from_env()
        self.config = unified_module.UnifiedConfig.from_env(
            host=dconfig.host, token=dconfig.token,
            username=dconfig.username, password=dconfig.password,
            auth=dconfig.auth, english_bible=dconfig.english_bible,
            akan_bible=dconfig.akan_bible)
        self.projector = unified_module.LiveProjector(
            self.config, lambda event: self._forward_projector_event(event))
        # Interactive buttons use a short-timeout projector so the GUI never
        # waits on the 5s production timeout + fallback + verify chain.
        fast_config = copy.copy(self.config)
        fast_config.timeout = min(self.config.timeout, 1.5)
        fast_config.verify_live = False
        self.fast_projector = unified_module.LiveProjector(
            fast_config, lambda event: self._forward_projector_event(event))
        # Live safety state. The gates are the ONLY projection entry points
        # used from here on, so manual buttons and the listener share one
        # freeze switch. One previous verse is kept for a single-step undo.
        self._live_locked = False
        self._current_live = None
        self._restore_last = None
        self.projector_gate = LiveProjectionGate(
            self.projector, lambda: self._live_locked, self._emit_live_blocked)
        self.fast_gate = LiveProjectionGate(
            self.fast_projector, lambda: self._live_locked,
            self._emit_live_blocked)
        self.action_worker = None
        self.dispatcher = dispatcher_module.LPGhanaDispatcher(
            self.config.host, token=self.config.token,
            username=self.config.username, password=self.config.password,
            auth=self.config.auth, timeout=self.config.timeout,
            console=lambda line: self.consoleLine.emit(f"[API] {line}"))
        self.detections: List[object] = []
        self.queue: List[object] = []
        self.unquoted: List[object] = []
        self.unquoted_reference = QLabel("No spoken Scripture detected")
        self.unquoted_reference.setStyleSheet(
            f"color: {LEMON_LIGHT}; font-size: 16pt; font-weight: bold;")
        self.unquoted_display = ScriptureBrowser()
        self.unquoted_display.setPlaceholderText(
            "A quoted verse will appear here with its full text...")
        self.output_verses: List[str] = []
        self.output_index = 0
        self.output_reference = ""
        self.embed_state = None
        self.worker = None
        self.translation = "en"
        self.view_prefs = load_view_prefs()
        self.view_actions = {}
        # Live listener -> browser search hand-off. Manual typing wins.
        self._browser_manual_override = False
        self._last_search_sync = ""
        # Repetition emphasis: reset whenever the operator changes verse.
        self._emphasis = RepetitionTracker()
        self._emphasis_enabled = True
        self._verse_push_enabled = True
        self._remote_status_text = REMOTE_OFFLINE_READOUT
        # Local slide decks are pure data; the GUI below only re-renders lists
        # and never edits these dictionaries off the main thread.
        self._slides_file = slides_data.SLIDES_FILE
        self.slides_decks = slides_data.load_decks(self._slides_file)
        self._active_deck_index = 0
        self._slides_loading = False
        self._slides_active = False
        # Song library state. All reads/writes stay on the GUI thread.
        self._songs_file = songs_data.SONGS_FILE
        self.songs = songs_data.load_songs(self._songs_file)
        self._filtered_songs = []
        self._active_song = None
        self._stanza_index = 0
        self._songs_loading = False
        self._songs_active = False
        self._last_staged_reference = ""
        # Structured context for voice "next/previous/verse N" and contextual
        # chapter commands.
        self._active_preview_match = None
        self._voice_nav_key = None
        self._voice_nav_time = 0.0
        # Operator theme state. This is deliberately kept separate from
        # projection state and is never applied to QApplication.
        self.operator_theme = load_operator_theme()
        self.operator_stylesheet = ""
        self.slides_stylesheet = ""
        self.theme_actions = {}
        # Audience projection state is separate from the operator palette.
        self.audience_prefs = load_audience_prefs()
        self.audience_selection = audience_module.resolve_selection(
            self.audience_prefs, project_root=PROJECT_DIR)
        self.audience_dialog = None
        self.audience_theme_worker = None
        self.embedded_window = None
        self.theme_manager = None
        self._projected_highlights: List[str] = []
        self._emphasis_timer = QTimer(self)
        self._emphasis_timer.setSingleShot(True)
        self._emphasis_timer.timeout.connect(self._push_emphasis_update)
        # Direct output state. Assignments are restored only when the saved
        # screen still exists; the windows themselves are never children of
        # the operator root and carry their own explicit styling.
        try:
            screen_count = len(QGuiApplication.screens())
        except Exception:
            screen_count = 0
        self.output_prefs = load_output_prefs()
        self._live_screen = normalise_output_screen(
            self.output_prefs.get(DIRECT_LIVE_SCREEN_KEY), screen_count)
        self._preview_screen = normalise_output_screen(
            self.output_prefs.get(DIRECT_PREVIEW_SCREEN_KEY), screen_count)
        self._layout_mode = normalise_layout_mode(
            self.output_prefs.get(LAYOUT_MODE_KEY, "full"))
        self._clear_text = False
        self._text_size = normalise_text_size(
            self.output_prefs.get(OUTPUT_TEXT_SIZE_KEY, "auto"))
        self._font_family = normalise_font_family(
            self.output_prefs.get(FONT_FAMILY_KEY, DEFAULT_FONT_FAMILY))
        self._font_style = normalise_font_style(
            self.output_prefs.get(FONT_STYLE_KEY, "bold"))
        self._font_family_actions = {}
        self._font_style_actions = {}
        self._font_size_actions = {}
        self._output_context_widgets = set()
        self.direct_live_window = DirectProjectionWindow("live")
        self.direct_preview_window = DirectProjectionWindow("preview")
        self.direct_live_window.set_output_resolution(
            self.output_prefs.get(OUTPUT_RESOLUTION_KEY, "auto"))
        self.direct_live_window.escapePressed.connect(
            lambda: self._hide_output("live", persist=True))
        self.direct_preview_window.escapePressed.connect(
            lambda: self._hide_output("preview", persist=True))
        # Optional NDI sender. It never owns Qt objects; frames are rendered on
        # this GUI thread and only cached bytes are re-sent by the keep-alive.
        self.ndi = ndi_module.NDIOutputManager()
        self._ndi_keepalive = QTimer(self)
        self._ndi_keepalive.setInterval(500)   # 2 fps, cached frame only
        self._ndi_keepalive.timeout.connect(self._send_ndi_keepalive)
        self._ndi_pending = False
        self._apply_typography()
        self._refresh_direct_output_theme()
        self._live_status_message = "live output ready"

        root = QVBoxLayout(self)
        root.setContentsMargins(6, 4, 6, 4)
        root.setSpacing(3)
        self._top_bar = self._build_top_bar()
        self._top_bar.setObjectName("operatorTopBar")
        root.addWidget(self._top_bar)

        self.stack = QStackedWidget()
        self.stack.setObjectName("operatorStack")
        self.mode_tabs.currentChanged.connect(self.stack.setCurrentIndex)
        root.addWidget(self.stack, 1)
        self._scriptures_page = self._build_scriptures_page()
        self._scriptures_page.setObjectName("operatorScripturesPage")
        self._slides_page = self._build_slides_page()
        self._slides_page.setObjectName("operatorSlidesPage")
        self._songs_page = self._build_songs_page()
        self._songs_page.setObjectName("operatorSongsPage")
        self.stack.addWidget(self._scriptures_page)
        self.stack.addWidget(self._slides_page)
        self.stack.addWidget(self._songs_page)

        self.status_bar = QLabel("Ready - LP Ghana embedded, Remote API on "
                                 f"{self.config.host}")
        self.status_bar.setObjectName("statusBar")
        root.addWidget(self.status_bar)

        self._populate_books()
        self._populate_chapter()
        self._refresh_output()
        self._update_restore_button()
        self._set_translation_pill(self.translation)
        # The stage panes exist only after the pages are built; re-apply the
        # saved scripture typography here so it survives the theme refresh.
        self._apply_typography()
        # Apply the persisted Operator Mode before the window is shown. This
        # only styles operator widgets; OpenLP is embedded later and keeps its
        # own styling.
        self.set_operator_theme(self.operator_theme, persist=False)
        # Restore local screens once Qt has settled the primary screen geometry.
        QTimer.singleShot(250, self._restore_saved_outputs)
        # Restore the optional network sender after the window has a size.
        QTimer.singleShot(300, self._restore_ndi_output)

    # ------------------------------------------------------------------
    # Operator-only theme
    # ------------------------------------------------------------------
    def set_operator_theme(self, mode: object, *, persist: bool = True) -> str:
        """Switch Operator Mode without touching projection styling.

        Only the top bar, Scriptures/Songs pages, status bar and a few direct
        label styles are restyled. The Slides page receives host-only rules so
        the embedded OpenLP widget tree (and therefore the second screen) is
        never a descendant of a full operator stylesheet.
        """
        theme = normalise_operator_theme(mode)
        self.operator_theme = theme
        set_active_operator_theme(theme)
        if persist:
            save_operator_theme(theme)
        qss = studio_stylesheet(theme)
        self.operator_stylesheet = qss
        p = operator_palette(theme)
        # Style only the root widget itself; the ID selector never matches the
        # embedded OpenLP tree, even though it shares this window.
        self.setStyleSheet(
            f"QWidget#operatorRoot {{ background: {p['CANVAS']}; "
            f"color: {p['TEXT_PRIMARY']}; }}")
        self._top_bar.setStyleSheet(qss)
        self._scriptures_page.setStyleSheet(qss)
        self._songs_page.setStyleSheet(qss)
        # The slide editor is operator chrome, so it follows Dark/Light.  It is
        # a sibling of lp_host, and its stylesheet never reaches the embedded
        # OpenLP tree or any projection surface.
        if hasattr(self, "slide_workspace"):
            self.slide_workspace.setStyleSheet(qss)
        if hasattr(self, "slide_tabs"):
            self.slide_tabs.setStyleSheet(f"""
                QTabWidget#slideWorkspaceTabs {{
                    background: {p['CANVAS']}; border: none;
                }}
                QTabBar::tab {{
                    background: {p['CARD']}; color: {p['TEXT_MUTED']};
                    padding: 5px 10px; border: none;
                }}
                QTabBar::tab:selected {{
                    background: {p['CARD_RAISED']}; color: {p['GOLD']};
                    font-weight: 700;
                }}
            """)

        self.slides_stylesheet = f"""
            QWidget#lpGhanaEmbedHost {{ background: {p['CANVAS']}; }}
            QLabel#lpGhanaHint {{ color: {p['TEXT_MUTED']}; }}
        """
        if hasattr(self, "lp_host"):
            self.lp_host.setObjectName("lpGhanaEmbedHost")
            self.lp_host.setStyleSheet(self.slides_stylesheet)
        if hasattr(self, "slides_hint"):
            self.slides_hint.setObjectName("lpGhanaHint")
            self.slides_hint.setStyleSheet(
                f"color: {p['TEXT_MUTED']};")
        if hasattr(self, "status_bar"):
            self.status_bar.setStyleSheet(
                f"color: {p['TEXT_FAINT']}; font-size: 9pt; padding: 2px 4px;")
        if hasattr(self, "unquoted_reference"):
            self.unquoted_reference.setStyleSheet(
                f"color: {p['REFERENCE_GOLD']}; "
                f"font-size: 16pt; font-weight: bold;")
        for action_key, action in self.theme_actions.items():
            action.blockSignals(True)
            action.setChecked(action_key == theme)
            action.blockSignals(False)
        if getattr(self, "audience_dialog", None) is not None:
            self.audience_dialog.setStyleSheet(qss)
        # Rich text and emphasised verses store their colours inline, so they
        # must be re-rendered after a palette change.
        self._set_live_status(getattr(self, "_live_status_message", ""))
        for browser in self.findChildren(ScriptureBrowser):
            browser.refit()
        # Re-assert the audience surface after the operator QSS cascade; the
        # surrounding chrome stays in Operator Mode, the stage panes do not.
        self._refresh_stage_themes()
        return theme

    # ------------------------------------------------------------------
    # Audience / second-screen projection themes
    # ------------------------------------------------------------------
    def open_audience_theme_dialog(self) -> AudienceThemeDialog:
        """Open the Theme-panel swatch dialog (operator UI only)."""
        if self.audience_dialog is None:
            dialog = AudienceThemeDialog(self, PROJECT_DIR)
            dialog.presetSelected.connect(self._select_audience_preset)
            dialog.customRequested.connect(self._add_audience_images)
            dialog.customCleared.connect(self._clear_audience_pool)
            dialog.scrimToggled.connect(self._toggle_audience_scrim)
            dialog.imageRemoved.connect(self._remove_audience_image)
            dialog.poolCleared.connect(self._clear_audience_pool)
            dialog.placementChanged.connect(self._set_audience_placement)
            dialog.previousRequested.connect(
                lambda: self._rotate_audience_image(-1))
            dialog.nextRequested.connect(
                lambda: self._rotate_audience_image(1))
            self.audience_dialog = dialog
        dialog = self.audience_dialog
        dialog.setStyleSheet(self.operator_stylesheet or studio_stylesheet())
        dialog.set_selection(self.audience_selection, self.audience_prefs)
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()
        # Re-activate the persisted theme so a newly started external LP Ghana
        # instance also follows the saved selection.
        self._apply_audience_theme(persist=False)
        return dialog

    def apply_saved_audience_theme(self) -> bool:
        """Startup hook: re-apply the persisted audience theme."""
        self._refresh_audience_selection()
        return self._apply_audience_theme(persist=False)

    def _refresh_audience_selection(self, prefs: Optional[dict] = None) -> dict:
        self.audience_prefs = prefs if isinstance(prefs, dict) else load_audience_prefs()
        self.audience_selection = audience_module.resolve_selection(
            self.audience_prefs, project_root=PROJECT_DIR)
        if self.audience_dialog is not None:
            self.audience_dialog.set_selection(
                self.audience_selection, self.audience_prefs)
        self._refresh_stage_themes()
        self._update_pool_controls()
        return self.audience_selection

    def _pool_entries(self) -> List[dict]:
        """Validated pool entries, including images kept while a preset is on."""
        selection = getattr(self, "audience_selection", None) or {}
        pool = selection.get("pool")
        if isinstance(pool, list) and (pool or selection.get("pool_active")):
            return [dict(entry) for entry in pool if isinstance(entry, dict)]
        return audience_module.normalise_pool(self.audience_prefs, PROJECT_DIR)

    def _current_pool_index(self) -> int:
        selection = getattr(self, "audience_selection", None) or {}
        try:
            index = int(selection.get("pool_index"))
        except (TypeError, ValueError):
            return -1
        return index

    def _persist_pool(self, entries: List[dict], index: int,
                      message: str) -> dict:
        """Persist a validated pool and re-apply the newly selected image."""
        clean = [dict(entry) for entry in entries if isinstance(entry, dict)]
        audience_module.prune_pool_cache(
            PROJECT_DIR, keep=[entry.get("cache") for entry in clean])
        prefs = save_audience_prefs({
            AUDIENCE_IMAGE_POOL_KEY: clean,
            AUDIENCE_POOL_INDEX_KEY: max(0, int(index)),
            AUDIENCE_POOL_ACTIVE_KEY: bool(clean),
            AUDIENCE_IMAGE_KEY: "",
        })
        self._refresh_audience_selection(prefs)
        self._apply_audience_theme(persist=False)
        self.status_bar.setText(message)
        return prefs

    def _update_pool_controls(self) -> None:
        """Mirror the active BG index into the compact top-bar controls."""
        label = getattr(self, "top_pool_index_label", None)
        if label is None:
            return
        entries = self._pool_entries()
        index = self._current_pool_index()
        label.setText(f"BG {index + 1}/{len(entries)}"
                      if entries and index >= 0 else f"BG 0/{len(entries)}")
        for name in ("top_previous_image_button", "top_next_image_button"):
            button = getattr(self, name, None)
            if button is not None:
                button.setEnabled(bool(entries))
        tooltip = ("Manually step through audience backgrounds; "
                   "there is no automatic rotation")
        label.setToolTip(tooltip)

    def _select_audience_preset(self, key: str) -> None:
        """Choose a built-in preset, keeping any saved image pool for later."""
        prefs = save_audience_prefs({
            AUDIENCE_THEME_KEY: audience_module.normalise_preset(key),
            AUDIENCE_IMAGE_KEY: "",
            AUDIENCE_POOL_ACTIVE_KEY: False,
        })
        self._refresh_audience_selection(prefs)
        self._apply_audience_theme(persist=False)

    def _add_audience_images(self) -> int:
        """Add several local church/Bible images at once to the pool."""
        paths, _filter = QFileDialog.getOpenFileNames(
            self, "Add church or Bible images", "",
            "Images (*.jpg *.jpeg *.png *.webp)")
        if not paths:
            return 0
        entries = self._pool_entries()
        seen = {str(entry.get("path", "")).casefold() for entry in entries}
        added = 0
        for path in paths:
            prepared = audience_module.prepare_pool_image(path, PROJECT_DIR)
            if prepared is None:
                continue
            identity = str(prepared["path"]).casefold()
            if identity in seen:
                continue
            seen.add(identity)
            entries.append(prepared)
            added += 1
        if not added:
            self.status_bar.setText(
                "No readable images added - use .jpg, .jpeg, .png or .webp")
            return 0
        index = self._current_pool_index()
        if index < 0 or index >= len(entries):
            index = 0
        source = Path(str(entries[index].get("path") or "")).name
        self._persist_pool(
            entries, index,
            f"Audience image pool: {len(entries)} image(s), showing {source}")
        return added

    def _choose_audience_image(self) -> int:
        """Backward-compatible hook; the picker now accepts multiple images."""
        return self._add_audience_images()

    def _remove_audience_image(self, row: int) -> bool:
        """Remove one pool entry and keep a valid active index."""
        entries = self._pool_entries()
        try:
            row = int(row)
        except (TypeError, ValueError):
            return False
        if not entries or row < 0 or row >= len(entries):
            return False
        del entries[row]
        index = self._current_pool_index()
        if not entries:
            index = 0
        elif index < 0:
            index = 0
        elif row < index:
            index -= 1
        elif index >= len(entries):
            index = len(entries) - 1
        message = (f"Audience image removed - {len(entries)} image(s) remaining"
                   if entries else "Audience image pool cleared")
        self._persist_pool(entries, index, message)
        return True

    def _clear_audience_pool(self) -> bool:
        """Return to the built-in preset without deleting its saved pattern."""
        audience_module.prune_pool_cache(PROJECT_DIR, keep=())
        prefs = save_audience_prefs({
            AUDIENCE_IMAGE_POOL_KEY: [],
            AUDIENCE_POOL_INDEX_KEY: 0,
            AUDIENCE_POOL_ACTIVE_KEY: False,
            AUDIENCE_IMAGE_KEY: "",
        })
        self._refresh_audience_selection(prefs)
        self._apply_audience_theme(persist=False)
        self.status_bar.setText(
            "Audience image pool cleared - built-in preset is active")
        return True

    def _clear_audience_image(self) -> bool:
        """Backward-compatible hook for the old single-image Clear action."""
        return self._clear_audience_pool()

    def _rotate_audience_image(self, step: int) -> bool:
        """Manual-only background rotation; never called by a timer."""
        entries = self._pool_entries()
        if not entries:
            self.status_bar.setText(
                "No audience images in pool - use Theme > Add Images...")
            return False
        try:
            step = int(step)
        except (TypeError, ValueError):
            step = 0
        current = self._current_pool_index()
        if current < 0:
            current = 0 if step >= 0 else len(entries) - 1
        else:
            current = (current + step) % len(entries)
        source = Path(str(entries[current].get("path") or "")).name
        self._persist_pool(
            entries, current,
            f"Audience background {current + 1}/{len(entries)} - {source}")
        return True

    def _set_audience_placement(self, mode: str) -> None:
        """Lock projected text to Auto/Top/Bottom/Center."""
        prefs = save_audience_prefs({
            AUDIENCE_PLACEMENT_KEY: audience_module.normalise_placement(mode)})
        self._refresh_audience_selection(prefs)
        self._apply_audience_theme(persist=False)

    def _toggle_audience_scrim(self, enabled: bool) -> None:
        """Toggle the automatic readability overlay on the audience screen."""
        prefs = save_audience_prefs({AUDIENCE_SCRIM_KEY: bool(enabled)})
        self._refresh_audience_selection(prefs)
        self._apply_audience_theme(persist=False)

    def _apply_audience_theme(self, *, persist: bool = True) -> bool:
        """Install the active offline theme in LP Ghana and activate it."""
        if persist:
            save_audience_prefs(self.audience_prefs)
        selection = self._active_audience_selection()
        if not selection:
            return False
        self.status_bar.setText(
            f"Audience theme ready: {selection['label']} - activating...")
        if not self._activate_layout_theme(selection):
            return False
        # Keep the local Live window visually identical to OpenLP's new theme.
        self._refresh_direct_output_theme()
        self._sync_direct_outputs(live=True, preview=False)
        return True

    # ------------------------------------------------------------------
    # Direct monitor outputs (independent of Remote API and operator theme)
    # ------------------------------------------------------------------
    @staticmethod
    def _output_key(role: str) -> str:
        return (DIRECT_PREVIEW_SCREEN_KEY if str(role).casefold() == "preview"
                else DIRECT_LIVE_SCREEN_KEY)

    @staticmethod
    def _output_label(role: str) -> str:
        return "Preview" if str(role).casefold() == "preview" else "Live"

    def _output_window(self, role: str) -> Optional[DirectProjectionWindow]:
        if str(role).casefold() == "preview":
            return getattr(self, "direct_preview_window", None)
        return getattr(self, "direct_live_window", None)

    def _output_screen(self, role: str) -> Optional[int]:
        if str(role).casefold() == "preview":
            return getattr(self, "_preview_screen", None)
        return getattr(self, "_live_screen", None)

    def _set_output_screen(self, role: str, index: Optional[int]) -> None:
        if str(role).casefold() == "preview":
            self._preview_screen = index
        else:
            self._live_screen = index

    def _local_live_active(self) -> bool:
        """True while a local audience monitor owns the Live output."""
        return getattr(self, "_live_screen", None) is not None

    def _full_screen_audience_selection(self) -> dict:
        """Return the saved Full Screen audience theme, including custom pool.

        Operator Preview is a planning surface: it must always show what Full
        Screen output will look like, even while Live/Lower Third is active.
        """
        return dict(getattr(self, "audience_selection", None) or {})

    def _active_audience_selection(self) -> dict:
        """Return the selection for the current Output Mode.

        Lower Third deliberately switches to a built-in/transparent theme and
        drops the custom pool from the rendered surface. The operator's saved
        ``audience_selection`` stays untouched, so Full Screen restores the
        previous picture and pool index verbatim.
        """
        if normalise_layout_mode(getattr(self, "_layout_mode", "full")) == "lower":
            return audience_module.resolve_lower_third_selection(
                self.output_prefs, project_root=PROJECT_DIR)
        return self._full_screen_audience_selection()

    def _output_scrim(self) -> bool:
        return (bool(self.audience_prefs.get(AUDIENCE_SCRIM_KEY, True))
                if getattr(self, "audience_prefs", None) else True)

    def _refresh_stage_themes(self) -> None:
        """Route stage themes: Preview stays Full Screen, Live follows Output."""
        scrim = self._output_scrim()
        # Songs route straight to the main stage panes, so there is only one
        # Live surface to follow Output Mode and one always-Full-Screen Preview.
        live = getattr(self, "live_display", None)
        if isinstance(live, AudienceStageBrowser):
            live.set_audience_theme(
                self._active_audience_selection(), scrim=scrim,
                project_root=PROJECT_DIR,
                layout_mode=getattr(self, "_layout_mode", "full"))
        preview = getattr(self, "preview", None)
        if isinstance(preview, AudienceStageBrowser):
            preview.set_audience_theme(
                self._full_screen_audience_selection(), scrim=scrim,
                project_root=PROJECT_DIR, layout_mode="full")

    def _refresh_direct_output_theme(self) -> None:
        """Repaint the Live monitor with the active audience theme and scrim."""
        window = getattr(self, "direct_live_window", None)
        if window is None:
            return
        window.set_audience_theme(
            self._active_audience_selection(), scrim=self._output_scrim(),
            project_root=PROJECT_DIR,
            layout_mode=getattr(self, "_layout_mode", "full"),
            clear_text=getattr(self, "_clear_text", False),
            text_size=getattr(self, "_text_size", "auto"))
        self._schedule_ndi_frame()

    def _sync_direct_outputs(self, *, live: bool = True,
                             preview: bool = True) -> None:
        """Mirror the operator Live/Preview panes into their output windows."""
        if live:
            window = self._output_window("live")
            current = getattr(self, "_current_live", None) or {}
            reference = str(current.get("reference", ""))
            passage = str(current.get("passage_text", ""))
            highlights = []
            pane = getattr(self, "live_display", None)
            if passage and pane is not None and getattr(pane, "_passage", ""):
                if (_scripture_plain(pane._passage).strip()
                        == _scripture_plain(passage).strip()):
                    highlights = pane.active_highlights
                else:
                    highlights = self._projection_highlights(passage)
            if window is not None:
                window.set_passage(reference, passage, highlights)
                self._schedule_ndi_frame()
        if preview:
            window = self._output_window("preview")
            pane = getattr(self, "preview", None)
            reference = str(getattr(pane, "_reference", "") or "")
            passage = str(getattr(pane, "_passage", "") or "")
            if not reference and getattr(self, "_active_preview_match", None):
                try:
                    reference = self._reference(self._active_preview_match)
                except Exception:
                    reference = ""
            highlights = pane.active_highlights if pane is not None else []
            if window is not None:
                window.set_passage(reference, passage, highlights)

    def _add_output_screen_actions(self, menu: QMenu, role: str) -> None:
        """Populate one menu with all monitors plus a hide action."""
        current = self._output_screen(role)
        label = self._output_label(role)
        entries = output_screen_entries()
        if not entries:
            item = menu.addAction("No monitors detected")
            item.setEnabled(False)
        for entry in entries:
            action = menu.addAction(f"Send {label} to {entry['label']}")
            action.setCheckable(True)
            action.setChecked(current == entry["index"])
            action.triggered.connect(
                lambda _checked=False, r=role, i=entry["index"]:
                self._assign_output_screen(r, i))
        menu.addSeparator()
        hide = menu.addAction(f"Close / Hide {label} Screen")
        hide.setEnabled(current is not None)
        hide.triggered.connect(
            lambda *_a, r=role: self._hide_output(r, persist=True))

    def _rebuild_outputs_menu(self, menu: Optional[QMenu] = None) -> None:
        """Refresh the Outputs button menu from the current monitor list."""
        menu = menu if menu is not None else getattr(self, "outputs_menu", None)
        if menu is None:
            return
        menu.clear()
        layout_menu = menu.addMenu("Output Mode")
        for key, label in (("full", "Full Screen"), ("lower", "Lower Third")):
            action = layout_menu.addAction(label)
            action.setCheckable(True)
            action.setChecked(key == getattr(self, "_layout_mode", "full"))
            action.triggered.connect(
                lambda _checked=False, m=key: self._set_layout_mode(m))

        resolution_menu = menu.addMenu("Output Resolution")
        for preset in OUTPUT_RESOLUTION_PRESETS:
            label = ("Auto (Match Assigned Screen)" if preset == "auto"
                     else preset)
            action = resolution_menu.addAction(label)
            action.setCheckable(True)
            action.setChecked(
                preset == self.output_prefs.get(OUTPUT_RESOLUTION_KEY, "auto"))
            action.triggered.connect(
                lambda _checked=False, v=preset: self._set_output_resolution(v))
        resolution_menu.addSeparator()
        resolution_menu.addAction(
            "Custom Width x Height...",
            lambda: self._choose_output_resolution())

        manager = getattr(self, "ndi", None)
        ndi_action = menu.addAction("Enable NDI Output (LP-Ghana-Live)")
        ndi_action.setCheckable(True)
        ndi_action.setChecked(bool(manager is not None and manager.active))
        if manager is None or not manager.available:
            ndi_action.setEnabled(False)
            ndi_action.setToolTip(ndi_module.NDI_UNAVAILABLE_MESSAGE)
        ndi_action.triggered.connect(
            lambda checked=False: self._set_ndi_enabled(bool(checked)))

        lower_menu = menu.addMenu("Lower-Third Theme")
        for key, label in audience_module.lower_third_theme_choices():
            action = lower_menu.addAction(label)
            action.setCheckable(True)
            action.setChecked(
                key == self.output_prefs.get(LOWER_THIRD_THEME_KEY,
                                             audience_module.TRANSPARENT_KEY))
            action.triggered.connect(
                lambda _checked=False, k=key: self._set_lower_third_theme(k))

        clear = menu.addAction("Clear Text")
        clear.setCheckable(True)
        clear.setChecked(bool(getattr(self, "_clear_text", False)))
        clear.triggered.connect(
            lambda checked=False: self._set_clear_text(bool(checked)))
        lock = menu.addAction("Lock Live")
        lock.setCheckable(True)
        lock.setChecked(bool(getattr(self, "_live_locked", False)))
        lock.triggered.connect(
            lambda checked=False: self.lock_live_button.setChecked(bool(checked)))
        restore = menu.addAction("Restore Last")
        restore.setEnabled(bool(getattr(self, "_restore_last", None))
                           and not getattr(self, "_live_locked", False))
        restore.triggered.connect(lambda *_a: self._restore_last_live())

        menu.addSeparator()
        self._add_output_screen_actions(menu.addMenu("Send Live to..."), "live")
        self._add_output_screen_actions(
            menu.addMenu("Send Preview to..."), "preview")

    def _attach_output_context_menu(self, widget, role: str) -> None:
        """Allow right-click on a pane (and its children) to assign a screen."""
        if widget is None:
            return
        targets = [widget] + list(widget.findChildren(QWidget))
        for child in targets:
            if child in self._output_context_widgets:
                continue
            self._output_context_widgets.add(child)
            child.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            child.customContextMenuRequested.connect(
                lambda pos, r=role, w=child:
                self._show_output_context_menu(r, w, pos))

    def _show_output_context_menu(self, role: str, source: QWidget,
                                  position) -> None:
        menu = QMenu(source)
        self._add_output_screen_actions(menu, role)
        try:
            menu.exec(source.mapToGlobal(position))
        except Exception:
            menu.exec_()

    def _assign_output_screen(self, role: str, screen_index: object, *,
                              persist: bool = True, announce: bool = True) -> bool:
        """Show one borderless window on the requested connected monitor."""
        role = str(role or "").strip().casefold()
        if role not in OUTPUT_SCREEN_KEYS:
            return False
        screens = output_screen_entries()
        index = normalise_output_screen(screen_index, len(screens))
        if index is None:
            self.status_bar.setText(
                f"{self._output_label(role)} output: screen is not connected")
            return False
        self._set_output_screen(role, index)
        if persist:
            save_output_prefs({self._output_key(role): index})
            self.output_prefs = load_output_prefs()
        # Repaint before showing so the first frame already has theme + verse.
        self._refresh_direct_output_theme()
        self._sync_direct_outputs()
        window = self._output_window(role)
        if window is not None:
            window.show_on_screen(screens[index]["screen"])
        self._rebuild_outputs_menu()
        if announce:
            display = index + 1
            if role == "live":
                self._refresh_live_status()
                self.status_bar.setText(f"Audience Live sent to Display {display}")
            else:
                self.status_bar.setText(f"Stage Preview sent to Display {display}")
        return True

    def _hide_output(self, role: str, *, persist: bool = True) -> None:
        """Stop one direct output without touching the main Studio window."""
        role = str(role or "").strip().casefold()
        if role not in OUTPUT_SCREEN_KEYS:
            return
        window = self._output_window(role)
        if window is not None:
            window.hide()
        self._set_output_screen(role, None)
        if persist:
            save_output_prefs({self._output_key(role): None})
            self.output_prefs = load_output_prefs()
        self._rebuild_outputs_menu()
        self._refresh_live_status()
        self.status_bar.setText(
            f"{self._output_label(role)} screen hidden - Studio stays open")

    def _restore_saved_outputs(self) -> None:
        """Reopen saved screen assignments only if those monitors still exist."""
        restored = []
        missing = []
        entries = output_screen_entries()
        for role in OUTPUT_SCREEN_KEYS:
            saved = self.output_prefs.get(self._output_key(role))
            if saved is None:
                continue
            index = normalise_output_screen(saved, len(entries))
            if index is None:
                missing.append(f"{self._output_label(role)} Display {saved}")
                continue
            if self._assign_output_screen(role, index, persist=False,
                                          announce=False):
                restored.append(f"{self._output_label(role)}: Display {index + 1}")
        if restored:
            self._refresh_live_status()
            self.status_bar.setText("Restored local outputs - "
                                    + ", ".join(restored))
        elif missing:
            self.status_bar.setText(
                "Saved screen no longer connected - " + ", ".join(missing))

    # ------------------------------------------------------------------
    # Network output, layout mode and stage controls
    # ------------------------------------------------------------------
    def _ndi_output_size(self) -> Tuple[int, int]:
        """Resolve the single frame size shared by the window and NDI sender."""
        explicit = resolution_tuple(
            self.output_prefs.get(OUTPUT_RESOLUTION_KEY, "auto"))
        if explicit:
            return explicit
        window = getattr(self, "direct_live_window", None)
        if window is not None and getattr(window, "_output_size", None):
            return tuple(window._output_size)
        if window is not None and window.width() > 320 and window.height() > 240:
            return int(window.width()), int(window.height())
        return 1920, 1080

    def _restore_ndi_output(self) -> None:
        """Restart the sender only when it was enabled on the previous run."""
        if bool(self.output_prefs.get(NDI_ENABLED_KEY, False)):
            self._set_ndi_enabled(True, persist=False, announce=False)

    def _set_ndi_enabled(self, enabled: bool, *, persist: bool = True,
                         announce: bool = True) -> bool:
        """Start or cleanly destroy the NDI sender on the GUI thread."""
        wanted = bool(enabled)
        manager = getattr(self, "ndi", None)
        if wanted:
            if manager is None or not manager.available:
                message = ndi_module.NDI_UNAVAILABLE_MESSAGE
                self.status_bar.setText(message)
                self._refresh_live_status()
                return False
            width, height = self._ndi_output_size()
            if not manager.start(width, height, fps=2):
                self.status_bar.setText(manager.error or "NDI start failed")
                self._refresh_live_status()
                return False
            self._ndi_keepalive.start(500)
            self._schedule_ndi_frame()
        else:
            self._ndi_keepalive.stop()
            if manager is not None:
                manager.stop()
        if persist:
            self.output_prefs = save_output_prefs({NDI_ENABLED_KEY: wanted})
        else:
            self.output_prefs = dict(self.output_prefs)
            self.output_prefs[NDI_ENABLED_KEY] = wanted
        QTimer.singleShot(0, self._rebuild_outputs_menu)
        self._refresh_live_status()
        if announce:
            self.status_bar.setText(
                f"NDI output {'ON' if wanted else 'OFF'}: "
                f"{ndi_module.NDI_STREAM_NAME}")
        return True

    def _schedule_ndi_frame(self) -> None:
        """Coalesce state changes into one offscreen render per event loop tick."""
        if not getattr(self, "_ndi_pending", False):
            self._ndi_pending = True
            QTimer.singleShot(0, self._publish_ndi_frame)

    def _publish_ndi_frame(self) -> None:
        """Render the Live canvas once and hand an RGBA frame to the sender."""
        self._ndi_pending = False
        manager = getattr(self, "ndi", None)
        window = getattr(self, "direct_live_window", None)
        if manager is None or window is None or not manager.active:
            return
        width, height = self._ndi_output_size()
        if manager.resolution != (width, height):
            if not manager.start(width, height, fps=2):
                self.status_bar.setText(manager.error or "NDI resize failed")
                return
        try:
            frame = window.render_frame((width, height))
        except Exception as exc:
            self.status_bar.setText(f"NDI frame render failed: {exc}")
            return
        if not manager.send_image(frame):
            self.status_bar.setText(manager.error or "NDI frame send failed")

    def _send_ndi_keepalive(self) -> None:
        """Re-send the cached frame at 2 fps without re-rendering the canvas."""
        manager = getattr(self, "ndi", None)
        if manager is not None and manager.active:
            manager.send_cached()

    def _activate_layout_theme(self, selection: dict) -> bool:
        """Activate a built-in Lower Third theme through the normal worker."""
        if not selection:
            return False
        try:
            background = audience_module.ensure_background(
                selection, PROJECT_DIR, scrim=self._output_scrim())
            name = audience_module.install_theme(
                selection, background, PROJECT_DIR,
                theme_manager=self.theme_manager)
        except Exception as exc:
            self.status_bar.setText(f"Audience theme unavailable: {exc}")
            return False
        if (self.audience_theme_worker is not None
                and self.audience_theme_worker.isRunning()):
            return True
        worker = StudioActionWorker(
            "audience_theme", self.dispatcher.set_theme, name)
        worker.done.connect(self._on_action_done)
        self.audience_theme_worker = worker
        worker.start()
        return True

    def _refresh_layout(self) -> None:
        """Apply layout changes everywhere without losing the image pool."""
        self._refresh_stage_themes()
        self._refresh_direct_output_theme()
        self._sync_direct_outputs(live=True, preview=True)
        self._activate_layout_theme(self._active_audience_selection())
        QTimer.singleShot(0, self._rebuild_outputs_menu)

    def _set_layout_mode(self, mode) -> None:
        normal = normalise_layout_mode(mode)
        if normal == getattr(self, "_layout_mode", "full"):
            return
        self._layout_mode = normal
        self.output_prefs = save_output_prefs({LAYOUT_MODE_KEY: normal})
        self._refresh_layout()
        self.status_bar.setText(
            "Output Mode: Lower Third (built-in themes only)"
            if normal == "lower"
            else "Output Mode: Full Screen (custom pool restored)")

    def _set_lower_third_theme(self, key) -> None:
        normal = audience_module.normalise_lower_third_theme(key)
        if normal == self.output_prefs.get(LOWER_THIRD_THEME_KEY):
            return
        self.output_prefs = save_output_prefs({LOWER_THIRD_THEME_KEY: normal})
        if getattr(self, "_layout_mode", "full") == "lower":
            self._refresh_layout()
        QTimer.singleShot(0, self._rebuild_outputs_menu)
        self.status_bar.setText(
            f"Lower Third theme: {audience_module.lower_third_spec(normal)['label']}")

    def _set_output_resolution(self, value) -> None:
        """Apply an explicit WxH to the Live window and the NDI sender."""
        normal = normalise_output_resolution(value)
        self.output_prefs = save_output_prefs({OUTPUT_RESOLUTION_KEY: normal})
        window = getattr(self, "direct_live_window", None)
        if window is not None:
            window.set_output_resolution(normal)
            if normal != "auto" and self._live_screen is not None:
                entries = output_screen_entries()
                if self._live_screen < len(entries):
                    window.show_on_screen(entries[self._live_screen]["screen"])
        manager = getattr(self, "ndi", None)
        if manager is not None and manager.active:
            width, height = self._ndi_output_size()
            if manager.resolution != (width, height):
                if not manager.start(width, height, fps=2):
                    self.status_bar.setText(manager.error or "NDI resize failed")
                    return
                self._schedule_ndi_frame()
        QTimer.singleShot(0, self._rebuild_outputs_menu)
        self._refresh_live_status()
        self.status_bar.setText(
            f"Output resolution: {normal}" if normal != "auto"
            else "Output resolution: Auto (match assigned screen)")

    def _choose_output_resolution(self) -> None:
        current = self.output_prefs.get(OUTPUT_RESOLUTION_KEY, "auto")
        default = "" if current == "auto" else str(current)
        text, accepted = QInputDialog.getText(
            self, "Custom Output Resolution",
            "Width x Height (320x240 to 4096x2160):", text=default)
        if accepted and str(text or "").strip():
            self._set_output_resolution(text)

    # ------------------------------------------------------------------
    # Scripture typography (stage surfaces only, never operator chrome)
    # ------------------------------------------------------------------
    def _sync_typography_controls(self) -> None:
        for family, action in getattr(self, "_font_family_actions", {}).items():
            action.setChecked(family == getattr(self, "_font_family", ""))
        for style, action in getattr(self, "_font_style_actions", {}).items():
            action.setChecked(style == getattr(self, "_font_style", ""))
        for size, action in getattr(self, "_font_size_actions", {}).items():
            action.setChecked(str(size) == str(getattr(self, "_text_size", "")))

    def _apply_typography(self, *, persist: bool = False) -> None:
        """Push font family/style/size to every scripture surface on GUI thread."""
        family = normalise_font_family(
            getattr(self, "_font_family", DEFAULT_FONT_FAMILY))
        style = normalise_font_style(getattr(self, "_font_style", "bold"))
        size = normalise_text_size(getattr(self, "_text_size", "auto"))
        self._font_family, self._font_style, self._text_size = family, style, size
        if persist:
            self.output_prefs = save_output_prefs({
                FONT_FAMILY_KEY: family,
                FONT_STYLE_KEY: style,
                OUTPUT_TEXT_SIZE_KEY: size,
            })
        else:
            self.output_prefs = dict(getattr(self, "output_prefs", {}) or {})
            self.output_prefs[FONT_FAMILY_KEY] = family
            self.output_prefs[FONT_STYLE_KEY] = style
            self.output_prefs[OUTPUT_TEXT_SIZE_KEY] = size
        for attribute in ("live_display", "preview"):
            stage = getattr(self, attribute, None)
            if isinstance(stage, AudienceStageBrowser):
                stage.set_typography(family, style, size=size)
        for attribute in ("direct_live_window", "direct_preview_window"):
            window = getattr(self, attribute, None)
            if window is not None:
                window.browser.set_typography(family, style)
                window.set_text_size(size)
        self._update_text_size_controls()
        self._sync_typography_controls()
        self._schedule_ndi_frame()

    def _set_font_family(self, value) -> None:
        family = normalise_font_family(value)
        if family == getattr(self, "_font_family", ""):
            return
        self._font_family = family
        self._apply_typography(persist=True)
        self.status_bar.setText(f"Scripture font: {family}")

    def _set_font_style(self, value) -> None:
        style = normalise_font_style(value)
        if style == getattr(self, "_font_style", ""):
            return
        self._font_style = style
        self._apply_typography(persist=True)
        self.status_bar.setText(
            f"Scripture font style: {FONT_STYLE_LABELS[style]}")

    def _choose_font_size(self) -> None:
        current = getattr(self, "_text_size", "auto")
        text, accepted = QInputDialog.getText(
            self, "Scripture Font Size",
            "Auto or point size (20-96):", text=str(current))
        if accepted and str(text or "").strip():
            self._set_text_size(text)

    def _set_clear_text(self, clear: bool) -> None:
        """Hide verse text on audience outputs while Studio keeps it loaded."""
        wanted = bool(clear)
        if wanted == getattr(self, "_clear_text", False):
            return
        self._clear_text = wanted
        window = getattr(self, "direct_live_window", None)
        if window is not None:
            window.set_clear_text(wanted)
        button = getattr(self, "clear_text_button", None)
        if button is not None:
            button.setChecked(wanted)
        self._schedule_ndi_frame()
        self.status_bar.setText(
            "Audience text cleared" if wanted else "Audience text restored")

    def _update_text_size_controls(self) -> None:
        label = getattr(self, "text_size_label", None)
        if label is None:
            return
        size = getattr(self, "_text_size", "auto")
        label.setText("Text: Auto" if size == "auto" else f"Text: {size}pt")
        label.setToolTip("Click to return to Auto font sizing")

    def _set_text_size(self, value) -> None:
        normal = normalise_text_size(value)
        if normal == getattr(self, "_text_size", None):
            self._update_text_size_controls()
            return
        self._text_size = normal
        self._apply_typography(persist=True)
        self.status_bar.setText(
            "Scripture font size: Auto" if normal == "auto"
            else f"Scripture font size: {normal}pt")

    def _step_text_size(self, delta: int) -> None:
        current = getattr(self, "_text_size", "auto")
        base = 36 if current == "auto" else int(current)
        self._set_text_size(max(20, min(96, base + int(delta))))

    # ------------------------------------------------------------------
    # Top bar
    # ------------------------------------------------------------------
    def _output_status_suffix(self) -> str:
        """Describe active direct monitors in the compact top-right badge."""
        parts = []
        for role, index in (("LIVE", getattr(self, "_live_screen", None)),
                            ("PREVIEW", getattr(self, "_preview_screen", None))):
            if index is not None:
                parts.append(f"{role}: Display {int(index) + 1}")
        manager = getattr(self, "ndi", None)
        if manager is not None and manager.active:
            parts.append("NDI: ON")
        return " | ".join(parts)

    def _set_live_status(self, message: str) -> None:
        """Show the small live dot plus active local output assignments."""
        clean = str(message or "").lstrip("●").strip()
        self._live_status_message = clean
        suffix = self._output_status_suffix()
        if suffix:
            shown = f"{clean} | {suffix}" if clean else suffix
        else:
            shown = clean
        p = operator_palette()
        self.top_status.setText(
            f'<span style="color:{p["EMERALD"]};">●</span> '
            f'<span style="color:{p["TEXT_MUTED"]};">{html.escape(shown)}</span>')

    def _refresh_live_status(self) -> None:
        """Re-render the badge after an output assignment changes."""
        self._set_live_status(getattr(self, "_live_status_message", ""))

    def _build_top_bar(self) -> QWidget:
        bar = QFrame()
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        self.mode_tabs = QTabBar()
        self.mode_tabs.addTab("Scriptures")
        self.mode_tabs.addTab("Slides")
        self.mode_tabs.addTab("Songs")
        layout.addWidget(self.mode_tabs)

        self.top_status = QLabel()
        self.top_status.setObjectName("liveBadge")
        self._set_live_status("live output ready")
        layout.addStretch(1)
        layout.addWidget(self.top_status)

        outputs = QPushButton("Outputs")
        outputs.setObjectName("utilityButton")
        outputs_menu = QMenu(outputs)
        self.outputs_menu = outputs_menu
        outputs_menu.aboutToShow.connect(
            lambda: self._rebuild_outputs_menu(outputs_menu))
        self._rebuild_outputs_menu(outputs_menu)
        outputs.setMenu(outputs_menu)
        # Right-click the button as well as either stage pane for screen choice.
        self._attach_output_context_menu(outputs, "live")
        layout.addWidget(outputs)

        theme = QPushButton("Theme")
        theme.setObjectName("utilityButton")
        theme_menu = QMenu(theme)
        builtin = theme_menu.addMenu("Built-In Themes")
        for key, spec in audience_module.PRESETS.items():
            action = builtin.addAction(spec["label"])
            action.setCheckable(True)
            action.setChecked(
                key == audience_module.normalise_preset(
                    self.audience_prefs.get(AUDIENCE_THEME_KEY)))
            action.triggered.connect(
                lambda _checked=False, k=key: self._select_audience_preset(k))
        builtin.addSeparator()
        audience_action = builtin.addAction(
            "Audience / Second Screen Themes...")
        audience_action.triggered.connect(self.open_audience_theme_dialog)
        self.audience_theme_action = audience_action

        # Scripture typography is audience/stage-only; operator chrome keeps
        # its own Dark/Light stylesheet (moved to Settings).
        theme_menu.addSeparator()
        font_menu = theme_menu.addMenu("Font Family")
        for family in available_font_families():
            action = font_menu.addAction(family)
            action.setCheckable(True)
            action.setChecked(family == self._font_family)
            action.setToolTip(
                "Choose a font with Latin Extended-A support for ɛ and ɔ")
            action.triggered.connect(
                lambda _checked=False, f=family: self._set_font_family(f))
            self._font_family_actions[family] = action
        style_menu = theme_menu.addMenu("Font Style")
        for key, label in FONT_STYLE_LABELS.items():
            action = style_menu.addAction(label)
            action.setCheckable(True)
            action.setChecked(key == self._font_style)
            action.triggered.connect(
                lambda _checked=False, s=key: self._set_font_style(s))
            self._font_style_actions[key] = action
        size_menu = theme_menu.addMenu("Font Size")
        for key, label in (("auto", "Auto (fit verse)"),
                           ("minus", "- Decrease"),
                           ("plus", "+ Increase")):
            action = size_menu.addAction(label)
            action.setCheckable(key == "auto")
            action.setChecked(key == str(self._text_size))
            if key == "auto":
                action.triggered.connect(
                    lambda *_a: self._set_text_size("auto"))
            else:
                action.triggered.connect(
                    lambda *_a, d=(-4 if key == "minus" else 4):
                    self._step_text_size(d))
            self._font_size_actions[key] = action
        size_menu.addSeparator()
        size_menu.addAction("Custom Size...",
                            lambda *_a: self._choose_font_size())

        emphasis_menu = theme_menu.addMenu("Repetition Emphasis")
        emphasis = emphasis_menu.addAction("Enabled")
        emphasis.setCheckable(True)
        emphasis.setChecked(bool(self._emphasis_enabled))
        emphasis.triggered.connect(
            lambda checked=False: self._set_emphasis_enabled(bool(checked)))
        self.emphasis_enabled_action = emphasis
        clear_emphasis = emphasis_menu.addAction(
            "Clear Current Highlights", self._clear_highlights)
        clear_emphasis.setToolTip("Reset repeated-word highlighting now")
        theme.setMenu(theme_menu)
        self.theme_button = theme
        layout.addWidget(theme)

        # Manual-only audience background rotation. No QTimer is attached to
        # these controls: verse changes never move the image pool.
        previous_image = QPushButton("◀ BG")
        previous_image.setObjectName("utilityButton")
        previous_image.setToolTip(
            "Previous audience background (manual only, no auto-rotation)")
        previous_image.clicked.connect(
            lambda *_a: self._rotate_audience_image(-1))
        self.top_previous_image_button = previous_image
        layout.addWidget(previous_image)

        self.top_pool_index_label = QLabel("BG 0/0")
        self.top_pool_index_label.setObjectName("metaBadgeGold")
        self.top_pool_index_label.setToolTip(
            "Active audience background / images in pool")
        layout.addWidget(self.top_pool_index_label)

        next_image = QPushButton("BG ▶")
        next_image.setObjectName("utilityButton")
        next_image.setToolTip(
            "Next audience background (manual only, no auto-rotation)")
        next_image.clicked.connect(
            lambda *_a: self._rotate_audience_image(1))
        self.top_next_image_button = next_image
        layout.addWidget(next_image)

        studio = QPushButton("Studio")
        studio.setObjectName("utilityButton")
        studio_menu = QMenu(studio)
        self.studio_menu = studio_menu
        studio_menu.aboutToShow.connect(
            lambda: self._refresh_studio_menu(studio_menu))
        self._refresh_studio_menu(studio_menu)
        studio.setMenu(studio_menu)
        self.studio_button = studio
        layout.addWidget(studio)

        remote = QPushButton("Remote")
        remote.setObjectName("utilityButton")
        remote_menu = QMenu(remote)
        self.remote_menu = remote_menu
        remote_menu.aboutToShow.connect(
            lambda: self._refresh_remote_menu(remote_menu))
        self._refresh_remote_menu(remote_menu)
        remote.setMenu(remote_menu)
        self.remote_button = remote
        layout.addWidget(remote)

        settings = QPushButton("Settings")
        settings.setObjectName("utilityButton")
        settings_menu = QMenu(settings)
        self.settings_menu = settings_menu
        settings_menu.aboutToShow.connect(
            lambda: self._refresh_settings_menu(settings_menu))
        self._refresh_settings_menu(settings_menu)
        settings.setMenu(settings_menu)
        self.settings_button = settings
        layout.addWidget(settings)

        views = QPushButton("Views")
        views.setObjectName("utilityButton")
        views_menu = QMenu(views)
        for key, label in (
                ("live_transcript", "Live transcript"),
                ("queue", "Queue"),
                ("recent_detections", "Recent detections")):
            action = views_menu.addAction(label)
            action.setCheckable(True)
            action.setChecked(bool(self.view_prefs.get(key, False)))
            action.toggled.connect(
                lambda _checked, k=key: self._toggle_view_panel(k))
            self.view_actions[key] = action
        views.setMenu(views_menu)
        layout.addWidget(views)
        self._update_pool_controls()
        return bar

    def _select_mode(self, index: int) -> None:
        self.mode_tabs.setCurrentIndex(index)
        self.stack.setCurrentIndex(index)

    def _show_settings(self) -> None:
        QMessageBox.information(
            self, "Studio settings",
            f"Remote API: {self.config.host}\n"
            f"ASR endpoint: {ASR_ENDPOINT_READOUT}\n"
            f"ASR model: {self.config.model} / {self.config.device} / "
            f"{self.config.compute_type}\n"
            f"{VERSE_PUSH_NOTE}.")

    def _check_api(self) -> None:
        try:
            state = self.dispatcher.prepare()
            connected = bool(state.get("connected"))
            self._remote_status_text = (
                f"API {'connected' if connected else 'offline'} - "
                f"auth={state.get('auth_required')} "
                f"bibles={state.get('bibles_plugin')}")
        except Exception as exc:
            self._remote_status_text = f"API error: {exc}"
        self.status_bar.setText(self._remote_status_text)
        self._refresh_remote_menu()

    def _set_verse_push_enabled(self, enabled: bool) -> None:
        wanted = bool(enabled)
        if wanted == getattr(self, "_verse_push_enabled", True):
            return
        self._verse_push_enabled = wanted
        self.status_bar.setText(
            "LP Ghana Live push enabled" if wanted
            else "LP Ghana Live push paused - verses stage in Preview only")
        self._refresh_remote_menu()

    def _set_emphasis_enabled(self, enabled: bool) -> None:
        wanted = bool(enabled)
        if wanted == getattr(self, "_emphasis_enabled", True):
            return
        self._emphasis_enabled = wanted
        if not wanted:
            self._reset_emphasis()
        self._refresh_emphasis_controls()
        self.status_bar.setText(
            "Repetition emphasis enabled" if wanted
            else "Repetition emphasis disabled")

    def _refresh_emphasis_controls(self) -> None:
        action = getattr(self, "emphasis_enabled_action", None)
        if action is not None:
            action.setChecked(bool(getattr(self, "_emphasis_enabled", True)))

    def _save_all_settings(self) -> None:
        save_view_prefs(dict(getattr(self, "view_prefs", {}) or {}))
        save_operator_theme(getattr(self, "operator_theme", "dark"))
        save_audience_prefs(dict(getattr(self, "audience_prefs", {}) or {}))
        self.output_prefs = save_output_prefs({
            NDI_ENABLED_KEY: bool(self.output_prefs.get(NDI_ENABLED_KEY)),
            LAYOUT_MODE_KEY: getattr(self, "_layout_mode", "full"),
            LOWER_THIRD_THEME_KEY: self.output_prefs.get(
                LOWER_THIRD_THEME_KEY, audience_module.TRANSPARENT_KEY),
            OUTPUT_RESOLUTION_KEY: self.output_prefs.get(
                OUTPUT_RESOLUTION_KEY, "auto"),
            OUTPUT_TEXT_SIZE_KEY: getattr(self, "_text_size", "auto"),
            FONT_FAMILY_KEY: getattr(self, "_font_family", DEFAULT_FONT_FAMILY),
            FONT_STYLE_KEY: getattr(self, "_font_style", "bold"),
        })
        self.status_bar.setText(
            "Settings saved to studio_view_prefs.json")

    def _reset_settings(self) -> None:
        answer = QMessageBox.question(
            self, "Reset Studio settings",
            "Reset Views, Operator Mode, Output Mode, resolution, NDI and "
            "typography to defaults? The audience image pool is kept.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.view_prefs = dict(DEFAULT_VIEW_PREFS)
        save_view_prefs(self.view_prefs)
        self._apply_view_panels()
        for key, action in self.view_actions.items():
            action.setChecked(bool(self.view_prefs.get(key, False)))
        self.set_operator_theme("dark")
        for role in OUTPUT_SCREEN_KEYS:
            if self._output_screen(role) is not None:
                self._hide_output(role, persist=False)
        self._layout_mode = "full"
        self._clear_text = False
        self._font_family = DEFAULT_FONT_FAMILY
        self._font_style = "bold"
        self._text_size = "auto"
        self.output_prefs = save_output_prefs({
            NDI_ENABLED_KEY: False,
            LAYOUT_MODE_KEY: "full",
            LOWER_THIRD_THEME_KEY: audience_module.TRANSPARENT_KEY,
            OUTPUT_RESOLUTION_KEY: "auto",
            OUTPUT_TEXT_SIZE_KEY: "auto",
            FONT_FAMILY_KEY: DEFAULT_FONT_FAMILY,
            FONT_STYLE_KEY: "bold",
            DIRECT_LIVE_SCREEN_KEY: None,
            DIRECT_PREVIEW_SCREEN_KEY: None,
        })
        if getattr(self, "clear_text_button", None) is not None:
            self.clear_text_button.setChecked(False)
        self._apply_typography(persist=False)
        self._refresh_direct_output_theme()
        self._sync_direct_outputs()
        self._rebuild_outputs_menu()
        self.status_bar.setText("Studio settings reset to defaults")

    def _refresh_studio_menu(self, menu: Optional[QMenu] = None) -> None:
        menu = menu if menu is not None else getattr(self, "studio_menu", None)
        if menu is None:
            return
        menu.clear()
        menu.addAction("Open Scripture Workspace",
                       lambda: self._select_mode(0))
        menu.addAction("Show Embedded LP Ghana",
                       lambda: self._show_embedded_lp_ghana())
        menu.addSeparator()
        english = menu.addAction("Start / Stop English Listener")
        english.setCheckable(True)
        english.setChecked(bool(getattr(self, "listen_button", None)
                                and self.listen_button.isChecked()))
        english.triggered.connect(
            lambda checked=False: self.listen_button.setChecked(bool(checked)))
        akan = menu.addAction("Start / Stop Akan Listener")
        akan.setCheckable(True)
        akan.setChecked(bool(getattr(self, "akan_button", None)
                             and self.akan_button.isChecked()))
        akan.triggered.connect(
            lambda checked=False: self.akan_button.setChecked(bool(checked)))
        menu.addSeparator()
        footer = (
            "Preview: Locked to Full Screen",
            "Live Display: Synced with Output Mode",
            f"Output Mode: {'Lower Third' if getattr(self, '_layout_mode', 'full') == 'lower' else 'Full Screen'}",
            f"Lock Live: {'ON' if getattr(self, '_live_locked', False) else 'OFF'}",
            f"Restore Last: {'available' if getattr(self, '_restore_last', None) else 'empty'}",
        )
        for text in footer:
            action = menu.addAction(text)
            action.setEnabled(False)

    def _refresh_remote_menu(self, menu: Optional[QMenu] = None) -> None:
        menu = menu if menu is not None else getattr(self, "remote_menu", None)
        if menu is None:
            return
        menu.clear()
        readout = menu.addAction(
            getattr(self, "_remote_status_text", REMOTE_OFFLINE_READOUT))
        readout.setEnabled(False)
        menu.addAction("Refresh / Check Status", self._check_api)
        note = menu.addAction(VERSE_PUSH_NOTE)
        note.setEnabled(False)
        push = menu.addAction("Send detected/presented verses to LP Ghana Live")
        push.setCheckable(True)
        push.setChecked(bool(getattr(self, "_verse_push_enabled", True)))
        push.triggered.connect(
            lambda checked=False: self._set_verse_push_enabled(bool(checked)))
        menu.addSeparator()
        menu.addAction("Open Embedded LP Ghana",
                       lambda: self._show_embedded_lp_ghana())

    def _refresh_settings_menu(self, menu: Optional[QMenu] = None) -> None:
        menu = menu if menu is not None else getattr(self, "settings_menu", None)
        if menu is None:
            return
        menu.clear()
        endpoint = menu.addAction(ASR_ENDPOINT_READOUT)
        endpoint.setEnabled(False)
        note = menu.addAction(VERSE_PUSH_NOTE)
        note.setEnabled(False)
        mode_menu = menu.addMenu("Operator Mode")
        for key in ("dark", "light"):
            label = f"Operator Mode: {key.title()}"
            action = mode_menu.addAction(label)
            action.setCheckable(True)
            action.setChecked(key == getattr(self, "operator_theme", "dark"))
            action.triggered.connect(
                lambda _checked=False, m=key: self.set_operator_theme(m))
            self.theme_actions[key] = action
        storage = menu.addMenu("Reset / Save Settings")
        storage.addAction("Save Settings", self._save_all_settings)
        storage.addAction("Reset Settings...", self._reset_settings)
        menu.addSeparator()
        menu.addAction("Settings Details...", self._show_settings)

    # ------------------------------------------------------------------
    # Views menu: show/hide optional panels without touching their state
    # ------------------------------------------------------------------
    def _toggle_view_panel(self, key: str) -> None:
        action = self.view_actions.get(key)
        if action is None:
            return
        self.view_prefs[key] = bool(action.isChecked())
        save_view_prefs(self.view_prefs)
        self._apply_view_panels()

    def _apply_view_panels(self) -> None:
        """Apply visibility and let the main stages fill freed vertical space.

        Widgets are only hidden, never removed or rebuilt, so active listeners,
        queue contents and detection rows all survive a toggle.
        """
        transcript_on = bool(self.view_prefs.get("live_transcript", True))
        queue_on = bool(self.view_prefs.get("queue", False))
        detections_on = bool(self.view_prefs.get("recent_detections", False))
        panels = (
            (getattr(self, "_transcript_panel", None), transcript_on),
            (getattr(self, "_queue_panel", None), queue_on),
            # This toggle now affects ONLY the Recent detections history card.
            (getattr(self, "_detections_panel", None), detections_on),
        )
        for panel, visible in panels:
            if panel is not None:
                panel.setVisible(visible)
        # Spoken Scripture lives directly under Preview and is never hidden
        # by the Views menu.
        spoken = getattr(self, "_spoken_panel", None)
        if spoken is not None:
            spoken.setVisible(True)

        center = getattr(self, "_center_layout", None)
        if center is not None and getattr(self, "_live_panel", None) is not None:
            center.setStretchFactor(
                self._live_panel, 4 + (0 if transcript_on else 3)
                + (0 if queue_on else 2))
        right = getattr(self, "_right_layout", None)
        if right is not None and getattr(self, "_preview_panel", None) is not None:
            right.setStretchFactor(
                self._preview_panel, 4 + (0 if detections_on else 3))

    # ------------------------------------------------------------------
    # Pages
    # ------------------------------------------------------------------
    @staticmethod
    def _vcolumn() -> Tuple[QWidget, QVBoxLayout]:
        """Tight column: shade contrast, not gaps, separates the cards."""
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(3)
        return widget, layout

    def _build_scriptures_page(self) -> QWidget:
        """Three-column workspace: browser | live + controls | preview + AI.

        Every pane keeps its original builder and signal wiring; only the
        arrangement and spacing changed. Columns: left Bible browser (fixed),
        center Live display / transcript / queue, right Preview / recent
        detections / spoken Scripture.
        """
        page = QWidget()
        root = QHBoxLayout(page)
        root.setContentsMargins(4, 4, 4, 4)
        root.setSpacing(3)

        # Left: portrait Bible browser, full content height.
        browser = self._build_browser_pane()
        browser.setMinimumWidth(290)
        browser.setMaximumWidth(360)
        root.addWidget(browser, 0)

        # Center: the live stage, then the listener and its queue.
        center, center_layout = self._vcolumn()
        self._live_panel = self._build_live_display_pane()
        self._transcript_panel = self._build_transcript_pane()
        self._queue_panel = self._build_queue_pane()
        center_layout.addWidget(self._live_panel, 4)
        center_layout.addWidget(self._transcript_panel, 3)
        center_layout.addWidget(self._queue_panel, 2)
        self._center_layout = center_layout
        root.addWidget(center, 1)

        # Right: Preview, its always-visible Spoken Scripture strip, then the
        # optional Recent detections history card.
        right, right_layout = self._vcolumn()
        self._preview_panel = self._build_main_output_pane()
        self._spoken_panel = self._build_unquoted_pane()
        self._detections_panel = self._build_detections_pane()
        right_layout.addWidget(self._preview_panel, 4)
        right_layout.addWidget(self._spoken_panel, 2)
        right_layout.addWidget(self._detections_panel, 3)
        self._right_layout = right_layout
        root.addWidget(right, 1)

        # Right-click anywhere on either stage pane to assign a local monitor.
        self._attach_output_context_menu(self._live_panel, "live")
        self._attach_output_context_menu(self._preview_panel, "preview")

        self._apply_view_panels()
        return page

    def _group(self, title: str) -> Tuple[QGroupBox, QVBoxLayout]:
        group = QGroupBox(title)
        layout = QVBoxLayout(group)
        layout.setContentsMargins(4, 6, 4, 4)
        layout.setSpacing(3)
        return group, layout

    def _build_transcript_pane(self):
        group, layout = self._group("Live transcript")
        self.transcript = QPlainTextEdit()
        self.transcript.setReadOnly(True)
        self.transcript.setPlaceholderText("Speech-to-text output appears here...")
        layout.addWidget(self.transcript, 1)
        row = QHBoxLayout()
        self.listen_button = QPushButton("Start English listener")
        self.listen_button.setCheckable(True)
        self.listen_button.toggled.connect(self._toggle_listening)
        self.listen_status = QLabel("idle")
        self.listen_status.setObjectName("pill")
        self.akan_bridge_button = QPushButton("Start Akan listener")
        self.akan_bridge_button.setCheckable(True)
        self.akan_bridge_button.toggled.connect(self._toggle_akan_bridge)
        row.addWidget(self.listen_button)
        row.addWidget(self.akan_bridge_button)
        row.addWidget(self.listen_status, 1)
        layout.addLayout(row)
        return group

    # ---- Checkable button state helpers ---------------------------------
    def _set_listen_button(self, checked: bool, text: str = "") -> None:
        button = getattr(self, "listen_button", None)
        if button is None:
            return
        button.blockSignals(True)
        button.setChecked(checked)
        if text:
            button.setText(text)
        button.blockSignals(False)

    def _set_akan_button(self, checked: bool, text: str = "") -> None:
        button = getattr(self, "akan_bridge_button", None)
        if button is None:
            return
        button.blockSignals(True)
        button.setChecked(checked)
        if text:
            button.setText(text)
        button.blockSignals(False)

    def _idle_status(self) -> str:
        """Status to restore when the English listener thread finishes."""
        return ("offline Akan listener running" if self.akan_bridge is not None
                else "idle")

    def _toggle_akan_bridge(self, checked: bool) -> None:
        if checked:
            # Only one listener may own the microphone / GPU at a time.
            self.stop_listening(reason="Akan listener started")
            self._set_listen_button(False, "Start English listener")
            self.start_akan_bridge()
        else:
            self.stop_akan_bridge()

    def _build_detections_pane(self):
        group, layout = self._group("Recent detections")
        self.detection_list = QListWidget()
        self.detection_list.setAlternatingRowColors(True)
        self.detection_list.setSelectionMode(QAbstractItemView.SingleSelection)
        self.detection_list.itemSelectionChanged.connect(self._stage_selected_detection)
        layout.addWidget(self.detection_list, 1)
        row = QHBoxLayout()
        add = QPushButton("+ Add to queue")
        add.clicked.connect(self._queue_selected_detection)
        present = QPushButton("Present")
        present.clicked.connect(self._present_selected_detection)
        row.addWidget(add); row.addWidget(present)
        layout.addLayout(row)
        return group

    def _build_live_display_pane(self):
        group, layout = self._group("Live display")
        group.setTitle("")  # heading and safety controls share one compact row
        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(4)
        heading = QLabel("Live display")
        heading.setObjectName("panelHeading")
        header.addWidget(heading)
        header.addStretch(1)
        pill = QFrame()
        pill.setObjectName("translationPill")
        pill_layout = QHBoxLayout(pill)
        pill_layout.setContentsMargins(0, 0, 0, 0)
        pill_layout.setSpacing(0)
        self.translation_en_button = QPushButton("EN")
        self.translation_en_button.setObjectName("translationEnButton")
        self.translation_en_button.setCheckable(True)
        self.translation_en_button.setToolTip(
            "Show this verse in English (same book, chapter and verse)")
        self.translation_en_button.clicked.connect(
            lambda *_a: self._switch_translation("en", source="manual"))
        self.translation_twi_button = QPushButton("TWI")
        self.translation_twi_button.setObjectName("translationTwiButton")
        self.translation_twi_button.setCheckable(True)
        self.translation_twi_button.setToolTip(
            "Show this verse in Akan Twi (same book, chapter and verse)")
        self.translation_twi_button.clicked.connect(
            lambda *_a: self._switch_translation("ak", source="manual"))
        pill_layout.addWidget(self.translation_en_button)
        pill_layout.addWidget(self.translation_twi_button)
        header.addWidget(pill)

        self.clear_text_button = QPushButton("Clear Text")
        self.clear_text_button.setObjectName("clearTextButton")
        self.clear_text_button.setCheckable(True)
        self.clear_text_button.setToolTip(
            "Hide verse text on audience output and NDI; Studio keeps it loaded")
        self.clear_text_button.clicked.connect(
            lambda *_a: self._set_clear_text(not bool(self._clear_text)))
        header.addWidget(self.clear_text_button)

        self.text_size_minus = QPushButton("-")
        self.text_size_minus.setObjectName("utilityButton")
        self.text_size_minus.setToolTip("Decrease audience text size")
        self.text_size_minus.clicked.connect(
            lambda *_a: self._step_text_size(-4))
        header.addWidget(self.text_size_minus)
        self.text_size_label = QPushButton("Text: Auto")
        self.text_size_label.setObjectName("utilityButton")
        self.text_size_label.setToolTip("Click to return to Auto font sizing")
        self.text_size_label.clicked.connect(
            lambda *_a: self._set_text_size("auto"))
        header.addWidget(self.text_size_label)
        self.text_size_plus = QPushButton("+")
        self.text_size_plus.setObjectName("utilityButton")
        self.text_size_plus.setToolTip("Increase audience text size")
        self.text_size_plus.clicked.connect(
            lambda *_a: self._step_text_size(4))
        header.addWidget(self.text_size_plus)
        self._update_text_size_controls()

        self.restore_last_button = QPushButton("Restore Last")
        self.restore_last_button.setObjectName("restoreLastButton")
        self.restore_last_button.setToolTip(
            "Restore the previous Live verse (available while unlocked)")
        self.restore_last_button.clicked.connect(self._restore_last_live)
        self.lock_live_button = QPushButton("Lock Live")
        self.lock_live_button.setObjectName("lockLiveButton")
        self.lock_live_button.setCheckable(True)
        self.lock_live_button.setToolTip(
            "Freeze Live output; Preview and browsing stay available")
        self.lock_live_button.toggled.connect(self._toggle_live_lock)
        header.addWidget(self.restore_last_button)
        header.addWidget(self.lock_live_button)
        layout.addLayout(header)

        self.live_display = AudienceStageBrowser()
        self.live_display.setObjectName("stageCanvas")
        self.live_display.setPlaceholderText("Verses staged or going live...")
        self.live_display.setFont(QFont("Segoe UI", 16))
        self.live_display.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        layout.addWidget(self.live_display, 1)
        return group

    def _build_main_output_pane(self):
        """Large Preview stage with compact metadata in its own title row."""
        group, layout = self._group("Preview")
        group.setObjectName("previewCard")
        group.setTitle("")  # title row below keeps badges on the same line

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(4)
        heading = QLabel("Preview")
        heading.setObjectName("panelHeading")
        header.addWidget(heading)
        header.addStretch(1)
        self.output_badge = QLabel("PREVIEW - LP Ghana")
        self.output_badge.setObjectName("metaBadge")
        self.output_reference = QLabel("No verse in Preview")
        self.output_reference.setObjectName("metaBadgeGold")
        header.addWidget(self.output_badge)
        header.addWidget(self.output_reference)
        clear = QPushButton("Clear highlight")
        clear.setObjectName("clearHighlightButton")
        clear.setToolTip("Remove repetition emphasis from the displayed verse")
        clear.clicked.connect(self._clear_highlights)
        header.addWidget(clear)
        self.clear_highlight_button = clear
        layout.addLayout(header)

        self.output_text = AudienceStageBrowser()
        self.output_text.setObjectName("stageCanvas")
        self.output_text.setPlaceholderText(
            "Selected verse appears here before it goes live...")
        self.output_text.setFont(QFont("Segoe UI", 16))
        self.output_text.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        layout.addWidget(self.output_text, 1)
        # The separate Preview pane was removed; keep one shared widget so
        # existing callers and tests using ``window.preview`` still work.
        self.preview = self.output_text
        row = QHBoxLayout()
        previous = QPushButton("◀ Previous")
        previous.clicked.connect(lambda: self._change_slide(-1))
        nxt = QPushButton("Next ▶")
        nxt.clicked.connect(lambda: self._change_slide(1))
        push = QPushButton("Push live")
        push.setObjectName("primaryButton")
        push.clicked.connect(self._push_current_live)
        row.addWidget(previous); row.addWidget(nxt); row.addWidget(push)
        layout.addLayout(row)
        return group

    def _build_browser_pane(self):
        """Narrow portrait browser: controls stacked vertically on the left."""
        group, layout = self._group("Scripture browser & search")
        controls = QVBoxLayout()
        controls.setSpacing(3)
        self.translation_combo = QComboBox()
        for key, label in verse_lookup.TRANSLATIONS:
            self.translation_combo.addItem(label, key)
        self.translation_combo.currentIndexChanged.connect(self._populate_chapter)
        self.book_combo = QComboBox()
        self.book_combo.currentIndexChanged.connect(self._populate_chapter)
        self.chapter_spin = QSpinBox()
        self.chapter_spin.setRange(1, 150)
        self.chapter_spin.valueChanged.connect(self._populate_chapter)
        for caption, widget in (
                ("Translation:", self.translation_combo),
                ("Book:", self.book_combo),
                ("Chapter:", self.chapter_spin)):
            control_row = QHBoxLayout()
            label = QLabel(caption)
            label.setMinimumWidth(72)
            control_row.addWidget(label)
            control_row.addWidget(widget, 1)
            controls.addLayout(control_row)
        layout.addLayout(controls)

        self.search_box = QLineEdit()
        self.search_box.setPlaceholderText("Search book, chapter or verse text...")
        self.search_box.textChanged.connect(self._populate_chapter)
        # Manual interaction wins over listener-driven live search updates.
        self.search_box.textEdited.connect(self._on_manual_search_edited)
        self.search_box.installEventFilter(self)
        layout.addWidget(self.search_box)

        self.verse_list = QListWidget()
        self.verse_list.setAlternatingRowColors(True)
        self.verse_list.itemSelectionChanged.connect(self._stage_selected_verse)
        self.verse_list.itemDoubleClicked.connect(lambda _item: self._present_selected_verse())
        layout.addWidget(self.verse_list, 1)

        actions = QHBoxLayout()
        preview = QPushButton("Preview")
        preview.clicked.connect(self._stage_selected_verse)
        queue = QPushButton("+ Queue")
        queue.clicked.connect(self._queue_selected_verse)
        present = QPushButton("Present")
        present.clicked.connect(self._present_selected_verse)
        actions.addWidget(preview); actions.addWidget(queue); actions.addWidget(present)
        layout.addLayout(actions)
        return group

    def _build_queue_pane(self):
        group, layout = self._group("Queue")
        self.queue_list = QListWidget()
        self.queue_list.setAlternatingRowColors(True)
        layout.addWidget(self.queue_list, 1)
        row = QHBoxLayout()
        clear = QPushButton("Clear queue")
        clear.clicked.connect(self._clear_queue)
        row.addWidget(clear)
        layout.addLayout(row)
        return group

    def _build_unquoted_pane(self) -> QWidget:
        """Single flat Spoken Scripture card, always under Preview.

        Detected verses are listed by reference only; their full passage is
        stored on the entry so Stage in Preview / Push to Live still work.
        They are staged only, never auto-live. All action bindings stay
        exactly as they were.
        """
        group, layout = self._group("Spoken Scripture detected")
        self.unquoted_list = QListWidget()
        self.unquoted_list.setAlternatingRowColors(True)
        self.unquoted_list.setFont(QFont("Segoe UI", 11))
        self.unquoted_list.setSelectionMode(QAbstractItemView.SingleSelection)
        self.unquoted_list.itemSelectionChanged.connect(
            self._stage_selected_unquoted)
        layout.addWidget(self.unquoted_list, 1)
        actions = QHBoxLayout()
        stage = QPushButton("Stage in Preview")
        stage.clicked.connect(self._stage_unquoted_preview)
        push = QPushButton("Push to live")
        push.setObjectName("primaryButton")
        push.clicked.connect(self._push_unquoted_live)
        clear = QPushButton("Clear list")
        clear.clicked.connect(self._clear_unquoted)
        actions.addWidget(stage); actions.addWidget(push); actions.addWidget(clear)
        layout.addLayout(actions)

        # Hidden compatibility widgets - no visible "Full Bible verse not
        # live" section, but callers can still inspect the staged passage.
        compat = QWidget()
        compat.setVisible(False)
        compat_layout = QVBoxLayout(compat)
        compat_layout.addWidget(self.unquoted_reference)
        compat_layout.addWidget(self.unquoted_display)
        layout.addWidget(compat)
        return group

    def _build_slides_page(self) -> QWidget:
        """Slide decks workspace plus the embedded LP Ghana manager tab."""
        page = QWidget()
        page.setObjectName("operatorSlidesPage")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(6, 4, 6, 4)
        layout.setSpacing(4)
        self.slides_hint = QLabel(
            "Build local slide decks here. Stage in Preview or Push Live uses "
            "the same audience theme, output mode and NDI stream as Scripture. "
            "LP Ghana / OpenLP stays available on its own tab.")
        self.slides_hint.setObjectName("lpGhanaHint")
        layout.addWidget(self.slides_hint)

        self.slide_tabs = QTabWidget()
        self.slide_tabs.setObjectName("slideWorkspaceTabs")
        layout.addWidget(self.slide_tabs, 1)

        workspace = QWidget()
        workspace.setObjectName("slideDeckWorkspace")
        self.slide_workspace = workspace
        columns = QHBoxLayout(workspace)
        columns.setContentsMargins(4, 4, 4, 4)
        columns.setSpacing(6)

        # Decks / Sets column -------------------------------------------------
        deck_box = QGroupBox("Decks / Sets")
        deck_layout = QVBoxLayout(deck_box)
        deck_actions = QHBoxLayout()
        self.new_deck_button = QPushButton("New")
        self.rename_deck_button = QPushButton("Rename")
        self.duplicate_deck_button = QPushButton("Copy")
        self.delete_deck_button = QPushButton("Delete")
        for button in (self.new_deck_button, self.rename_deck_button,
                       self.duplicate_deck_button, self.delete_deck_button):
            button.setObjectName("utilityButton")
            deck_actions.addWidget(button)
        deck_layout.addLayout(deck_actions)
        self.deck_list = QListWidget()
        self.deck_list.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection)
        deck_layout.addWidget(self.deck_list, 1)
        self.loop_slides_check = QCheckBox("Loop Slides (wrap navigation)")
        self.loop_slides_check.setToolTip(
            "Wraps Previous/Next at the deck edges. It never auto-advances "
            "and never changes a staged or live slide by itself.")
        deck_layout.addWidget(self.loop_slides_check)
        columns.addWidget(deck_box, 1)

        # Slide list column ---------------------------------------------------
        slide_box = QGroupBox("Slides in Deck")
        slide_layout = QVBoxLayout(slide_box)
        slide_actions = QHBoxLayout()
        self.add_slide_button = QPushButton("Add")
        self.delete_slide_button = QPushButton("Delete")
        self.move_slide_up_button = QPushButton("Up")
        self.move_slide_down_button = QPushButton("Down")
        for button in (self.add_slide_button, self.delete_slide_button,
                       self.move_slide_up_button, self.move_slide_down_button):
            button.setObjectName("utilityButton")
            slide_actions.addWidget(button)
        slide_layout.addLayout(slide_actions)
        self.slide_list = QListWidget()
        self.slide_list.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection)
        slide_layout.addWidget(self.slide_list, 1)
        navigation = QHBoxLayout()
        self.previous_slide_button = QPushButton("Previous")
        self.next_slide_button = QPushButton("Next")
        navigation.addWidget(self.previous_slide_button)
        navigation.addWidget(self.next_slide_button)
        slide_layout.addLayout(navigation)
        columns.addWidget(slide_box, 1)

        # Editor column -------------------------------------------------------
        editor_box = QGroupBox("Slide Editor")
        editor_layout = QVBoxLayout(editor_box)
        template_row = QHBoxLayout()
        self.slide_template_combo = QComboBox()
        for key, label in slides_data.template_choices():
            self.slide_template_combo.addItem(label, key)
        self.apply_template_button = QPushButton("Apply Template")
        self.split_slides_button = QPushButton("Split into Slides")
        for button in (self.apply_template_button, self.split_slides_button):
            button.setObjectName("utilityButton")
        template_row.addWidget(self.slide_template_combo, 1)
        template_row.addWidget(self.apply_template_button)
        template_row.addWidget(self.split_slides_button)
        editor_layout.addLayout(template_row)
        editor_layout.addWidget(QLabel("Title / Heading"))
        self.slide_title_edit = QLineEdit()
        editor_layout.addWidget(self.slide_title_edit)
        editor_layout.addWidget(QLabel("Body Text"))
        self.slide_body_edit = QPlainTextEdit()
        editor_layout.addWidget(self.slide_body_edit, 1)
        editor_layout.addWidget(QLabel("Footer / Note"))
        self.slide_footer_edit = QLineEdit()
        editor_layout.addWidget(self.slide_footer_edit)
        output_row = QHBoxLayout()
        self.stage_slide_button = QPushButton("Stage in Preview")
        self.push_slide_button = QPushButton("Push Live")
        self.push_slide_button.setObjectName("pushButton")
        output_row.addWidget(self.stage_slide_button)
        output_row.addWidget(self.push_slide_button)
        editor_layout.addLayout(output_row)
        self.slide_status = QLabel("No deck selected")
        self.slide_status.setObjectName("lpGhanaHint")
        editor_layout.addWidget(self.slide_status)
        columns.addWidget(editor_box, 2)

        # Embedded OpenLP host is a sibling of every operator control, so no
        # cockpit stylesheet can ever cascade onto its projection widget tree.
        embed_tab = QWidget()
        self.lp_embed_tab = embed_tab
        embed_layout = QVBoxLayout(embed_tab)
        embed_note = QLabel(
            "LP Ghana / OpenLP is embedded here. AI verses detected on the "
            "Scriptures page still go straight to its Live controller.")
        embed_note.setObjectName("lpGhanaHint")
        embed_layout.addWidget(embed_note)
        self.lp_host = QWidget()
        self.lp_host.setObjectName("lpGhanaEmbedHost")
        self.lp_host.setLayout(QVBoxLayout())
        embed_layout.addWidget(self.lp_host, 1)

        self.slide_tabs.addTab(workspace, "Slide Decks")
        self.slide_tabs.addTab(embed_tab, "LP Ghana / OpenLP")

        self.deck_list.currentRowChanged.connect(self._on_deck_selected)
        self.slide_list.currentRowChanged.connect(self._on_slide_selected)
        self.new_deck_button.clicked.connect(
            lambda *_a: self._new_deck())
        self.rename_deck_button.clicked.connect(
            lambda *_a: self._rename_deck())
        self.duplicate_deck_button.clicked.connect(
            lambda *_a: self._duplicate_deck())
        self.delete_deck_button.clicked.connect(
            lambda *_a: self._delete_deck())
        self.loop_slides_check.toggled.connect(self._on_loop_toggled)
        self.add_slide_button.clicked.connect(
            lambda *_a: self._add_slide())
        self.delete_slide_button.clicked.connect(
            lambda *_a: self._delete_slide())
        self.move_slide_up_button.clicked.connect(
            lambda *_a: self._move_slide(-1))
        self.move_slide_down_button.clicked.connect(
            lambda *_a: self._move_slide(1))
        self.previous_slide_button.clicked.connect(
            lambda *_a: self._step_slide(-1))
        self.next_slide_button.clicked.connect(
            lambda *_a: self._step_slide(1))
        self.apply_template_button.clicked.connect(
            lambda *_a: self._apply_slide_template())
        self.split_slides_button.clicked.connect(
            lambda *_a: self._split_slide_text())
        self.slide_title_edit.textChanged.connect(
            lambda *_a: self._on_slide_edited())
        self.slide_body_edit.textChanged.connect(
            lambda *_a: self._on_slide_edited())
        self.slide_footer_edit.textChanged.connect(
            lambda *_a: self._on_slide_edited())
        self.stage_slide_button.clicked.connect(
            lambda *_a: self._stage_slide())
        self.push_slide_button.clicked.connect(
            lambda *_a: self._push_slide_live())

        self._refresh_slides_ui()
        return page

    def _show_embedded_lp_ghana(self) -> None:
        """Open the Slides tab that actually hosts the embedded OpenLP window."""
        self._select_mode(1)
        tabs = getattr(self, "slide_tabs", None)
        host = getattr(self, "lp_embed_tab", None)
        if tabs is not None and host is not None:
            index = tabs.indexOf(host)
            if index >= 0:
                tabs.setCurrentIndex(index)

    # ------------------------------------------------------------------
    # Local slide decks: all edits happen on this GUI thread
    # ------------------------------------------------------------------
    def _persist_slides(self) -> bool:
        written = slides_data.save_decks(self.slides_decks, self._slides_file)
        if written is None:
            self.status_bar.setText("Slide decks could not be saved")
            return False
        return True

    def _set_slide_status(self, message: str) -> None:
        label = getattr(self, "slide_status", None)
        if label is not None:
            label.setText(str(message))

    def _current_deck(self) -> Optional[dict]:
        if not self.slides_decks:
            return None
        index = max(0, min(int(self._active_deck_index),
                           len(self.slides_decks) - 1))
        return self.slides_decks[index]

    def _current_slide(self):
        """Return ``(slide, index)`` for the selected slide, or ``None``."""
        deck = self._current_deck()
        if deck is None:
            return None
        slides = deck.get("slides") or []
        if not slides:
            return None
        row = self.slide_list.currentRow() if hasattr(self, "slide_list") else 0
        if not (0 <= row < len(slides)):
            row = 0
        return slides[row], row

    def _slide_list_label(self, slide: dict, index: int) -> str:
        clean = slides_data.normalise_slide(slide)
        title = clean["title"]
        if not title:
            first = clean["body"].split("\n", 1)[0].strip()
            title = first[:36] if first else f"Slide {index + 1}"
        return f"{index + 1}. {title}"

    def _refresh_slides_ui(self, *, selected_deck=None,
                           selected_slide=None) -> None:
        """Repaint deck/slide lists and editor from the in-memory decks."""
        if not hasattr(self, "deck_list"):
            return
        self._slides_loading = True
        try:
            if self.slides_decks:
                wanted = (self._active_deck_index if selected_deck is None
                          else int(selected_deck))
                self._active_deck_index = max(
                    0, min(int(wanted), len(self.slides_decks) - 1))
            else:
                self._active_deck_index = -1

            self.deck_list.clear()
            for deck in self.slides_decks:
                marker = "  [loop]" if deck.get("loop") else ""
                self.deck_list.addItem(
                    f"{deck.get('name', 'Deck')} "
                    f"({len(deck.get('slides') or [])}){marker}")
            if self._active_deck_index >= 0:
                self.deck_list.setCurrentRow(self._active_deck_index)

            deck = self._current_deck()
            slides = list((deck or {}).get("slides") or [])
            self.slide_list.clear()
            if slides:
                wanted_slide = (self.slide_list.currentRow()
                                if selected_slide is None
                                else int(selected_slide))
                if not (0 <= wanted_slide < len(slides)):
                    wanted_slide = 0
                for index, slide in enumerate(slides):
                    self.slide_list.addItem(
                        self._slide_list_label(slide, index))
                self.slide_list.setCurrentRow(wanted_slide)
            self.loop_slides_check.setChecked(bool((deck or {}).get("loop")))
            self._load_slide_into_editor()
            if deck is not None:
                self._set_slide_status(
                    f"{deck.get('name', 'Deck')}: {len(slides)} slide(s)")
            else:
                self._set_slide_status("Create a deck to begin")
        finally:
            self._slides_loading = False

    def _load_slide_into_editor(self) -> None:
        self._slides_loading = True
        try:
            entry = self._current_slide()
            if entry is None:
                self.slide_title_edit.clear()
                self.slide_body_edit.clear()
                self.slide_footer_edit.clear()
                return
            slide, _index = entry
            self.slide_title_edit.setText(slide.get("title", ""))
            self.slide_body_edit.setPlainText(slide.get("body", ""))
            self.slide_footer_edit.setText(slide.get("footer", ""))
        finally:
            self._slides_loading = False

    def _on_deck_selected(self, row: int) -> None:
        if getattr(self, "_slides_loading", False) or row < 0:
            return
        self._active_deck_index = row
        self._refresh_slides_ui(selected_deck=row, selected_slide=0)

    def _on_slide_selected(self, row: int) -> None:
        if getattr(self, "_slides_loading", False) or row < 0:
            return
        self._load_slide_into_editor()

    def _on_slide_edited(self) -> None:
        if getattr(self, "_slides_loading", False):
            return
        entry = self._current_slide()
        if entry is None:
            return
        slide, index = entry
        slide["title"] = str(self.slide_title_edit.text())[
            :slides_data.MAX_TITLE_CHARS]
        slide["body"] = str(self.slide_body_edit.toPlainText())[
            :slides_data.MAX_BODY_CHARS]
        slide["footer"] = str(self.slide_footer_edit.text())[
            :slides_data.MAX_FOOTER_CHARS]
        self._persist_slides()
        item = self.slide_list.item(index)
        if item is not None:
            item.setText(self._slide_list_label(slide, index))
        self._set_slide_status("Slide updated - stage or push to refresh output")

    def _new_deck(self) -> None:
        suggested = f"Deck {len(self.slides_decks) + 1}"
        name, accepted = QInputDialog.getText(
            self, "New slide deck", "Deck name:", text=suggested)
        if not accepted or not name.strip():
            return
        name = slides_data.unique_deck_name(self.slides_decks, name)
        template = self.slide_template_combo.currentData()
        deck = slides_data.new_deck(name, template)
        self.slides_decks.append(deck)
        self._persist_slides()
        self._refresh_slides_ui(selected_deck=len(self.slides_decks) - 1,
                                selected_slide=0)
        self.status_bar.setText(f"Slide deck created: {name}")

    def _rename_deck(self) -> None:
        deck = self._current_deck()
        if deck is None:
            return
        name, accepted = QInputDialog.getText(
            self, "Rename slide deck", "Deck name:",
            text=str(deck.get("name", "")))
        if not accepted or not name.strip():
            return
        requested = str(name).strip()
        others = [entry for entry in self.slides_decks if entry is not deck]
        clean = slides_data.unique_deck_name(others, requested)
        deck["name"] = clean
        self._persist_slides()
        self._refresh_slides_ui(selected_deck=self._active_deck_index,
                                selected_slide=self.slide_list.currentRow())
        self.status_bar.setText(f"Slide deck renamed: {clean}")

    def _duplicate_deck(self) -> None:
        deck = self._current_deck()
        if deck is None:
            return
        duplicate = copy.deepcopy(deck)
        duplicate["name"] = slides_data.unique_deck_name(
            self.slides_decks, f"{deck.get('name', 'Deck')} Copy")
        insert_at = self._active_deck_index + 1
        self.slides_decks.insert(insert_at, duplicate)
        self._persist_slides()
        self._refresh_slides_ui(selected_deck=insert_at, selected_slide=0)
        self.status_bar.setText(f"Slide deck duplicated: {duplicate['name']}")

    def _delete_deck(self) -> None:
        deck = self._current_deck()
        if deck is None:
            return
        name = str(deck.get("name", "Deck"))
        answer = QMessageBox.question(
            self, "Delete slide deck",
            f"Delete the deck '{name}' and all of its slides?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            return
        del self.slides_decks[self._active_deck_index]
        self._persist_slides()
        self._active_deck_index = max(0, self._active_deck_index - 1)
        self._refresh_slides_ui(selected_deck=self._active_deck_index,
                                selected_slide=0)
        self.status_bar.setText(f"Slide deck deleted: {name}")

    def _on_loop_toggled(self, checked: bool) -> None:
        if getattr(self, "_slides_loading", False):
            return
        deck = self._current_deck()
        if deck is None:
            return
        deck["loop"] = bool(checked)
        self._persist_slides()
        self._refresh_slides_ui(selected_deck=self._active_deck_index,
                                selected_slide=self.slide_list.currentRow())
        self.status_bar.setText(
            "Loop Slides ON - Previous/Next wraps at deck edges"
            if checked else "Loop Slides OFF - Previous/Next stops at deck edges")

    def _add_slide(self) -> None:
        deck = self._current_deck()
        if deck is None:
            return
        template = self.slide_template_combo.currentData()
        slide = slides_data.template_slide(template) if template else (
            slides_data.normalise_slide({}))
        slides = deck.setdefault("slides", [])
        if len(slides) >= slides_data.MAX_SLIDES_PER_DECK:
            self.status_bar.setText("Slide limit reached for this deck")
            return
        slides.append(slide)
        self._persist_slides()
        self._refresh_slides_ui(selected_deck=self._active_deck_index,
                                selected_slide=len(slides) - 1)
        self.status_bar.setText("Slide added")

    def _delete_slide(self) -> None:
        entry = self._current_slide()
        deck = self._current_deck()
        if entry is None or deck is None:
            return
        _slide, index = entry
        del deck["slides"][index]
        self._persist_slides()
        self._refresh_slides_ui(
            selected_deck=self._active_deck_index,
            selected_slide=min(index, max(0, len(deck["slides"]) - 1)))
        self.status_bar.setText("Slide deleted")

    def _move_slide(self, delta: int) -> None:
        entry = self._current_slide()
        if entry is None:
            return
        _slide, index = entry
        target = index + int(delta)
        if not slides_data.moved_slide(
                self.slides_decks, self._active_deck_index, index, target):
            return
        self._persist_slides()
        self._refresh_slides_ui(selected_deck=self._active_deck_index,
                                selected_slide=target)
        self.status_bar.setText(f"Slide moved to position {target + 1}")

    def _step_slide(self, direction: int) -> None:
        """Select and stage the next/previous slide; never changes Live."""
        deck = self._current_deck()
        entry = self._current_slide()
        if deck is None or entry is None:
            return
        _slide, index = entry
        slides = deck.get("slides") or []
        if bool(deck.get("loop")):
            target = (index + int(direction)) % len(slides)
        else:
            target = index + int(direction)
            if not (0 <= target < len(slides)):
                self._set_slide_status(
                    "No slide in that direction (Loop Slides is off)")
                return
        self.slide_list.setCurrentRow(target)
        self._load_slide_into_editor()
        self._stage_slide()

    def _apply_slide_template(self) -> None:
        template = slides_data.template_slide(
            self.slide_template_combo.currentData())
        entry = self._current_slide()
        if entry is None:
            self._add_slide()
            entry = self._current_slide()
            if entry is None:
                return
        slide, index = entry
        slide.update(template)
        self._persist_slides()
        self._load_slide_into_editor()
        item = self.slide_list.item(index)
        if item is not None:
            item.setText(self._slide_list_label(slide, index))
        self.status_bar.setText(
            f"Template applied: {self.slide_template_combo.currentText()}")

    def _split_slide_text(self) -> None:
        entry = self._current_slide()
        deck = self._current_deck()
        if entry is None or deck is None:
            return
        slide, index = entry
        chunks = slides_data.split_body(self.slide_body_edit.toPlainText())
        if len(chunks) <= 1:
            self.status_bar.setText(
                "Nothing to split - use blank lines, --- or several lines")
            return
        base = slides_data.normalise_slide(slide)
        created = []
        for number, body in enumerate(chunks):
            item = dict(base)
            item["title"] = slides_data.numbered_title(
                base["title"], number, len(chunks))
            item["body"] = body
            created.append(item)
        deck["slides"][index:index + 1] = created
        self._persist_slides()
        self._refresh_slides_ui(selected_deck=self._active_deck_index,
                                selected_slide=index)
        self.status_bar.setText(f"Slide split into {len(created)} slides")

    def _slide_match(self, slide: dict, deck: dict, index: int,
                     count: int) -> SimpleNamespace:
        """Mark a slide so scripture-only workers never consume it."""
        return SimpleNamespace(
            book="", chapter=1, verse=1,
            search_text=f"{deck.get('name', 'Slide')} - Slide {index + 1}/{count}",
            passage_text=slides_data.slide_text(slide),
            akan_display="", language="en", dual=False,
            is_slide=True, slide_deck=str(deck.get("name", "")),
            slide_index=int(index), slide_count=int(count))

    def _stage_slide(self):
        """Stage the selected slide into the always-Full-Screen Preview."""
        entry = self._current_slide()
        deck = self._current_deck()
        if entry is None or deck is None:
            self.status_bar.setText("Select a slide to stage")
            return None
        slide, index = entry
        count = len(deck.get("slides") or [])
        match = self._slide_match(slide, deck, index, count)
        reference = slides_data.slide_reference(
            slide, deck, index=index, count=count)
        text = slides_data.slide_text(slide)
        self._slides_active = True
        self._active_preview_match = self._snapshot_match(match, text)
        self.preview.set_passage(reference, text,
                                 show_reference=bool(reference))
        self.output_reference.setText("STAGED: " + reference)
        self.output_verses = [line for line in text.split("\n")
                              if line.strip()] or [text]
        self.output_index = 0
        # ``preview`` is the compat output browser. The generic scripture
        # refresh would overwrite the slide reference with an empty one, so
        # mirror the stage surfaces directly instead.
        self._sync_direct_outputs(live=False, preview=True)
        self._set_slide_status(f"Staged in Preview: {reference}")
        self.status_bar.setText(f"Slide staged in Preview: {reference}")
        return match

    def _push_slide_live(self) -> None:
        """Push the selected slide through the shared freeze-aware Live path."""
        entry = self._current_slide()
        deck = self._current_deck()
        if entry is None or deck is None:
            self.status_bar.setText("Select a slide to push Live")
            return
        slide, index = entry
        match = self._stage_slide()
        if match is None:
            return
        reference = slides_data.slide_reference(
            slide, deck, index=index, count=len(deck.get("slides") or []))
        text = slides_data.slide_text(slide)
        if self._live_locked:
            self._set_live_status("Live locked")
            self.status_bar.setText(
                f"Live locked - slide staged in Preview only: {reference}")
            return
        if self._set_live_display(reference, text, match):
            self._set_live_status("slide on LIVE")
            self._set_slide_status(f"LIVE: {reference}")
            self.status_bar.setText(f"Slide on LIVE: {reference}")
        else:
            self.status_bar.setText("Slide unchanged on Live display")

    def _build_songs_page(self) -> QWidget:
        """Song Library on the left, stanza strip and Preview/Live splitter."""
        page = QWidget()
        page.setObjectName("operatorSongsPage")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(6, 4, 6, 4)
        layout.setSpacing(4)
        body = QHBoxLayout()
        body.setSpacing(6)

        # Left portrait panel -------------------------------------------------
        library = QGroupBox("Song Library")
        library_layout = QVBoxLayout(library)
        library_layout.setContentsMargins(4, 4, 4, 4)
        search_row = QHBoxLayout()
        self.song_search = QLineEdit()
        self.song_search.setPlaceholderText(
            "Search title, lyrics or category...")
        self.song_category_combo = QComboBox()
        self.song_category_combo.addItem("All Categories", "all")
        for category in songs_data.categories(self.songs):
            self.song_category_combo.addItem(category, category)
        search_row.addWidget(self.song_search, 2)
        search_row.addWidget(self.song_category_combo, 1)
        library_layout.addLayout(search_row)
        actions = QHBoxLayout()
        self.new_song_button = QPushButton("+ New Song")
        self.edit_song_button = QPushButton("Edit")
        self.delete_song_button = QPushButton("Delete")
        self.import_songs_button = QPushButton("Import Songs...")
        self.import_folder_button = QPushButton("Import Folder...")
        for button in (self.new_song_button, self.edit_song_button,
                       self.delete_song_button, self.import_songs_button,
                       self.import_folder_button):
            button.setObjectName("utilityButton")
            actions.addWidget(button)
        library_layout.addLayout(actions)
        self.song_list = QListWidget()
        self.song_list.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection)
        library_layout.addWidget(self.song_list, 1)
        body.addWidget(library, 1)

        # Right workspace: one unobstructed sections panel -------------------
        sections = QGroupBox("Song Sections / Stanzas")
        sections_layout = QVBoxLayout(sections)
        sections_layout.setContentsMargins(4, 4, 4, 4)
        sections_layout.setSpacing(4)
        self.song_header = QLabel("Select a song to load its stanzas")
        self.song_header.setObjectName("panelHeading")
        sections_layout.addWidget(self.song_header)

        self.stanza_scroll = QScrollArea()
        self.stanza_scroll.setObjectName("stanzaCardScroll")
        self.stanza_scroll.setWidgetResizable(True)
        stanza_host = QWidget()
        self.stanza_cards_layout = QVBoxLayout(stanza_host)
        self.stanza_cards_layout.setContentsMargins(2, 2, 2, 2)
        self.stanza_cards_layout.setSpacing(3)
        self.stanza_scroll.setWidget(stanza_host)
        sections_layout.addWidget(self.stanza_scroll, 1)

        controls = QHBoxLayout()
        self.previous_stanza_button = QPushButton("Previous")
        self.next_stanza_button = QPushButton("Next")
        self.stage_stanza_button = QPushButton("Stage in Preview")
        self.push_stanza_button = QPushButton("Push Live")
        self.push_stanza_button.setObjectName("pushButton")
        for button in (self.previous_stanza_button, self.next_stanza_button):
            button.setObjectName("utilityButton")
        for button in (self.previous_stanza_button, self.next_stanza_button,
                       self.stage_stanza_button, self.push_stanza_button):
            controls.addWidget(button)
        sections_layout.addLayout(controls)
        body.addWidget(sections, 2)
        layout.addLayout(body, 1)

        self.song_search.textChanged.connect(
            lambda *_a: self._refresh_songs_ui())
        self.song_category_combo.currentIndexChanged.connect(
            lambda *_a: self._refresh_songs_ui())
        self.song_list.currentRowChanged.connect(self._on_song_selected)
        self.new_song_button.clicked.connect(lambda *_a: self._new_song())
        self.edit_song_button.clicked.connect(lambda *_a: self._edit_song())
        self.delete_song_button.clicked.connect(lambda *_a: self._delete_song())
        self.import_songs_button.clicked.connect(
            lambda *_a: self._import_songs())
        self.import_folder_button.clicked.connect(
            lambda *_a: self._import_song_folder())
        self.previous_stanza_button.clicked.connect(
            lambda *_a: self._step_stanza(-1))
        self.next_stanza_button.clicked.connect(
            lambda *_a: self._step_stanza(1))
        self.stage_stanza_button.clicked.connect(
            lambda *_a: self._stage_stanza())
        self.push_stanza_button.clicked.connect(
            lambda *_a: self._push_stanza_live())

        self._refresh_songs_ui()
        return page

    # ------------------------------------------------------------------
    # Song library: all edits are GUI-thread only
    # ------------------------------------------------------------------
    def _persist_songs(self) -> bool:
        written = songs_data.save_songs(self.songs, self._songs_file)
        if written is None:
            self.status_bar.setText("Song library could not be saved")
            return False
        return True

    def _refresh_songs_ui(self, *, select=None) -> None:
        if not hasattr(self, "song_list"):
            return
        self._songs_loading = True
        try:
            category = self.song_category_combo.currentData()
            self._filtered_songs = songs_data.filter_songs(
                self.songs, self.song_search.text(), category)
            self.song_list.clear()
            for song in self._filtered_songs:
                count = len(song.get("stanzas") or [])
                self.song_list.addItem(
                    f"{song.get('title', 'Song')} "
                    f"[{song.get('category', 'General')}] - {count} stanza(s)")
            if self._filtered_songs:
                wanted = (self.song_list.currentRow() if select is None
                          else int(select))
                if not (0 <= wanted < len(self._filtered_songs)):
                    wanted = 0
                self.song_list.setCurrentRow(wanted)
                # The row-change signal is suppressed while loading, so load
                # the selected song explicitly as well.
                self._active_song = self._filtered_songs[wanted]
                self._stanza_index = 0
                self._load_stanza_cards()
            else:
                self._active_song = None
                self._clear_stanza_cards()
                self.song_header.setText("No songs match the current filter")
        finally:
            self._songs_loading = False

    def _on_song_selected(self, row: int) -> None:
        if getattr(self, "_songs_loading", False) or row < 0:
            return
        if not (0 <= row < len(self._filtered_songs)):
            return
        self._active_song = self._filtered_songs[row]
        self._stanza_index = 0
        self._load_stanza_cards()

    def _clear_stanza_cards(self) -> None:
        layout = getattr(self, "stanza_cards_layout", None)
        if layout is None:
            return
        while layout.count() > 0:
            item = layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

    def _load_stanza_cards(self) -> None:
        self._clear_stanza_cards()
        song = self._active_song
        if song is None:
            self.song_header.setText("Select a song to load its stanzas")
            return
        stanzas = song.get("stanzas") or []
        self.song_header.setText(
            f"{song.get('title', 'Song')} - {len(stanzas)} stanza(s)")
        if not stanzas:
            self.stanza_cards_layout.insertWidget(
                0, QLabel("This song has no stanzas yet - use Edit to add lyrics."))
            return
        self._stanza_index = max(0, min(self._stanza_index, len(stanzas) - 1))
        for index, stanza in enumerate(stanzas):
            self.stanza_cards_layout.insertWidget(
                index, self._stanza_card(song, stanza, index, len(stanzas)))
        self._highlight_stanza_card(self._stanza_index)

    def _stanza_card(self, song: dict, stanza: dict, index: int,
                     count: int) -> StanzaCard:
        label = songs_data.normalise_section_label(
            stanza.get("label") or f"Stanza {index + 1}")
        preview = " / ".join(
            line.strip() for line in str(stanza.get("text", "")).split("\n")
            if line.strip())[:120] or "(empty section)"
        card = StanzaCard(label, preview, index)
        card.clicked.connect(lambda *_a, i=index: self._stage_stanza(i))
        card.doubleClicked.connect(lambda i: self._push_stanza_live(i))
        card.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        card.customContextMenuRequested.connect(
            lambda pos, w=card, i=index: self._show_stanza_menu(w, i, pos))
        return card

    def _show_stanza_menu(self, card: StanzaCard, index: int, position) -> None:
        menu = QMenu(card)
        labels = menu.addMenu("Set section label")
        for label in songs_data.COMMON_SECTIONS:
            labels.addAction(
                label,
                lambda *_a, l=label, i=index: self._rename_stanza_label(i, l))
        labels.addSeparator()
        labels.addAction(
            "Custom label...",
            lambda *_a, i=index: self._custom_stanza_label(i))
        menu.addSeparator()
        menu.addAction(
            "Stage in Preview", lambda *_a, i=index: self._stage_stanza(i))
        menu.addAction(
            "Push Live", lambda *_a, i=index: self._push_stanza_live(i))
        try:
            menu.exec(card.mapToGlobal(position))
        except Exception:
            menu.exec_()

    def _custom_stanza_label(self, index: int) -> None:
        song = self._active_song
        if song is None:
            return
        stanzas = song.get("stanzas") or []
        if not (0 <= index < len(stanzas)):
            return
        current = str(stanzas[index].get("label", ""))
        name, accepted = QInputDialog.getText(
            self, "Rename section", "Section label:", text=current)
        if accepted and name.strip():
            self._rename_stanza_label(index, name)

    def _rename_stanza_label(self, index: int, label: object) -> None:
        song = self._active_song
        if song is None:
            return
        stanzas = song.get("stanzas") or []
        if not (0 <= index < len(stanzas)):
            return
        stanzas[index]["label"] = songs_data.normalise_section_label(label)
        self._persist_songs()
        self._load_stanza_cards()
        self.status_bar.setText(
            f"Section renamed: {stanzas[index]['label']}")

    def _highlight_stanza_card(self, index: int) -> None:
        layout = getattr(self, "stanza_cards_layout", None)
        if layout is None:
            return
        for position in range(layout.count()):
            widget = layout.itemAt(position).widget()
            if isinstance(widget, StanzaCard):
                widget.setObjectName(
                    "activeStanzaCard" if position == index else "stanzaCard")
                widget.style().unpolish(widget)
                widget.style().polish(widget)

    def _new_song(self) -> None:
        dialog = SongEditorDialog(parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        song = dialog.values()
        song["title"] = songs_data.unique_song_title(self.songs, song["title"])
        self.songs.append(song)
        self._persist_songs()
        self._refresh_categories()
        self._refresh_songs_ui(select=len(self._filtered_songs))
        self.status_bar.setText(f"Song saved: {song['title']}")

    def _edit_song(self) -> None:
        if self._active_song is None:
            self.status_bar.setText("Select a song to edit")
            return
        dialog = SongEditorDialog(self._active_song, parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        updated = dialog.values()
        self._active_song.update(updated)
        self._persist_songs()
        self._refresh_categories()
        self._refresh_songs_ui(select=self.song_list.currentRow())
        self._load_stanza_cards()
        self.status_bar.setText(f"Song updated: {updated['title']}")

    def _delete_song(self) -> None:
        if self._active_song is None:
            self.status_bar.setText("Select a song to delete")
            return
        title = str(self._active_song.get("title", "Song"))
        answer = QMessageBox.question(
            self, "Delete song", f"Delete '{title}' from the song library?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            return
        for index, song in enumerate(self.songs):
            if song is self._active_song:
                del self.songs[index]
                break
        self._active_song = None
        self._persist_songs()
        self._refresh_songs_ui()
        self.status_bar.setText(f"Song deleted: {title}")

    def _refresh_categories(self) -> None:
        combo = getattr(self, "song_category_combo", None)
        if combo is None:
            return
        selected = combo.currentData()
        combo.blockSignals(True)
        combo.clear()
        combo.addItem("All Categories", "all")
        for category in songs_data.categories(self.songs):
            combo.addItem(category, category)
        index = combo.findData(selected)
        combo.setCurrentIndex(index if index >= 0 else 0)
        combo.blockSignals(False)

    def _apply_import_result(self, result: dict) -> None:
        if not result.get("ok") or not result.get("songs"):
            self.status_bar.setText(
                str(result.get("message", "No songs were imported")))
            return
        before = len(self.songs)
        self.songs = songs_data.merge_songs(self.songs, result["songs"])
        added = len(self.songs) - before
        self._persist_songs()
        self._refresh_categories()
        self._refresh_songs_ui(select=len(self.songs) - added)
        self.status_bar.setText(
            f"{result.get('message', 'Songs imported')} "
            f"({added} added)")

    def _import_songs(self) -> None:
        paths, _selected = QFileDialog.getOpenFileNames(
            self, "Import song sheets", "",
            "Song sheets (*.xlsx *.txt);;Excel workbooks (*.xlsx);;"
            "Text lyric sheets (*.txt)")
        if not paths:
            return
        workbooks = [path for path in paths
                     if path.lower().endswith(".xlsx")]
        texts = [path for path in paths
                 if not path.lower().endswith(".xlsx")]
        for path in workbooks:
            self._apply_import_result(songs_data.import_xlsx(path))
        if texts:
            self._apply_import_result(songs_data.import_text_files(texts))

    def _import_song_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(
            self, "Import a folder of .txt song sheets", "")
        if not folder:
            return
        self._apply_import_result(songs_data.import_folder(folder))

    def _song_match(self, song: dict, stanza: dict, index: int,
                    count: int) -> SimpleNamespace:
        """Mark a stanza so scripture-only workers never consume it."""
        return SimpleNamespace(
            book="", chapter=1, verse=1,
            search_text=songs_data.stanza_reference(song, stanza, index, count),
            passage_text=songs_data.song_text(stanza),
            akan_display="", language="en", dual=False,
            is_song=True, song_title=str(song.get("title", "")),
            stanza_label=str(stanza.get("label", "")),
            stanza_index=int(index), stanza_count=int(count))

    def _stage_stanza(self, index: object = None):
        """Stage one stanza into the always-Full-Screen Preview."""
        song = self._active_song
        if song is None:
            self.status_bar.setText("Select a song to stage")
            return None
        stanzas = song.get("stanzas") or []
        if not stanzas:
            self.status_bar.setText("This song has no stanzas to stage")
            return None
        wanted = self._stanza_index if index is None else int(index)
        wanted = max(0, min(int(wanted), len(stanzas) - 1))
        self._stanza_index = wanted
        stanza = stanzas[wanted]
        match = self._song_match(song, stanza, wanted, len(stanzas))
        reference = songs_data.stanza_reference(
            song, stanza, wanted, len(stanzas))
        text = songs_data.song_text(stanza)
        self._songs_active = True
        self._active_preview_match = self._snapshot_match(match, text)
        self.preview.set_passage(reference, text, show_reference=True)
        self.output_reference.setText("STAGED: " + reference)
        self.output_verses = [line for line in text.split("\n")
                              if line.strip()] or [text]
        self.output_index = 0
        self._sync_direct_outputs(live=False, preview=True)
        self._highlight_stanza_card(wanted)
        self.status_bar.setText(f"Stanza staged in Preview: {reference}")
        return match

    def _push_stanza_live(self, index: object = None) -> None:
        song = self._active_song
        if song is None:
            self.status_bar.setText("Select a song to push Live")
            return
        stanzas = song.get("stanzas") or []
        if not stanzas:
            self.status_bar.setText("This song has no stanzas to push")
            return
        wanted = self._stanza_index if index is None else int(index)
        wanted = max(0, min(int(wanted), len(stanzas) - 1))
        match = self._stage_stanza(wanted)
        if match is None:
            return
        stanza = stanzas[wanted]
        reference = songs_data.stanza_reference(
            song, stanza, wanted, len(stanzas))
        text = songs_data.song_text(stanza)
        if self._live_locked:
            self._set_live_status("Live locked")
            self.status_bar.setText(
                f"Live locked - stanza staged in Preview only: {reference}")
            return
        if self._set_live_display(reference, text, match):
            self._set_live_status("song stanza on LIVE")
            self.status_bar.setText(f"Song stanza on LIVE: {reference}")
        else:
            self.status_bar.setText("Song stanza unchanged on Live display")

    def _step_stanza(self, direction: int) -> None:
        """Select and stage the next/previous stanza; never changes Live."""
        song = self._active_song
        if song is None:
            return
        stanzas = song.get("stanzas") or []
        if not stanzas:
            return
        target = self._stanza_index + int(direction)
        if not (0 <= target < len(stanzas)):
            self.status_bar.setText("No stanza in that direction")
            return
        self._stanza_index = target
        self._stage_stanza(target)

    # ------------------------------------------------------------------
    # Embedded LP Ghana
    # ------------------------------------------------------------------
    def embed_lp_ghana(self) -> bool:
        try:
            result = embed_module.bootstrap(
                PROJECT_DIR, QApplication.instance(),
                port=int(os.environ.get("LP_GHANA_API_PORT", "4316")),
                enable_api=True)
        except Exception as exc:
            result = {"ok": False, "message": str(exc), "window": None}
        self.embed_state = result
        if result.get("ok") and result.get("window") is not None:
            embedded = result["window"]
            embedded.setObjectName("lpGhanaEmbeddedWindow")
            self.embedded_window = embedded
            self.theme_manager = getattr(
                embedded, "theme_manager_contents", None)
            # Defensive isolation: a legacy caller may have installed a global
            # stylesheet. Clear it before OpenLP is hosted so second-screen
            # output can never inherit operator colours.
            app = QApplication.instance()
            if app is not None and app.styleSheet():
                app.setStyleSheet("")
            embed_module.show_in_container(embedded, self.lp_host)
            self.set_operator_theme(self.operator_theme, persist=False)
            # The saved audience theme is installed into OpenLP's theme folder
            # and activated through its own Remote API, not via operator QSS.
            self._apply_audience_theme(persist=False)
            self._set_live_status("LP Ghana embedded - LIVE ready")
            return True
        self._set_live_status("embed failed - API mode only")
        return False

    # ------------------------------------------------------------------
    # Offline Akan/Twi voice-to-verse bridge (Qt-safe integration)
    # ------------------------------------------------------------------
    def start_akan_bridge(self) -> None:
        """Load the offline bridge off the UI thread, then start its mic thread.

        Called from the Listener toolbar.  The bridge itself never touches Qt;
        its callbacks emit queued signals here so all GUI work stays on the
        main thread.
        """
        if self.akan_bridge is not None:
            self._append_transcript("[Akan listener] already running")
            return
        # Invalidate any earlier (still loading) bridge attempt so it cannot
        # start its microphone after another listener has taken ownership.
        self._akan_start_token += 1
        token = self._akan_start_token
        self._browser_manual_override = False
        self._last_search_sync = ""
        self.listen_status.setText("loading offline Akan listener...")
        worker = StudioActionWorker("akan_bridge", self._load_akan_bridge)
        worker.done.connect(
            lambda action, result, t=token: self._on_bridge_worker_done(
                action, result, t))
        # Dedicated attribute: never clobber the slide-push worker.
        self.bridge_worker = worker
        worker.start()

    def _load_akan_bridge(self):
        import akan_bible_bridge as bridge_module
        # GPU-only: CPU Akan inference caused the crash.  Defaults are CUDA
        # int8_float16 and can only be overridden by explicit environment vars.
        bridge = bridge_module.AkanBibleBridge(
            device=bridge_module.AKAN_DEVICE,
            compute_type=bridge_module.AKAN_COMPUTE_TYPE)
        # The bridge runs on its own Python thread. A stale listener can outlive
        # a StudioWindow during restarts; hold only a weak reference so a
        # late callback can never emit through a deleted Qt signal source.
        owner_ref = weakref.ref(self)

        def _emit(signal_name: str, payload) -> None:
            owner = owner_ref()
            if owner is None:
                return
            try:
                getattr(owner, signal_name).emit(payload)
            except RuntimeError:
                # Qt object already destroyed; drop this late audio event.
                pass

        def _transcript(text):
            _emit("bridgeTranscript", str(text))

        def _match(result):
            _emit("bridgeMatch", dict(result))

        bridge.on_transcript = _transcript
        bridge.on_match = _match
        bridge.start_microphone()
        return bridge

    def _on_bridge_worker_done(self, action: str, result, token=None) -> None:
        if action != "akan_bridge":
            self._on_action_done(action, result)
            return
        if token is not None and token != self._akan_start_token:
            # Superseded: another start request or the English listener won.
            # Release the microphone on the discarded instance if it opened.
            if hasattr(result, "stop_microphone"):
                try:
                    result.stop_microphone()
                except Exception:
                    pass
            return
        if isinstance(result, Exception) or not isinstance(result, object) or \
                (isinstance(result, dict) and not result.get('ok', True)):
            message = result.get('message', str(result)) if isinstance(result, dict) \
                else str(result)
            self.bridgeReady.emit(None, f"Akan listener FAILED: {message}")
            self._set_akan_button(False, "Start Akan listener")
            return
        self.akan_bridge = result
        self.bridgeReady.emit(self.akan_bridge, "offline Akan listener running")

    def _on_bridge_ready(self, bridge, message: str) -> None:
        self.listen_status.setText(message)
        self._append_transcript(f"[Akan listener] {message}")

    def _on_bridge_transcript(self, text: str) -> None:
        self._append_transcript(f"[Akan ASR] {text}")
        self._observe_spoken_transcript(text)
        self._handle_voice_translation(text)
        self._handle_voice_navigation(text)

    def _on_bridge_match(self, result: dict) -> None:
        """Stage a phrase-matched Twi verse in the Spoken Scripture pane.

        The Akan listener also recognises Bible phrases spoken without a
        reference. Those matches appear by reference in the Spoken Scripture
        pane (full Twi text stays linked for staging) and are NEVER
        auto-projected - the operator
        decides when to push them live, exactly as for English quotes.
        """
        verse_id = str(result.get('verse_id', ''))
        parsed = parse_verse_id(verse_id)
        if parsed is None:
            self._append_transcript(f"[Akan listener] bad reference: {verse_id}")
            return
        book, chapter, verse = parsed
        twi_text = str(result.get('twi_text', '')).strip()
        status = result.get('status', 'none')
        score = result.get('score', 0)
        spoken = str(result.get('transcript', ''))
        # Rolling microphone chunks can repeat the same phrase; stage it once.
        key = (verse_id, spoken[:80])
        now = time.monotonic()
        if (key == getattr(self, '_bridge_spoken_key', None) and
                now - getattr(self, '_bridge_spoken_time', 0.0) < 5.0):
            return
        self._bridge_spoken_key, self._bridge_spoken_time = key, now
        # Reflect the Akan candidate lookup in the browser too.
        self._sync_browser_search(
            f"{book} {chapter}:{verse}", book=book, chapter=chapter,
            verse=verse)
        self._append_transcript(
            f"[Akan listener] {status.upper()} {verse_id} ({score}) "
            "-> Spoken Scripture (staged)")
        self._record_unquoted({
            'reference': f"{book} {chapter}:{verse}",
            'book': book, 'chapter': chapter, 'verse': verse,
            'translation': 'ak',
            'passage_text': twi_text,
            'spoken': spoken,
            'score': score,
        })

    def _projection_highlights(self, passage: object = "") -> List[str]:
        """Return emphasis terms from the pane showing this exact passage."""
        needle = _scripture_plain(passage).strip()
        for pane in (getattr(self, "preview", None),
                     getattr(self, "live_display", None)):
            if pane is None or not getattr(pane, "_passage", ""):
                continue
            if needle and _scripture_plain(pane._passage).strip() != needle:
                continue
            return list(pane.active_highlights)
        return []

    def _projection_emphasis_tag(self) -> str:
        """Readable OpenLP colour tag for the current audience theme."""
        return audience_module.emphasis_tag(self.audience_selection)

    def _start_projection_worker(self, match, passage: str,
                                 action: str = "push") -> bool:
        """Start one non-blocking LIVE push with audience emphasis attached."""
        if getattr(match, "is_slide", False) or getattr(match, "is_song", False):
            self.status_bar.setText(
                "Slides and songs use local stage output, not the scripture Live controller")
            return False
        if not getattr(self, "_verse_push_enabled", True):
            self.status_bar.setText(
                "LP Ghana Live push paused - verse staged in Preview only")
            return False
        highlights = self._projection_highlights(passage)
        self._projected_highlights = tuple(highlights)
        worker = StudioActionWorker(
            action, self.fast_gate.project, match, None,
            passage_text=passage, highlights=highlights,
            emphasis_tag=self._projection_emphasis_tag())
        worker.done.connect(self._on_action_done)
        self.action_worker = worker
        worker.start()
        return True

    def _stage_and_push(self, match, passage: str) -> None:
        """Stage an explicit passage then push it using the fast worker."""
        self._stage(match, passage_text=passage)
        if self._live_locked:
            self._set_live_status("Live locked")
            self.status_bar.setText(
                f"Live locked - staged in Preview only: {self._reference(match)}")
            return
        self._set_live_status("sending to LIVE...")
        if self.action_worker is not None and self.action_worker.isRunning():
            return
        self._start_projection_worker(match, passage)

    def stop_akan_bridge(self, reason: str = "manual") -> None:
        # Invalidate a pending load even when nothing is running yet.
        self._akan_start_token += 1
        if self.akan_bridge is None:
            self._set_akan_button(False, "Start Akan listener")
            if reason != "manual":
                self.listen_status.setText(self._idle_status())
            return
        try:
            self.akan_bridge.stop_microphone()
        finally:
            self.akan_bridge = None
        self._set_akan_button(False, "Start Akan listener")
        self.listen_status.setText(
            "offline Akan listener stopped" if reason == "manual"
            else self._idle_status())
        self._append_transcript(
            f"[Akan listener] stopped"
            + (f" ({reason})" if reason != "manual" else ""))

    # ------------------------------------------------------------------
    # Listener / events
    # ------------------------------------------------------------------
    def _listener_settings(self) -> dict:
        return {
            "backend": os.environ.get("LP_GHANA_UNIFIED_BACKEND", "whisper"),
            "model": os.environ.get("LP_GHANA_UNIFIED_MODEL", "small"),
            "asr_device": os.environ.get("LP_GHANA_UNIFIED_DEVICE", "cuda"),
            "dialect": parser_module.DEFAULT_DIALECT,
            "host": self.config.host,
            "phrases": [],
            "dry_run": self.config.dry_run,
            "cooldown": self.config.cooldown,
            "chapter_grace_seconds": self.config.chapter_grace_seconds,
            "dual": self.config.dual,
        }

    def start_listening(self) -> None:
        if self.worker is not None and self.worker.isRunning():
            return
        # Only one listener may own the microphone / GPU at a time. Invalidate
        # any pending Akan load and stop a running Akan bridge before English
        # takes over.
        self._akan_start_token += 1
        if self.akan_bridge is not None:
            self.stop_akan_bridge(reason="English listener started")
        self._set_akan_button(False, "Start Akan listener")
        # The worker prepares LP Ghana so the GUI never blocks on port 4316.
        # The listener receives the gate, not the bare projector, so a voice
        # detected verse cannot unfreeze Live while Lock Live is on.
        self.worker = StudioListenerWorker(
            self._listener_settings(), self.projector_gate)
        self.worker.stage.connect(self._on_stage)
        self.worker.finished.connect(self._listener_finished)
        self.worker.start()
        # A fresh listening session regains browser search hand-off.
        self._browser_manual_override = False
        self._last_search_sync = ""
        self._set_listen_button(True, "Stop English listener")
        self.listen_status.setText("loading model / starting...")

    def stop_listening(self, reason: str = "manual") -> None:
        if self.worker is not None:
            self.worker.request_stop()
        self.listen_status.setText("stopping...")
        if reason != "manual":
            self._append_transcript(f"[English listener] stopping ({reason})")

    def _toggle_listening(self, checked: bool) -> None:
        if checked:
            self.start_listening()
        else:
            self.stop_listening()

    def _listener_finished(self) -> None:
        self._set_listen_button(False, "Start English listener")
        self.listen_status.setText(self._idle_status())

    def _projector_status(self, event) -> None:
        if event.stage == unified_module.ERROR:
            if self._local_live_active():
                display = int(self._live_screen) + 1
                self._set_live_status("remote offline - local Live active")
                self.status_bar.setText(
                    f"Remote LP Ghana unavailable; Audience Live remains on "
                    f"Display {display}")
            else:
                self._set_live_status("LP Ghana LIVE error")
                self.status_bar.setText(event.text)
        elif event.stage == unified_module.LIVE:
            self._set_live_status("pushed to LP Ghana LIVE")

    def _forward_projector_event(self, event) -> None:
        """Relay projection events to the GUI thread before touching panes."""
        self.projectorStage.emit(
            event.stage, event.text,
            json.dumps(event.data, ensure_ascii=False, default=str))

    def _append_transcript(self, line: str) -> None:
        self.transcript.appendPlainText(line)

    # ------------------------------------------------------------------
    # Live safety: freeze output and one-step restore
    # ------------------------------------------------------------------
    def _emit_live_blocked(self, match=None) -> None:
        """Report a blocked projection from any worker thread via Qt signal."""
        try:
            reference = self._reference(match) if match is not None else "Live"
        except Exception:
            reference = "Live"
        self.projectorStage.emit(
            unified_module.INFO,
            f"Live locked - blocked projection: {reference}", "{}")

    def _toggle_live_lock(self, locked: bool) -> None:
        self._live_locked = bool(locked)
        self._update_restore_button()
        self.status_bar.setText(
            "Live locked - Preview stays editable" if self._live_locked
            else "Live unlocked - projection available")

    def _update_restore_button(self) -> None:
        button = getattr(self, "restore_last_button", None)
        if button is not None:
            button.setEnabled(
                not self._live_locked and self._restore_last is not None)

    @staticmethod
    def _snapshot_match(match, passage_text: str = "") -> object:
        """Copy only the fields the projector needs for a later restore."""
        if match is None:
            return None
        book = getattr(match, "book", "")
        chapter = getattr(match, "chapter", 1)
        verse = getattr(match, "verse", 1)
        label = getattr(match, "search_text", "")
        if not label:
            label = f"{book} {chapter}:{verse}"
        return SimpleNamespace(
            book=book, chapter=int(chapter or 1), verse=int(verse or 1),
            end_verse=getattr(match, "end_verse", None), search_text=label,
            akan_display=getattr(match, "akan_display", ""),
            language=getattr(match, "language", "en"),
            dual=bool(getattr(match, "dual", False)),
            passage_text=str(passage_text or getattr(match, "passage_text", "")),
            is_slide=bool(getattr(match, "is_slide", False)),
            slide_deck=str(getattr(match, "slide_deck", "") or ""),
            slide_index=int(getattr(match, "slide_index", 0) or 0),
            slide_count=int(getattr(match, "slide_count", 0) or 0),
            is_song=bool(getattr(match, "is_song", False)),
            song_title=str(getattr(match, "song_title", "") or ""),
            stanza_label=str(getattr(match, "stanza_label", "") or ""),
            stanza_index=int(getattr(match, "stanza_index", 0) or 0),
            stanza_count=int(getattr(match, "stanza_count", 0) or 0))

    def _set_live_display(self, reference, passage, match=None) -> bool:
        """Single freeze-aware writer for the Live display pane.

        A successful change moves the previous verse into the one-step backup.
        Identical repeats and locked updates leave both the screen and backup
        untouched.
        """
        if self._live_locked:
            return False
        ref = str(reference or "").strip()
        text = str(passage or "")
        if not text:
            return False
        previous = dict(self._current_live) if self._current_live else None
        if previous is not None and (
                previous.get("reference") == ref and
                str(previous.get("passage_text", "")).strip() == text.strip()):
            return False
        if previous is not None:
            self._restore_last = previous
        self._current_live = {
            "reference": ref,
            "passage_text": text,
            "match": self._snapshot_match(match, text),
        }
        self.live_display.set_passage(ref, text, show_reference=bool(ref))
        self._sync_direct_outputs(live=True, preview=False)
        self._update_restore_button()
        return True

    def _restore_last_live(self) -> None:
        """Put the immediately preceding Live verse back in one click."""
        if self._live_locked:
            self.status_bar.setText("Unlock Live before restoring")
            return
        backup = self._restore_last
        if not backup:
            self.status_bar.setText("No previous Live verse to restore")
            return
        reference = str(backup.get("reference", ""))
        passage = str(backup.get("passage_text", ""))
        match = backup.get("match")
        # Swapping makes a second click undo the restore; no deeper history.
        self._set_live_display(reference, passage, match)
        # Slides restore through the local stage pipeline only. Sending their
        # title/body to the scripture controller would create a fake verse.
        if (match is None or getattr(match, "is_slide", False)
                or getattr(match, "is_song", False)):
            self.status_bar.setText(f"Restored Live display: {reference}")
            return
        if self.action_worker is not None and self.action_worker.isRunning():
            self.status_bar.setText("Restore skipped: another Live action is running")
            return
        self._start_projection_worker(match, passage)
        self.status_bar.setText(f"Restored previous Live verse: {reference}")

    # ------------------------------------------------------------------
    # Repetition-based emphasis on the displayed verse
    # ------------------------------------------------------------------
    def _reset_emphasis(self) -> None:
        """Forget repetition history and highlight state (no status noise)."""
        self._emphasis.clear()
        for pane in (getattr(self, "live_display", None),
                     getattr(self, "preview", None)):
            if pane is not None and hasattr(pane, "clear_highlights"):
                pane.clear_highlights()
        self._sync_direct_outputs()

    def _schedule_emphasis_projection(self) -> None:
        """Debounce a second-screen refresh when emphasis changes."""
        if not getattr(self, "_emphasis_enabled", True):
            return
        if self._live_locked or not getattr(self, "_current_live", None):
            return
        live_match = (self._current_live or {}).get("match")
        if (getattr(live_match, "is_slide", False)
                or getattr(live_match, "is_song", False)):
            return
        passage = str(self._current_live.get("passage_text", ""))
        highlights = self._projection_highlights(passage)
        if tuple(highlights) == tuple(self._projected_highlights):
            return
        self._emphasis_timer.start(900)

    def _push_emphasis_update(self) -> None:
        """Re-push the live verse with the current emphasis markup."""
        if not getattr(self, "_emphasis_enabled", True):
            return
        if self._live_locked or not getattr(self, "_current_live", None):
            return
        if self.action_worker is not None and self.action_worker.isRunning():
            self._emphasis_timer.start(900)
            return
        live = self._current_live
        match = live.get("match")
        passage = str(live.get("passage_text", "") or getattr(
            match, "passage_text", ""))
        if (match is None or not passage
                or getattr(match, "is_slide", False)
                or getattr(match, "is_song", False)):
            return
        highlights = self._projection_highlights(passage)
        if tuple(highlights) == tuple(self._projected_highlights):
            return
        self._projected_highlights = tuple(highlights)
        self._schedule_ndi_frame()
        worker = StudioActionWorker(
            "emphasis", self.fast_gate.project, match, None,
            passage_text=passage, highlights=highlights,
            emphasis_tag=self._projection_emphasis_tag())
        worker.done.connect(self._on_action_done)
        self.action_worker = worker
        worker.start()

    def _clear_highlights(self) -> None:
        """Manual reset, also wired to the Preview header button."""
        self._reset_emphasis()
        self._sync_direct_outputs()
        self._schedule_emphasis_projection()
        self.status_bar.setText("Emphasis highlight cleared")

    def _observe_spoken_transcript(self, text: str) -> None:
        """Highlight repeated words/phrases inside the active verse only.

        Called for both listeners. A phrase repeated by the preacher is only
        painted when it actually occurs in the passage currently on screen;
        the other pane is left untouched if it shows a different verse.
        """
        raw = str(text or "").strip()
        if not raw or raw.startswith("["):
            return
        if not getattr(self, "_emphasis_enabled", True):
            return
        candidates = self._emphasis.observe(raw)
        if not candidates:
            return
        updated = False
        for pane in (getattr(self, "live_display", None),
                     getattr(self, "preview", None)):
            if pane is None or not getattr(pane, "_passage", ""):
                continue
            matched = [term for term in candidates
                       if term.casefold() in pane._passage.casefold()]
            if matched and pane.set_highlights(matched):
                updated = True
        if updated:
            active = (getattr(self, "preview", None).active_highlights
                      if getattr(self, "preview", None) is not None else [])
            self.status_bar.setText("Emphasis: " + ", ".join(active[:4]))
            self._sync_direct_outputs()
            self._schedule_emphasis_projection()

    # ------------------------------------------------------------------
    # Bilingual translation switching (voice cues + EN/TWI pill)
    # ------------------------------------------------------------------
    @staticmethod
    def _normalise_translation_code(value) -> str:
        key = str(value or "").strip().casefold()
        if key in ("ak", "akan", "twi", "tw", "asante_twi", "akuapem",
                   "akuapem_twi", "asante"):
            return "ak"
        return "en"

    def _set_translation_pill(self, translation: str) -> None:
        code = self._normalise_translation_code(translation)
        for button, wanted in (
                (getattr(self, "translation_en_button", None), code == "en"),
                (getattr(self, "translation_twi_button", None), code == "ak")):
            if button is None:
                continue
            button.blockSignals(True)
            button.setChecked(wanted)
            button.blockSignals(False)

    def _handle_voice_translation(self, text: str) -> bool:
        """Switch the active verse's Bible translation on an explicit cue."""
        try:
            target = parse_voice_translation_command(text)
            if target is None:
                return False
            return self._switch_translation(target, source="voice")
        except Exception as exc:
            self.status_bar.setText(f"Voice translation cue ignored: {exc}")
            return False

    def _switch_translation(self, translation, *, source: str = "manual") -> bool:
        """Show the SAME reference from the requested loaded XML Bible.

        A missing translation is reported in the status bar; the existing
        passage is never cleared. Preview always follows the switch, while
        Live only follows when it is not locked.
        """
        target = self._normalise_translation_code(translation)
        active = self._voice_active_match()
        if active is None:
            self.status_bar.setText("No active scripture to translate")
            return False
        try:
            book = str(active.book).strip()
            chapter = int(active.chapter)
            verse = int(getattr(active, "verse", 1) or 1)
        except (TypeError, ValueError, AttributeError):
            self.status_bar.setText("Active scripture has no usable reference")
            return False
        reference = f"{book} {chapter}:{verse}"
        try:
            passage = verse_lookup.verse_text(
                book, chapter, verse, translation=target,
                project_root=PROJECT_DIR)
        except Exception:
            passage = ""
        if not str(passage or "").strip():
            label = "Twi/Akan" if target == "ak" else "English"
            self.status_bar.setText(
                f"{label} Bible unavailable for {reference}; display unchanged")
            return False
        passage = str(passage)

        target_match = self._snapshot_match(active, passage)
        target_match.book = book
        target_match.chapter = chapter
        target_match.verse = verse
        target_match.end_verse = None
        target_match.search_text = reference
        target_match.language = target
        target_match.dual = False
        target_match.passage_text = passage

        self.translation = target
        self._set_translation_pill(target)
        index = self.translation_combo.findData(target)
        if index >= 0:
            self.translation_combo.blockSignals(True)
            self.translation_combo.setCurrentIndex(index)
            self.translation_combo.blockSignals(False)

        self._stage(target_match, passage_text=passage)
        self._sync_browser_search(
            reference, book=book, chapter=chapter, verse=verse)
        label = "Twi" if target == "ak" else "English"
        if self._live_locked:
            self.status_bar.setText(
                f"Live locked - {reference} in {label} staged in Preview only")
            return True
        self._set_live_display(reference, passage, target_match)
        self._present_match(target_match)
        self.status_bar.setText(
            f"{reference} switched to {label} ({source}); Live updated")
        return True

    # ------------------------------------------------------------------
    # Voice verse navigation from the live transcript
    # ------------------------------------------------------------------
    def _handle_voice_navigation(self, text: str) -> bool:
        """Act only on explicit chapter/verse commands; never on preaching.

        Chapter commands are checked first: ``chapter six verse two`` must not
        be mistaken for a jump to verse 2 of the current chapter. A short
        cooldown deduplicates overlapping streaming chunks of the same phrase.
        """
        try:
            command = parse_voice_chapter_command(text)
            if command is None:
                command = parse_voice_verse_command(text)
            if command is None:
                return False
            # Key on the spoken phrase itself. Overlapping mic chunks repeat
            # the same words; the active chapter changes after the first jump
            # and must not make that duplicate look like a new command.
            key = (parser_module.normalize(text), command.get("action"))
            now = time.monotonic()
            if (key == self._voice_nav_key
                    and now - self._voice_nav_time < 3.0):
                return False
            self._voice_nav_key = key
            self._voice_nav_time = now
            if command.get("action") == "chapter":
                return self._voice_go_to_chapter(
                    command, spoken=str(text or ""))
            return self._voice_go_to_verse(command)
        except Exception as exc:
            self.status_bar.setText(f"Voice navigation command ignored: {exc}")
            return False

    def _voice_active_match(self) -> Optional[object]:
        """Pick the chapter the operator is looking at right now.

        Preview wins so that staging while Live is locked still steers the
        next spoken command; the frozen Live display and the browser are
        fallbacks when Preview has not been used.
        """
        candidates = (
            getattr(self, "_active_preview_match", None),
            (self._current_live or {}).get("match"),
            self._browser_match(),
        )
        for candidate in candidates:
            if candidate is None:
                continue
            try:
                book = str(getattr(candidate, "book", "") or "").strip()
                chapter = int(getattr(candidate, "chapter", 0) or 0)
                verse = int(getattr(candidate, "verse", 0) or 0)
            except (TypeError, ValueError):
                continue
            if book and chapter > 0 and verse > 0:
                return candidate
        return None

    def _voice_go_to_verse(self, command: dict) -> bool:
        """Resolve a voice command inside the active book and chapter."""
        active = self._voice_active_match()
        if active is None:
            return False
        try:
            book = str(active.book).strip()
            chapter = int(active.chapter)
            current = int(getattr(active, "verse", 1) or 1)
        except (TypeError, ValueError, AttributeError):
            return False
        translation = self._match_translation(active, self.translation)
        try:
            chapter_map = dict(verse_lookup.chapter_verses(
                book, chapter, translation=translation,
                project_root=PROJECT_DIR))
        except Exception:
            chapter_map = {}
        if not chapter_map:
            return False

        action = str(command.get("action", ""))
        if action == "next":
            target = current + 1
        elif action == "previous":
            target = current - 1
        elif action == "jump":
            try:
                target = int(command.get("number", 0))
            except (TypeError, ValueError):
                return False
        else:
            return False

        passage = chapter_map.get(target)
        if not passage or not str(passage).strip():
            self.status_bar.setText(
                f"Verse {target} not found in {book} {chapter}; ignored")
            return False
        passage = str(passage)
        reference = f"{book} {chapter}:{target}"
        target_match = self._snapshot_match(active, passage)
        target_match.verse = target
        target_match.end_verse = None
        target_match.search_text = reference
        target_match.passage_text = passage

        # Preview and browser always follow the navigation, even when Live is
        # frozen. Staging also records the new chapter for the next command.
        self._stage(target_match, passage_text=passage)
        self._sync_browser_search(
            reference, book=book, chapter=chapter, verse=target)
        if self._live_locked:
            self.status_bar.setText(
                f"Live locked - {reference} staged in Preview only")
            return True
        self._set_live_display(reference, passage, target_match)
        self._present_match(target_match)
        return True

    def _voice_go_to_chapter(self, command: dict, *, spoken: str = "") -> bool:
        """Navigate inside the active book using a contextual chapter cue."""
        active = self._voice_active_match()
        if active is None:
            self.status_bar.setText(
                "No active book for chapter command; ignored")
            return False
        try:
            book = str(active.book).strip()
            target_chapter = int(command.get("chapter", 0))
            target_verse = int(command.get("verse", 1) or 1)
        except (TypeError, ValueError, AttributeError):
            return False
        if not book or target_chapter < 1 or target_verse < 1:
            return False
        translation = self._match_translation(active, self.translation)
        try:
            chapter_map = dict(verse_lookup.chapter_verses(
                book, target_chapter, translation=translation,
                project_root=PROJECT_DIR))
        except Exception:
            chapter_map = {}
        if not chapter_map:
            self.status_bar.setText(
                f"Chapter {target_chapter} not found in {book}; ignored")
            return False
        passage = chapter_map.get(target_verse)
        if not passage or not str(passage).strip():
            self.status_bar.setText(
                f"Verse {target_verse} not found in {book} {target_chapter}; "
                "ignored")
            return False
        passage = str(passage)
        reference = f"{book} {target_chapter}:{target_verse}"
        target_match = self._snapshot_match(active, passage)
        target_match.book = book
        target_match.chapter = target_chapter
        target_match.verse = target_verse
        target_match.end_verse = None
        target_match.search_text = reference
        target_match.passage_text = passage

        # Spoken Scripture shows the resolved reference first; Preview and the
        # browser always follow, so the next standalone "verse Y" uses this
        # newly active chapter even while Live is frozen.
        self._record_unquoted({
            "reference": reference,
            "book": book,
            "chapter": target_chapter,
            "verse": target_verse,
            "passage_text": passage,
            "spoken": spoken,
            "translation": translation,
            "score": 1.0,
        })
        self._stage(target_match, passage_text=passage)
        self._sync_browser_search(
            reference, book=book, chapter=target_chapter, verse=target_verse)
        if self._live_locked:
            self.status_bar.setText(
                f"Live locked - {reference} staged in Preview only")
            return True
        self._set_live_display(reference, passage, target_match)
        self._present_match(target_match)
        self.status_bar.setText(f"{reference} navigated by voice; Live updated")
        return True

    @staticmethod
    def _event_match(data: dict) -> SimpleNamespace:
        """Build a lightweight match from a PARSED/LIVE event payload."""
        reference = data.get("reference") or {}
        book = reference.get("book", "")
        chapter = int(reference.get("chapter", 1) or 1)
        verse = int(reference.get("verse", 1) or 1)
        end_verse = reference.get("end_verse")
        label = f"{book} {chapter}:{verse}"
        if end_verse:
            label += f"-{end_verse}"
        return SimpleNamespace(
            book=book, chapter=chapter, verse=verse, end_verse=end_verse,
            search_text=label, akan_display="",
            language=data.get("language", "en"),
            dual=bool(data.get("dual", False)),
            passage_text=data.get("passage_text") or "")

    def _on_stage(self, stage: str, text: str, data_json: str) -> None:
        if stage == unified_module.HEARD:
            self._append_transcript(text)
            self._observe_spoken_transcript(text)
            self._handle_voice_translation(text)
            self._handle_voice_navigation(text)
            self.listen_status.setText("heard: " + text[:48])
            # Mirror an explicit spoken reference while the listener works.
            # Bare number words are ambiguous here; PARSED carries the
            # authoritative lookup from the XML Bible.
            if re.search(r"\d", text):
                try:
                    candidate = parser_module.parse_transcript(
                        text, threshold=95.0)
                except Exception:
                    candidate = None
                if candidate is not None:
                    self._sync_browser_search(
                        f"{candidate.book} {candidate.chapter}:{candidate.verse}",
                        book=candidate.book, chapter=candidate.chapter,
                        verse=candidate.verse)
        elif stage == unified_module.PARSED:
            try:
                data = json.loads(data_json)
            except Exception:
                data = {}
            match = self._event_match(data)
            self._record_detection(match)
            self._sync_browser_search(
                match.search_text, book=match.book, chapter=match.chapter,
                verse=match.verse)
        elif stage == unified_module.UNQUOTED:
            try:
                data = json.loads(data_json)
            except Exception:
                data = {}
            self._record_unquoted(data)
            ref = str(data.get("reference") or "")
            parts = parse_verse_id(ref) if ref else None
            if parts:
                self._sync_browser_search(
                    ref, book=parts[0], chapter=parts[1], verse=parts[2])
        elif stage == unified_module.LIVE:
            self.status_bar.setText(text[:180])
            # The result carries the same resolved text as the PARSED event.
            # Show that passage large and bold in the Live display pane and
            # keep Main output in sync even if the LIVE result arrives first.
            try:
                data = json.loads(data_json)
            except Exception:
                data = {}
            result = data.get("result") or {}
            passage = result.get("passage_text") or data.get("passage_text") or ""
            label = result.get("reference") or ""
            match = None
            if passage:
                payload = result.get("payload") or {}
                reference = payload.get("reference") or {}
                match = next((m for m in self.detections
                              if self._reference(m) == label), None)
                # Never stage a fabricated " 1:1" match when a LIVE event
                # arrives without a usable reference or a prior PARSED event.
                if match is None and reference.get("book"):
                    match = self._event_match(
                        {"reference": reference, "passage_text": passage,
                         "language": data.get("language", "en")})
            # Locked updates are dropped here too, so a late LIVE event from a
            # listener cannot repaint the frozen display. Preview staging below
            # still runs - only the Live pane is protected.
            self._set_live_display(
                label if passage else "", passage or text, match)
            if passage and match is not None:
                self._stage(match, passage_text=passage)
            self.output_badge.setText("LIVE OUTPUT - LP Ghana")
        elif stage == unified_module.INFO:
            self.status_bar.setText(text[:180])
            if "Live locked" in text:
                self._set_live_status("Live locked")
                return
            if any(word in text for word in ("Whisper", "Loading", "model", "ASR")):
                self._append_transcript(f"[status] {text}")
                self.listen_status.setText(text[:48])
            self.output_badge.setText("LIVE OUTPUT - LP Ghana")
        elif stage == unified_module.ERROR:
            self._set_live_status("error")
            self.status_bar.setText(text[:180])

    # ------------------------------------------------------------------
    # Detections / queue / presentation
    # ------------------------------------------------------------------
    def _reference(self, match) -> str:
        label = f"{match.book} {match.chapter}:{match.verse}"
        if getattr(match, "end_verse", None):
            label += f"-{match.end_verse}"
        return label

    def _record_detection(self, match, passage_text: Optional[str] = None) -> None:
        reference = self._reference(match)
        text = passage_text if passage_text is not None else getattr(
            match, "passage_text", "")
        if not text:
            translation = self._match_translation(match, self.translation)
            text = verse_lookup.reference_text(
                match, translation=translation, project_root=PROJECT_DIR)
            if not text and translation != "ak":
                text = verse_lookup.reference_text(
                    match, translation="en", project_root=PROJECT_DIR)
        preview = " ".join(str(text).split())
        # Newest first, and no flood of identical back-to-back rows. The
        # passage/live display keeps its last state for an immediate repeat.
        if self.detections and self._reference(self.detections[0]) == reference:
            return
        self.detections.insert(0, match)
        row = _row_widget(
            f"{reference}  {preview[:60]}",
            (("+ Queue", lambda *_a, m=match: self._queue_match(m)),
             ("Present", lambda *_a, m=match: self._present_match(m))))
        # Create unparented: QListWidgetItem(parent) appends first, and a
        # following insertItem(0, item) leaves the custom row widget behind at
        # the old index. Newest-first must move the row widget as well.
        item = QListWidgetItem()
        item.setSizeHint(row.sizeHint())
        self.detection_list.insertItem(0, item)
        self.detection_list.setItemWidget(item, row)
        self.detection_list.setCurrentRow(0)
        self._set_live_display(reference, text, match)
        self._stage(match, passage_text=text)

    # ------------------------------------------------------------------
    # Spoken verses without a reference (staged only, never auto-live)
    # ------------------------------------------------------------------
    def _record_unquoted(self, data: dict) -> None:
        reference = str(data.get("reference") or "")
        text = str(data.get("passage_text") or "")
        spoken = str(data.get("spoken") or "")
        if not reference or not text:
            return
        # Rolling mic chunks may re-detect the same verse immediately. Keep a
        # single newest entry rather than flooding the list with duplicates.
        if self.unquoted and self.unquoted[0].search_text == reference:
            return
        entry = SimpleNamespace(
            book=data.get("book") or reference.split()[0],
            chapter=int(data.get("chapter") or 1),
            verse=int(data.get("verse") or 1),
            end_verse=None,
            search_text=reference,
            akan_display="",
            language=data.get("translation", "en"),
            dual=False,
            passage_text=text,
            spoken=spoken,
            score=float(data.get("score") or 0.0))
        # The panel shows the reference only; the complete passage stays on
        # the entry so Stage in Preview / Push to Live still project full text.
        self.unquoted.insert(0, entry)
        row = _row_widget(
            reference,
            (("Preview", lambda *_a, e=entry: self._show_unquoted(e)),
             ("Live", lambda *_a, e=entry: self._push_unquoted(e))))
        # Unparented item keeps its custom row widget when moved to index 0.
        item = QListWidgetItem()
        item.setSizeHint(row.sizeHint())
        self.unquoted_list.insertItem(0, item)
        self.unquoted_list.setItemWidget(item, row)
        self.unquoted_list.setCurrentRow(0)
        self.status_bar.setText(
            f"Spoken Scripture staged (not Live): {reference}")
        self._set_live_status("spoken verse staged")

    def _selected_unquoted(self) -> Optional[object]:
        row = self.unquoted_list.currentRow()
        return self.unquoted[row] if 0 <= row < len(self.unquoted) else None

    def _show_unquoted(self, entry) -> None:
        self.unquoted_reference.setText(f"STAGED: {entry.search_text}")
        self.unquoted_display.set_passage(entry.search_text, entry.passage_text)

    def _stage_selected_unquoted(self) -> None:
        entry = self._selected_unquoted()
        if entry is not None:
            self._show_unquoted(entry)

    def _stage_unquoted_preview(self) -> None:
        entry = self._selected_unquoted()
        if entry is not None:
            self._stage(entry, passage_text=entry.passage_text)
            self.status_bar.setText(
                f"Staged in Preview: {entry.search_text}")

    def _push_unquoted(self, entry=None) -> None:
        entry = entry or self._selected_unquoted()
        if entry is not None:
            self._present_match(entry)

    def _push_unquoted_live(self) -> None:
        self._push_unquoted()

    def _clear_unquoted(self) -> None:
        self.unquoted.clear()
        self.unquoted_list.clear()
        self.unquoted_reference.setText("No spoken Scripture detected")
        self.unquoted_display.clear()

    def _selected_match(self, list_widget) -> Optional[object]:
        row = list_widget.currentRow()
        if row < 0:
            return None
        source = self.detections if list_widget is self.detection_list else self.queue
        return source[row] if row < len(source) else None

    def _stage_selected_detection(self) -> None:
        match = self._selected_match(self.detection_list)
        if match is not None:
            self._stage(match)

    def _queue_selected_detection(self) -> None:
        match = self._selected_match(self.detection_list)
        if match is not None:
            self._queue_match(match)

    def _present_selected_detection(self) -> None:
        match = self._selected_match(self.detection_list)
        if match is not None:
            self._present_match(match)

    def _queue_match(self, match) -> None:
        self.queue.append(match)
        reference = self._reference(match)
        row = _row_widget(
            reference,
            (("Present", lambda *_a, m=match: self._present_match(m)),
             ("Remove", lambda *_a: self._remove_queue_item())))
        item = QListWidgetItem(self.queue_list)
        item.setSizeHint(row.sizeHint())
        self.queue_list.addItem(item)
        self.queue_list.setItemWidget(item, row)
        self.queue_list.setCurrentRow(self.queue_list.count() - 1)
        self.status_bar.setText(f"Queued: {reference}")

    def _remove_queue_item(self) -> None:
        row = self.queue_list.currentRow()
        if row < 0:
            return
        self.queue_list.takeItem(row)
        if row < len(self.queue):
            self.queue.pop(row)

    def _clear_queue(self) -> None:
        self.queue_list.clear()
        self.queue.clear()

    def _build_slides(self, match, resolved: str) -> List[str]:
        """One slide per verse for ranges; otherwise the resolved text."""
        try:
            chapter_map = dict(verse_lookup.chapter_verses(
                match.book, int(match.chapter), translation=self.translation,
                project_root=PROJECT_DIR))
            start = int(match.verse)
            end = int(getattr(match, "end_verse", None) or start)
            if end > start:
                slides = [chapter_map[v] for v in range(start, end + 1)
                          if v in chapter_map and str(chapter_map[v]).strip()]
                if slides:
                    return [_scripture_plain(s) for s in slides]
        except Exception:
            pass
        slides = [_scripture_plain(line) for line in resolved.split("\n")
                  if line.strip()]
        return slides or [resolved or self._reference(match)]

    @staticmethod
    def _match_translation(match, studio_translation: str) -> str:
        """Akan matches always resolve against the Twi Bible, never English."""
        language = str(getattr(match, "language", "") or "").strip().casefold()
        if language in ("ak", "akan", "twi", "asante_twi", "akuapem",
                        "akuapem_twi", "asante"):
            return "ak"
        return studio_translation or "en"

    def _stage(self, match, passage_text: Optional[str] = None) -> None:
        self._slides_active = False
        self._songs_active = False
        reference = self._reference(match)
        if reference != getattr(self, "_last_staged_reference", ""):
            # A different verse: emphasis from the previous passage is stale.
            self._reset_emphasis()
            self._last_staged_reference = reference
        text = passage_text if passage_text is not None else getattr(
            match, "passage_text", "")
        if not text:
            translation = self._match_translation(match, self.translation)
            text = verse_lookup.reference_text(
                match, translation=translation, project_root=PROJECT_DIR)
            if not text and translation != "ak":
                text = verse_lookup.reference_text(
                    match, translation="en", project_root=PROJECT_DIR)
        self._active_preview_match = self._snapshot_match(match, text)
        self.preview.set_passage(reference, text)
        self.output_reference.setText("STAGED: " + reference)
        self.output_verses = self._build_slides(match, text)
        self.output_index = 0
        self._refresh_output()

    def _present_match(self, match) -> None:
        reference = self._reference(match)
        translation = self._match_translation(match, self.translation)
        resolved = getattr(match, "passage_text", "") or (
            verse_lookup.reference_text(
                match, translation=translation, project_root=PROJECT_DIR))
        if not resolved and translation != "ak":
            resolved = verse_lookup.reference_text(
                match, translation="en", project_root=PROJECT_DIR)
        # Stage and show the passage immediately - never block on HTTP.
        self._stage(match, passage_text=resolved)
        if self._live_locked:
            self._set_live_status("Live locked")
            self.status_bar.setText(
                f"Live locked - staged in Preview only: {reference}")
            return
        self._set_live_status("sending to LIVE...")
        self.status_bar.setText(f"Sending to LP Ghana Live: {reference} ...")
        if self.action_worker is not None and self.action_worker.isRunning():
            return
        self._start_projection_worker(match, resolved)

    def _on_action_done(self, action: str, result) -> None:
        result = result if isinstance(result, dict) else {}
        if action == "push":
            if result.get("locked"):
                self._set_live_status("Live locked")
                self.status_bar.setText(
                    "Live locked - projection blocked; Preview kept")
                return
            if result.get("ok"):
                self.output_badge.setText("PREVIEW - LP Ghana")
                self._set_live_status("pushed to LP Ghana LIVE")
                self.status_bar.setText(
                    f"Sent to LP Ghana Live: {result.get('reference', '')}")
            elif self._local_live_active():
                # A direct monitor is already showing the verse: a missing
                # Remote API must not look like a failed projection.
                display = int(self._live_screen) + 1
                self._set_live_status("remote offline - local Live active")
                self.status_bar.setText(
                    f"Remote LP Ghana unavailable; Audience Live remains on "
                    f"Display {display}")
            else:
                self._set_live_status("LIVE FAILED")
                self.status_bar.setText(
                    f"LP Ghana LIVE error: {result.get('message', 'unknown')}")
        elif action == "audience_theme":
            if result.get("ok"):
                label = self.audience_selection.get("label", "Audience theme")
                self.status_bar.setText(f"Audience theme active on second screen: {label}")
            else:
                self.status_bar.setText(
                    "Audience theme installed; LP Ghana is not connected yet")
        elif action == "emphasis":
            if not result.get("ok", True):
                self.status_bar.setText(
                    f"Second-screen emphasis unavailable: "
                    f"{result.get('message', 'unknown')}")
        elif action == "progress":
            if not result.get("ok", True):
                self.status_bar.setText(
                    f"Slide control unavailable: {result.get('message', '')}")

    def _present_selected_verse(self) -> None:
        match = self._browser_match()
        if match is not None:
            self._present_match(match)

    # ------------------------------------------------------------------
    # Scripture browser + live listener search hand-off
    # ------------------------------------------------------------------
    def _on_manual_search_edited(self, _text: str = "") -> None:
        """Typing in the search bar suspends listener-driven updates."""
        self._browser_manual_override = True

    def eventFilter(self, obj, event) -> bool:
        # Focusing or clicking into the search bar also means manual browsing.
        if (obj is getattr(self, "search_box", None) and event.type() in
                (QEvent.Type.FocusIn, QEvent.Type.MouseButtonPress)):
            self._browser_manual_override = True
        return super().eventFilter(obj, event)

    @staticmethod
    def _find_book_id(name: str) -> Optional[int]:
        needle = str(name or "").strip().casefold()
        if not needle:
            return None
        books = parser_module.list_books()
        for book_id, english, akan in books:
            if needle in (english.casefold(), akan.casefold()):
                return book_id
        for book_id, english, akan in books:
            if (needle in english.casefold() or english.casefold() in needle or
                    needle in akan.casefold() or akan.casefold() in needle):
                return book_id
        return None

    def _sync_browser_search(self, query: str, *, book=None, chapter=None,
                             verse=None) -> None:
        """Mirror a listener's candidate lookup in the browser controls.

        Only display state changes: the search input, book/chapter selectors
        and verse highlight are updated, but nothing is staged or projected.
        Manual browsing always wins, including mid-typing.
        """
        if self._browser_manual_override or self.search_box.hasFocus():
            return
        query = " ".join(str(query or "").split())
        if not query:
            return
        if query == self._last_search_sync and book is None:
            return
        self._last_search_sync = query

        self.search_box.blockSignals(True)
        self.search_box.setText(query)
        self.search_box.blockSignals(False)

        if book is not None:
            book_id = self._find_book_id(str(book))
            if book_id is not None:
                index = self.book_combo.findData(book_id)
                if index >= 0:
                    self.book_combo.blockSignals(True)
                    self.book_combo.setCurrentIndex(index)
                    self.book_combo.blockSignals(False)
        if chapter is not None:
            try:
                value = max(1, min(150, int(chapter)))
            except (TypeError, ValueError):
                value = None
            if value is not None:
                self.chapter_spin.blockSignals(True)
                self.chapter_spin.setValue(value)
                self.chapter_spin.blockSignals(False)

        # Repopulate and highlight silently: listener lookups must never
        # stage a browser verse or overwrite the detected passage.
        self.verse_list.blockSignals(True)
        try:
            self._populate_chapter()
            if verse is not None:
                try:
                    target = int(verse)
                except (TypeError, ValueError):
                    target = None
                if target is not None:
                    for row in range(self.verse_list.count()):
                        item = self.verse_list.item(row)
                        if int(item.data(Qt.ItemDataRole.UserRole) or 0) == target:
                            self.verse_list.setCurrentRow(row)
                            break
        finally:
            self.verse_list.blockSignals(False)

    def _populate_books(self) -> None:
        self.book_combo.clear()
        for book_id, english, akan in parser_module.list_books():
            self.book_combo.addItem(f"{english}  /  {akan}", book_id)

    def _browser_match(self) -> Optional[object]:
        book_id = self.book_combo.currentData()
        if not book_id:
            return None
        book = parser_module.BOOKS.get(int(book_id))
        item = self.verse_list.currentItem()
        if item is None and self.verse_list.count():
            item = self.verse_list.item(0)
        if book is None or item is None:
            return None
        verse_no = int(item.data(Qt.ItemDataRole.UserRole) or 0)
        if not verse_no:
            return None
        return SimpleNamespace(
            book=book.english, chapter=int(self.chapter_spin.value()),
            verse=verse_no, end_verse=None,
            search_text=f"{book.english} {self.chapter_spin.value()}:{verse_no}",
            akan_display=f"{book.akan()} {self.chapter_spin.value()}:{verse_no}",
            language="ak" if self.translation != "en" else "en", dual=False)

    def _populate_chapter(self) -> None:
        translation = self.translation_combo.currentData() or "en"
        self.translation = translation
        book_id = self.book_combo.currentData()
        if not book_id:
            return
        book = parser_module.BOOKS.get(int(book_id))
        if book is None:
            return
        needle = self.search_box.text().strip().casefold()
        self.verse_list.clear()
        for verse_no, text in verse_lookup.chapter_verses(
                book.english, int(self.chapter_spin.value()),
                translation=translation, project_root=PROJECT_DIR):
            if needle and needle not in text.casefold() and \
                    needle not in f"{book.english} {self.chapter_spin.value()}:{verse_no}".casefold():
                continue
            item = QListWidgetItem(f"{verse_no}. {text}")
            item.setData(Qt.ItemDataRole.UserRole, verse_no)
            self.verse_list.addItem(item)
        # Always select a verse so Preview / Present buttons work immediately.
        if self.verse_list.count() and self.verse_list.currentRow() < 0:
            self.verse_list.setCurrentRow(0)

    def _stage_selected_verse(self) -> None:
        match = self._browser_match()
        if match is not None:
            self._stage(match)

    def _queue_selected_verse(self) -> None:
        match = self._browser_match()
        if match is not None:
            self._queue_match(match)

    # ------------------------------------------------------------------
    # Main output controls
    # ------------------------------------------------------------------
    def _refresh_output(self) -> None:
        if not self.output_verses:
            self.output_text.clear()
            self.output_text._passage = ""
            self._sync_direct_outputs(live=False, preview=True)
            return
        self.output_text.set_passage(
            "", self.output_verses[self.output_index], show_reference=False)
        self._sync_direct_outputs(live=False, preview=True)

    def _change_slide(self, direction: int) -> None:
        if getattr(self, "_slides_active", False):
            # Top-bar Previous/Next follows deck slides while slides are live.
            self._step_slide(direction)
            return
        if getattr(self, "_songs_active", False):
            # ...or song stanzas while a song is the staged content.
            self._step_stanza(direction)
            return
        if not self.output_verses:
            return
        # Next/Previous always moves to another slide: drop old emphasis.
        self._reset_emphasis()
        self.output_index = (self.output_index + direction) % len(self.output_verses)
        self._refresh_output()
        self.status_bar.setText(
            f"Slide {self.output_index + 1}/{len(self.output_verses)}")
        if self._live_locked:
            self.status_bar.setText(
                f"Live locked - Preview slide {self.output_index + 1}/"
                f"{len(self.output_verses)} only")
            return
        # Move LP Ghana's live controller off-thread; retry=True allows a
        # 401 to trigger login instead of silently doing nothing. Skip the
        # network call entirely when offline so buttons still work locally.
        if (not getattr(self, "_slides_active", False) and not self.config.dry_run
                and dispatcher_module.LPGhanaDispatcher(
                self.config.host, token=self.config.token,
                timeout=0.4).check_connection().get("connected")):
            if self.action_worker is not None and self.action_worker.isRunning():
                return
            worker = StudioActionWorker(
                "progress", self._progress_request,
                "next" if direction > 0 else "previous")
            worker.done.connect(self._on_action_done)
            self.action_worker = worker
            worker.start()

    def _progress_request(self, action: str) -> dict:
        """Move LP Ghana's live slide; return a plain status dict."""
        try:
            response = self.dispatcher._request(
                "POST", "controller/progress", json_body={"action": action})
            ok = bool(response is not None and getattr(response, "ok", False))
            return {"ok": ok,
                    "message": "" if ok else "LP Ghana controller did not respond"}
        except Exception as exc:
            return {"ok": False, "message": str(exc)}

    def _push_current_live(self) -> None:
        match = self._browser_match() or (
            self.detections[0] if self.detections else None)
        if match is not None:
            self._present_match(match)
