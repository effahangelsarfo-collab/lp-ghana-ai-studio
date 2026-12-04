# -*- coding: utf-8 -*-
"""Church song library, stanza parser and offline bulk importers.

Qt-free on purpose: every helper is safe to call from the GUI thread and can be
unit tested without a display.  The library is one bounded JSON file inside a
``songs/`` directory next to the studio so Desktop and workspace copies stay
independent.
"""
from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path
from typing import Dict, List, Optional

import paths

PROJECT_ROOT = paths.bundled_dir()
# Development paths are unchanged; frozen builds use %APPDATA% and seed the
# bundled starter song library on first run.
SONGS_FILE = paths.user_file("songs/songs.json", seed="songs/songs.json")
SONGS_DIR = SONGS_FILE.parent

MAX_SONGS = 1000
MAX_STANZAS = 200
MAX_TITLE_CHARS = 160
MAX_CATEGORY_CHARS = 80
MAX_LABEL_CHARS = 60
MAX_STANZA_CHARS = 8000
DEFAULT_CATEGORY = "General"

_LABEL_LINE = re.compile(r"^\s*\[([^\[\]]{1,60})\]\s*$")
_GENERIC_SHEET = re.compile(r"^(sheet|worksheet)\s*\d*$", re.IGNORECASE)
COMMON_SECTIONS = ("Verse 1", "Chorus", "Verse 2", "Bridge", "Outro")


def normalise_section_label(value: object) -> str:
    """Use canonical spelling for common section labels."""
    text = _clean(value, MAX_LABEL_CHARS)
    for label in COMMON_SECTIONS:
        if text.casefold() == label.casefold():
            return label
    return text or "Stanza"


def _clean(value: object, limit: int) -> str:
    text = str(value if value is not None else "").replace("\r\n", "\n")
    return text.replace("\r", "\n").strip()[:limit]


def parse_lyrics(text: object) -> List[Dict[str, str]]:
    """Split lyrics on blank lines or ``[Verse 1]`` / ``[Chorus]`` tags."""
    raw = str(text if text is not None else "").replace("\r\n", "\n")
    raw = raw.replace("\r", "\n")
    result: List[Dict[str, str]] = []
    label: Optional[str] = None
    lines: List[str] = []

    def commit() -> None:
        body = "\n".join(line for line in lines if line).strip()
        if body:
            result.append({"label": normalise_section_label(
                label or f"Stanza {len(result) + 1}"),
                "text": body[:MAX_STANZA_CHARS]})
        lines.clear()

    for line in raw.split("\n"):
        stripped = line.strip()
        match = _LABEL_LINE.match(line)
        if match:
            commit()
            label = _clean(match.group(1), MAX_LABEL_CHARS)
            continue
        if not stripped:
            commit()
            label = None
            continue
        lines.append(stripped)
    commit()
    return result[:MAX_STANZAS]


def format_lyrics(song: object) -> str:
    """Rebuild editor-friendly lyrics from structured stanzas."""
    data = song if isinstance(song, dict) else {}
    blocks = []
    for stanza in data.get("stanzas") or []:
        if not isinstance(stanza, dict):
            continue
        label = _clean(stanza.get("label"), MAX_LABEL_CHARS)
        body = _clean(stanza.get("text"), MAX_STANZA_CHARS)
        if body:
            blocks.append(f"[{label}]\n{body}" if label else body)
    return "\n\n".join(blocks)


def normalise_song(value: object) -> Dict[str, object]:
    """Coerce any value into a bounded song with structured stanzas."""
    data = value if isinstance(value, dict) else {}
    raw_stanzas = data.get("stanzas")
    stanzas: List[Dict[str, str]] = []
    if isinstance(raw_stanzas, (list, tuple)):
        for entry in raw_stanzas[:MAX_STANZAS]:
            if not isinstance(entry, dict):
                continue
            body = _clean(entry.get("text"), MAX_STANZA_CHARS)
            if not body:
                continue
            stanzas.append({
                "label": normalise_section_label(
                    entry.get("label") or f"Stanza {len(stanzas) + 1}"),
                "text": body,
            })
    if not stanzas and data.get("lyrics"):
        stanzas = parse_lyrics(data.get("lyrics"))
    return {
        "title": _clean(data.get("title"), MAX_TITLE_CHARS) or "Untitled Song",
        "category": _clean(data.get("category"), MAX_CATEGORY_CHARS)
                    or DEFAULT_CATEGORY,
        "stanzas": stanzas,
    }


