# -*- coding: utf-8 -*-
"""
Fuzzy Scripture & Intent Parser for LP Ghana
===========================================

Turns a *live ASR transcript* (English, Akan/Twi, or code-switched) into a
structured scripture reference and an HTTP payload for LP Ghana's local Remote
API, ready to be dropped into the live listener loop.

Pipeline
--------
    ASR text -> normalise/fold diacritics -> exact + rapidfuzz book match
            -> chapter/verse regex + spoken-number conversion
            -> intent (English / Akan / dual)
            -> COMMAND GATE (AUTO-LIVE vs PREVIEW)
            -> ScriptureMatch -> /api/v2/controller/display-bible payload

Command Gate (Phase 4)
----------------------
A scripture reference is only allowed to interrupt the Live display when an
explicit directive appears *near the book name* (10 words before / 4 after):

  English : turn to, open to, let's read, read, go to, look at
  Akan    : yɛnkan (yenkan), kan, bue, kɔ (ko), hwɛ (hwe)

Anything else -- "John 3:16 was written by ..." -- is a passive mention and is
classified ``PREVIEW``. ``parse_with_intent()`` returns ``(match, CommandIntent)``
and ``build_api_payload(..., target='auto')`` emits ``target: live|preview`` for
``lp_dispatcher.py``.

Design notes
------------
* The 66-book table is taken from LP Ghana's authoritative
  ``openlp/plugins/bibles/lib/akan_books.py`` (book_reference_id 1..66, Asante
  Twi / Akuapem Twi / Fante). It is embedded here so this module is standalone.
* Two preacher-facing names from the deployment's ``INITIAL_PROMPT`` override
  the printed-Bible forms in :data:`ENGLISH_TO_AKAN`:
  ``Song of Solomon -> Dwom Mu Dwom`` and ``Proverbs -> Mmebusɛm``.
  The LP Ghana table names (``Awensɛm`` / ``Nkontonkro``) remain recognised
  aliases, so nothing is lost either way.
* ``rapidfuzz.process.extractOne`` is used with ``fuzz.WRatio`` and a hard
  ``score_cutoff`` of 85. Exact dictionary matches are tried first (longest
  span wins) so canonical names are never outvoted by a fuzzy near-miss.
* Twi is not a native Whisper language. The alias list absorbs the typical
  phonetic/ASCII misspellings this produces (``ɛ -> e``, ``ɔ -> o``, ``y/j``,
  dropped/swapped vowels, doubled consonants, trailing vowels).
* ``initial_prompt``-style vocabulary such as "Twerɛ Kronkron" (Holy Bible),
  "chapter", "verse", "ti", "nkyekyɛm" and all number words are blacklisted
  from book matching; without that, chapters like "ti" match "Tito" at 90%.

LP Ghana API contract (verified against ``lp_ghana_listener.LPGhanaRemote``
and ``openlp/core/api/versions/v2/controller.py``)::

    POST http://localhost:4316/api/v2/controller/display-bible
    Content-Type: application/json
    Authorization: <raw token>          # NOT "Bearer <token>"
    {
      "reference": {"book": "John", "chapter": 3, "verse": 16,
                    "end_verse": null},
      "language": "en" | "ak",
      "dual": false,
      "version": "<optional explicit bible name>"
    }

Quick start
-----------
    python scripture_parser.py --test
    python scripture_parser.py --text "Yɛnkan Yohane ti 3 nkyekyɛm 16"
    python scripture_parser.py --text "John 3:16" --dry-run
    python scripture_parser.py --text "Yohane 3:16" --send   # needs LP Ghana

Hook into the live listener (in ``lp_ghana_listener.py``, e.g. inside
``Listener._maybe_project`` or ``VerseExtractor.extract``)::

    from scripture_parser import parse_to_payload, send_to_lp_ghana
    payload = parse_to_payload(transcript)
    if payload:
        send_to_lp_ghana(payload, token=token, dry_run=False)
"""

from __future__ import annotations

import argparse
import io
import json
import os
import re
import sys
import threading
import unicodedata
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

# ---------------------------------------------------------------------------
# Global UTF-8 stdio reconfiguration (entry point)
# ---------------------------------------------------------------------------
# On Windows the console defaults to a legacy ANSI codepage (e.g. cp1252),
# which cannot encode Akan characters such as ɛ (U+025B) and ɔ (U+025C).
# ``test_suite()`` and the CLI below print Bible names like "Mmebusɛm", which
# raises ``UnicodeEncodeError: 'charmap' codec can't encode character ...``.
# Rewrapping stdout/stderr in UTF-8 TextIOWrappers here makes every print()
# in this module UTF-8 safe.
#
# IMPORTANT: we use ``stream.detach()`` (not ``stream.buffer``) to obtain the
# underlying binary buffer. Wrapping ``stream.buffer`` directly leaves the old
# TextIOWrapper owning that buffer; once it is garbage-collected it *closes*
# the shared buffer, which then breaks the new wrapper with
# "ValueError: I/O operation on closed file." ``detach()`` transfers ownership
# cleanly. We also keep a reference to the old wrappers so they are never
# collected prematurely.
#
# Guarded so it never crashes: ``sys.stdout``/``sys.stderr`` are ``None`` in a
# windowed/frozen ``.exe``, and any failure is swallowed so the module always
# imports.
_OLD_STD_STREAMS = []
_UTF8_STREAMS_OK = set()


