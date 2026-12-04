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
The :mod:`akan` module provides an importer for Akan (Twi / Fante) Bibles in a
structured JSON or XML format, designed for the LP Ghana dual-language
(Akan / English) Bible engine.

The importer guarantees a 1:1 alignment between Akan and English book names by
resolving every Akan book name to OpenLP's canonical ``book_reference_id`` via
:mod:`openlp.plugins.bibles.lib.akan_books`. This means an Akan Bible imported
with this importer lines up verse-for-verse with an English Bible (e.g. the
Akan book *Yohane* becomes John, ``book_reference_id`` 43), so the two can be
shown together in a parallel top/bottom slide.

JSON format
===========

::

    {
      "name": "Bibilia Kronkron (Twi)",
      "abbreviation": "TW",
      "language": "ak",
      "dialect": "asante_twi",
      "copyright": "(c) Bible Society of Ghana",
      "permissions": "Used by permission",
      "books": [
        {
          "book": "John",            // optional English name
          "book_akan": "Yohane",     // optional Akan name (either is enough)
          "chapters": [
            {
              "chapter": 3,
              "verses": [
                {"verse": 16, "text": "..."},
                {"verse": 17, "text": "..."}
              ]
            }
          ]
        }
      ]
    }

XML format
==========

.. code-block:: xml

    <bible name="Bibilia Kronkron (Twi)" language="ak" dialect="asante_twi">
      <book name="Yohane">
        <chapter n="3">
          <verse n="16">...</verse>
          <verse n="17">...</verse>
        </chapter>
      </book>
    </bible>

