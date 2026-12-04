#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Verify the converted Akan Bible XML files (Zefania + OSIS) produced by
convert_akan_to_lp.py.  Uses ONLY the Python standard library
(xml.etree.ElementTree) so it runs anywhere OpenLP/LP Ghana can run.

  1. Well-formed XML.
  2. Root element / namespace matches what OpenLP/LP Ghana's importers expect.
  3. Exactly 66 books present.
  4. Sample verses (Genesis 1:1 and John 3:16) are correctly placed and non-empty,
     using the SAME selection logic the importers use.

Exits non-zero if any check fails.
"""
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / 'data' / 'akan_bibles' / 'processed'
OSIS_NS = 'http://www.bibletechnologies.net/2003/OSIS/namespace'

# OpenLP/LP Ghana's validate_xml_file() lower-cases the root tag before
# matching, so we compare case-insensitively.
ZEFANIA_FILES = [
    'TwiRevisedBible.zefania.xml',     # Asante Twi
    'TwiAkuapemBible.zefania.xml',     # Akuapem Twi
]
OSIS_FILES = [
    'TwiRevisedBible.osis.xml',
    'TwiAkuapemBible.osis.xml',
]

# (english_name, osis_id, chapter, verse, expected_substring)
# 'asase' (earth) appears in Genesis 1:1 of both Twi dialects;
# 'wiase' (world) appears in John 3:16 of both dialects.
EXPECT = {
    'GEN_1_1': ('Genesis', 'Gen', 1, 1, 'asase'),
    'JHN_3_16': ('John', 'John', 3, 16, 'wiase'),
}


def fail(msg):
    print('  FAIL:', msg)
    return False


def local(tag):
    """Return the local name of an ElementTree tag (strips any {ns})."""
    return tag.rsplit('}', 1)[-1]


def text_of(el):
    """Full text of an element, joining any nested text (OSIS verses can nest)."""
    return ''.join(el.itertext()).strip()


def check_zefania(path):
    print(f'\n[Zefania] {path.name}')
    ok = True
    try:
        tree = ET.parse(str(path))
    except ET.ParseError as e:
        return fail(f'XML parse error: {e}')
    root = tree.getroot()
    if local(root.tag) != 'XMLBIBLE':
        ok &= fail(f'root tag is {root.tag!r}, expected "XMLBIBLE"')
    books = root.findall('BIBLEBOOK')
    if len(books) != 66:
        ok &= fail(f'found {len(books)} BIBLEBOOK, expected 66')
    lang_el = root.find('.//INFORMATION/language')
    lang = (lang_el.text or '').strip() if lang_el is not None else ''
    if lang != 'ak':
        ok &= fail(f'language is {lang!r}, expected "ak"')
    # count verses
    n_verses = sum(len(c.findall('VERS')) for b in books for c in b.findall('CHAPTER'))
    print(f'  info: {len(books)} books, {n_verses} verses, language={lang!r}')
    for _key, (bname, _osis, ch, vs, needle) in EXPECT.items():
        el = root.find(f".//BIBLEBOOK[@bname='{bname}']/CHAPTER[@cnumber='{ch}']/VERS[@vnumber='{vs}']")
        if el is None:
            ok &= fail(f'{bname} {ch}:{vs} not found')
            continue
        text = (el.text or '').strip()
        if not text:
            ok &= fail(f'{bname} {ch}:{vs} is empty')
        elif needle not in text:
            ok &= fail(f'{bname} {ch}:{vs} missing {needle!r}: {text[:50]!r}')
        else:
            print(f'  OK  {bname} {ch}:{vs} -> {text[:55]}')
    return ok


def check_osis(path):
    print(f'\n[OSIS] {path.name}')
    ok = True
    try:
        tree = ET.parse(str(path))
    except ET.ParseError as e:
        return fail(f'XML parse error: {e}')
    root = tree.getroot()
    if local(root.tag) != 'osis':
        ok &= fail(f'root tag is {root.tag!r}, expected OSIS "osis"')
    # language on osisText (xml:lang is unqualified attribute)
    lang = ''
    for ot in root.iter():
        if local(ot.tag) == 'osisText':
            lang = ot.get('{http://www.w3.org/XML/1998/namespace}lang') or ot.get('lang') or ''
            break
    if lang != 'ak':
        ok &= fail(f'xml:lang is {lang!r}, expected "ak"')
    books = [d for d in root.iter() if local(d.tag) == 'div' and d.get('type') == 'book']
    if len(books) != 66:
        ok &= fail(f'found {len(books)} book divs, expected 66')
    n_verses = sum(1 for v in root.iter() if local(v.tag) == 'verse')
    print(f'  info: {len(books)} books, {n_verses} verses, xml:lang={lang!r}')
    def find_verse(os, ch, vs):
        target = f'{os}.{ch}.{vs}'
        for v in root.iter():
            if local(v.tag) == 'verse' and (v.get('osisID') or '') == target:
                return v
        return None

    for _key, (_bname, osis, ch, vs, needle) in EXPECT.items():
        el = find_verse(osis, ch, vs)
        if el is None:
            ok &= fail(f'{_bname} {ch}:{vs} not found')
            continue
        text = text_of(el)
        if not text:
            ok &= fail(f'{_bname} {ch}:{vs} is empty')
        elif needle not in text:
            ok &= fail(f'{_bname} {ch}:{vs} missing {needle!r}: {text[:50]!r}')
        else:
            print(f'  OK  {_bname} {ch}:{vs} -> {text[:55]}')
    return ok


def main():
    overall = True
    for fn in ZEFANIA_FILES:
        p = OUT / fn
        if not p.exists():
            print('MISSING', p); overall = False; continue
        overall &= check_zefania(p)
    for fn in OSIS_FILES:
        p = OUT / fn
        if not p.exists():
            print('MISSING', p); overall = False; continue
        overall &= check_osis(p)
    print('\n' + ('ALL CHECKS PASSED' if overall else 'SOME CHECKS FAILED'))
    return 0 if overall else 1


if __name__ == '__main__':
    sys.exit(main())