def _apply_utf8_reconfigure() -> None:
    """Primary UTF-8 fix: reconfigure stdout/stderr at module startup.

    ``sys.stdout.reconfigure(encoding="utf-8", errors="replace")`` (and the
    stderr equivalent) is the documented Windows fix for Akan characters
    (ɛ, ɔ). Frozen builds where the streams are ``None`` or cannot be
    reconfigured fall through to the detach-based wrapper below.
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
    """Fallback for streams that do not support ``reconfigure``."""
    for _name in ("stdout", "stderr"):
        if _name in _UTF8_STREAMS_OK:
            continue                      # reconfigure() already made it UTF-8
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


_apply_utf8_reconfigure()
_reconfigure_stdio_to_utf8()

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
FUZZY_THRESHOLD = 85.0            # minimum similarity required by rapidfuzz
MAX_BOOK_WORDS = 5                # longest book name: "Nnwoma a Edikan a Esomafo"
MIN_FUZZY_LENGTH = 3              # ignore very short fuzzy candidates
MAX_CHAPTER = 150                 # sanity bound (Psalm 119 is the longest chapter)
MAX_VERSE = 176                   # Psalm 119 has 176 verses
DEFAULT_API_HOST = 'http://localhost:4316'
DISPLAY_BIBLE_ENDPOINT = '/api/v2/controller/display-bible'
DEFAULT_DIALECT = 'asante_twi'
AKAN_DIALECTS = ('asante_twi', 'akuapem_twi', 'fante')

# --- Command Gate (Phase 4) -------------------------------------------------
# A reference is only allowed to interrupt the Live display when the preacher
# explicitly asked for it. Everything else is staged in Preview for the
# operator. Triggers are normalised token sequences (see ``normalize``), so
# "Yɛnkan" is stored as "yenkan" and "let's" becomes "let s".
INTENT_AUTO_LIVE = 'AUTO-LIVE'
INTENT_PREVIEW = 'PREVIEW'
COMMAND_WINDOW_BEFORE = 10            # words before the book name
COMMAND_WINDOW_AFTER = 4              # words after the reference span

COMMAND_TRIGGERS_EN: Tuple[str, ...] = (
    'turn to', 'turn with me to', 'open to', 'open your bibles to',
    'lets read', 'let s read', 'let us read', 'read',
    'go to', 'look at',
)
COMMAND_TRIGGERS_AK: Tuple[str, ...] = (
    'yenkan', 'ma yenkan', 'kan', 'bue', 'ko', 'hwe',
)
_COMMAND_PHRASES: Tuple[Tuple[Tuple[str, ...], str, str], ...] = tuple(
    [(tuple(phrase.split()), phrase, 'en') for phrase in COMMAND_TRIGGERS_EN] +
    [(tuple(phrase.split()), phrase, 'ak') for phrase in COMMAND_TRIGGERS_AK]
)

# ---------------------------------------------------------------------------
# 1. BIBLE BOOK MAPPING DICTIONARY (66 books, 3 Akan dialects)
#    Source of truth: lp_ghana_src/openlp/plugins/bibles/lib/akan_books.py
#    (id, english, abbreviation, asante_twi, akuapem_twi, fante)
# ---------------------------------------------------------------------------
BOOK_TABLE: Tuple[Tuple[int, str, str, str, str, str], ...] = (
    (1, 'Genesis', 'Gen', 'Genesiso', 'Genesiso', 'Genesia'),
    (2, 'Exodus', 'Exo', 'Esodo', 'Esodo', 'Ekodor'),
    (3, 'Leviticus', 'Lev', 'Lewifii', 'Lewifii', 'Lewitiko'),
    (4, 'Numbers', 'Num', 'Noma', 'Noma', 'Dwumadzi'),
    (5, 'Deuteronomy', 'Deut', 'Diwuma a Edikan', 'Diwuma a Edikan', 'Osian'),
    (6, 'Joshua', 'Josh', 'Yosua', 'Yosua', 'Yosua'),
    (7, 'Judges', 'Judg', 'Atemmui', 'Atemmui', 'Atemmuo'),
    (8, 'Ruth', 'Ruth', 'Ruth', 'Ruth', 'Ruth'),
    (9, '1 Samuel', '1 Sam', '1 Samuɛl', '1 Samuɛl', '1 Samuele'),
    (10, '2 Samuel', '2 Sam', '2 Samuɛl', '2 Samuɛl', '2 Samuele'),
    (11, '1 Kings', '1 Kgs', '1 Aheman', '1 Aheman', '1 Aheneum'),
    (12, '2 Kings', '2 Kgs', '2 Aheman', '2 Aheman', '2 Aheneum'),
    (13, '1 Chronicles', '1 Chr', '1 Esiane', '1 Esiane', '1 Kronika'),
    (14, '2 Chronicles', '2 Chr', '2 Esiane', '2 Esiane', '2 Kronika'),
    (15, 'Ezra', 'Ezra', 'Esira', 'Esira', 'Esira'),
    (16, 'Nehemiah', 'Neh', 'Nehemia', 'Nehemia', 'Nehemia'),
    (17, 'Esther', 'Esth', 'Estɛa', 'Estɛa', 'Estɛa'),
    (18, 'Job', 'Job', 'Job', 'Job', 'Job'),
    (19, 'Psalms', 'Ps', 'Nwomkro', 'Nwomkro', 'Nwom'),
    (20, 'Proverbs', 'Prov', 'Nkontonkro', 'Nkontonkro', 'Nkonton'),
    (21, 'Ecclesiastes', 'Eccl', 'Nkontonkro Awarie', 'Nkontonkro Awarie', 'Okwankyerefo'),
    (22, 'Song of Solomon', 'Song', 'Awensɛm', 'Awensɛm', 'Nwontoma'),
    (23, 'Isaiah', 'Isa', 'Yesaia', 'Yesaia', 'Yesaia'),
    (24, 'Jeremiah', 'Jer', 'Yeremia', 'Yeremia', 'Yeremia'),
    (25, 'Lamentations', 'Lam', 'Yeremia Aekwɛnsɛm', 'Yeremia Aekwɛnsɛm', 'Yeremia Nsu'),
    (26, 'Ezekiel', 'Ezek', 'Esekiel', 'Esekiel', 'Esekiel'),
    (27, 'Daniel', 'Dan', 'Daniel', 'Daniel', 'Daniel'),
    (28, 'Hosea', 'Hos', 'Hosea', 'Hosea', 'Hosea'),
    (29, 'Joel', 'Joel', 'Yoel', 'Yoel', 'Yoel'),
    (30, 'Amos', 'Amos', 'Amos', 'Amos', 'Amos'),
    (31, 'Obadiah', 'Obad', 'Obadia', 'Obadia', 'Obadia'),
    (32, 'Jonah', 'Jonah', 'Yona', 'Yona', 'Yona'),
    (33, 'Micah', 'Mic', 'Mika', 'Mika', 'Mika'),
    (34, 'Nahum', 'Nah', 'Nahum', 'Nahum', 'Nahum'),
    (35, 'Habakkuk', 'Hab', 'Habakuk', 'Habakuk', 'Habakuk'),
    (36, 'Zephaniah', 'Zeph', 'Zefania', 'Zefania', 'Zefania'),
    (37, 'Haggai', 'Hag', 'Haggai', 'Haggai', 'Haggai'),
    (38, 'Zechariah', 'Zech', 'Zekaria', 'Zekaria', 'Zekaria'),
    (39, 'Malachi', 'Mal', 'Malaki', 'Malaki', 'Malaki'),
    (40, 'Matthew', 'Matt', 'Mateo', 'Matteo', 'Matteo'),
    (41, 'Mark', 'Mark', 'Marko', 'Marko', 'Marko'),
    (42, 'Luke', 'Luke', 'Luka', 'Luka', 'Luka'),
    (43, 'John', 'John', 'Yohane', 'Yohane', 'Yohane'),
    (44, 'Acts', 'Acts', 'Asomafo Nhomakorabea', 'Asomafo Nhomakorabea',
     'Nnwoma a Edikan a Esomafo'),
    (45, 'Romans', 'Rom', 'Romafo', 'Rom', 'Romafo'),
    (46, '1 Corinthians', '1 Cor', '1 Korintofo', '1 Korintofo', '1 Korintofo'),
    (47, '2 Corinthians', '2 Cor', '2 Korintofo', '2 Korintofo', '2 Korintofo'),
    (48, 'Galatians', 'Gal', 'Galatiafo', 'Galatiafo', 'Galatiafo'),
    (49, 'Ephesians', 'Eph', 'Efeso', 'Efeso', 'Efeso'),
    (50, 'Philippians', 'Phil', 'Filipi', 'Filipi', 'Filipi'),
    (51, 'Colossians', 'Col', 'Koloso', 'Koloso', 'Koloso'),
    (52, '1 Thessalonians', '1 Thess', '1 Ahesa', '1 Ahesa', '1 Ahesa'),
    (53, '2 Thessalonians', '2 Thess', '2 Ahesa', '2 Ahesa', '2 Ahesa'),
    (54, '1 Timothy', '1 Tim', '1 Timoteo', '1 Timoteo', '1 Timoteo'),
    (55, '2 Timothy', '2 Tim', '2 Timoteo', '2 Timoteo', '2 Timoteo'),
    (56, 'Titus', 'Titus', 'Tito', 'Tito', 'Tito'),
    (57, 'Philemon', 'Phlm', 'Filemon', 'Filemon', 'Filemon'),
    (58, 'Hebrews', 'Heb', 'Hebrefo', 'Hebrefo', 'Hebrefo'),
    (59, 'James', 'James', 'Yakobo', 'Yakobo', 'Yakobo'),
    (60, '1 Peter', '1 Pet', '1 Petɛ', '1 Petɛ', '1 Petɛ'),
    (61, '2 Peter', '2 Pet', '2 Petɛ', '2 Petɛ', '2 Petɛ'),
    (62, '1 John', '1 John', '1 Yohane', '1 Yohane', '1 Yohane'),
    (63, '2 John', '2 John', '2 Yohane', '2 Yohane', '2 Yohane'),
    (64, '3 John', '3 John', '3 Yohane', '3 Yohane', '3 Yohane'),
    (65, 'Jude', 'Jude', 'Yuda', 'Yuda', 'Yuda'),
    (66, 'Revelation', 'Rev', 'Adiyisɛm', 'Nkɔwimmu', 'Nkɔwimmu'),
)

# Preacher-facing overrides requested for the deployment (the LP Ghana table
# names above remain valid aliases).
PREFERRED_AKAN_OVERRIDES: Dict[str, str] = {
    'Song of Solomon': 'Dwom Mu Dwom',
    'Proverbs': 'Mmebusɛm',
}

# ---------------------------------------------------------------------------
# Common phonetic spelling variations / typical Whisper misspellings.
# Each entry is (variant, language-tag-of-the-spoken-form).
# Keys of the outer dict are canonical English book names.
# ---------------------------------------------------------------------------
PHONETIC_VARIANTS: Dict[str, Tuple[Tuple[str, str], ...]] = {
    'Genesis': (('Gyenesis', 'ak'), ('Jenesis', 'ak'), ('Geneses', 'ak'),
                ('Genesia', 'ak'), ('Genesis', 'en')),
    'Exodus': (('Eksodo', 'ak'), ('Exodo', 'ak'), ('Esodo', 'ak')),
    'Leviticus': (('Lewitiko', 'ak'), ('Lefitiko', 'ak'), ('Lewitikus', 'ak')),
    'Numbers': (('Noma', 'ak'), ('Dwumadzi', 'ak')),
    'Joshua': (('Yosua', 'ak'), ('Josua', 'ak'), ('Yoshua', 'ak')),
    'Judges': (('Atemmuo', 'ak'), ('Atemmui', 'ak'), ('Atemmu', 'ak')),
    '1 Samuel': (('Samuel a Edikan', 'ak'), ('1 Samuele', 'ak')),
    '2 Samuel': (('Samuel a Eto so Abien', 'ak'), ('2 Samuele', 'ak')),
    '1 Kings': (('Ahene a Edikan', 'ak'), ('1 Aheman', 'ak')),
    '2 Kings': (('Ahene a Eto so Abien', 'ak'), ('2 Aheman', 'ak')),
    '1 Chronicles': (('Kronika a Edikan', 'ak'), ('1 Esiane', 'ak')),
    '2 Chronicles': (('Kronika a Eto so Abien', 'ak'), ('2 Esiane', 'ak')),
    'Ezra': (('Esra', 'ak'), ('Esira', 'ak')),
    'Nehemiah': (('Nehemaya', 'ak'), ('Nehemia', 'ak')),
    'Esther': (('Esta', 'ak'), ('Estea', 'ak'), ('Estɛa', 'ak')),
    'Job': (('Hiob', 'ak'),),
    'Psalms': (('Nwom', 'ak'), ('Dwom', 'ak'), ('Nwomkro', 'ak'),
               ('Ndwom', 'ak'), ('Psalm', 'en'), ('Psalms', 'en')),
    'Proverbs': (('Mmebusɛm', 'ak'), ('Mmebusem', 'ak'), ('Mebusem', 'ak'),
                 ('Mmebusɛm', 'ak'), ('Nkonton', 'ak'), ('Nkontonkro', 'ak'),
                 ('Proverb', 'en')),
    'Ecclesiastes': (('Okwankyerefo', 'ak'), ('Nkontonkro Awarie', 'ak')),
    'Song of Solomon': (('Dwom Mu Dwom', 'ak'), ('Dwom mu dwom', 'ak'),
                        ('Dwom Mu Duom', 'ak'), ('Dwom Mu Ndwom', 'ak'),
                        ('Ndwom Mu Ndwom', 'ak'), ('Awensɛm', 'ak'),
                        ('Nwontoma', 'ak'), ('Song of Songs', 'en'),
                        ('Canticles', 'en'), ('Song', 'en')),
    'Isaiah': (('Yesaia', 'ak'), ('Isaaya', 'ak'), ('Yesaya', 'ak')),
    'Jeremiah': (('Yeremia', 'ak'), ('Jeremaya', 'ak'), ('Yeremiah', 'ak')),
    'Ezekiel': (('Esekiel', 'ak'), ('Ezekiel', 'en'), ('Esekel', 'ak')),
    'Daniel': (('Daniɛl', 'ak'), ('Danyel', 'ak')),
    'Hosea': (('Hoseya', 'ak'),),
    'Joel': (('Yoel', 'ak'), ('Joeli', 'ak')),
    'Jonah': (('Yona', 'ak'), ('Jona', 'ak')),
    'Micah': (('Mika', 'ak'), ('Maika', 'ak')),
    'Habakkuk': (('Habakuk', 'ak'), ('Habakuku', 'ak')),
    'Zephaniah': (('Zefania', 'ak'), ('Sefania', 'ak')),
    'Haggai': (('Hagai', 'ak'),),
    'Zechariah': (('Zekaria', 'ak'), ('Sakaria', 'ak'), ('Zakaria', 'ak')),
    'Malachi': (('Malaki', 'ak'), ('Malakai', 'ak')),
    'Matthew': (('Mateo', 'ak'), ('Matteo', 'ak'), ('Matew', 'ak'),
                ('Mathayo', 'ak'), ('Mathew', 'en')),
    'Mark': (('Marko', 'ak'), ('Marek', 'ak'), ('Marco', 'ak')),
    'Luke': (('Luka', 'ak'), ('Luko', 'ak'), ('Luk', 'en')),
    'John': (('Yohane', 'ak'), ('Yohanne', 'ak'), ('Yohani', 'ak'),
             ('Johane', 'ak'), ('Yohannes', 'ak'),
             ('Johan', 'ak'), ('Yohaneh', 'ak'), ('Jon', 'en'),
             ('John (Gospel)', 'en')),
    'Acts': (('Asomafo No Nnwuma', 'ak'), ('Asomafo Nnwuma', 'ak'),
             ('Asomafo Nhomakorabea', 'ak'), ('Asomafo Nnwuma Nhoma', 'ak'),
             ('Nnwuma', 'ak'), ('Acts of the Apostles', 'en')),
    'Romans': (('Romafo', 'ak'), ('Romanfo', 'ak'), ('Romfo', 'ak'),
               ('Roma', 'ak'), ('Rom', 'en')),
    '1 Corinthians': (('1 Korintofo', 'ak'), ('Korintofo a Edikan', 'ak'),
                      ('First Corinthians', 'en'), ('Korintofo', 'ak')),
    '2 Corinthians': (('2 Korintofo', 'ak'), ('Korintofo a Eto so Abien', 'ak'),
                      ('Second Corinthians', 'en')),
    'Galatians': (('Galatiafo', 'ak'), ('Galatifo', 'ak')),
    'Ephesians': (('Efeso', 'ak'), ('Efesofo', 'ak'), ('Efesus', 'en')),
    'Philippians': (('Filipi', 'ak'), ('Filipifo', 'ak'), ('Filippi', 'en')),
    'Colossians': (('Koloso', 'ak'), ('Kolosofo', 'ak'), ('Kolose', 'ak')),
    '1 Timothy': (('1 Timoteo', 'ak'), ('Timoteo a Edikan', 'ak')),
    '2 Timothy': (('2 Timoteo', 'ak'), ('Timoteo a Eto so Abien', 'ak')),
    'Titus': (('Tito', 'ak'), ('Tito Nhoma', 'ak')),
    'Philemon': (('Filemon', 'ak'), ('Filemom', 'ak')),
    'Hebrews': (('Hebrefo', 'ak'), ('Hebriao', 'ak'), ('Hebrifo', 'ak'),
                ('Hebrɛwfo', 'ak')),
    'James': (('Yakobo', 'ak'), ('Yakob', 'ak'), ('Jems', 'en')),
    '1 Peter': (('1 Petɛ', 'ak'), ('1 Petro', 'ak'), ('Peter a Edikan', 'ak')),
    '2 Peter': (('2 Petɛ', 'ak'), ('2 Petro', 'ak')),
    '1 John': (('1 Yohane', 'ak'), ('Yohane a Edikan', 'ak')),
    '2 John': (('2 Yohane', 'ak'), ('Yohane a Eto so Abien', 'ak')),
    '3 John': (('3 Yohane', 'ak'),),
    'Jude': (('Yuda', 'ak'), ('Yudas', 'ak')),
    'Revelation': (('Adiyisɛm', 'ak'), ('Adiyisem', 'ak'), ('Nkɔwimmu', 'ak'),
                   ('Nkowimmu', 'ak'), ('Apocalypse', 'en'),
                   ('Revelations', 'en')),
}

# Phrases that must never be treated as a book name.
IGNORED_PHRASES = frozenset({
    'twere kronkron', 'bible verses', 'holy bible', 'the bible', 'bible',
    'chapter and verse', 'chapter verse', 'word of god', 'onwame asem',
    'nyame asem', 'ti ne nkyekyem',
})

# ---------------------------------------------------------------------------
# Normalisation
# ---------------------------------------------------------------------------
_TWI_FOLD = str.maketrans({
    'ɛ': 'e', 'Ɛ': 'E', 'ɔ': 'o', 'Ɔ': 'O',
    'ə': 'e', 'Ə': 'E', 'ɩ': 'i', 'ʊ': 'u',
})


def normalize(text: str) -> str:
    """Lower-case, fold Twi characters to ASCII, and drop punctuation.

    ``'Yɛnkan Yohane ti 3 nkyekyɛm 16'`` -> ``'yenkan yohane ti 3 nkyekyem 16'``
    """
    if not text:
        return ''
    text = text.translate(_TWI_FOLD)
    text = unicodedata.normalize('NFKD', text)
    text = ''.join(ch for ch in text if not unicodedata.combining(ch))
    text = text.encode('ascii', 'ignore').decode('ascii').lower()
    text = re.sub(r'[^a-z0-9]+', ' ', text)
    return ' '.join(text.split())


@dataclass(frozen=True)
class Book:
    id: int
    english: str
    abbr: str
    asante_twi: str
    akuapem_twi: str
    fante: str

    def akan(self, dialect: str = DEFAULT_DIALECT) -> str:
        return getattr(self, dialect, self.asante_twi)


BOOKS: Dict[int, Book] = {
    row[0]: Book(*row) for row in BOOK_TABLE
}
BOOK_BY_ENGLISH: Dict[str, Book] = {b.english: b for b in BOOKS.values()}
ENGLISH_TO_AKAN: Dict[str, str] = {
    b.english: PREFERRED_AKAN_OVERRIDES.get(b.english, b.asante_twi)
    for b in BOOKS.values()
}
AKAN_TO_ENGLISH: Dict[str, str] = {
    normalize(PREFERRED_AKAN_OVERRIDES.get(b.english, b.asante_twi)): b.english
    for b in BOOKS.values()
}


def list_books(dialect: str = DEFAULT_DIALECT) -> List[Tuple[int, str, str]]:
    """Return ``(book_reference_id, english, akan_name)`` for all 66 books."""
    if dialect not in AKAN_DIALECTS:
        dialect = DEFAULT_DIALECT
    return [(i, BOOKS[i].english, BOOKS[i].akan(dialect))
            for i in sorted(BOOKS)]


# ---------------------------------------------------------------------------
# Surface-form index used by the exact + fuzzy matcher
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Surface:
    key: str                 # normalised form used for matching
    display: str             # original spelling (for the console / logs)
    english: str             # canonical English book name
    book_id: int
    language: str            # 'en' | 'ak' -- language of the spoken form
    dialect: str             # 'english' | asante_twi | ... | 'alias'


def _build_surfaces() -> Dict[str, Surface]:
    surfaces: Dict[str, Surface] = {}

    def add(name: str, book: Book, language: str, dialect: str):
        key = normalize(name)
        if not key or key in surfaces or key in IGNORED_PHRASES:
            return
        surfaces[key] = Surface(key, name.strip(), book.english,
                                book.id, language, dialect)

    for book in BOOKS.values():
        # Preacher-facing override first so it wins over the printed table name.
        if book.english in PREFERRED_AKAN_OVERRIDES:
            add(PREFERRED_AKAN_OVERRIDES[book.english], book, 'ak', 'preferred')
        add(book.english, book, 'en', 'english')
        add(book.abbr, book, 'en', 'english')
        add(book.asante_twi, book, 'ak', 'asante_twi')
        add(book.akuapem_twi, book, 'ak', 'akuapem_twi')
        add(book.fante, book, 'ak', 'fante')
        for variant, language in PHONETIC_VARIANTS.get(book.english, ()):
            add(variant, book, language, 'alias')
    return surfaces


SURFACES: Dict[str, Surface] = _build_surfaces()
SURFACE_KEYS: List[str] = sorted(SURFACES)   # rapidfuzz choices (list, not dict)


def _fuzz_modules():
    """Lazy import so --help/--test diagnostics work without rapidfuzz."""
    try:
        from rapidfuzz import fuzz, process
    except ImportError as exc:  # pragma: no cover - dependency missing
        raise RuntimeError(
            'rapidfuzz is required for fuzzy book matching. '
            'Install it with: pip install rapidfuzz') from exc
    return fuzz, process


# ---------------------------------------------------------------------------
# 3. NUMBER & CHAPTER/VERSE EXTRACTION
# ---------------------------------------------------------------------------
# Spoken number words. Keys are already normalised (ASCII-folded, lower-case).
NUMBER_WORDS: Dict[str, int] = {
    # English
    'zero': 0, 'one': 1, 'two': 2, 'three': 3, 'four': 4, 'five': 5,
    'six': 6, 'seven': 7, 'eight': 8, 'nine': 9, 'ten': 10,
    'eleven': 11, 'twelve': 12, 'thirteen': 13, 'fourteen': 14,
    'fifteen': 15, 'sixteen': 16, 'seventeen': 17, 'eighteen': 18,
    'nineteen': 19, 'twenty': 20, 'thirty': 30, 'forty': 40, 'fifty': 50,
    'sixty': 60, 'seventy': 70, 'eighty': 80, 'ninety': 90,
    'hundred': 100, 'thousand': 1000,
    # Akan / Asante Twi (folded: ɛ -> e, ɔ -> o)
    'hwee': 0, 'ohunu': 0, 'baako': 1, 'biako': 1, 'baakoro': 1, 'koro': 1,
    'mmienu': 2, 'mienu': 2, 'abien': 2, 'ebien': 2,
    'mmiensa': 3, 'mmensa': 3, 'abiensa': 3, 'miensa': 3,
    'enan': 4, 'anan': 4, 'nan': 4,
    'enum': 5, 'anum': 5, 'num': 5,
    'nsia': 6, 'asia': 6,
    'nson': 7, 'ason': 7,
    'nwotwe': 8, 'awotwe': 8, 'nwotwe': 8,
    'nkron': 9, 'akron': 9,
    'du': 10, 'edu': 10,
    'dubaako': 11, 'dummienu': 12, 'dummensa': 13, 'dunnan': 14,
    'dunnum': 15, 'dunsia': 16, 'dunson': 17, 'dunnwotwe': 18,
    'dunkron': 19,
    'aduonu': 20, 'aduasa': 30, 'aduanan': 40, 'aduonum': 50,
    'aduosia': 60, 'aduonson': 70, 'aduowotwe': 80, 'aduokron': 90,
    'oha': 100, 'apem': 1000,
    # Fante / Akuapem variants
    'kor': 1, 'ebien': 2, 'ebiasa': 3, 'anan': 4, 'enum': 5, 'esia': 6,
    'esuon': 7, 'awotwe': 8, 'akron': 9, 'edu': 10,
}
MULTIPLIERS = frozenset({100, 1000})
TENS = frozenset({20, 30, 40, 50, 60, 70, 80, 90})

CHAPTER_WORDS = frozenset({'chapter', 'chapters', 'chap', 'ch', 'ti', 'tiri', 'tsitsir'})
VERSE_WORDS = frozenset({'verse', 'verses', 'v', 'vs', 'nkyekyem',
                         'nkyekyemu', 'nkyekye', 'kyekyem', 'kyekyemu',
                         'kyekye'})
MARKER_WORDS = CHAPTER_WORDS | VERSE_WORDS
RANGE_WORDS = ('kosi', 'kopem', 'kɔpem', 'pem', 'de ko', 'to', 'through',
               'until', 'till', 'thru', 'dash', 'minus')
CONNECTOR_WORDS = frozenset({'and', 'ne', 'na', 'a', 'no', 'so', 'eto',
                             'ye', 'yɛ', 'mu', 'no', 'a', 'the', 'of'})

# Words that must never be offered to the fuzzy book matcher.
STOPWORDS: frozenset = frozenset(
    set(MARKER_WORDS) | set(NUMBER_WORDS) | set(CONNECTOR_WORDS) | {
        'bible', 'verses', 'verse', 'chapter', 'twere', 'kronkron', 'holy',
        'read', 'please', 'yenkan', 'kenkan', 'ma', 'ye', 'yɛ', 'momma',
        'let', 'us', 'open', 'turn', 'look', 'see', 'quote', 'quoting',
        'refer', 'consider', 'at', 'in', 'from', 'of', 'the', 'show',
        'both', 'dual', 'kosi', 'kopem', 'pem', 'de', 'ko', 'pote',
        'pɔtee', 'a', 'ne', 'no', 'mu', 'wɔ', 'wo', 'ɛwɔ', 'ewo', 'fi',
        'kɔ', 'ba', 'nkyekyɛm', 'nkyekyem', 'ti', 'tiri', 'chapter',
    })

# Compiled regexes (requirement 3).
_RE_REF = re.compile(
    r'(?<!\d)(?P<chapter>\d{1,3})\s*[:.]\s*(?P<verse>\d{1,3})'
    r'(?:\s*(?:[-–—]|\bto\b|\bkosi\b|\bkopem\b|\bpem\b)\s*'
    r'(?P<end_verse>\d{1,3}))?')
_RE_MARKER = re.compile(
    r'\b(chapters?|chap|ch|v|vs|verses?|ti|tiri|tsitsir|'
    r'nkyekyemu|nkyekyem|nkyekye|kyekyemu|kyekyem|kyekye)\b', re.IGNORECASE)
_RE_TWI_ORDINAL = re.compile(r'\ba\s+eto\s+so\b|\ba\s+et[ɔo]\s+so\b')
_RE_RANGE = re.compile(
    r'\b(?:kosi|kopem|pem|de\s+ko|to|through|until|till|thru|dash|minus)\b'
    r'|[-–—]')
_RE_WORD = re.compile(r'[a-z0-9]+')


def number_from_phrase(phrase: str) -> Optional[int]:
    """Convert digits or spoken number words (English or Twi) to an integer.

    ``'16'`` -> 16, ``'sixteen'`` -> 16, ``'dunsia'`` -> 16,
    ``'twenty one'`` -> 21, ``'one hundred sixteen'`` -> 116,
    ``'aduonu baako'`` -> 21.
    """
    if not phrase:
        return None
    tokens = _RE_WORD.findall(normalize(phrase))
    total = 0
    found = False
    for token in tokens:
        if token in CONNECTOR_WORDS:
            continue
        if token.isdigit():
            if found:
                # "3 16" is two numbers, not 19. A digit always starts its own
                # number phrase, so stop before the second one.
                break
            value = int(token)
        elif token in NUMBER_WORDS:
            value = NUMBER_WORDS[token]
        else:
            break                       # stop at the first non-number word
        if found:
            if value in MULTIPLIERS:
                total = (total or 1) * value
            elif total in TENS or (total >= 100 and total % 10 == 0):
                # "twenty one" = 21, "one hundred sixteen" = 116.
                total += value
            else:
                # "three sixteen" is chapter 3, verse 16 - not 19.
                break
        else:
            total = (total or 1) * value if value in MULTIPLIERS else value
            found = True
    return total if found else None


def _number_groups(text: str) -> List[int]:
    """Find every number group in normalised text, in order."""
    groups: List[int] = []
    current: List[str] = []
    for token in _RE_WORD.findall(text):
        if token in MARKER_WORDS or token in CONNECTOR_WORDS:
            if current:
                groups.append(number_from_phrase(' '.join(current)))
                current = []
            continue
        if token.isdigit():
            # Stand-alone digits are separate numbers ("3 16" -> [3, 16]).
            if current:
                groups.append(number_from_phrase(' '.join(current)))
                current = []
            groups.append(int(token))
        elif token in NUMBER_WORDS:
            if current:
                existing = number_from_phrase(' '.join(current))
                candidate = number_from_phrase(' '.join(current + [token]))
                if candidate is None or candidate == existing:
                    # Spoken chapter and verse are two groups:
                    # "three sixteen" -> [3, 16], not [19].
                    if existing is not None:
                        groups.append(existing)
                    current = [token]
                else:
                    current.append(token)
            else:
                current = [token]
        else:
            if current:
                groups.append(number_from_phrase(' '.join(current)))
                current = []
    if current:
        groups.append(number_from_phrase(' '.join(current)))
    return [g for g in groups if g is not None]


def _valid_chapter_verse(chapter: Optional[int], verse: Optional[int],
                         end_verse: Optional[int]):
    if chapter is None or not (1 <= chapter <= MAX_CHAPTER):
        return None
    if verse is None or not (1 <= verse <= MAX_VERSE):
        return None
    if end_verse is not None and not (verse <= end_verse <= MAX_VERSE):
        end_verse = None
    return chapter, verse, end_verse


def extract_chapter_verse(original: str) -> Optional[Tuple[int, int, Optional[int], bool]]:
    """Return ``(chapter, verse, end_verse, verse_inferred)`` or ``None``.

    Handles ``3:16``, ``3:16-18``, ``chapter 3 verse 16``,
    ``ti 3 nkyekyɛm 16``, spoken number words in both languages, verse ranges
    and chapter-only references (which infer verse 1, matching OpenLP).
    """
    if not original:
        return None
    norm = normalize(original)

    # Pattern A: shorthand "3:16", "3 : 16", "3:16-18", "3:16 kosi 18".
    m = _RE_REF.search(original)
    if m:
        end = int(m.group('end_verse')) if m.group('end_verse') else None
        result = _valid_chapter_verse(int(m.group('chapter')),
                                      int(m.group('verse')), end)
        if result:
            return (*result, False)

    # Pattern B: explicit chapter / verse markers, English or Twi.
    markers = list(_RE_MARKER.finditer(norm))
    chapter = verse = end_verse = None
    for index, marker in enumerate(markers):
        word = marker.group(1).lower()
        seg_end = markers[index + 1].start() if index + 1 < len(markers) else len(norm)
        segment = norm[marker.end():seg_end]
        segment = _RE_TWI_ORDINAL.sub(' ', segment)
        tail = segment
        range_match = _RE_RANGE.search(segment)
        if range_match:
            tail = segment[:range_match.start()]
        value = number_from_phrase(tail)
        if value is None:
            continue
        if word in CHAPTER_WORDS and chapter is None:
            chapter = value
        elif word in VERSE_WORDS and verse is None:
            verse = value
            if range_match:
                end = number_from_phrase(segment[range_match.end():])
                if end is not None:
                    end_verse = end
    # Pattern C: bare numbers ("Yohane 3 nkyekyɛm 16", "John 3 16").
    if chapter is None or verse is None:
        groups = _number_groups(norm)
        if chapter is None and groups:
            chapter = groups[0]
        if verse is None and len(groups) >= 2:
            verse = groups[1]
    if chapter is not None and verse is None:
        verse = 1                       # chapter-only reference
        inferred = True
    else:
        inferred = False
    result = _valid_chapter_verse(chapter, verse, end_verse)
    if not result:
        return None
    return (*result, inferred)


# ---------------------------------------------------------------------------
# Intent detection (English / Akan / dual)
# ---------------------------------------------------------------------------
_RE_DUAL = re.compile(
    r'\b(?:show|display|project|give)\s+(?:me\s+)?both\b'
    r'|\bboth\b.*\b(?:languages|versions|bibles|twi|english)\b'
    r'|\bdual\b|\babien\b.*\bnyinaa\b'
    r'|\btwi\s+(?:and|ne)\s+(?:english|borofo)\b'
    r'|\b(?:akan|asante)\s+(?:and|ne)\s+(?:english|borofo)\b', re.IGNORECASE)
_RE_ENGLISH = re.compile(
    r'\bin english\b|\bborofo\b|\benglish (?:version|bible|translation)\b',
    re.IGNORECASE)
_RE_AKAN = re.compile(
    r'\bin twi\b|\bw[ɔo] twi mu\b|\bakan\b|\basante\b|\bakuapem\b'
    r'|\btwi (?:version|bible|translation)\b|\btwer[ɛe] kronkron\b',
    re.IGNORECASE)


def detect_intent(text: str) -> Tuple[Optional[str], bool]:
    """Return ``(forced_language, dual)`` from explicit speaker intent."""
    folded = normalize(text)
    dual = bool(_RE_DUAL.search(folded))
    if _RE_ENGLISH.search(folded):
        return 'en', dual
    if _RE_AKAN.search(folded):
        return 'ak', dual
    return None, dual


# ---------------------------------------------------------------------------
# 1b. COMMAND GATE / INTENT CLASSIFIER
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class CommandIntent:
    """Result of classifying a scripture mention as a command or a mention."""
    mode: str                            # 'AUTO-LIVE' | 'PREVIEW'
    trigger: Optional[str] = None        # the phrase that fired, if any
    language: Optional[str] = None       # 'en' | 'ak'
    distance: int = -1                  # tokens between trigger and book name
    matched: bool = False

    @property
    def auto_live(self) -> bool:
        return self.mode == INTENT_AUTO_LIVE

    def to_dict(self) -> dict:
        return {'mode': self.mode, 'trigger': self.trigger,
                'language': self.language, 'distance': self.distance,
                'matched': self.matched}


def detect_command(text: str, start: Optional[int] = None,
                   end: Optional[int] = None,
                   before: int = COMMAND_WINDOW_BEFORE,
                   after: int = COMMAND_WINDOW_AFTER) -> CommandIntent:
    """Find an explicit "go live" command *around* a detected book name.

    ``start``/``end`` are the book-name token indices from :class:`BookHit`.
    Only triggers inside that proximity window count: a passing "we read last
    week ... John 3:16" must NOT hijack the projector. Longer phrases win over
    shorter ones ("let s read" beats "read"), then the nearer trigger wins.
    """
    tokens = _tokens(text)
    if not tokens:
        return CommandIntent(INTENT_PREVIEW)
    words = [token[3] for token in tokens]
    lo = 0 if start is None else max(0, start - before)
    hi = len(words) if end is None else min(len(words), end + after)
    window = words[lo:hi]
    best = None
    for sequence, display, language in _COMMAND_PHRASES:
        size = len(sequence)
        for index in range(0, len(window) - size + 1):
            if tuple(window[index:index + size]) != sequence:
                continue
            absolute_start = lo + index
            absolute_end = absolute_start + size
            if start is None:
                distance = 0
            elif absolute_start < end and absolute_end > start:
                # A trigger overlapping the book name is part of the name.
                continue
            elif absolute_end <= start:
                distance = start - absolute_end
            else:
                distance = absolute_start - end + 1
            candidate = (-size, distance, display, language)
            if best is None or candidate < best[0]:
                best = (candidate, display, language, distance)
    if best is None:
        return CommandIntent(INTENT_PREVIEW)
    return CommandIntent(INTENT_AUTO_LIVE, best[1], best[2], best[3], True)


def classify_intent(text: str, match=None) -> str:
    """Convenience helper returning ``'AUTO-LIVE'`` or ``'PREVIEW'``."""
    if match is not None and getattr(match, 'intent', None):
        return match.intent
    return detect_command(text).mode


# ---------------------------------------------------------------------------
# 2. PHONETIC & FUZZY MATCHING (rapidfuzz)
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class BookHit:
    surface: Surface
    score: float
    start: int                 # token index in the transcript
    end: int                   # exclusive
    exact: bool


def _tokens(text: str) -> List[Tuple[str, int, int, str]]:
    """Return ``(raw, start, end, normalised)`` word tokens with offsets."""
    return [(m.group(0), m.start(), m.end(), normalize(m.group(0)))
            for m in re.finditer(r'\w+', text, re.UNICODE)]


def _spans(tokens: Sequence[Tuple[str, int, int, str]]) -> Iterable[Tuple[int, int, str]]:
    for start in range(len(tokens)):
        for length in range(1, min(MAX_BOOK_WORDS, len(tokens) - start) + 1):
            end = start + length
            if tokens[end - 1][3].isdigit():
                # Never let a trailing chapter/verse digit become part of the
                # book span ("Yohan 3" would otherwise swallow the chapter).
                continue
            words = [tokens[i][3] for i in range(start, end)]
            if any(not w for w in words):
                continue
            yield start, end, ' '.join(words)


RANGE_MARKERS = frozenset({'to', 'through', 'until', 'till', 'thru', 'dash',
                           'minus', 'kosi', 'kopem', 'pem', 'de', 'ko'})


def _useful_span(joined: str) -> bool:
    if joined in IGNORED_PHRASES or len(joined) < MIN_FUZZY_LENGTH:
        return False
    words = joined.split()
    if all(word in STOPWORDS or word.isdigit() for word in words):
        return False
    # A span made entirely of number words must not become a book.
    if all(word in NUMBER_WORDS or word.isdigit() for word in words):
        return False
    # WRatio is a *partial* scorer: "turn to chapter 3 verse" scores 85.5
    # against "3 john". Never offer a span that contains chapter/verse/range
    # grammar to the matcher.
    if any(word in MARKER_WORDS or word in RANGE_MARKERS for word in words):
        return False
    return True


def match_book(text: str, threshold: float = FUZZY_THRESHOLD) -> Optional[BookHit]:
    """Find the best book name in ``text`` using exact lookup + rapidfuzz."""
    tokens = _tokens(text)
    if not tokens:
        return None
    spans = list(_spans(tokens))

    # Fast path: longest exact match wins ("1 John" beats "John",
    # "Dwom Mu Dwom" beats "Dwom").
    exact = [s for s in spans if s[2] in SURFACES]
    if exact:
        start, end, key = max(exact, key=lambda s: (s[1] - s[0], -s[0]))
        return BookHit(SURFACES[key], 100.0, start, end, True)

    # Fuzzy path: rapidfuzz.process.extractOne against every known surface.
    _, process = _fuzz_modules()
    from rapidfuzz import fuzz
    best: Optional[BookHit] = None
    best_rank: Tuple[float, int, int] = (-1.0, -1, 0)
    for start, end, joined in spans:
        if not _useful_span(joined):
            continue
        hit = process.extractOne(joined, SURFACE_KEYS, scorer=fuzz.WRatio,
                                 score_cutoff=threshold)
        if not hit:
            continue
        key, score = hit[0], float(hit[1])
        # Second guard against WRatio's partial matching: a book name and the
        # candidate span must be of comparable length.
        length_ratio = len(joined) / max(1, len(key))
        if not (0.5 <= length_ratio <= 2.0):
            continue
        rank = (score, end - start, -start)
        if rank > best_rank:
            best_rank = rank
            best = BookHit(SURFACES[key], score, start, end, False)
    return best


# ---------------------------------------------------------------------------
# Result object
# ---------------------------------------------------------------------------
@dataclass
class ScriptureMatch:
    book: str
    book_reference_id: int
    akan_book: str
    matched_name: str
    matched_language: str            # language of the spoken book name
    language: str                    # routing language ('en' | 'ak')
    chapter: int
    verse: int
    end_verse: Optional[int]
    dual: bool
    score: float
    exact: bool
    verse_inferred: bool
    raw_text: str
    intent: str = INTENT_PREVIEW           # 'AUTO-LIVE' | 'PREVIEW'
    command_trigger: Optional[str] = None
    command_language: Optional[str] = None
    search_text: str = field(init=False)
    akan_display: str = field(init=False)

    def __post_init__(self):
        self.search_text = f'{self.book} {self.chapter}:{self.verse}'
        if self.end_verse:
            self.search_text += f'-{self.end_verse}'
        self.akan_display = f'{self.akan_book} {self.chapter}:{self.verse}'
        if self.end_verse:
            self.akan_display += f'-{self.end_verse}'

    def to_dict(self) -> dict:
        return {
            'book': self.book,
            'book_reference_id': self.book_reference_id,
            'akan_book': self.akan_book,
            'matched_name': self.matched_name,
            'matched_language': self.matched_language,
            'language': self.language,
            'chapter': self.chapter,
            'verse': self.verse,
            'end_verse': self.end_verse,
            'dual': self.dual,
            'score': self.score,
            'exact': self.exact,
            'verse_inferred': self.verse_inferred,
            'raw_text': self.raw_text,
            'intent': self.intent,
            'command_trigger': self.command_trigger,
            'command_language': self.command_language,
            'search_text': self.search_text,
            'akan_display': self.akan_display,
        }

    @property
    def command_intent(self) -> CommandIntent:
        """Rebuild the :class:`CommandIntent` stored on this match."""
        return CommandIntent(self.intent, self.command_trigger,
                             self.command_language,
                             0 if self.command_trigger else -1,
                             bool(self.command_trigger))


def parse_transcript(text: str, *, threshold: float = FUZZY_THRESHOLD,
                     dialect: str = DEFAULT_DIALECT,
                     require_explicit_verse: bool = False) -> Optional[ScriptureMatch]:
    """Parse a live ASR transcript into a :class:`ScriptureMatch`, or ``None``.

    This is the function the live listener loop should call once per transcript.
    When ``require_explicit_verse`` is True, chapter-only references (e.g.
    ``"Yohane ti 3"``) are rejected instead of silently projecting verse 1 --
    safer for unattended live projection. ``ScriptureMatch.verse_inferred``
    always reports this so the caller can decide for itself.
    """
    if not text or not text.strip():
        return None
    hit = match_book(text, threshold=threshold)
    if hit is None:
        return None
    tokens = _tokens(text)
    char_end = tokens[hit.end - 1][2]
    remainder = text[char_end:]
    numbers = extract_chapter_verse(remainder)
    if numbers is None:
        # Some speakers say "3:16 Yohane" -- look before the book name too.
        char_start = tokens[hit.start][1]
        numbers = extract_chapter_verse(text[:char_start])
    if numbers is None:
        return None
    chapter, verse, end_verse, verse_inferred = numbers
    if require_explicit_verse and verse_inferred:
        return None
    forced_language, dual = detect_intent(text)
    command = detect_command(text, start=hit.start, end=hit.end)
    book = BOOKS[hit.surface.book_id]
    return ScriptureMatch(
        book=book.english,
        book_reference_id=book.id,
        akan_book=ENGLISH_TO_AKAN[book.english],
        matched_name=hit.surface.display,
        matched_language=hit.surface.language,
        language=forced_language or hit.surface.language,
        chapter=chapter,
        verse=verse,
        end_verse=end_verse,
        dual=dual,
        score=round(hit.score, 2),
        exact=hit.exact,
        verse_inferred=verse_inferred,
        raw_text=text.strip(),
        intent=command.mode,
        command_trigger=command.trigger,
        command_language=command.language,
    )


def parse_with_intent(text: str, **kwargs) -> Tuple[Optional[ScriptureMatch], CommandIntent]:
    """One-call helper for the master pipeline: ``(match, command_intent)``."""
    match = parse_transcript(text, **kwargs)
    if match is None:
        return None, CommandIntent(INTENT_PREVIEW)
    return match, match.command_intent


# ---------------------------------------------------------------------------
# 4. LP GHANA API INTEGRATION
# ---------------------------------------------------------------------------
def build_api_payload(match: ScriptureMatch, *, version: Optional[str] = None,
                      dual: Optional[bool] = None,
                      target: Optional[str] = None) -> dict:
    """Build the exact JSON body for ``/api/v2/controller/display-bible``.

    ``target`` ('live' | 'preview') is opt-in so the original contract stays
    byte-for-byte identical for callers that predate the Phase 4 command gate.
    """
    payload = {
        'reference': {
            'book': match.book,
            'chapter': match.chapter,
            'verse': match.verse,
            'end_verse': match.end_verse,
        },
        'language': match.language,
        'dual': match.dual if dual is None else bool(dual),
    }
    if version:
        payload['version'] = version
    if target:
        payload['target'] = ('live' if match.intent == INTENT_AUTO_LIVE else 'preview') \
            if target == 'auto' else target
    return payload


def build_api_request(match: ScriptureMatch, *, host: str = DEFAULT_API_HOST,
                      token: Optional[str] = None,
                      version: Optional[str] = None,
                      target: Optional[str] = 'live') -> dict:
    """Return ``{'method', 'url', 'headers', 'json'}`` without sending anything.

    ``target`` defaults to ``'live'`` so this standalone helper always lands on
    the broadcast/projection controller, never Preview. Pass ``'auto'`` to
    honour the parsed Command Gate intent instead.
    """
    headers = {'Content-Type': 'application/json'}
    token = token or os.environ.get('LP_GHANA_API_TOKEN')
    if token:
        # LP Ghana's @login_required compares the raw header to the raw token.
        headers['Authorization'] = token
    return {
        'method': 'POST',
        'url': f'{host.rstrip("/")}{DISPLAY_BIBLE_ENDPOINT}',
        'headers': headers,
        'json': build_api_payload(match, version=version, target=target),
    }


def send_to_lp_ghana(match: ScriptureMatch, *, host: str = DEFAULT_API_HOST,
                     token: Optional[str] = None, dry_run: bool = True,
                     timeout: float = 5.0, version: Optional[str] = None,
                     target: Optional[str] = 'live') -> bool:
    """POST the resolved reference to LP Ghana's LIVE controller by default."""
    request = build_api_request(match, host=host, token=token, version=version,
                                target=target)
    if dry_run:
        print('[dry-run] {method} {url}\n{body}'.format(
            method=request['method'], url=request['url'],
            body=json.dumps(request['json'], ensure_ascii=False, indent=2)))
        return True
    try:
        import requests
    except ImportError as exc:  # pragma: no cover - optional dependency
        raise RuntimeError('The "requests" package is required to call the '
                           'LP Ghana Remote API. Install it or use dry_run=True.') from exc
    response = requests.post(request['url'], json=request['json'],
                             headers=request['headers'], timeout=timeout)
    if response.status_code not in (200, 204):
        print(f'LP Ghana returned HTTP {response.status_code}: {response.text[:200]}',
              file=sys.stderr)
        return False
    return True


