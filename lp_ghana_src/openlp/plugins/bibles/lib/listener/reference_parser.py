##########################################################################
# LP Ghana - Open Source Lyrics Projection                                 #
# ---------------------------------------------------------------------- #
# Copyright (c) 2025 LP Ghana Developers                                   #
#                                                                        #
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
Detect Bible references inside free-form transcribed speech (English or Akan/Twi).

The detector is deliberately self-contained (no OpenLP imports) so it can be
unit-tested in isolation. When running inside LP Ghana it prefers the richer
``openlp.plugins.bibles.lib.akan_books.parse_akan_reference`` mapping (which
understands code-switching and Twi phrasing) and only falls back to the built-in
table below when OpenLP is not importable.
"""
import re

# 66-book Protestant canon (canonical English name -> [aliases]).
_BOOKS = [
    ('Genesis', ['gen', 'ge', 'ntwraseɛ', 'ntwrasee']),
    ('Exodus', ['exod', 'ex', 'exit', 'nkɔwano']),
    ('Leviticus', ['lev', 'le', 'ntiwim']),
    ('Numbers', ['num', 'nm', 'dodoɔ']),
    ('Deuteronomy', ['deut', 'dt', 'sanwɔnwoma']),
    ('Joshua', ['josh', 'jos', 'yosua']),
    ('Judges', ['judg', 'jdg', 'atɛnfoɔ']),
    ('Ruth', ['ruth', 'ru', 'ruut']),
    ('1 Samuel', ['1sam', '1sa', 'samuel a edi kan']),
    ('2 Samuel', ['2sam', '2sa', 'samuel a ɛto so abien']),
    ('1 Kings', ['1kgs', '1ki', 'awurade ahenfo a edi kan']),
    ('2 Kings', ['2kgs', '2ki', 'awurade ahenfo a ɛto so abien']),
    ('1 Chronicles', ['1chr', '1ch', 'ndwomfo abakɔsɛm a edi kan']),
    ('2 Chronicles', ['2chr', '2ch', 'ndwomfo abakɔsɛm a ɛto so abien']),
    ('Ezra', ['ezra', 'ezr']),
    ('Nehemiah', ['neh', 'nehemia']),
    ('Esther', ['esth', 'est', 'ɛseta']),
    ('Job', ['job', 'jb']),
    ('Psalms', ['ps', 'psa', 'psalm', 'asembɔnnwoma', 'nwomkro', 'nwom']),
    ('Proverbs', ['prov', 'pr', 'abɛn']),
    ('Ecclesiastes', ['eccl', 'ec', 'okwankyerefo']),
    ('Song of Songs', ['song', 'sos', 'dwom ahorow']),
    ('Isaiah', ['isa', 'is', 'yesaya']),
    ('Jeremiah', ['jer', 'je', 'jeremaia']),
    ('Lamentations', ['lam', 'la', 'awehawi']),
    ('Ezekiel', ['ezek', 'eze', 'ekyɛzikɛl']),
    ('Daniel', ['dan', 'da', 'daniel']),
    ('Hosea', ['hos', 'ho', 'osea']),
    ('Joel', ['joel', 'jl']),
    ('Amos', ['amos', 'am']),
    ('Obadiah', ['obad', 'ob']),
    ('Jonah', ['jonah', 'jon', 'yona']),
    ('Micah', ['mic', 'mi', 'mika']),
    ('Nahum', ['nah', 'na']),
    ('Habakkuk', ['hab', 'hb', 'habakuk']),
    ('Zephaniah', ['zeph', 'zep', 'sepania']),
    ('Haggai', ['hag', 'hg']),
    ('Zechariah', ['zech', 'zec', 'sekaría']),
    ('Malachi', ['mal', 'ml']),
    ('Matthew', ['matt', 'mt', 'mateo', 'matewo']),
    ('Mark', ['mark', 'mk', 'maro']),
    ('Luke', ['luke', 'lk', 'luka']),
    ('John', ['john', 'jn', 'yohane']),
    ('Acts', ['acts', 'ac', 'asɛmpa dwumadie', 'sumafoɔ']),
    ('Romans', ['rom', 'ro', 'romafoɔ']),
    ('1 Corinthians', ['1cor', '1co', 'korintofo a edi kan']),
    ('2 Corinthians', ['2cor', '2co', 'korintofo a ɛto so abien']),
    ('Galatians', ['gal', 'ga', 'galatiafoɔ']),
    ('Ephesians', ['eph', 'ep', 'efesefoɔ']),
    ('Philippians', ['phil', 'php', 'afilipifoɔ']),
    ('Colossians', ['col', 'co', 'kolosaifoɔ']),
    ('1 Thessalonians', ['1thess', '1th', 'tesalonikafo a edi kan']),
    ('2 Thessalonians', ['2thess', '2th', 'tesalonikafo a ɛto so abien']),
    ('1 Timothy', ['1tim', '1ti', 'timoteo a edi kan']),
    ('2 Timothy', ['2tim', '2ti', 'timoteo a ɛto so abien']),
    ('Titus', ['titus', 'tit', 'tito']),
    ('Philemon', ['phlm', 'phm', 'filemon']),
    ('Hebrews', ['heb', 'he', 'hebreo']),
    ('James', ['jas', 'jm', 'yakob']),
    ('1 Peter', ['1pet', '1pe', 'pita a edi kan']),
    ('2 Peter', ['2pet', '2pe', 'pita a ɛto so abien']),
    ('1 John', ['1john', '1jn', 'yohane a edi kan']),
    ('2 John', ['2john', '2jn', 'yohane a ɛto so abien']),
    ('3 John', ['3john', '3jn', 'yohane a ɛto so mmiensa']),
    ('Jude', ['jude', 'jud', 'yuda']),
    ('Revelation', ['rev', 're', 'nkɔwimmuae', 'awisiwiri']),
]

# Build a normalised lookup: alias -> canonical english name.
_LOOKUP = {}
for _canon, _aliases in _BOOKS:
    _LOOKUP[_canon.lower()] = _canon
    for _a in _aliases:
        _LOOKUP[_a.lower()] = _canon

# Try to upgrade to OpenLP's richer Akan-aware parser when available.
try:
    from openlp.plugins.bibles.lib.akan_books import parse_akan_reference as _oai_parse
    _HAVE_OPENLP = True
except Exception:  # pragma: no cover - sandbox without OpenLP
    _oai_parse = None
    _HAVE_OPENLP = False

_REF_RE = re.compile(r'(\d{1,3})\s*[:\-–]\s*(\d{1,3})(?:\s*[-–]\s*(\d{1,3}))?')


def _strip_leading(text):
    # Drop filler words preachers use before a reference.
    text = re.sub(r'^(read|let us read|turn to|please turn to|open your bibles to|'
                  r'san yɛ|kenkan|monkenkan|hwɛ)\b[\s,.:-]*', '', text,
                  flags=re.IGNORECASE)
    return text.strip()


def _find_book(text):
    """Return (canonical_book, end_index) for the longest matching book token."""
    norm = text.lower()
    best = None
    for token, canon in _LOOKUP.items():
        for m in re.finditer(re.escape(token), norm):
            s, e = m.start(), m.end()
            prev = norm[s - 1] if s > 0 else ' '
            nxt = norm[e] if e < len(norm) else ' '
            if not (prev.isalnum() or nxt.isalnum()):
                if best is None or (e - s) > (best[1] - best[0]):
                    best = (s, e, canon)
    return best


def _akan_reference(text):
    """Fallback to the authoritative Akan book-name mapping (no verse ranges)."""
    if not (_HAVE_OPENLP and _oai_parse):
        return None
    try:
        res = _oai_parse(text)
    except Exception:  # never let a bad mapping crash the listener
        return None
    if not res:
        return None
    _book_id, english, chapter, verse = res
    return {'book': english, 'chapter': chapter, 'verse': verse, 'end_verse': None}


def detect_reference(text):
    """
    Detect a single Bible reference in ``text``.

    :param text: Transcribed speech / free text.
    :return: dict ``{'book': <english>, 'chapter': int, 'verse': int,
             'end_verse': int|None}`` or ``None``.
    """
    if not text:
        return None
    # The built-in parser runs first because it preserves verse ranges
    # (e.g. "Romans 8:28-30"). Any miss - including an unknown Twi book name
    # like "Yesaia" or "Asomafo Nhomakorabea" - falls back to the richer
    # Akan mapping shipped with LP Ghana.
    cleaned = _strip_leading(text)
    if not cleaned:
        return None
    book = _find_book(cleaned)
    if book:
        s, e, canon = book
        remainder = cleaned[e:].strip()
        m = _REF_RE.search(remainder)
        if m:
            return {'book': canon, 'chapter': int(m.group(1)), 'verse': int(m.group(2)),
                    'end_verse': int(m.group(3)) if m.group(3) else None}
        # "chapter 3 verse 16" style
        nums = [int(n) for n in re.findall(r'\d{1,3}', remainder)]
        if len(nums) >= 2:
            return {'book': canon, 'chapter': nums[0], 'verse': nums[1],
                    'end_verse': nums[2] if len(nums) > 2 else None}
    return _akan_reference(text)


def format_reference(ref):
    """Render a detected reference dict back to 'Book ch:verse' form."""
    if not ref:
        return ''
    out = '{book} {chapter}:{verse}'.format(**ref)
    if ref.get('end_verse'):
        out += '-{0}'.format(ref['end_verse'])
    return out


# ---------------------------------------------------------------------------
# Language + "show both" intent detection
# ---------------------------------------------------------------------------
def _fold(text):
    """ASCII-fold Twi diacritics (ɛ->e, ɔ->o) and lower-case for tolerant matching."""
    text = text.lower()
    text = text.replace('ɛ', 'e').replace('Ɛ', 'E')
    text = text.replace('ɔ', 'o').replace('Ɔ', 'O')
    return text


# Explicit language keywords (ascii-folded form). "borofo" is Twi for English.
_LANG_AK = ['twi', 'akan', 'aken', 'wo twi', 'twi kasa', 'akan kasa', 'twi mu']
_LANG_EN = ['english', 'borofo', 'in english', 'english version', 'borofo kasa']
# "Show both / side-by-side" triggers for dual-language display.
_DUAL = ['both', 'dual', 'side by side', 'together', 'nkabom', 'mmienu',
         'twi ne borofo', 'akan ne borofo', 'show both', 'both versions', 'parallel']

# Twi-specific book-name tokens. When one of these appears we infer a Twi request.
# Built primarily from the authoritative Akan mapping (the same names shown in the
# imported Bible) so detection never drifts from what is actually displayed.
TWI_BOOK_TOKENS = {
    'ntwraseɛ', 'nkɔwano', 'yosua', 'atɛnfoɔ', 'yohane', 'mateo', 'luka',
    'romafoɔ', 'tito', 'filemon', 'hebreo', 'yakob', 'yuda', 'nwomkro',
}
try:
    from openlp.plugins.bibles.lib.akan_books import AKAN_BY_ID as _AKAN_BY_ID
    _twi_from_map = set()
    for _entry in _AKAN_BY_ID.values():
        for _col in ('asante_twi', 'akuapem_twi', 'fante'):
            _name = _entry.get(_col)
            if _name:
                _twi_from_map.add(_fold(_name))
    TWI_BOOK_TOKENS = TWI_BOOK_TOKENS | _twi_from_map
except Exception:
    pass


def detect_intent(text, detected_language=None):
    """
    Decide the desired display language and whether side-by-side dual is requested.

    :param text: The transcribed speech / free text.
    :param detected_language: optional language code from the STT engine.
        Only ``'en'`` and explicit Akan codes (``'ak'``, ``'tw'``, ``'twi'``)
        are trusted. Whisper has no native Twi language code, so an unrelated
        guess (French, Yoruba, ...) must **not** be treated as Twi.
    :return: dict ``{'language': 'en'|'ak'|None, 'dual': bool}``.
             ``language`` is ``None`` when no signal is present (caller should
             fall back to its own default, e.g. English).
    """
    if not text:
        return {'language': None, 'dual': False}
    folded = _fold(text)
    dual = any(k in folded for k in _DUAL)
    twi_hits = sum(1 for t in TWI_BOOK_TOKENS if t in folded)
    eng_hits = sum(1 for canon, _aliases in _BOOKS if _fold(canon) in folded)
    # 1) Explicit language keywords always win outright.
    if any(k in folded for k in _LANG_AK):
        return {'language': 'ak', 'dual': dual}
    if any(k in folded for k in _LANG_EN):
        return {'language': 'en', 'dual': dual}
    # 2) Book-name vocabulary is stronger than a potentially wrong STT guess.
    if twi_hits > 0 and eng_hits == 0:
        return {'language': 'ak', 'dual': dual}
    if eng_hits > 0 and twi_hits == 0:
        return {'language': 'en', 'dual': dual}
    # 3) Trusted language codes only. An unsupported/unknown code deliberately
    #    yields None so the caller applies its default rather than projecting
    #    the wrong Bible.
    lang = (detected_language or '').lower()
    if lang == 'en':
        return {'language': 'en', 'dual': dual}
    if lang in ('ak', 'tw', 'twi'):
        return {'language': 'ak', 'dual': dual}
    return {'language': None, 'dual': dual}
