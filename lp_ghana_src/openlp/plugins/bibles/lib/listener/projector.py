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
Project a Bible reference onto the Live display.

This reuses the Bible media item's own slide-generation logic (including the
Dual Language Akan/English top/bottom rendering when that feature is enabled),
then pushes the resulting service item to the live controller - the exact same
path the Remote API endpoint uses.
"""
import logging
import re

from openlp.core.common.enum import LanguageSelection
from openlp.core.common.registry import Registry
from openlp.core.lib.serviceitem import ServiceItem
from openlp.plugins.bibles.lib.db import BiblesResourcesDB

log = logging.getLogger(__name__)

_VALID_EMPHASIS_TAGS = frozenset('rbgypokw')


def _emphasize_text(text, highlights, emphasis_tag='y'):
    """Wrap repeated phrases using LP Ghana's built-in formatting tags.

    The second screen renders these tags as coloured bold text, so emphasis
    remains visible on every audience theme without a custom web view.
    """
    source = str(text or '')
    tag = str(emphasis_tag or 'y')
    if tag not in _VALID_EMPHASIS_TAGS:
        tag = 'y'
    terms = []
    for term in highlights or ():
        token = ' '.join(str(term or '').split())
        if token and token.casefold() not in [t.casefold() for t in terms]:
            terms.append(token)
    if not source or not terms:
        return source
    terms.sort(key=len, reverse=True)
    pattern = re.compile(
        '|'.join(r'(?<!\w)' + re.escape(term) + r'(?!\w)' for term in terms),
        re.IGNORECASE | re.UNICODE)
    opening = '{' + tag + '}{st}'
    closing = '{/st}{/' + tag + '}'
    return pattern.sub(lambda match: opening + match.group(0) + closing, source)


def _emphasize_service_item(service_item, highlights, emphasis_tag='y'):
    """Apply repetition emphasis to every text slide in a generated item."""
    if not highlights or service_item is None:
        return
    slides = getattr(service_item, 'slides', None)
    if not slides:
        return
    for index, slide in enumerate(slides):
        if not isinstance(slide, dict):
            continue
        text = slide.get('text')
        marked = _emphasize_text(text, highlights, emphasis_tag)
        if marked != text:
            slide['text'] = marked
            slide['title'] = marked[:30].split('\n')[0]
    clear_cache = getattr(service_item, '_clear_slides_cache', None)
    if callable(clear_cache):
        clear_cache()


def _get_bibles_parts():
    """Return (manager, media_item) from the Registry, trying several keys."""
    manager = media_item = None
    for key in ('bibles_plugin', 'bibles'):
        try:
            plugin = Registry().get(key)
        except Exception:
            plugin = None
        if plugin is not None:
            manager = getattr(plugin, 'manager', None) or manager
            media_item = getattr(plugin, 'media_item', None) or media_item
    if manager is None:
        try:
            manager = Registry().get('bibles_manager')
        except Exception:
            manager = None
    if media_item is None:
        try:
            media_item = Registry().get('bibles_media_item')
        except Exception:
            media_item = None
    return manager, media_item


def _get_meta_value(bible_db, key):
    """Read a metadata value from a Bible DB (best effort)."""
    try:
        return bible_db.get_meta(key)
    except Exception:
        return None


def _verse_count(bible_db):
    """Number of verses in a Bible, best effort (0 when unavailable)."""
    try:
        return int(bible_db.session.query(bible_db.Verse).count())
    except Exception:
        return 0


def _is_akan_version(name, bible_db):
    """Recognise an Akan/Twi Bible by metadata, language id or name."""
    if str(_get_meta_value(bible_db, 'dual_language_akan')).strip().casefold() in (
            'true', '1', 'yes'):
        return True
    if str(_get_meta_value(bible_db, 'language_id')).strip() == '126':
        return True
    folded = str(name or '').casefold()
    return any(token in folded for token in ('twi', 'akan', 'twere', 'kronkron'))


def _version_rank(name, bible_db, akan=False):
    """Rank versions so a real full Bible wins over empty/stub databases."""
    rank = _verse_count(bible_db)
    folded = str(name or '').casefold()
    if akan:
        if 'twere kronkron' in folded:
            rank += 10000
        elif 'kronkron' in folded:
            rank += 5000
        if str(_get_meta_value(bible_db, 'dual_language_akan')).strip().casefold() == 'true':
            rank += 1000
    else:
        if 'kjv' in folded:
            rank += 10000
        elif 'holy bible' in folded:
            rank += 5000
    return rank


def _resolve_versions(bibles, english_version=None, akan_version=None):
    """
    Work out which installed Bible is the Akan (Twi) one and which is the English
    one. Explicit arguments win. Auto-detection ranks candidates by actual verse
    count: the installed ``akan bible`` is only a 5-verse stub, while
    ``TWERE KRONKRON`` holds the complete Twi Bible. Picking the stub made every
    Akan projection fail with "No verses resolved" and silently fall back.
    """
    if not akan_version:
        candidates = [(name, db) for name, db in bibles.items()
                      if _is_akan_version(name, db)]
        if candidates:
            akan_version = max(
                candidates, key=lambda row: _version_rank(row[0], row[1], akan=True))[0]
    if not english_version:
        candidates = [(name, db) for name, db in bibles.items()
                      if name != akan_version and not _is_akan_version(name, db)]
        if not candidates:
            candidates = [(name, db) for name, db in bibles.items()
                          if name != akan_version]
        if candidates:
            english_version = max(
                candidates, key=lambda row: _version_rank(row[0], row[1]))[0]
    return english_version, akan_version


def _adaptive_reference(detected_ref, target_bible_db, manager, target_name):
    """
    Build a reference string the *target* Bible will actually parse, regardless of
    the user's "Book name language" setting.

    The listener always emits canonical English book names (e.g. ``"John"``).
    OpenLP's parser resolves a book name against either (a) the Bible's own stored
    names when the setting is ``Bible``, or (b) the canonical English names when the
    setting is ``English``/``Application``.  So we:
      * translate the English book name to its ``book_reference_id``,
      * read the target Bible's *own* stored book name for that id, and
      * use the stored name when the target's language selection is ``Bible``,
        otherwise the canonical English name.
    ``reference`` may also arrive as a plain string (e.g. from the HTTP API), in
    which case it is returned unchanged.
    """
    if not isinstance(detected_ref, dict):
        return detected_ref
    book = detected_ref.get('book')
    if not book:
        return '{book} {chapter}:{verse}'.format(**detected_ref)
    ref_id = None
    try:
        row = BiblesResourcesDB.get_book(book, True)
        if row:
            ref_id = row['id']
    except Exception:
        ref_id = None
    stored = None
    if ref_id is not None and target_bible_db is not None:
        try:
            bk = target_bible_db.get_book_by_book_ref_id(ref_id)
            if bk is not None:
                stored = getattr(bk, 'name', None)
                if not stored and isinstance(bk, dict):
                    stored = bk.get('name')
        except Exception:
            stored = None
    lang_sel = None
    if target_name:
        try:
            lang_sel = manager.get_language_selection(target_name)
        except Exception:
            lang_sel = None
    book_name = stored if (lang_sel == LanguageSelection.Bible and stored) else book
    rest = {k: v for k, v in detected_ref.items() if k != 'book'}
    ref = '{book} {chapter}:{verse}'.format(book=book_name, **rest)
    if detected_ref.get('end_verse'):
        ref += '-{0}'.format(detected_ref['end_verse'])
    return ref


def _target_controller(preview):
    """Return the slide controller for the requested display target."""
    key = 'preview_controller' if preview else 'live_controller'
    controller = Registry().get(key)
    if not controller:
        log.error('%s not available', key)
    return controller


def project_reference(version=None, reference=None, dual=False, language=None,
                     english_version=None, akan_version=None, preview=False,
                     highlights=None, emphasis_tag='y'):
    """
    Resolve ``reference`` and send it to the Live display.

    Behaviour (language-aware, single-version-by-default):
      * ``dual=True``  -> show Akan (top) and English (bottom) side by side.
      * otherwise show ONE version: the Akan Bible when ``language == 'ak'``,
        otherwise the English Bible (this is the default).
      * If only one Bible is installed, the missing language falls back to the
        one that is present so something is always projected.

    :param version: Explicit single Bible name (overrides language selection).
    :param reference: A reference dict (from ``detect_reference``) or a string
        such as "John 3:16" / "Yohane 3:16-18".
    :param dual: Show Akan + English in parallel (only when explicitly requested).
    :param language: ``'en'`` or ``'ak'``; ``None`` is treated as English.
    :param english_version: Name of the English Bible (auto-detected if omitted).
    :param akan_version: Name of the Akan/Twi Bible (auto-detected if omitted).
    :param preview: When True, show the generated slides in the Preview pane
        instead of the Live display. Used by the standalone dispatcher's
        ``PREVIEW`` intent so passive mentions never interrupt the service.
    :param highlights: Repeated phrases to mark with OpenLP formatting tags.
    :param emphasis_tag: Protected OpenLP colour tag used for the highlights.
    :return: True if the verse was projected, False otherwise.
    """
    manager, media_item = _get_bibles_parts()
    if not manager or not media_item:
        log.error('Bibles manager/media_item not available')
        return False
    if not reference:
        log.error('project_reference requires a reference')
        return False
    bibles = manager.get_bibles()
    english_version, akan_version = _resolve_versions(bibles, english_version, akan_version)
    prev_bible = getattr(media_item, 'bible', None)
    try:
        # --- Dual (side-by-side) when explicitly requested ---
        if dual:
            if not (english_version and akan_version and english_version != akan_version):
                log.error('Dual requested but both an English and an Akan Bible are required (have: %s)',
                          ', '.join(bibles.keys()))
                return False
            reference_str = _adaptive_reference(reference, bibles.get(english_version), manager, english_version)
            media_item.bible = bibles.get(english_version)
            items = media_item.create_item_from_id(reference_str)
            if not items:
                log.warning('No verses resolved for "%s"', reference_str)
                return False
            service_item = ServiceItem(Registry().get('bibles_plugin'))
            ok = media_item._generate_dual_language_slides(service_item, items, akan_version, english_version)
            if not ok:
                log.error('_generate_dual_language_slides failed for %s', reference_str)
                return False
            _emphasize_service_item(service_item, highlights, emphasis_tag)
            target_controller = _target_controller(preview)
            if not target_controller:
                return False
            target_controller.add_service_item(service_item)
            log.info('Projected dual "%s" to %s', reference_str,
                     'preview' if preview else 'live')
            return True

        # --- Single version (default behaviour) ---
        if version:
            target = version
        else:
            if language == 'ak':
                target = akan_version or english_version
                if not akan_version and english_version:
                    log.warning('Akan requested but no Akan Bible installed; using English fallback')
            else:
                target = english_version or akan_version
                if not english_version and akan_version:
                    log.warning('English (default) requested but no English Bible installed; using Akan fallback')
        if not target:
            log.error('No Bible version resolved for language %s (have: %s)',
                      language, ', '.join(bibles.keys()))
            return False
        bible = bibles.get(target)
        if not bible:
            log.error('Bible version not found: %s', target)
            return False
        # Point the media item at the chosen version so parsing + slide building use it.
        reference_str = _adaptive_reference(reference, bible, manager, target)
        media_item.bible = bible
        items = media_item.create_item_from_id(reference_str)
        if not items:
            log.warning('No verses resolved for "%s" in %s', reference_str, target)
            return False
        service_item = ServiceItem(Registry().get('bibles_plugin'))
        ok = media_item.generate_slide_data(service_item, item=items)
        if not ok:
            log.error('generate_slide_data failed for %s', reference_str)
            return False
        _emphasize_service_item(service_item, highlights, emphasis_tag)
        target_controller = _target_controller(preview)
        if not target_controller:
            return False
        target_controller.add_service_item(service_item)
        log.info('Projected "%s" from %s to %s', reference_str, target,
                 'preview' if preview else 'live')
        return True
    finally:
        # Restore the media item's previously-selected Bible so the UI is unaffected.
        try:
            media_item.bible = prev_bible
        except Exception:
            pass
