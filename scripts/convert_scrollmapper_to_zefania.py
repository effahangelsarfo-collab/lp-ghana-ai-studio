#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Convert a scrollmapper Bible JSON file (sources/<lang>/<VER>/<VER>.json) into a
Zefania 2005 XML file that LP Ghana / OpenLP can import directly.

scrollmapper JSON shape (per version):

    {
      "books": [
        {
          "name": "Genesis",
          "chapters": [
            {
              "chapter": 1,
              "name": "Genesis 1",
              "verses": [
                {"verse": 1, "chapter": 1, "name": "Genesis 1:1", "text": "..."},
                ...
              ]
            },
            ...
          ]
        },
        ...
      ]
    }

Zefania 2005 output (the only attributes LP Ghana's Zefania importer actually
reads are: INFORMATION/language, BIBLEBOOK/@bnumber, CHAPTER/@cnumber,
VERS/@vnumber and VERS text).  We deliberately OMIT @bname so the importer
falls back to int(bnumber) -> canonical book_reference_id (1..66) and stores
OpenLP's own canonical English book names.  This keeps cross-Bible verse
alignment (which is keyed by book_reference_id) correct.

Usage:
    python3 convert_scrollmapper_to_zefania.py INPUT.json OUTPUT.xml \
        --name "King James Version" --lang en
"""

import argparse
import html
import sys
from xml.sax.saxutils import escape as _xml_escape

# Order is the standard Protestant 66-book canon (OT 1..39, NT 40..66) which is
# exactly the book_reference_id LP Ghana/OpenLP expects.
TESTAMENT_ID = [None] + ['OT'] * 39 + ['NT'] * 27


def xml_escape(text):
    """Escape the five XML special characters (text content only)."""
    if text is None:
        return ''
    # escape() handles &, <, >; we also guard quotes just in case of attributes.
    return _xml_escape(str(text), {'"': '&quot;', "'": '&apos;'})


def convert(input_path, output_path, bible_name, lang):
    import json

    with open(input_path, 'r', encoding='utf-8') as fh:
        data = json.load(fh)

    books = data.get('books')
    if not books:
        raise SystemExit('No "books" array found in {0}'.format(input_path))

    if len(books) not in (66, 39, 27):
        print('WARNING: {0} books found (expected 66/39/27)'.format(len(books)),
              file=sys.stderr)

    lines = []
    lines.append('<?xml version="1.0" encoding="UTF-8"?>')
    lines.append('<XMLBIBLE xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
                 'xsi:noNamespaceSchemaLocation="zef2005.xsd" '
                 'version="2.0.1.18" status="v" '
                 'biblename="{name}" type="x-{lang}" lang="{lang}">'.format(
                     name=xml_escape(bible_name), lang=lang))
    lines.append('  <INFORMATION>')
    lines.append('    <language>{0}</language>'.format(xml_escape(lang)))
    lines.append('    <version>{0}</version>'.format(xml_escape(bible_name)))
    lines.append('  </INFORMATION>')

    total_verses = 0
    for idx, book in enumerate(books):
        bnumber = idx + 1
        chapters = book.get('chapters') or []
        lines.append('  <BIBLEBOOK bnumber="{0}">'.format(bnumber))
        for chapter in chapters:
            if isinstance(chapter, dict):
                cnumber = chapter.get('chapter')
                verses = chapter.get('verses') or []
            else:
                # Defensive: some exports use a plain list of verse strings.
                cnumber = None
                verses = chapter if isinstance(chapter, list) else []
            if cnumber is None:
                continue
            lines.append('    <CHAPTER cnumber="{0}">'.format(cnumber))
            for verse in verses:
                if isinstance(verse, dict):
                    vnumber = verse.get('verse')
                    vtext = verse.get('text')
                else:
                    vnumber = None
                    vtext = verse
                if vnumber is None:
                    continue
                lines.append('      <VERS vnumber="{0}">{1}</VERS>'.format(
                    vnumber, xml_escape(vtext)))
                total_verses += 1
            lines.append('    </CHAPTER>')
        lines.append('  </BIBLEBOOK>')

    lines.append('</XMLBIBLE>')

    with open(output_path, 'w', encoding='utf-8') as fh:
        fh.write('\n'.join(lines) + '\n')

    print('Wrote {0}'.format(output_path))
    print('  books : {0}'.format(len(books)))
    print('  verses: {0}'.format(total_verses))
    return len(books), total_verses


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('input', help='scrollmapper Bible .json file')
    ap.add_argument('output', help='Zefania .xml output file')
    ap.add_argument('--name', default='Imported Bible',
                    help='Display name of the Bible')
    ap.add_argument('--lang', default='en', help='ISO language code (e.g. en)')
    args = ap.parse_args()
    convert(args.input, args.output, args.name, args.lang)


if __name__ == '__main__':
    main()