def parse_to_payload(text: str, *, version: Optional[str] = None,
                     target: Optional[str] = None,
                     **kwargs) -> Optional[dict]:
    """One-call helper for the live listener loop: transcript -> JSON body.

    Pass ``target='live'`` (or the default ``None`` for the legacy payload
    contract) when feeding a raw HTTP client; the unified listener always goes
    through ``lp_ghana_unified.LiveProjector`` instead.
    """
    match = parse_transcript(text, **kwargs)
    return build_api_payload(match, version=version, target=target) if match else None


# ---------------------------------------------------------------------------
# 4b. TEST SUITE
# ---------------------------------------------------------------------------
# (sample text, expected book, expected chapter, expected verse,
#  expected end_verse, expected language, expected dual)
SAMPLE_CASES: Tuple[Tuple[str, str, int, int, Optional[int], str, bool], ...] = (
    ('John 3:16', 'John', 3, 16, None, 'en', False),
    ('Yohane 3:16', 'John', 3, 16, None, 'ak', False),
    # Verbatim sample from the task: "let us read John chapter one verse ...".
    # The unrecognised word after nkyekyɛm means verse 1 is inferred (OpenLP
    # behaviour for chapter-only references).
    ('Yɛnkan Yohane ti baako nkyekyɛm pɔtee...', 'John', 1, 1, None, 'ak', False),
    ('Yɛnkan Yohane ti 3 nkyekyɛm 16', 'John', 3, 16, None, 'ak', False),
    ('John chapter 3 verse 16', 'John', 3, 16, None, 'en', False),
    ('Please read Song of Solomon 2:1', 'Song of Solomon', 2, 1, None, 'en', False),
    ('Dwom Mu Dwom 2:1', 'Song of Solomon', 2, 1, None, 'ak', False),
    ('Mmebusɛm 3:5-6', 'Proverbs', 3, 5, 6, 'ak', False),
    ('Yohanne ti mmiɛnsa nkyekyɛm dunsia', 'John', 3, 16, None, 'ak', False),
    ('Asomafo Nnwuma 2:1', 'Acts', 2, 1, None, 'ak', False),
    ('Romafo 8:28', 'Romans', 8, 28, None, 'ak', False),
    ('Romanfo 8:28-30', 'Romans', 8, 28, 30, 'ak', False),
    ('Show both John 3:16', 'John', 3, 16, None, 'en', True),
    ('John 3:16 in Twi', 'John', 3, 16, None, 'ak', False),
    ('Nwomkro 23:1', 'Psalms', 23, 1, None, 'ak', False),
    ('Yesaia 1:18', 'Isaiah', 1, 18, None, 'ak', False),
    ('Genesiso 1:1', 'Genesis', 1, 1, None, 'ak', False),
    ('Yohane 3:16-18', 'John', 3, 16, 18, 'ak', False),
    ('John chapter three verse sixteen', 'John', 3, 16, None, 'en', False),
    ('Yohane ti baako nkyekyɛm dunsia', 'John', 1, 16, None, 'ak', False),
    ('Hebriao 11:1', 'Hebrews', 11, 1, None, 'ak', False),
    ('1 Yohane 1:9', '1 John', 1, 9, None, 'ak', False),
    ('Mateo 5 ne nkyekyɛm 3', 'Matthew', 5, 3, None, 'ak', False),
)
NO_REFERENCE_SAMPLES = (
    'This sentence has no reference at all.',
    'Twerɛ Kronkron yɛ Onyame asɛm.',
    '3:16',
    'Amen, hallelujah, praise the Lord.',
)


