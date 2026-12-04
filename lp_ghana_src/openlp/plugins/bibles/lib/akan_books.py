# -*- coding: utf-8 -*-

##########################################################################
# LP Ghana - Open Source Lyrics Projection                                 #
# ---------------------------------------------------------------------- #
# Copyright (c) 2008 LP Ghana Developers                                   #
# ---------------------------------------------------------------------- #
# This program is free software: you can redistribute it and/or modify   #
# it under the terms of the GNU General Public License as published by   #
# the Free Software Foundation, either version 3 of the License, or      #
# (at your option) any later version.                                    #
#                                                                        #
# This program is distributed in the hope that it will be useful,        #
# but WITHOUT ANY WARRANTY; without even the implied warranty of         #
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the          #
# GNU General Public License for more details.                           #
#                                                                        #
# You should have received a copy of the GNU General Public License      #
# along with this program.  If not, see <https://www.gnu.org/licenses/>. #
##########################################################################
"""
Akan (Twi / Fante) Bible book-name mapping and scripture reference parser.

This module is the shared foundation for the LP Ghana dual-language (Akan /
English) Bible engine. It provides:

* A 1:1 mapping between the 66 standard Bible books and their Akan names in
  three dialects -- Asante Twi, Akuapem Twi and Fante.
* Forward lookup: ``english_to_akan('John', 'asante_twi') -> 'Yohane'``.
* Reverse lookup: ``akan_to_english('Yohane') -> ('John', 43)``.
* A tolerant reference parser ``parse_akan_reference`` that extracts a
  ``(book_reference_id, english_book, chapter, verse)`` tuple from text spoken
  or written in either English or Akan (e.g. ``"Yohane 3:16"``,
  ``"Yɛnkan Yohane ti 3 nkyekyɛm 16"`` or ``"John chapter 3 verse 16"``).

The book_reference_id values follow OpenLP's canonical ordering
(OT = 1..39, NT = 40..66) so imported Akan Bibles line up 1:1 with the
English Bibles already in the database.
"""

from __future__ import annotations

import re
import unicodedata

# Canonical dialect identifiers used throughout LP Ghana.
AKAN_DIALECTS = ('asante_twi', 'akuapem_twi', 'fante')
DEFAULT_DIALECT = 'asante_twi'

# (book_reference_id, english, abbreviation, asante_twi, akuapem_twi, fante)
# Akuapem Twi is, for printed scripture, virtually identical to Asante Twi, so
# the same forms are recorded. Fante has its own distinct tradition.
_BOOK_TABLE = [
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
    (44, 'Acts', 'Acts', 'Asomafo Nhomakorabea', 'Asomafo Nhomakorabea', 'Nnwoma a Edikan a Esomafo'),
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
]

# Build lookup structures.
AKAN_BY_ID = {row[0]: {'id': row[0], 'english': row[1], 'abbr': row[2],
                       'asante_twi': row[3], 'akuapem_twi': row[4], 'fante': row[5]}
              for row in _BOOK_TABLE}

# Normalised name -> (english, book_reference_id)
_NAME_INDEX = {}


def _ascii_fold(text):
    """Fold Unicode to rough ASCII so STT output (often ASCII) still matches.

    Twi characters ɛ -> e, ɔ -> o; accents are stripped.
    """
    text = text.replace('ɛ', 'e').replace('Ɛ', 'E')
    text = text.replace('ɔ', 'o').replace('Ɔ', 'O')
    return unicodedata.normalize('NFKD', text).encode('ascii', 'ignore').decode('ascii')


def normalize(name):
    """Lower-case, strip, and ASCII-fold a book name for tolerant matching."""
    return _ascii_fold(name).strip().lower()


def _index_name(name, english, book_id):
    _NAME_INDEX[normalize(name)] = (english, book_id)


for _row in _BOOK_TABLE:
    _id, _eng, _abbr, _asn, _akp, _fan = _row
    _index_name(_eng, _eng, _id)
    _index_name(_abbr, _eng, _id)
    for _nm in (_asn, _akp, _fan):
        _index_name(_nm, _eng, _id)

