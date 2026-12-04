"""
Headless logic test for the Live Audio Listener projector.

The real LP Ghana / OpenLP runtime needs PySide6 + a GUI + audio devices, none
of which exist in this sandbox.  This test stubs the four OpenLP modules that
``projector.py`` imports, loads the REAL ``projector.py`` from disk via
importlib, and drives ``project_reference`` through six scenarios that prove the
adaptive-reference logic and the full project-to-live path actually work.

Run:  python3 scripts/test_projector_headless.py
Exit:  0 = all PASS, 1 = at least one FAIL
"""
import importlib.util
import sys
import types

# --------------------------------------------------------------------------- #
# 1. Stub the OpenLP modules that projector.py imports at module-load time.     #
#    We inject them into sys.modules BEFORE importing projector.py.             #
# --------------------------------------------------------------------------- #

# openlp.core.common.enum  -> LanguageSelection
enum_mod = types.ModuleType("openlp.core.common.enum")
import enum as _enum


class LanguageSelection(_enum.Enum):
    Unknown = -1
    Application = 0
    English = 1
    Bible = 2


enum_mod.LanguageSelection = LanguageSelection
sys.modules["openlp.core.common.enum"] = enum_mod

# openlp.core.common.registry -> Registry (a tiny in-memory singleton stub)
registry_mod = types.ModuleType("openlp.core.common.registry")


class Registry:
    _store = {}

    def __init__(self, *a, **k):
        pass

    def get(self, key):
        return Registry._store.get(key)


registry_mod.Registry = Registry
sys.modules["openlp.core.common.registry"] = registry_mod

# openlp.core.lib.serviceitem -> ServiceItem
serviceitem_mod = types.ModuleType("openlp.core.lib.serviceitem")


class ServiceItem:
    def __init__(self, plugin=None):
        self.plugin = plugin
        self.slides = []


serviceitem_mod.ServiceItem = ServiceItem
sys.modules["openlp.core.lib.serviceitem"] = serviceitem_mod

# openlp.plugins.bibles.lib.db -> BiblesResourcesDB
db_mod = types.ModuleType("openlp.plugins.bibles.lib.db")


class BiblesResourcesDB:
    # book name -> {'id': book_reference_id}
    _books = {
        "John": {"id": 43},   # John is the 4th Gospel -> ref id 43
        "Genesis": {"id": 1},
    }

    @classmethod
    def get_book(cls, name, key_is_id=False):
        return cls._books.get(name)


db_mod.BiblesResourcesDB = BiblesResourcesDB
sys.modules["openlp.plugins.bibles.lib.db"] = db_mod

# --------------------------------------------------------------------------- #
# 2. Load the REAL projector.py from disk.                                      #
# --------------------------------------------------------------------------- #
PROJECTOR_PATH = "lp_ghana_src/openlp/plugins/bibles/lib/listener/projector.py"
spec = importlib.util.spec_from_file_location("listener_projector_under_test", PROJECTOR_PATH)
projector = importlib.util.module_from_spec(spec)
spec.loader.exec_module(projector)

# --------------------------------------------------------------------------- #
# 3. Fake domain objects.                                                       #
# --------------------------------------------------------------------------- #

class FakeBook:
    def __init__(self, name):
        self.name = name


class FakeBibleDB:
    def __init__(self, stored_name, is_akan=False):
        self._stored_name = stored_name
        self._is_akan = is_akan

    def get_meta(self, key):
        if key == "dual_language_akan":
            return "True" if self._is_akan else None
        return None

    def get_book_by_book_ref_id(self, ref_id):
        # We only test John (43) -> the Bible's own stored name for that id.
        if ref_id == 43:
            return FakeBook(self._stored_name)
        return None


class FakeMediaItem:
    def __init__(self, manager, bibles):
        self.bible = None
        self._manager = manager
        self._bibles = bibles
        self.last_ref = None

    def create_item_from_id(self, reference_str):
        # Record what reference the projector handed us, then "resolve" it.
        self.last_ref = reference_str
        return [{"reference": reference_str}]

    def generate_slide_data(self, service_item, item=None):
        service_item.slides.append(item)
        return True

    def _generate_dual_language_slides(self, service_item, items, akan_version, english_version):
        service_item.slides.append(items)
        return True


class FakeLiveController:
    def __init__(self):
        self.last_service_item = None

    def add_service_item(self, service_item):
        self.last_service_item = service_item
        return True


class FakeManager:
    def __init__(self, bibles, selections):
        self._bibles = bibles
        self._selections = selections  # name -> LanguageSelection member

    def get_bibles(self):
        return self._bibles

    def get_language_selection(self, name):
        return self._selections.get(name, LanguageSelection.English)


# --------------------------------------------------------------------------- #
# 4. Helpers to build a fresh fixture per scenario.                             #
# --------------------------------------------------------------------------- #
ENG_NAME = "KJV (English)"
AK_NAME = "Twi Revised (Akan)"


def build_live(selections, bibles=None, only_english=False):
    """Wire up Registry + fakes for one scenario. Returns (projector_fn, live, media)."""
    if only_english:
        bibles = {ENG_NAME: FakeBibleDB("John")}
    else:
        bibles = bibles or {
            ENG_NAME: FakeBibleDB("John"),
            AK_NAME: FakeBibleDB("Yohane (John)", is_akan=True),
        }
    manager = FakeManager(bibles, selections)
    media = FakeMediaItem(manager, bibles)
    live = FakeLiveController()
    preview = FakeLiveController()
    plugin = types.SimpleNamespace(manager=manager, media_item=media)
    Registry._store = {
        "bibles_plugin": plugin,
        "live_controller": live,
        "preview_controller": preview,
    }
    return manager, live, media