def load_songs(path: object = None) -> List[Dict[str, object]]:
    """Load songs safely; missing/corrupt files give an empty library."""
    target = Path(path) if path is not None else SONGS_FILE
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return []
    entries = raw.get("songs") if isinstance(raw, dict) else raw
    if not isinstance(entries, (list, tuple)):
        return []
    return [normalise_song(entry) for entry in entries[:MAX_SONGS]
            if isinstance(entry, dict)]


def save_songs(songs: List[Dict[str, object]],
               path: object = None) -> Optional[Path]:
    """Atomically persist the library; return path or ``None`` on error."""
    target = Path(path) if path is not None else SONGS_FILE
    payload = {
        "version": 1,
        "songs": [normalise_song(song) for song in (songs or [])[:MAX_SONGS]],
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


def _fold(value: object) -> str:
    text = unicodedata.normalize("NFKD", str(value or ""))
    return "".join(char for char in text if not unicodedata.combining(char)
                   ).casefold()


def filter_songs(songs: List[Dict[str, object]], query: object = "",
                 category: object = None) -> List[Dict[str, object]]:
    """Filter by title, category/language or any lyric text."""
    needle = _fold(query).strip()
    wanted = _fold(category).strip()
    result = []
    for song in songs:
        # Keep the original dictionary so callers can edit/delete by identity.
        clean = song if isinstance(song, dict) and "stanzas" in song else (
            normalise_song(song))
        if wanted and wanted not in ("all", "any") and _fold(
                clean["category"]) != wanted:
            continue
        if not needle:
            result.append(clean)
            continue
        haystack = [clean["title"], clean["category"]]
        haystack.extend(stanza["text"] for stanza in clean["stanzas"])
        if any(needle in _fold(part) for part in haystack):
            result.append(clean)
    return result


def categories(songs: List[Dict[str, object]]) -> List[str]:
    """Sorted unique categories for the filter combo."""
    found = {normalise_song(song)["category"] for song in songs}
    return sorted(found, key=str.casefold)


def song_text(stanza: object) -> str:
    """Projection-safe text for one stanza."""
    clean = stanza if isinstance(stanza, dict) else {}
    text = _clean(clean.get("text"), MAX_STANZA_CHARS)
    return text or _clean(clean.get("label"), MAX_LABEL_CHARS) or " "


def stanza_reference(song: object, stanza: object, index: int = 0,
                     count: int = 1) -> str:
    """Gold header shown above a projected stanza."""
    title = _clean((song or {}).get("title"), MAX_TITLE_CHARS) or "Song"
    label = _clean((stanza or {}).get("label"), MAX_LABEL_CHARS)
    if not label:
        label = f"Stanza {index + 1}"
    if count <= 1:
        return f"{title} - {label}"
    return f"{title} - {label} ({index + 1}/{count})"


def unique_song_title(existing: List[Dict[str, object]],
                      base: object) -> str:
    """Avoid overwriting a song when bulk importing duplicate titles."""
    wanted = _clean(base, MAX_TITLE_CHARS) or "Untitled Song"
    taken = {_fold(song.get("title", "")) for song in existing}
    if _fold(wanted) not in taken:
        return wanted
    for number in range(2, MAX_SONGS + 2):
        candidate = f"{wanted} ({number})"
        if _fold(candidate) not in taken:
            return candidate
    return wanted[:MAX_TITLE_CHARS - 8] + " (import)"


def merge_songs(existing: List[Dict[str, object]],
                incoming: List[Dict[str, object]]) -> List[Dict[str, object]]:
    """Append imported songs without replacing same-titled originals."""
    combined = [normalise_song(song) for song in existing]
    for song in incoming:
        if len(combined) >= MAX_SONGS:
            break
        clean = normalise_song(song)
        clean["title"] = unique_song_title(combined, clean["title"])
        combined.append(clean)
    return combined


def openpyxl_available(library: object = None) -> bool:
    """Safe optional dependency probe; never raises."""
    try:
        module = library if library is not None else __import__("openpyxl")
        return bool(getattr(module, "load_workbook", None))
    except (ImportError, AttributeError, TypeError):
        return False


def import_xlsx(path: object, *, library: object = None) -> Dict[str, object]:
    """Import one song per worksheet.

    ``library`` is injectable so the importer can be tested without openpyxl.
    A missing library returns a clear message instead of raising.
    """
    target = Path(path)
    try:
        module = library if library is not None else __import__("openpyxl")
        workbook = module.load_workbook(
            str(target), data_only=True, read_only=True)
    except (ImportError, OSError, ValueError, TypeError, AttributeError) as exc:
        return {"ok": False, "songs": [],
                "message": f"Excel import unavailable: {exc}"}

    songs: List[Dict[str, object]] = []
    try:
        for sheet in workbook.worksheets:
            lines: List[str] = []
            try:
                rows = sheet.iter_rows(values_only=True)
            except AttributeError:
                rows = []
            for row in rows:
                cells = [str(cell).strip() for cell in row
                         if cell is not None and str(cell).strip()]
                if cells:
                    lines.append(" ".join(cells))
            if not lines:
                continue
            title = _clean(getattr(sheet, "title", ""), MAX_TITLE_CHARS)
            if _GENERIC_SHEET.match(title) and len(lines[0]) <= 80:
                title = lines.pop(0)
            if not title:
                title = "Untitled Song"
            songs.append(normalise_song({
                "title": title,
                "category": DEFAULT_CATEGORY,
                "lyrics": "\n".join(lines),
            }))
            if len(songs) >= MAX_SONGS:
                break
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        return {"ok": False, "songs": songs,
                "message": f"Excel sheet could not be read: {exc}"}
    finally:
        try:
            workbook.close()
        except Exception:
            pass
    if not songs:
        return {"ok": False, "songs": [],
                "message": "No lyrics found in the workbook sheets"}
    return {"ok": True, "songs": songs,
            "message": f"Imported {len(songs)} song(s) from workbook sheets"}


def import_text_files(paths, *, category: object = None) -> Dict[str, object]:
    """Import many ``.txt`` lyric sheets; filename becomes the title."""
    songs: List[Dict[str, object]] = []
    skipped: List[str] = []
    for path in paths:
        target = Path(path)
        try:
            raw = target.read_text(encoding="utf-8", errors="replace")
        except OSError:
            skipped.append(target.name)
            continue
        stanzas = parse_lyrics(raw)
        if not stanzas:
            skipped.append(target.name)
            continue
        songs.append(normalise_song({
            "title": target.stem,
            "category": _clean(category, MAX_CATEGORY_CHARS)
                        or DEFAULT_CATEGORY,
            "stanzas": stanzas,
        }))
        if len(songs) >= MAX_SONGS:
            break
    message = f"Imported {len(songs)} song(s) from text sheets"
    if skipped:
        message += f"; skipped {len(skipped)} empty/unreadable file(s)"
    return {"ok": bool(songs), "songs": songs, "message": message}


def import_folder(path: object, *, category: object = None) -> Dict[str, object]:
    """Recursively import every ``.txt`` lyric sheet in a folder."""
    root = Path(path)
    if not root.is_dir():
        return {"ok": False, "songs": [],
                "message": "That folder is not available"}
    files = sorted(root.rglob("*.txt"), key=lambda entry: str(entry).casefold())
    return import_text_files(files, category=category)