# Spoken "lead-in" verbs / filler that may precede a reference in live speech.
_LEAD_INS = re.compile(
    r'^(yenkan|kenkan|ma|yɛ|let us|read|please read|turn to|open|let\'?s read|'
    r'quote|quoting|refer to|see|look at|consider)\b[\s,:]*',
    re.IGNORECASE)
# Akan "chapter/verse" words used in fully-Twi references.
_CHAPTER_WORDS = re.compile(r'\b(ti|chapter|nkyekyɛm|verse|nkɔmmɔnne|adinkɛ)\b', re.IGNORECASE)
_NUM = r'(\d{1,3})'


def english_to_akan(book, dialect=DEFAULT_DIALECT):
    """Return the Akan book name for an English book, or ``None``.

    :param book: English book name or abbreviation (str).
    :param dialect: One of :data:`AKAN_DIALECTS`.
    :return: Akan book name (str) or ``None``.
    """
    if dialect not in AKAN_DIALECTS:
        dialect = DEFAULT_DIALECT
    entry = _NAME_INDEX.get(normalize(book))
    if not entry:
        return None
    english, book_id = entry
    return AKAN_BY_ID[book_id].get(dialect)


def akan_to_english(name):
    """Return ``(english_book, book_reference_id)`` for an Akan/English name.

    :param name: A book name in Akan (any dialect) or English (str).
    :return: Tuple ``(english, book_reference_id)`` or ``None`` if unknown.
    """
    return _NAME_INDEX.get(normalize(name))


def parse_akan_reference(text, dialect=DEFAULT_DIALECT):
    """Parse a scripture reference spoken/written in English or Akan.

    Handles code-switching and several natural phrasings, e.g.::

        "John 3:16"
        "Yohane 3:16"
        "Yɛnkan Yohane ti 3 nkyekyɛm 16"
        "John chapter 3 verse 16"
        "Yohane 3 verse 16"

    :param text: The transcribed/raw reference string.
    :param dialect: Preferred Akan dialect (affects nothing for resolution,
        but accepted for API symmetry with the rest of the engine).
    :return: ``(book_reference_id, english_book, chapter, verse)`` or ``None``.
    """
    if not text:
        return None
    text = _LEAD_INS.sub('', text).strip()
    if not text:
        return None

    # 1) Find the book name: scan for the longest known book token.
    norm = normalize(text)
    best = None  # (span_start, span_end, english, book_id)
    for token, value in _NAME_INDEX.items():
        # Word-boundary-ish: token must be delimited in the normalised text.
        for m in re.finditer(re.escape(token), norm):
            start, end = m.start(), m.end()
            prev = norm[start - 1] if start > 0 else ' '
            nxt = norm[end] if end < len(norm) else ' '
            if not (prev.isalnum() or nxt.isalnum()):
                if best is None or (end - start) > (best[1] - best[0]):
                    best = (start, end, value[0], value[1])
    if best is None:
        return None
    _, end, english, book_id = best
    remainder = text[end:].strip()

    # 2) Extract chapter and verse numbers from the remainder.
    chapter = verse = None
    # Pattern A: "3:16" or "3 : 16"
    m = re.search(r'{c}\s*:\s*{v}'.format(c=_NUM, v=_NUM), remainder)
    if m:
        chapter, verse = int(m.group(1)), int(m.group(2))
    else:
        # Pattern B: "chapter 3 verse 16" / "ti 3 nkyekyɛm 16" / "3 verse 16"
        nums = [int(n) for n in re.findall(r'\d{1,3}', remainder)]
        if len(nums) >= 2:
            chapter, verse = nums[0], nums[1]
        elif len(nums) == 1:
            chapter, verse = nums[0], 1
    if chapter is None:
        return None
    if verse is None:
        verse = 1
    return book_id, english, chapter, verse


def list_akan_books(dialect=DEFAULT_DIALECT):
    """Return a list of ``(book_reference_id, akan_name, english)`` tuples."""
    out = []
    for _id in sorted(AKAN_BY_ID):
        out.append((_id, AKAN_BY_ID[_id].get(dialect), AKAN_BY_ID[_id]['english']))
    return out