def run(**kwargs):
    return projector.project_reference(**kwargs)


# --------------------------------------------------------------------------- #
# 5. Scenarios.                                                                #
# --------------------------------------------------------------------------- #
results = []


def check(name, cond, detail=""):
    results.append((name, cond, detail))
    mark = "PASS" if cond else "FAIL"
    print(f"[{mark}] {name}" + (f"  -- {detail}" if detail else ""))


# Scenario 1: DUAL (Akan top + English bottom) from a canonical English ref.
m, live, media = build_live(
    {ENG_NAME: LanguageSelection.English, AK_NAME: LanguageSelection.Bible},
)
ok = run(reference={"book": "John", "chapter": 3, "verse": 16},
         dual=True, language="ak", english_version=ENG_NAME, akan_version=AK_NAME)
check("1. dual projects + uses canonical English ref",
      ok and live.last_service_item is not None and media.last_ref == "John 3:16",
      f"ok={ok} ref={media.last_ref!r}")

# Scenario 2: SINGLE English (default) from canonical English ref.
m, live, media = build_live(
    {ENG_NAME: LanguageSelection.English, AK_NAME: LanguageSelection.Bible},
)
ok = run(reference={"book": "John", "chapter": 3, "verse": 16}, language="en")
check("2. single English projects 'John 3:16'",
      ok and live.last_service_item is not None and media.last_ref == "John 3:16",
      f"ok={ok} ref={media.last_ref!r}")

# Scenario 3 (KEY FIX): SINGLE Akan with DEFAULT 'Bible' book-name setting ->
#   the English ref must be rewritten to the Akan Bible's own stored name.
m, live, media = build_live(
    {ENG_NAME: LanguageSelection.English, AK_NAME: LanguageSelection.Bible},
)
ok = run(reference={"book": "John", "chapter": 3, "verse": 16}, language="ak")
check("3. single Akan w/ Bible setting rewrites to 'Yohane (John) 3:16'",
      ok and media.last_ref == "Yohane (John) 3:16",
      f"ok={ok} ref={media.last_ref!r}")

# Scenario 4: SINGLE Akan but user set book-name language to 'English' ->
#   keep canonical English name.
m, live, media = build_live(
    {ENG_NAME: LanguageSelection.English, AK_NAME: LanguageSelection.English},
)
ok = run(reference={"book": "John", "chapter": 3, "verse": 16}, language="ak")
check("4. single Akan w/ English setting keeps 'John 3:16'",
      ok and media.last_ref == "John 3:16",
      f"ok={ok} ref={media.last_ref!r}")

# Scenario 5: plain-string reference (HTTP API path) passes through unchanged.
m, live, media = build_live(
    {ENG_NAME: LanguageSelection.English, AK_NAME: LanguageSelection.Bible},
)
ok = run(reference="John 3:16", language="en")
check("5. plain-string ref passes through unchanged",
      ok and media.last_ref == "John 3:16",
      f"ok={ok} ref={media.last_ref!r}")

# Scenario 6: Akan requested but ONLY an English Bible is installed ->
#   graceful fallback to English.
m, live, media = build_live(
    {ENG_NAME: LanguageSelection.English}, only_english=True,
)
ok = run(reference={"book": "John", "chapter": 3, "verse": 16}, language="ak")
check("6. Akan-only request falls back to installed English Bible",
      ok and live.last_service_item is not None and media.last_ref == "John 3:16",
      f"ok={ok} ref={media.last_ref!r}")

# Scenario 7 (PHASE 4): PREVIEW intent routes to preview_controller, NOT live.
m, live, media = build_live(
    {ENG_NAME: LanguageSelection.English, AK_NAME: LanguageSelection.Bible},
)
preview = Registry._store["preview_controller"]
ok = run(reference={"book": "John", "chapter": 3, "verse": 16},
         language="en", preview=True)
check("7. preview=True stages on Preview and never touches Live",
      ok and preview.last_service_item is not None
      and live.last_service_item is None,
      f"ok={ok} live={live.last_service_item!r}")

# Scenario 8 (PHASE 4): default target is still Live (backwards compatible).
m, live, media = build_live(
    {ENG_NAME: LanguageSelection.English, AK_NAME: LanguageSelection.Bible},
)
preview = Registry._store["preview_controller"]
ok = run(reference={"book": "John", "chapter": 3, "verse": 16},
         language="en", dual=True,
         english_version=ENG_NAME, akan_version=AK_NAME)
check("8. dual preview=False still goes Live (backwards compatible)",
      ok and live.last_service_item is not None
      and preview.last_service_item is None,
      f"ok={ok} preview={preview.last_service_item!r}")

# Scenario 9 (PHASE 4): dual + preview must also stay off the projector.
m, live, media = build_live(
    {ENG_NAME: LanguageSelection.English, AK_NAME: LanguageSelection.Bible},
)
preview = Registry._store["preview_controller"]
ok = run(reference={"book": "John", "chapter": 3, "verse": 16},
         language="ak", dual=True, preview=True,
         english_version=ENG_NAME, akan_version=AK_NAME)
check("9. dual + preview=True generates dual slides on Preview only",
      ok and preview.last_service_item is not None
      and live.last_service_item is None,
      f"ok={ok} ref={media.last_ref!r}")

# --------------------------------------------------------------------------- #
# 6. Summary.                                                                  #
# --------------------------------------------------------------------------- #
failed = [r for r in results if not r[1]]
print("-" * 60)
print(f"{len(results) - len(failed)}/{len(results)} scenarios PASSED")
if failed:
    print("FAILED:")
    for name, _, detail in failed:
        print(f"  - {name}: {detail}")
    sys.exit(1)
print("ALL SCENARIOS PASSED")
sys.exit(0)
