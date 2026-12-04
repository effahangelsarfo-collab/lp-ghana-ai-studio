#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Convert the Beblia Twi (Akan) Bible XML into the structured JSON verse-mapping
format consumed directly by LP Ghana's AkanBible importer.

Source: Beblia "Holy-Bible-XML-Format" Twi files (Asante + Akuapem Twi).
Each <book> is keyed by a 1-66 canon `number`, mapped to the standard
Protestant canon order, so book normalisation is exact.

Output (into ../data/akan_bibles/processed):
  * akan_verses.json          - Asante Twi (default dialect)
  * akan_verses_akuapem.json  - Akuapem Twi

The produced JSON matches openlp.plugins.bibles.lib.importers.akan.AkanBible:
    {
      "name", "abbreviation", "language":"ak", "dialect",
      "copyright", "permissions",
      "books": [ { "book":<english>, "chapters":[ {chapter, verses:[{verse,text}]} ] } ]
    }

Usage:
  python scripts/convert_akan_json.py
"""
import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / 'data' / 'akan_bibles' / 'raw'
OUT = ROOT / 'data' / 'akan_bibles' / 'processed'

# (number, english_name, osis_id) in standard Protestant canon order (1-66).
BOOKS = [
    (1, 'Genesis', 'Gen'), (2, 'Exodus', 'Exod'), (3, 'Leviticus', 'Lev'),
    (4, 'Numbers', 'Num'), (5, 'Deuteronomy', 'Deut'), (6, 'Joshua', 'Josh'),
    (7, 'Judges', 'Judg'), (8, 'Ruth', 'Ruth'), (9, '1 Samuel', '1Sam'),
    (10, '2 Samuel', '2Sam'), (11, '1 Kings', '1Kgs'), (12, '2 Kings', '2Kgs'),
    (13, '1 Chronicles', '1Chr'), (14, '2 Chronicles', '2Chr'), (15, 'Ezra', 'Ezra'),
    (16, 'Nehemiah', 'Neh'), (17, 'Esther', 'Esth'), (18, 'Job', 'Job'),
    (19, 'Psalms', 'Ps'), (20, 'Proverbs', 'Prov'), (21, 'Ecclesiastes', 'Eccl'),
    (22, 'Song of Songs', 'Song'), (23, 'Isaiah', 'Isa'), (24, 'Jeremiah', 'Jer'),
    (25, 'Lamentations', 'Lam'), (26, 'Ezekiel', 'Ezek'), (27, 'Daniel', 'Dan'),
    (28, 'Hosea', 'Hos'), (29, 'Joel', 'Joel'), (30, 'Amos', 'Amos'),
    (31, 'Obadiah', 'Obad'), (32, 'Jonah', 'Jonah'), (33, 'Micah', 'Mic'),
    (34, 'Nahum', 'Nah'), (35, 'Habakkuk', 'Hab'), (36, 'Zephaniah', 'Zeph'),
    (37, 'Haggai', 'Hag'), (38, 'Zechariah', 'Zech'), (39, 'Malachi', 'Mal'),
    (40, 'Matthew', 'Matt'), (41, 'Mark', 'Mark'), (42, 'Luke', 'Luke'),
    (43, 'John', 'John'), (44, 'Acts', 'Acts'), (45, 'Romans', 'Rom'),
    (46, '1 Corinthians', '1Cor'), (47, '2 Corinthians', '2Cor'), (48, 'Galatians', 'Gal'),
    (49, 'Ephesians', 'Eph'), (50, 'Philippians', 'Phil'), (51, 'Colossians', 'Col'),
    (52, '1 Thessalonians', '1Thess'), (53, '2 Thessalonians', '2Thess'),
    (54, '1 Timothy', '1Tim'), (55, '2 Timothy', '2Tim'), (56, 'Titus', 'Titus'),
    (57, 'Philemon', 'Phlm'), (58, 'Hebrews', 'Heb'), (59, 'James', 'Jas'),
    (60, '1 Peter', '1Pet'), (61, '2 Peter', '2Pet'), (62, '1 John', '1John'),
    (63, '2 John', '2John'), (64, '3 John', '3John'), (65, 'Jude', 'Jude'),
    (66, 'Revelation', 'Rev'),
]
NUM_TO_BOOK = {num: (eng, osis) for num, eng, osis in BOOKS}

# (source_xml, output_json, name, abbreviation, dialect)
SOURCES = [
    ('TwiRevisedBible.xml', 'akan_verses.json',
     'Bibilia Kronkron (Asante Twi)', 'ASW', 'asante_twi'),
    ('TwiAkuapemBible.xml', 'akan_verses_akuapem.json',
     'Bibilia Kronkron (Akuapem Twi)', 'AKP', 'akuapem_twi'),
]

COPYRIGHT = 'The Bible Society of Ghana, 2012'
PERMISSIONS = 'Used by permission'


def verse_text(verse_elem):
    return ''.join(verse_elem.itertext()).strip()


def convert_one(xml_name, name, abbrev, dialect):
    """Parse a Beblia XML and return the AkanBible-schema dict."""
    root = ET.parse(str(RAW / xml_name)).getroot()
    translation = root.get('translation', name)
    books_out = []
    n_verses = 0
    # Books live inside <testament name="Old|New"> elements.
    for testament in root.findall('testament'):
        for book_el in testament.findall('book'):
            num = int(book_el.get('number', '0'))
            eng, _osis = NUM_TO_BOOK.get(num, (None, None))
            if eng is None:
                print(f'  WARN: unknown book number {num} (skipped)')
                continue
            chapters = []
            for ch_el in book_el.findall('chapter'):
                ch_num = int(ch_el.get('number', '0'))
                verses = []
                for v_el in ch_el.findall('verse'):
                    v_num = int(v_el.get('number', '0'))
                    text = verse_text(v_el)
                    if text:
                        verses.append({'verse': v_num, 'text': text})
                        n_verses += 1
                if verses:
                    chapters.append({'chapter': ch_num, 'verses': verses})
            books_out.append({'book': eng, 'chapters': chapters})
    data = {
        'name': name,
        'abbreviation': abbrev,
        'language': 'ak',
        'dialect': dialect,
        'copyright': COPYRIGHT,
        'permissions': PERMISSIONS,
        'source_translation': translation,
        'books': books_out,
    }
    return data, len(books_out), n_verses


def main():
    overall = True
    for xml_name, out_name, name, abbrev, dialect in SOURCES:
        src = RAW / xml_name
        if not src.exists():
            print(f'MISSING source: {src}')
            overall = False
            continue
        print(f'\n[convert] {xml_name} -> {out_name} (dialect={dialect})')
        data, n_books, n_verses = convert_one(xml_name, name, abbrev, dialect)
        out = OUT / out_name
        out.write_text(json.dumps(data, ensure_ascii=False, indent=1),
                       encoding='utf-8')
        print(f'  wrote {out}  books={n_books}  verses={n_verses}')
        if n_books != 66:
            print(f'  WARN: expected 66 books, got {n_books}')
            overall = False
    print('\n' + ('JSON CONVERSION COMPLETE' if overall else 'JSON CONVERSION HAD WARNINGS'))
    return 0 if overall else 1


if __name__ == '__main__':
    sys.exit(main())
