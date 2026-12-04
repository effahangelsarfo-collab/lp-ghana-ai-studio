"""
End-to-end GUI validation for LP Ghana dual-language Bible projection.

Loads the *real* generated Zefania Bibles (KJV + Twi Revised) into SQLite via
LP Ghana's own Zefania importer, builds a real BibleMediaItem slide pipeline,
and drives the exact ``project_reference`` function that the Remote API v2
``/controller/display-bible`` endpoint calls. Verifies the dual Akan/English
slide is actually generated with both languages, single English projection,
PREVIEW routing, and Akan book-name routing.

Run from the workspace root with the project venv:
    venv/Scripts/python.exe scripts/test_gui_e2e.py
Exit: 0 = PASS, 1 = FAIL
"""
import os
import sys
import tempfile
import types
import faulthandler
from pathlib import Path

faulthandler.dump_traceback_later(120, exit=True, file=sys.stderr)

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'lp_ghana_src'))

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication

app = QApplication([])

# --- Patch out modal UI that would block a headless run -------------------
import openlp.core.lib.ui as _ui
_ui.critical_error_message_box = lambda *a, **k: None

import openlp.plugins.bibles.forms as _forms


class FakeBookNameForm:
    """Stand-in that never pops a dialog; returns Genesis (id 1)."""
    def __init__(self, *a, **k):
        self.book_id = 1

    def exec(self, *a, **k):
        return True


_forms.BookNameForm = FakeBookNameForm

from openlp.core.common.registry import Registry
from openlp.core.common.settings import Settings
from openlp.core.common.applocation import AppLocation

# Redirect all LP Ghana data to a temp dir (this build ignores the
# 'advanced/data path' setting for AppLocation.get_data_path).
TMP = Path(tempfile.mkdtemp(prefix='lpg_e2e_'))
AppLocation.get_data_path = staticmethod(lambda: TMP)

settings = Settings()
Registry().create()
Registry().register('settings', settings)
Registry().register('settings_thread', settings)

# The isolated harness hasn't loaded plugin default settings (shortcuts, etc.).
# Make missing default settings return a harmless empty value so the real
# BibleMediaItem UI can be constructed headlessly.
import openlp.core.common.settings as _settings_mod
from openlp.core.common.enum import LayoutStyle, DisplayStyle

_orig_gdv = _settings_mod.Settings.get_default_value


def _patched_get_default_value(key):
    try:
        return _orig_gdv(key)
    except Exception:
        return []


_settings_mod.Settings.get_default_value = staticmethod(_patched_get_default_value)

_orig_value = _settings_mod.Settings.value


def _patched_value(self, key):
    try:
        return _orig_value(self, key)
    except KeyError:
        return []


_settings_mod.Settings.value = _patched_value


class FakeApplication:
    def process_events(self, *a, **k):
        pass


Registry().register('application', FakeApplication())


class FakeWizard:
    def __init__(self):
        self.progress_bar = types.SimpleNamespace(
            setMaximum=lambda *a, **k: None,
            setValue=lambda *a, **k: None,
            setMinimum=lambda *a, **k: None,
        )

    def increment_progress_bar(self, *a, **k):
        pass


from openlp.plugins.bibles.lib.manager import BibleManager
from openlp.plugins.bibles.lib.importers.zefania import ZefaniaBible


class FakeSettingsTab:
    """Minimal stand-in for the Bibles settings tab used during slide building."""
    layout_style = LayoutStyle.VersePerSlide
    is_verse_number_visible = True
    show_new_chapters = True
    display_style = DisplayStyle.NoBrackets
    bible_theme = None
    dual_language_enabled = False
    dual_language_akan_version = ''
    dual_language_english_version = ''


class FakePlugin:
    name = 'Bibles'

    def __init__(self):
        self.manager = None
        self.media_item = None
        self.settings_tab = FakeSettingsTab()

    def get_string(self, *a, **k):
        class _AnyStrDict(dict):
            def __getitem__(self, key):
                return super().get(key, 'Bibles')
        return _AnyStrDict()


plugin = FakePlugin()
manager = BibleManager(plugin)
plugin.manager = manager


def import_zefania(name, xml_path):
    imp = ZefaniaBible(plugin, path=TMP / 'bibles',
                        file_path=Path(xml_path), name=name)
    # Avoid launching the language-selection dialog in headless mode.
    imp.get_language_id = lambda file_language=None, bible_name=None: 1
    wiz = FakeWizard()
    imp.register(wiz)
    try:
        ok = imp.do_import(bible_name=name)
    except Exception:
        import traceback
        traceback.print_exc()
        return False, name, None
    # The importer normally persists these via the dialog code paths we stubbed.
    imp.save_meta('name', name)
    imp.save_meta('language_id', 1)
    imp.save_meta('copyright', '')
    imp.save_meta('permissions', '')
    imp.save_meta('version', name)
    # Keep the import session open; register the importer directly as the Bible.
    manager.db_cache[name] = imp
    return bool(ok), name, imp