See ``resources/akan_bible_schema.json`` for a formal description of the JSON
format and ``resources/sample_akan_yohane.json`` for a runnable sample.
"""

import json
import logging
from pathlib import Path
from typing import Optional

from lxml import etree

from openlp.core.common.i18n import translate
from openlp.core.lib.exceptions import ValidationError
from openlp.plugins.bibles.lib.akan_books import (
    AKAN_DIALECTS, akan_to_english, english_to_akan, normalize)
from openlp.plugins.bibles.lib.bibleimport import BibleImport

log = logging.getLogger(__name__)

# Metadata keys used to mark a Bible as an Akan dual-language source.
META_AKAN = 'dual_language_akan'
META_AKAN_DIALECT = 'akan_dialect'


class AkanBible(BibleImport):
    """
    Import an Akan (Twi / Fante) Bible from a structured JSON or XML file and
    store it so that it aligns 1:1 with the English Bible books.
    """
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.log_info(self.__class__.__name__)
        self.file_path = kwargs.get('file_path')
        self.dialect = kwargs.get('akan_dialect', 'asante_twi')
        if self.dialect not in AKAN_DIALECTS:
            self.dialect = 'asante_twi'

    # ------------------------------------------------------------------
    # Public entry point
    # ------------------------------------------------------------------
    def do_import(self, bible_name: Optional[str] = None) -> bool:
        """
        Import an Akan Bible from the supplied file.

        :param bible_name: Optional override for the Bible name.
        :return: ``True`` on success, ``False`` on failure or cancellation.
        """
        if not self.file_path or not Path(self.file_path).exists():
            self.log_error('No Akan Bible file supplied.')
            return False
        # Determine format from extension or content.
        suffix = Path(self.file_path).suffix.lower()
        try:
            if suffix == '.xml':
                data = self._load_xml(self.file_path)
            else:
                data = self._load_json(self.file_path)
        except (ValueError, etree.XMLSyntaxError) as exc:
            self.log_exception('Failed to parse Akan Bible file: {err}'.format(err=exc))
            return False

        bible_name = bible_name or data.get('name') or 'Akan Bible'
        # Resolve the Akan language id (falls back to the ISO code 'ak').
        self.language_id = self.get_language_id('ak', bible_name) or 'ak'
        if self.stop_import_flag:
            return False

        books = data.get('books', [])
        if not books:
            self.log_error('The Akan Bible file contains no books.')
            return False
        dialect = data.get('dialect') or self.dialect
        number_of_books = len(books)

        if self.wizard:
            self.wizard.progress_bar.setMinimum(0)
            self.wizard.progress_bar.setMaximum(number_of_books)

        for raw_book in books:
            if self.stop_import_flag:
                break
            self._import_book(raw_book, number_of_books, dialect)

        # Persist metadata, including dual-language markers.
        self.save_meta('name', bible_name)
        self.save_meta('language_id', self.language_id)
        if data.get('copyright'):
            self.save_meta('copyright', data['copyright'])
        if data.get('permissions'):
            self.save_meta('permissions', data['permissions'])
        if data.get('abbreviation'):
            self.save_meta('abbreviation', data['abbreviation'])
        self.save_meta(META_AKAN, 'True')
        self.save_meta(META_AKAN_DIALECT, dialect)
        self.session.commit()
        return True

    # ------------------------------------------------------------------
    # Per-book import
    # ------------------------------------------------------------------
    def _import_book(self, raw_book, number_of_books, dialect):
        book_eng = raw_book.get('book')
        book_akan = raw_book.get('book_akan')
        book_ref_id = None
        # Resolve the canonical book via the Akan mapping when an Akan name is
        # supplied, guaranteeing the 1:1 alignment with the English Bible.
        if book_akan:
            resolved = akan_to_english(book_akan)
            if resolved:
                book_eng, book_ref_id = resolved
            elif not book_eng:
                book_eng = book_akan
        if not book_eng:
            self.log_error('A book entry has neither "book" nor "book_akan": {b}'.format(b=raw_book))
            return
        if self.wizard:
            self.wizard.increment_progress_bar(
                translate('BiblesPlugin.AkanBible', 'Importing {book}...').format(book=book_eng))
        # find_and_create_book resolves the book_reference_id (preferring our
        # mapped guess_id) and creates the book row.
        book = self.find_and_create_book(book_eng, number_of_books, self.language_id, guess_id=book_ref_id)
        if book is None:
            self.log_error('Could not resolve book "{book}".'.format(book=book_eng))
            return
        # Group verses by chapter for efficient bulk insertion.
        chapters = raw_book.get('chapters', [])
        for chapter in chapters:
            chapter_num = int(chapter.get('chapter') or chapter.get('n') or 1)
            verse_map = {}
            for verse in chapter.get('verses', []):
                v_num = int(verse.get('verse') or verse.get('n') or 1)
                verse_map[v_num] = verse.get('text', '').strip()
            if verse_map:
                self.create_chapter(book.id, chapter_num, verse_map)
        self.session.commit()

    # ------------------------------------------------------------------
    # Loaders
    # ------------------------------------------------------------------
    def _load_json(self, file_path):
        """Load and lightly validate the Akan Bible JSON file."""
        with Path(file_path).open('r', encoding='utf-8') as handle:
            data = json.load(handle)
        if not isinstance(data, dict) or 'books' not in data:
            raise ValueError('Akan Bible JSON must be an object with a "books" array.')
        return data

    def _load_xml(self, file_path):
        """Load an Akan Bible XML file and normalise it to the JSON shape."""
        tree = etree.parse(str(file_path), parser=etree.XMLParser(recover=True))
        root = tree.getroot()
        if normalize(root.tag) not in ('bible', 'xmlbible'):
            raise ValueError('Unsupported XML root element: {tag}'.format(tag=root.tag))
        data = {
            'name': root.get('name'),
            'abbreviation': root.get('abbreviation'),
            'language': root.get('language', 'ak'),
            'dialect': root.get('dialect', self.dialect),
            'copyright': root.get('copyright'),
            'permissions': root.get('permissions'),
            'books': [],
        }
        for book_el in root.findall('book'):
            book_akan = book_el.get('name')
            book_eng = book_el.get('book')  # optional English override
            chapters = []
            for ch_el in book_el.findall('chapter'):
                verses = []
                for v_el in ch_el.findall('verse'):
                    verses.append({'verse': int(v_el.get('n') or 1), 'text': (v_el.text or '').strip()})
                chapters.append({'chapter': int(ch_el.get('n') or 1), 'verses': verses})
            data['books'].append({'book': book_eng, 'book_akan': book_akan, 'chapters': chapters})
        return data
