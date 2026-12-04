# -*- coding: utf-8 -*-
"""Offline slide decks for LP Ghana AI Studio.

This module is deliberately Qt-free: decks are plain dictionaries persisted as
one small JSON file, and every helper is safe to call from the GUI thread
without touching widgets, timers or the network.  All deck edits are bounded so
a corrupted or hand-edited file cannot grow memory without limit.
"""
from __future__ import annotations

import json
import re
from collections import OrderedDict
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import paths

PROJECT_ROOT = paths.bundled_dir()
# Frozen builds persist decks in %APPDATA%; the bundled starter file is copied
# only when the user's deck file does not yet exist.
SLIDES_FILE = paths.user_file("slides_decks.json", seed="slides_decks.json")

MAX_DECKS = 50
MAX_SLIDES_PER_DECK = 200
MAX_TITLE_CHARS = 160
MAX_BODY_CHARS = 4000
MAX_FOOTER_CHARS = 240
MAX_NAME_CHARS = 80

TEMPLATES: "OrderedDict[str, Dict[str, str]]" = OrderedDict((
    ("announcement", {
        "title": "Announcement",
        "body": "Please take note of today's announcements.\n"
                "Details will be shared after the service.",
        "footer": "Thank you.",
    }),
    ("sermon_point", {
        "title": "Sermon Point",
        "body": "Point 1 — write the main thought here.\n"
                "Point 2 — add the supporting thought.",
        "footer": "",
    }),
    ("welcome_closing", {
        "title": "Welcome",
        "body": "Welcome to our service today.\n"
                "We are glad you are here.",
        "footer": "Let us worship together.",
    }),
    ("giving_info", {
        "title": "Giving & Information",
        "body": "Giving is available at the exits.\n"
                "Please follow the usher's guidance.",
        "footer": "God bless you.",
    }),
))


def template_choices() -> List[Tuple[str, str]]:
    """Stable ``(key, label)`` list for the template combo box."""
    labels = {
        "announcement": "Announcement",
        "sermon_point": "Sermon Point",
        "welcome_closing": "Welcome / Closing",
        "giving_info": "Giving / Info",
    }
    return [(key, labels.get(key, key.title())) for key in TEMPLATES]


def template_slide(key: object) -> Dict[str, str]:
    """Return a fresh copy of a starter template."""
    spec = TEMPLATES.get(str(key or "").strip().casefold())
    if spec is None:
        spec = next(iter(TEMPLATES.values()))
    return normalise_slide(spec)


def _clean_text(value: object, limit: int) -> str:
    text = str(value if value is not None else "").replace("\r\n", "\n")
    text = text.replace("\r", "\n").strip()
    return text[:limit]


def normalise_slide(value: object) -> Dict[str, str]:
    """Coerce any value into a bounded ``title/body/footer`` slide."""
    data = value if isinstance(value, dict) else {}
    return {
        "title": _clean_text(data.get("title"), MAX_TITLE_CHARS),
        "body": _clean_text(data.get("body"), MAX_BODY_CHARS),
        "footer": _clean_text(data.get("footer"), MAX_FOOTER_CHARS),
    }


def normalise_deck(value: object) -> Dict[str, object]:
    """Coerce any value into a bounded deck with a bounded slide list."""
    data = value if isinstance(value, dict) else {}
    raw_name = _clean_text(data.get("name"), MAX_NAME_CHARS)
    raw_slides = data.get("slides")
    slides = []
    if isinstance(raw_slides, (list, tuple)):
        for entry in raw_slides[:MAX_SLIDES_PER_DECK]:
            if isinstance(entry, dict):
                slides.append(normalise_slide(entry))
    return {
        "name": raw_name or "Untitled Deck",
        "slides": slides,
        "loop": bool(data.get("loop", False)),
    }


def default_decks() -> List[Dict[str, object]]:
    """A useful first-run deck instead of an empty workspace."""
    return [normalise_deck({
        "name": "Service Slides",
        "loop": False,
        "slides": [template_slide("welcome_closing")],
    })]


def load_decks(path: object = None) -> List[Dict[str, object]]:
    """Load decks safely; missing/corrupt files fall back to a starter deck."""
    target = Path(path) if path is not None else SLIDES_FILE
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return default_decks()
    entries = raw.get("decks") if isinstance(raw, dict) else raw
    if not isinstance(entries, (list, tuple)):
        return default_decks()
    decks = [normalise_deck(entry) for entry in entries[:MAX_DECKS]
             if isinstance(entry, dict)]
    return decks or default_decks()