KJV_XML = ROOT / 'data' / 'akan_bibles' / 'raw' / 'KJV.zefania.xml'
TWI_XML = ROOT / 'data' / 'akan_bibles' / 'processed' / 'TwiRevisedBible.zefania.xml'

ok_kjv, kjv_name, kjv_imp = import_zefania('KJV', KJV_XML)
ok_twi, twi_name, twi_imp = import_zefania('Twi Revised', TWI_XML)

print('Import KJV ok={0} name={1}'.format(ok_kjv, kjv_name))
print('Import Twi ok={0} name={1}'.format(ok_twi, twi_name))
print('Manager bibles:', list(manager.get_bibles().keys()))

from openlp.plugins.bibles.lib.mediaitem import BibleMediaItem

media_item = BibleMediaItem(None, plugin)
plugin.media_item = media_item
Registry().register('bibles_plugin', plugin)


class FakeController:
    def __init__(self, label):
        self.label = label
        self.service_items = []

    def add_service_item(self, item, *a, **k):
        self.service_items.append(item)


live = FakeController('live')
preview = FakeController('preview')
Registry().register('live_controller', live)
Registry().register('preview_controller', preview)

from openlp.plugins.bibles.lib.listener.projector import project_reference

results = []


def check(name, cond, detail=''):
    results.append((name, bool(cond)))
    print('[{0}] {1}'.format('PASS' if cond else 'FAIL', name) +
          ('' if cond else '  -- ' + str(detail)))


def slide_texts(si):
    return [s.get('text', '') if isinstance(s, dict) else str(s)
            for s in getattr(si, 'slides', [])]


# --- 1. Dual Akan/English projection -------------------------------------
ref = {'book': 'John', 'chapter': 3, 'verse': 16, 'end_verse': None}
ok = project_reference(reference=ref, dual=True, language='en',
                      english_version=kjv_name, akan_version=twi_name)
check('dual project_reference returns True', ok, 'returned {0}'.format(ok))
check('dual slide went to LIVE controller', len(live.service_items) == 1,
      'live items={0}'.format(len(live.service_items)))
check('dual slide did NOT go to PREVIEW', len(preview.service_items) == 0)

if live.service_items:
    full = '\n'.join(slide_texts(live.service_items[0]))
    print('--- DUAL SLIDE TEXT ---')
    print(full[:800])
    print('--- END ---')
    check('dual slide contains English "John"', 'John' in full, full[:200])
    check('dual slide contains Akan verse text (lp-dual-akan + Twi characters)',
          ('lp-dual-akan' in full and ('ɔ' in full or 'ɛ' in full or 'Onyankopɔn' in full)),
          full[:200])
    check('dual slide contains English verse text',
          'lp-dual-english' in full and 'For God so loved' in full, full[:200])

# --- 2. Single English reference ------------------------------------------
live.service_items.clear()
ok = project_reference(reference='John 3:16', language='en',
                      english_version=kjv_name, akan_version=twi_name)
check('single English projects to LIVE', ok and len(live.service_items) == 1,
      'ok={0} items={1}'.format(ok, len(live.service_items)))
if live.service_items:
    _eng = '\n'.join(slide_texts(live.service_items[0]))
    check('English slide has John 3:16 verse text',
          ('For God so loved' in _eng and '3:16' in _eng), _eng[:200])

# --- 3. PREVIEW must not touch LIVE ---------------------------------------
live.service_items.clear()
preview.service_items.clear()
ok = project_reference(reference='John 3:16', language='en', preview=True,
                      english_version=kjv_name, akan_version=twi_name)
check('preview returns True', ok, 'returned {0}'.format(ok))
check('preview went to PREVIEW controller only',
      len(preview.service_items) == 1 and len(live.service_items) == 0,
      'preview={0} live={1}'.format(len(preview.service_items), len(live.service_items)))

# --- 4. Akan routing: canonical "John 3:16" with language='ak' uses Akan Bible text
live.service_items.clear()
ok = project_reference(reference='John 3:16', language='ak',
                      english_version=kjv_name, akan_version=twi_name)
check('Akan (language=ak) reference projects', ok and len(live.service_items) == 1,
      'ok={0} items={1}'.format(ok, len(live.service_items)))
if live.service_items:
    _ak = '\n'.join(slide_texts(live.service_items[0]))
    check('Akan slide contains Twi verse text (ɔ/ɛ/Onyankopɔn)',
          ('ɔ' in _ak or 'ɛ' in _ak or 'Onyankopɔn' in _ak), _ak[:200])

failed = [n for n, ok in results if not ok]
print('-' * 60)
print('{0}/{1} checks PASSED'.format(len(results) - len(failed), len(results)))
if failed:
    print('FAILED: ' + ', '.join(failed))
    sys.exit(1)
print('ALL CHECKS PASSED')
sys.exit(0)
