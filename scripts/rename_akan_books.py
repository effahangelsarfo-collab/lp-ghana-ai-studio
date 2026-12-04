# -*- coding: utf-8 -*-
"""
Rename the book names in the *imported* Akan Bible SQLite database(s) so they
display (and, in "Bible" language mode, search) in Akan (Twi) instead of
English.

Background
----------
When the Akan Bible was imported, the importer stored the *English* book name
as the display name (``book.name``).  The Akan book names live in
``openlp/plugins/bibles/lib/akan_books.py`` keyed by OpenLP's canonical
``book_reference_id`` (OT = 1..39, NT = 40..66).  Every book row keeps its
canonical ``book_reference_id``, so re-labelling ``book.name`` does NOT break
verse alignment, dual-language pairing, or search (search matches the name in
"English" language mode, or the Akan name in "Bible" language mode).

This script:
  1. Locates the imported Akan Bible DB(s) in the OpenLP data folder.
  2. Backs each one up to ``<name>.sqlite.bak.<timestamp>``.
  3. Reads the per-DB ``akan_dialect`` metadata (defaults to asante_twi).
  4. Maps every ``book_reference_id`` -> the dialect's Akan name and updates
     ``book.name``.
  5. Prints a before/after report.

It is idempotent: re-running it simply re-asserts the Akan names.
"""

import importlib.util
import os
import sqlite3
from datetime import datetime

# --- locate and load the Akan book mapping (pure-python, no GUI deps) -------
_HERE = os.path.dirname(os.path.abspath(__file__))
_AKAN_MODULE = os.path.join(
    _HERE, '..', 'lp_ghana_src', 'openlp', 'plugins', 'bibles', 'lib', 'akan_books.py')

_spec = importlib.util.spec_from_file_location('akan_books', _AKAN_MODULE)
_akan = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_akan)
AKAN_BY_ID = _akan.AKAN_BY_ID
DIALECT_COLUMN = {'asante_twi': 'asante_twi',
                  'akuapem_twi': 'akuapem_twi',
                  'fante': 'fante'}

# --- locate the OpenLP bibles data folder ------------------------------------
BIBLES_DIR = os.path.expandvars(r'%APPDATA%\openlp\data\bibles')

# Only touch databases that are actually Akan imports (have the marker meta).
AKAN_MARKER = 'dual_language_akan'


def akan_name_for(book_ref_id, column):
    """Return the display name for a book: Akan first, English in parentheses.

    Form: ``Yohane (John)``. When the Akan and English spellings are identical
    (e.g. Ruth, Job) only the single spelling is used to avoid ``Ruth (Ruth)``.
    """
    entry = AKAN_BY_ID.get(int(book_ref_id)) if book_ref_id is not None else None
    if not entry:
        return None
    akan = entry.get(column)
    eng = entry.get('english')
    if akan and eng and akan != eng:
        return '{0} ({1})'.format(akan, eng)
    return akan


def get_metadata(con):
    meta = {}
    try:
        for key, value in con.execute('SELECT key, value FROM metadata'):
            meta[key] = value
    except sqlite3.OperationalError:
        pass
    return meta


def rename_database(db_path):
    print('\n' + '=' * 70)
    print('Processing:', db_path)
    con = sqlite3.connect(db_path)
    try:
        meta = get_metadata(con)
        if meta.get(AKAN_MARKER) != 'True':
            print('  -> Not an Akan Bible (marker missing); skipping.')
            return
        dialect = meta.get('akan_dialect', 'asante_twi')
        column = DIALECT_COLUMN.get(dialect, 'asante_twi')
        print('  dialect:', dialect, '| name column:', column)

        books = list(con.execute(
            'SELECT id, book_reference_id, name FROM book ORDER BY id'))
        if not books:
            print('  -> No books found; skipping.')
            return

        # Backup before mutating.
        stamp = datetime.now().strftime('%Y%m%d-%H%M%S')
        backup = '{0}.bak.{1}'.format(db_path, stamp)
        con.close()
        with open(db_path, 'rb') as src, open(backup, 'wb') as dst:
            dst.write(src.read())
        print('  backup ->', backup)
        con = sqlite3.connect(db_path)

        changed = 0
        rows = []
        for bid, ref_id, old_name in books:
            new_name = akan_name_for(ref_id, column)
            if not new_name:
                rows.append((ref_id, old_name, old_name, 'NO MAPPING'))
                continue
            if new_name != old_name:
                con.execute('UPDATE book SET name = ? WHERE id = ?',
                            (new_name, bid))
                changed += 1
                rows.append((ref_id, old_name, new_name, 'CHANGED'))
            else:
                rows.append((ref_id, old_name, new_name, 'unchanged'))
        con.commit()

        print('  {0}/{1} book names updated.'.format(changed, len(books)))
        print('  {0:>3}  {1:18} -> {2:18}  {3}'.format('#', 'OLD', 'NEW', 'STATUS'))
        for ref_id, old_name, new_name, status in rows:
            print('  {0:>3}  {1:18} -> {2:18}  {3}'.format(
                ref_id, old_name, new_name, status))
    finally:
        con.close()


def main():
    if not os.path.isdir(BIBLES_DIR):
        print('Bibles folder not found:', BIBLES_DIR)
        return
    targets = []
    for name in sorted(os.listdir(BIBLES_DIR)):
        if name.lower().endswith('.sqlite'):
            targets.append(os.path.join(BIBLES_DIR, name))
    if not targets:
        print('No .sqlite files found in', BIBLES_DIR)
        return
    for db_path in targets:
        rename_database(db_path)
    print('\nDone.')


if __name__ == '__main__':
    main()