def _run_http_contract_check() -> Tuple[bool, str]:
    """Start a throwaway localhost server and verify the POST LP Ghana expects."""
    received = {}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get('Content-Length', 0))
            received['path'] = self.path
            received['content_type'] = self.headers.get('Content-Type')
            received['authorization'] = self.headers.get('Authorization')
            received['body'] = json.loads(self.rfile.read(length) or b'{}')
            self.send_response(204)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        host = f'http://127.0.0.1:{server.server_address[1]}'
        match = parse_transcript('Yohane 3:16')
        if match is None:
            return False, 'HTTP contract: could not parse Yohane 3:16'
        ok = send_to_lp_ghana(match, host=host, token='test-token-123',
                              dry_run=False, timeout=3.0)
        expected = {
            'reference': {'book': 'John', 'chapter': 3, 'verse': 16,
                          'end_verse': None},
            'language': 'ak',
            'dual': False,
            'target': 'live',
        }
        checks = (
            ok,
            received.get('path') == DISPLAY_BIBLE_ENDPOINT,
            received.get('content_type') == 'application/json',
            received.get('authorization') == 'test-token-123',
            received.get('body') == expected,
        )
        return all(checks), f'HTTP contract {sum(checks)}/5 (body={received.get("body")})'
    except Exception as exc:  # pragma: no cover - local server failure
        return False, f'HTTP contract raised {type(exc).__name__}: {exc}'
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)