def save_decks(decks: List[Dict[str, object]],
               path: object = None) -> Optional[Path]:
    """Atomically write the deck file; return its path, or ``None`` on error."""
    target = Path(path) if path is not None else SLIDES_FILE
    payload = {
        "version": 1,
        "decks": [normalise_deck(deck) for deck in (decks or [])[:MAX_DECKS]],
    }
    temporary = target.with_name(target.name + ".tmp")
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8")
        temporary.replace(target)
    except (OSError, TypeError, ValueError):
        try:
            temporary.unlink()
        except OSError:
            pass
        return None
    return target


def new_deck(name: object = "",
             template_key: object = None) -> Dict[str, object]:
    """Create one deck, optionally seeded with a template slide."""
    clean = _clean_text(name, MAX_NAME_CHARS) or "New Deck"
    slide = template_slide(template_key) if template_key else normalise_slide({})
    return normalise_deck({
        "name": clean,
        "loop": False,
        "slides": [slide] if (slide["title"] or slide["body"]) else [],
    })


def unique_deck_name(decks: List[Dict[str, object]], base: object) -> str:
    """Return ``base`` or ``base Copy 2`` ... without colliding."""
    wanted = _clean_text(base, MAX_NAME_CHARS) or "New Deck"
    existing = {str(deck.get("name", "")) for deck in decks}
    if wanted not in existing:
        return wanted
    for number in range(2, MAX_DECKS + 2):
        candidate = f"{wanted} Copy {number}"
        if candidate not in existing:
            return candidate
    return wanted[:MAX_NAME_CHARS - 8] + " Copy"


def slide_reference(slide: object, deck: object = None, *,
                    index: int = 0, count: int = 1) -> str:
    """Text shown in the gold reference header for one slide."""
    clean = normalise_slide(slide)
    title = clean["title"]
    if title:
        return title
    if deck is not None and str(deck.get("name", "") or "").strip():
        return f"{deck['name']} {index + 1}/{max(1, count)}"
    return "Slide"


def slide_text(slide: object) -> str:
    """Body + footer text sent to the shared scripture projection renderer."""
    clean = normalise_slide(slide)
    parts = [clean["body"]]
    if clean["footer"]:
        parts.append(clean["footer"])
    text = "\n".join(part for part in parts if part).strip()
    return text or clean["title"] or " "


def split_body(text: object) -> List[str]:
    """Split a long body into calm chunks for manual slide creation.

    Blank lines and ``---``/``===`` separators win.  A single unbroken block is
    grouped into chunks of at most four lines so each projected slide stays
    readable in both Full Screen and Lower Third modes.
    """
    raw = str(text if text is not None else "").replace("\r\n", "\n")
    raw = raw.replace("\r", "\n")
    chunks: List[List[str]] = []
    buffer: List[str] = []
    for line in raw.split("\n"):
        stripped = line.strip()
        if not stripped or re.fullmatch(r"[-=*_]{3,}", stripped):
            if buffer:
                chunks.append(buffer)
                buffer = []
            continue
        buffer.append(stripped)
    if buffer:
        chunks.append(buffer)
    if len(chunks) == 1 and len(chunks[0]) > 4:
        lines = chunks[0]
        chunks = [lines[i:i + 4] for i in range(0, len(lines), 4)]
    return ["\n".join(chunk) for chunk in chunks[:MAX_SLIDES_PER_DECK]]


def numbered_title(title: object, index: int, count: int) -> str:
    """Add ``(n/N)`` only when a split produced more than one slide."""
    base = _clean_text(title, MAX_TITLE_CHARS) or "Slide"
    if count <= 1:
        return base
    return f"{base} ({index + 1}/{count})"


def moved_slide(decks: List[Dict[str, object]], deck_index: int,
                source: int, target: int) -> bool:
    """Move one slide inside a deck; return ``False`` if the move is invalid."""
    if not (0 <= deck_index < len(decks)):
        return False
    slides = decks[deck_index].get("slides")
    if not isinstance(slides, list) or not (0 <= source < len(slides)):
        return False
    target = max(0, min(int(target), len(slides) - 1))
    if target == source:
        return False
    slides.insert(target, slides.pop(source))
    return True
