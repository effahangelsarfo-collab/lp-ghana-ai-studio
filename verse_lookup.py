# -*- coding: utf-8 -*-
"""Verse text lookup for the unified studio.

Loads the bundled English (KJV) and Akan/Twi Bible sources lazily and exposes
chapter/verse text plus chapter listings for the scripture browser. No network
call is needed to populate the studio panes; LP Ghana still owns projection.
"""
from __future__ import annotations

import json
import re
import sys
import threading
import unicodedata
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import paths
import scripture_parser as parser_module

# (book_reference_id, chapter, verse) -> text
_CACHE: Dict[str, Dict[Tuple[int, int, int], str]] = {}
_LOCK = threading.Lock()

TRANSLATIONS = (
    ("en", "English - King James Version"),
    ("ak", "Akan Twi - Twerɛ Kronkron"),
    ("akuapem", "Akan Twi - Akuapem Bible"),
)


def _root(project_root: Optional[Path] = None) -> Path:
    if project_root is not None:
        return Path(project_root)
    return paths.bundled_dir()


def _load_english(project_root: Optional[Path] = None):
    key = "en"
    with _LOCK:
        if key in _CACHE:
            return _CACHE[key]
        path = _root(project_root) / "data" / "akan_bibles" / "raw" / "KJV.zefania.xml"
        result: Dict[Tuple[int, int, int], str] = {}
        try:
            tree = ET.parse(path)
            for book in tree.getroot().findall("BIBLEBOOK"):
                try:
                    book_id = int(book.attrib.get("bnumber", "0"))
                except ValueError:
                    continue
                for chapter in book.findall("CHAPTER"):
                    try:
                        chapter_no = int(chapter.attrib.get("cnumber", "0"))
                    except ValueError:
                        continue
                    for verse in chapter.findall("VERS"):
                        try:
                            verse_no = int(verse.attrib.get("vnumber", "0"))
                        except ValueError:
                            continue
                        text = "".join(verse.itertext()).strip()
                        if text:
                            result[(book_id, chapter_no, verse_no)] = text
        except Exception:
            pass
        _CACHE[key] = result
        return result


def _load_akan(project_root: Optional[Path] = None, dialect: str = "ak"):
    key = "akuapem" if dialect == "akuapem" else "ak"
    with _LOCK:
        if key in _CACHE:
            return _CACHE[key]
        filename = ("akan_verses_akuapem.json" if key == "akuapem"
                    else "akan_verses.json")
        path = (_root(project_root) / "data" / "akan_bibles" /
                "processed" / filename)
        result: Dict[Tuple[int, int, int], str] = {}
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            for book in payload.get("books", []):
                english_name = book.get("book", "")
                book_row = parser_module.BOOK_BY_ENGLISH.get(english_name)
                if book_row is None:
                    continue
                for chapter in book.get("chapters", []):
                    chapter_no = int(chapter.get("chapter", 0))
                    for verse in chapter.get("verses", []):
                        verse_no = int(verse.get("verse", 0))
                        text = str(verse.get("text", "")).strip()
                        if text:
                            result[(book_row.id, chapter_no, verse_no)] = text
        except Exception:
            pass
        _CACHE[key] = result
        return result


def book_id(book: str) -> Optional[int]:
    """Resolve a canonical English or Akan book name to its reference id."""
    row = parser_module.BOOK_BY_ENGLISH.get(book)
    if row is not None:
        return row.id
    folded = parser_module.normalize(book)
    english = parser_module.AKAN_TO_ENGLISH.get(folded)
    row = parser_module.BOOK_BY_ENGLISH.get(english or "")
    return row.id if row else None


def verse_text(book: str, chapter: int, verse: int, *,
               translation: str = "en",
               project_root: Optional[Path] = None) -> str:
    """Return one verse's text, or an empty string when unavailable."""
    book_no = book_id(book)
    if not book_no:
        return ""
    table = (_load_english(project_root) if translation == "en"
             else _load_akan(project_root, translation))
    return table.get((book_no, int(chapter), int(verse)), "")


def chapter_verses(book: str, chapter: int, *, translation: str = "en",
                   project_root: Optional[Path] = None) -> List[Tuple[int, str]]:
    """Return ``[(verse_number, text), ...]`` for one chapter."""
    book_no = book_id(book)
    if not book_no:
        return []
    table = (_load_english(project_root) if translation == "en"
             else _load_akan(project_root, translation))
    found = [(verse, text) for (b, c, verse), text in table.items()
             if b == book_no and c == int(chapter)]
    return sorted(found)


