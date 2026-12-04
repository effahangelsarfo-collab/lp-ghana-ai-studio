#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Convert Beblia Twi (Akan) Bible XML into OpenLP / LP Ghana importable formats.

Source: Beblia "Holy-Bible-XML-Format" Twi files (Asante Twi, Akuapem Twi).
Each source <book> is keyed by a 1-66 canon `number`, which maps directly to the
standard Protestant canon order, so book normalisation is exact (no fuzzy name
matching needed).

Outputs (into ../data/akan_bibles/processed):
  * Zefania XML  - importable via OpenLP/LP Ghana "Zefania" importer
  * OSIS XML     - importable via OpenLP/LP Ghana "OSIS" importer

Usage:
  python scripts/convert_akan_to_lp.py
"""

import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent          # workspace root
RAW = ROOT / 'data' / 'akan_bibles' / 'raw'
OUT = ROOT / 'data' / 'akan_bibles' / 'processed'

OSIS_NS = 'http://www.bibletechnologies.net/2003/OSIS/namespace'
XML_NS = 'http://www.w3.org/XML/1998/namespace'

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

SOURCE_FILES = [
    ('TwiRevisedBible.xml', 'Twi Bible 2012 (Asante Twi)', 'asante_twi'),
    ('TwiAkuapemBible.xml', 'Twi Akuapem Bible', 'akuapem_twi'),
]


def verse_text(verse_elem):
    """Join all text nodes of a verse (robust to nested markup)."""
    return ''.join(verse_elem.itertext()).strip()


def parse_beblia(path):
    root = ET.parse(path).getroot()
    books = {}
    for b in root.iter('book'):
        try:
            num = int(b.get('number'))
        except (TypeError, ValueError):
            continue
        books[num] = b
    return root, books


def to_zefania(root, books, out_path, lang, name):
    """Emit Zefania XML (no namespace, root <XMLBIBLE>, per OpenLP's Zefania importer)."""
    xmlbible = ET.Element('XMLBIBLE', attrib={
        'biblename': name,
        'type': 'x-Beblia',
        'status': root.get('status', ''),
    })
    info = ET.SubElement(xmlbible, 'INFORMATION')
    lang_el = ET.SubElement(info, 'language')
    lang_el.text = lang

    written = 0
    for num, eng, _osis in BOOKS:
        src = books.get(num)
        if src is None:
            print(f'  ! missing book number {num} ({eng}) in source')
            continue
        bb = ET.SubElement(xmlbible, 'BIBLEBOOK',
                           attrib={'bnumber': str(num), 'bname': eng})
        for ch in src.findall('chapter'):
            chap = ET.SubElement(bb, 'CHAPTER', attrib={'cnumber': ch.get('number')})
            for v in ch.findall('verse'):
                vers = ET.SubElement(chap, 'VERS', attrib={'vnumber': v.get('number')})
                vers.text = verse_text(v)
                written += 1
    ET.indent(xmlbible, space='  ')
    ET.ElementTree(xmlbible).write(out_path, encoding='utf-8', xml_declaration=True)
    return written


def to_osis(root, books, out_path, lang, name):
    """Emit OSIS XML (canonical OSIS namespace + xml:lang), per OpenLP's OSIS importer."""
    osis = ET.Element(f'{{{OSIS_NS}}}osis')
    osis_text = ET.SubElement(osis, f'{{{OSIS_NS}}}osisText',
                              attrib={f'{{{XML_NS}}}lang': lang})
    title = ET.SubElement(osis_text, f'{{{OSIS_NS}}}title')
    title.text = name

    written = 0
    for num, _eng, osis_id in BOOKS:
        src = books.get(num)
        if src is None:
            continue
        # NOTE: OSIS element tags live in the OSIS namespace, but the 'type' and
        # 'osisID' *attributes* are unqualified (no namespace). The OpenLP/LP Ghana
        # OSIS importer reads them via plain .get('osisID'), so they must NOT be
        # namespaced.
        div = ET.SubElement(osis_text, f'{{{OSIS_NS}}}div',
                            attrib={'type': 'book', 'osisID': osis_id})
        for ch in src.findall('chapter'):
            cn = ch.get('number')
            chapter = ET.SubElement(div, f'{{{OSIS_NS}}}chapter',
                                    attrib={'osisID': f'{osis_id}.{cn}'})
            for v in ch.findall('verse'):
                vn = v.get('number')
                verse = ET.SubElement(chapter, f'{{{OSIS_NS}}}verse',
                                      attrib={'osisID': f'{osis_id}.{cn}.{vn}'})
                verse.text = verse_text(v)
                written += 1
    ET.indent(osis, space='  ')
    ET.ElementTree(osis).write(out_path, encoding='utf-8', xml_declaration=True)
    return written


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    total = 0
    for src_file, display, dialect in SOURCE_FILES:
        src_path = RAW / src_file
        if not src_path.exists():
            print(f'SKIP (missing source): {src_path}')
            continue
        print(f'\n=== {display} [{dialect}] ({src_file}) ===')
        root, books = parse_beblia(src_path)
        print(f'  parsed {len(books)} books from source')

        zef = OUT / f'{src_file.rsplit(".", 1)[0]}.zefania.xml'
        n1 = to_zefania(root, books, zef, 'ak', display)
        print(f'  Zefania -> {zef}  ({n1} verses)')

        osis = OUT / f'{src_file.rsplit(".", 1)[0]}.osis.xml'
        n2 = to_osis(root, books, osis, 'ak', display)
        print(f'  OSIS     -> {osis}  ({n2} verses)')
        total += n1 + n2
    print(f'\nDone. {total} verses written across all outputs.')


if __name__ == '__main__':
    sys.exit(main())