def test_suite(verbose: bool = True, with_http: bool = True) -> bool:
    """Run all sample inputs and the API contract check; return True if green."""
    results: List[Tuple[str, bool, str]] = []

    def check(name: str, condition: bool, detail: str = ''):
        results.append((name, bool(condition), detail))
        if verbose:
            mark = 'PASS' if condition else 'FAIL'
            print(f'[{mark}] {name}' + ('' if condition else f'  -- {detail}'))

    # --- Mapping integrity --------------------------------------------------
    check('mapping contains all 66 books', len(BOOKS) == 66, len(BOOKS))
    check('book_reference_id covers 1..66',
          sorted(BOOKS) == list(range(1, 67)))
    check('English -> Akan covers all 66 books', len(ENGLISH_TO_AKAN) == 66)
    check("John <-> Yohane", ENGLISH_TO_AKAN['John'] == 'Yohane',
          ENGLISH_TO_AKAN['John'])
    check('Song of Solomon <-> Dwom Mu Dwom',
          ENGLISH_TO_AKAN['Song of Solomon'] == 'Dwom Mu Dwom',
          ENGLISH_TO_AKAN['Song of Solomon'])
    check('Proverbs <-> Mmebusɛm',
          ENGLISH_TO_AKAN['Proverbs'] == 'Mmebusɛm',
          ENGLISH_TO_AKAN['Proverbs'])
    check('rapidfuzz threshold is 85', FUZZY_THRESHOLD == 85.0)
    check('surface index includes Akan + aliases', len(SURFACES) > 200,
          len(SURFACES))

    # --- Full 66-book round trip (5 name forms each = 330 lookups) ----------
    roundtrip_failures = []
    for book_id, book in BOOKS.items():
        for name in (book.english, book.asante_twi, book.akuapem_twi,
                     book.fante, ENGLISH_TO_AKAN[book.english]):
            resolved = parse_transcript(f'{name} 2:3')
            if resolved is None or resolved.book_reference_id != book_id:
                roundtrip_failures.append(
                    (book_id, name, resolved.book if resolved else None))
    check('all 66 books round-trip in 5 name forms (330 lookups)',
          not roundtrip_failures, roundtrip_failures[:5])

    # --- Grammar words must never become book names -------------------------
    for text in ('Please turn to chapter 3 verse 16',
                 'Twerɛ Kronkron ti 3 nkyekyɛm 16',
                 'Yɛnkan ti baako', 'Amen amen amen'):
        check(f'no book false positive {text!r}',
              parse_transcript(text) is None, parse_transcript(text))

    # --- Number words -------------------------------------------------------
    for phrase, expected in (('16', 16), ('sixteen', 16), ('dunsia', 16),
                             ('twenty one', 21), ('one hundred sixteen', 116),
                             ('aduonu baako', 21), ('mmiensa', 3),
                             ('nkyekyem', None)):
        check(f'spoken number {phrase!r} -> {expected}',
              number_from_phrase(phrase) == expected,
              number_from_phrase(phrase))

    # --- Reference extraction regex ----------------------------------------
    for phrase, expected in (
        ('3:16', (3, 16, None, False)),
        ('3 : 16', (3, 16, None, False)),
        ('chapter 3 verse 16', (3, 16, None, False)),
        ('ti 3 nkyekyɛm 16', (3, 16, None, False)),
        ('3:16-18', (3, 16, 18, False)),
        ('ti baako nkyekyɛm dunsia', (1, 16, None, False)),
        ('ti baako', (1, 1, None, True)),
    ):
        check(f'reference regex {phrase!r} -> {expected}',
              extract_chapter_verse(phrase) == expected,
              extract_chapter_verse(phrase))

    # --- End-to-end sample inputs ------------------------------------------
    for text, book, chapter, verse, end_verse, language, dual in SAMPLE_CASES:
        match = parse_transcript(text)
        actual = (match.book, match.chapter, match.verse, match.end_verse,
                  match.language, match.dual) if match else None
        expected = (book, chapter, verse, end_verse, language, dual)
        check(f'parse {text!r}', actual == expected,
              f'expected {expected}, got {actual}')

    for text in NO_REFERENCE_SAMPLES:
        check(f'no false positive {text!r}', parse_transcript(text) is None,
              parse_transcript(text))

    # --- Fuzzy (non-exact) matching ----------------------------------------
    fuzzy = parse_transcript('Yohan 3:16')
    check('fuzzy misspelling "Yohan" resolves to John',
          fuzzy is not None and fuzzy.book == 'John' and not fuzzy.exact
          and fuzzy.score >= FUZZY_THRESHOLD,
          fuzzy.to_dict() if fuzzy else None)
    check('fuzzy score respects the 85% cutoff',
          parse_transcript('completely unrelated words 3:16') is None,
          parse_transcript('completely unrelated words 3:16'))
    check('chapter-only reference is flagged as verse_inferred',
          parse_transcript('Yohane ti 3').verse_inferred is True,
          parse_transcript('Yohane ti 3'))
    check('require_explicit_verse suppresses inferred verses',
          parse_transcript('Yohane ti 3', require_explicit_verse=True) is None
          and parse_transcript('Yohane 3:16', require_explicit_verse=True) is not None,
          parse_transcript('Yohane ti 3', require_explicit_verse=True))

    # --- Command Gate / intent classifier ----------------------------------
    for phrase in ('turn to John 3:16', 'open to John 3:16',
                   "let's read John 3:16", 'read John 3:16',
                   'go to John 3:16', 'look at John 3:16',
                   'Brethren, turn with me to John chapter 3 verse 16'):
        found = parse_transcript(phrase)
        check(f'English command {phrase!r} -> AUTO-LIVE',
              found is not None and found.intent == INTENT_AUTO_LIVE,
              found.to_dict() if found else None)
    for phrase in ('Yɛnkan Yohane ti 3 nkyekyɛm 16', 'Kan Yohane 3:16',
                   'Bue Yohane 3:16', 'Kɔ Yohane 3:16', 'Hwɛ Yohane 3:16'):
        found = parse_transcript(phrase)
        check(f'Akan command {phrase!r} -> AUTO-LIVE',
              found is not None and found.intent == INTENT_AUTO_LIVE
              and found.command_language == 'ak',
              found.to_dict() if found else None)
    for phrase in ('John 3:16', 'Yohane 3:16',
                   'The preacher mentioned John 3:16 in the sermon',
                   'As Paul wrote in Romans 8:28 we are more than conquerors',
                   'Twerɛ Kronkron ka Yohane ti 3 ho asɛm'):
        found = parse_transcript(phrase)
        check(f'passive mention {phrase!r} -> PREVIEW',
              found is not None and found.intent == INTENT_PREVIEW
              and found.command_trigger is None,
              found.to_dict() if found else None)
    far_away = ("let's read together last week and afterwards we greeted "
                "the choir and the elders and then announced John 3:16")
    check('distant command does not hijack the projector',
          (parse_transcript(far_away) or None) is not None
          and parse_transcript(far_away).intent == INTENT_PREVIEW,
          parse_transcript(far_away))
    switched = parse_transcript('Brothers and sisters, yɛnkan John 3:16')
    check('code-switched command is recognised',
          switched is not None and switched.intent == INTENT_AUTO_LIVE
          and switched.command_language == 'ak',
          switched.to_dict() if switched else None)
    check('longer trigger phrase wins over bare "read"',
          parse_transcript("let's read John 3:16").command_trigger in
          ('lets read', 'let s read', 'let us read'),
          parse_transcript("let's read John 3:16").command_trigger)
    check('detect_command without a book span still finds a trigger',
          detect_command('Please turn to the book').matched is True)
    check('detect_command on empty text is PREVIEW',
          detect_command('').mode == INTENT_PREVIEW)
    parsed_match, parsed_intent = parse_with_intent('Turn to John 3:16')
    check('parse_with_intent returns (match, intent)',
          parsed_match is not None and parsed_intent.auto_live
          and classify_intent('Turn to John 3:16') == INTENT_AUTO_LIVE)
    check('command gate fields survive to_dict()',
          parsed_match.to_dict().get('intent') == INTENT_AUTO_LIVE)

    # --- Payload / API contract --------------------------------------------
    match = parse_transcript('Yohane 3:16')
    payload = build_api_payload(match) if match else None
    expected_payload = {
        'reference': {'book': 'John', 'chapter': 3, 'verse': 16,
                      'end_verse': None},
        'language': 'ak',
        'dual': False,
    }
    check('build_api_payload matches LP Ghana contract',
          payload == expected_payload, payload)
    check('target=auto maps AUTO-LIVE to "live"',
          build_api_payload(parse_transcript('Turn to John 3:16'),
                            target='auto').get('target') == 'live')
    check('target=auto maps a passive mention to "preview"',
          build_api_payload(parse_transcript('John 3:16'),
                            target='auto').get('target') == 'preview')
    check('payload without target keeps the original contract',
          'target' not in build_api_payload(match))
    request = build_api_request(match, token='secret') if match else {}
    check('API URL is /api/v2/controller/display-bible on localhost:4316',
          request.get('url') ==
          'http://localhost:4316/api/v2/controller/display-bible',
          request.get('url'))
    check('Authorization uses the raw token',
          request.get('headers', {}).get('Authorization') == 'secret',
          request.get('headers'))
    check('standalone HTTP helper defaults to LIVE (never Preview)',
          request.get('json', {}).get('target') == 'live', request.get('json'))
    check('parse_to_payload helper works',
          parse_to_payload('Yohane 3:16') == expected_payload,
          parse_to_payload('Yohane 3:16'))
    range_payload = parse_to_payload('Yohane 3:16-18')
    check('verse range reaches end_verse in payload',
          range_payload == {
              'reference': {'book': 'John', 'chapter': 3, 'verse': 16,
                            'end_verse': 18},
              'language': 'ak', 'dual': False},
          range_payload)
    if with_http:
        ok, detail = _run_http_contract_check()
        check(detail, ok)

    passed = sum(1 for _, ok, _ in results if ok)
    total = len(results)
    if verbose:
        print('-' * 60)
        print(f'{passed}/{total} checks PASSED')
        print('ALL CHECKS PASSED' if passed == total else 'SOME CHECKS FAILED')
    return passed == total


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description='LP Ghana Fuzzy Scripture & Intent Parser')
    parser.add_argument('--test', action='store_true',
                        help='Run the built-in sample-input test suite.')
    parser.add_argument('--text', help='Parse one transcript and print the result.')
    parser.add_argument('--threshold', type=float, default=FUZZY_THRESHOLD,
                        help=f'Fuzzy similarity cutoff (default {FUZZY_THRESHOLD}).')
    parser.add_argument('--host', default=DEFAULT_API_HOST,
                        help='LP Ghana Remote API base URL.')
    parser.add_argument('--token', default=None,
                        help='Raw Remote API token (or LP_GHANA_API_TOKEN env var).')
    parser.add_argument('--version', default=None,
                        help='Explicit Bible version name for the projector.')
    parser.add_argument('--dry-run', action='store_true',
                        help='Print the HTTP payload without sending it.')
    parser.add_argument('--send', action='store_true',
                        help='POST the payload to LP Ghana (requires the app).')
    parser.add_argument('--require-explicit-verse', action='store_true',
                        help='Reject chapter-only references instead of inferring verse 1.')
    parser.add_argument('--json', action='store_true',
                        help='Print machine-readable JSON for --text.')
    args = parser.parse_args(argv)

    if args.test:
        return 0 if test_suite() else 1

    if args.text:
        match = parse_transcript(
            args.text, threshold=args.threshold,
            require_explicit_verse=args.require_explicit_verse)
        if match is None:
            if args.json:
                print(json.dumps({'match': None}))
            else:
                print(f'No scripture reference found in: {args.text!r}')
            return 1
        payload = build_api_payload(match, version=args.version)
        if args.json:
            print(json.dumps({'match': match.to_dict(), 'payload': payload},
                             ensure_ascii=False, indent=2))
        else:
            print(f'{match.search_text}  <-  {match.raw_text!r}')
            print(f'  book_id={match.book_reference_id}  akan={match.akan_display}')
            print(f'  language={match.language}  dual={match.dual}  '
                  f'matched={match.matched_name!r} score={match.score} '
                  f'exact={match.exact} verse_inferred={match.verse_inferred}')
            trigger = f' (trigger={match.command_trigger!r} / {match.command_language})' \
                if match.command_trigger else ''
            print(f'  intent={match.intent}{trigger}')
            print('  payload: ' + json.dumps(payload, ensure_ascii=False))
        if args.send:
            ok = send_to_lp_ghana(match, host=args.host, token=args.token,
                                  dry_run=False, version=args.version)
            return 0 if ok else 1
        if args.dry_run:
            send_to_lp_ghana(match, host=args.host, token=args.token,
                             dry_run=True, version=args.version)
        return 0

    parser.print_help()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