def reference_text(match, *, translation: str = "en",
                   project_root: Optional[Path] = None) -> str:
    """Build display text for a ScriptureMatch (supports verse ranges)."""
    base = verse_text(match.book, int(match.chapter), int(match.verse),
                      translation=translation, project_root=project_root)
    end = getattr(match, "end_verse", None)
    if not end:
        return base
    extra = [verse_text(match.book, int(match.chapter), int(v),
                        translation=translation, project_root=project_root)
             for v in range(int(match.verse) + 1, int(end) + 1)]
    return " ".join([base] + [part for part in extra if part]).strip()


# ---------------------------------------------------------------------------
# Spoken-text -> verse matching (Bible quotes said without a reference)
# ---------------------------------------------------------------------------
_STOPWORDS = frozenset(
    "a an the and or but of to in on at by for from with as is are was were be "
    "been being it its he she they them his her their i you your we our this "
    "that these those not no so then than there here into out up down over "
    "under again further once when where why how all any both each few more "
    "most other some such only own same too can will just do does did done "
    "have has had shall may might must about after before between during".split())


def _fold(text: object) -> str:
    """Case/punctuation-insensitive fold that keeps Akan diacritics."""
    value = unicodedata.normalize("NFKC", str(text or "")).casefold()
    value = re.sub(r"[^0-9a-zɛɔæøåéèêëïíîıŋʃṉ’'\s]", " ", value)
    return " ".join(value.split())


def _tokens(text: object) -> List[str]:
    return [word for word in _fold(text).split()
            if len(word) > 2 and word not in _STOPWORDS]


class VerseQuote:
    """A local Bible verse matched from spoken text with no reference."""

    __slots__ = ("book_id", "book", "chapter", "verse", "text", "score",
                 "translation", "reference", "spoken")

    def __init__(self, book_id: int, book: str, chapter: int, verse: int,
                 text: str, score: float, translation: str, spoken: str):
        self.book_id = book_id
        self.book = book
        self.chapter = int(chapter)
        self.verse = int(verse)
        self.text = text
        self.score = float(score)
        self.translation = translation
        self.reference = f"{book} {chapter}:{verse}"
        self.spoken = spoken

    def __repr__(self) -> str:
        return f"VerseQuote({self.reference}, score={self.score:.1f})"


def _book_name(book_id: int) -> str:
    row = parser_module.BOOKS.get(int(book_id))
    return row.english if row else str(book_id)


def match_spoken_verse(spoken: object, *, translation: str = "en",
                       project_root: Optional[Path] = None,
                       threshold: float = 80.0) -> Optional[VerseQuote]:
    """Find the Bible verse most likely being quoted without a reference.

    Uses the bundled KJV / Akan data only - no network. A token pre-filter
    narrows 30k verses to a few hundred, then RapidFuzz scores the remainder.
    Returns ``None`` when the speech has too little signal or no good match.
    """
    spoken = str(spoken or "").strip()
    spoken_fold = _fold(spoken)
    spoken_tokens = _tokens(spoken)
    if len(spoken_fold) < 10 or not spoken_tokens:
        return None
    table = (_load_english(project_root) if translation == "en"
             else _load_akan(project_root, translation))
    if not table:
        # Try English when the requested Twi dataset is unavailable.
        if translation != "en":
            return match_spoken_verse(spoken, translation="en",
                                      project_root=project_root,
                                      threshold=threshold)
        return None

    try:
        from rapidfuzz import fuzz, process
    except Exception:
        return None

    token_set = set(spoken_tokens)
    candidates = []
    for (book_id, chapter, verse), text in table.items():
        words = _tokens(text)
        if not words:
            continue
        overlap = len(token_set.intersection(words))
        if overlap:
            # Require a meaningful share of the spoken content words.
            candidates.append(((book_id, chapter, verse), text, overlap))
    if not candidates:
        return None
    # Keep the strongest overlaps so fuzzy scoring stays fast.
    candidates.sort(key=lambda row: row[2], reverse=True)
    candidates = candidates[:600]

    best: Optional[VerseQuote] = None
    for (book_id, chapter, verse), text, overlap in candidates:
        fold_text = _fold(text)
        ratio = fuzz.ratio(spoken_fold, fold_text)
        partial = fuzz.partial_ratio(spoken_fold, fold_text)
        token_ratio = fuzz.token_set_ratio(spoken_fold, fold_text)
        # A short quote can be most of the spoken words but a small part of a
        # long verse. Partial/token-set ratios capture that; require genuine
        # word overlap as well so unrelated verses do not match on filler.
        score = max(ratio, partial * 0.97, token_ratio * 0.95)
        coverage = len(token_set.intersection(_tokens(text))) / max(1, len(token_set))
        if coverage < 0.6:
            continue
        score = min(100.0, score + min(4.0, overlap * 0.6))
        if score < threshold:
            continue
        if best is None or score > best.score:
            best = VerseQuote(book_id, _book_name(book_id), chapter, verse,
                              text, score, translation, spoken)
    return best
