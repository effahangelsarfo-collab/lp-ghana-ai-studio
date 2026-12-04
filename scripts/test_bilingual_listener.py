"""
Headless test for bilingual (English + Akan/Twi) live-listener logic.

Verifies two things without needing PySide6 / a microphone / faster-whisper:
  1. ``detect_reference`` resolves both English and Twi book names to the canonical
     English book (so the projector's adaptive-reference step can translate it).
  2. ``detect_intent`` routes to the correct Bible using Whisper's detected-language
     hint (the core of "listen live in both languages"):
       - detected 'en' + Twi book token  -> Akan (Twi overrides the English guess)
       - detected non-English (Twi)       -> Akan
       - detected 'en' + English token    -> English
       - explicit "in Twi" keyword        -> Akan
       - "show both"                      -> dual=True

Run:  python3 scripts/test_bilingual_listener.py
Exit: 0 = all PASS, 1 = at least one FAIL
"""
import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SOURCE_ROOT = ROOT / 'lp_ghana_src'
# The module under test is loaded by file path, so put the in-tree ``openlp``
# package on sys.path to exercise LP Ghana's authoritative Akan mapping without
# requiring callers to set PYTHONPATH manually.
if str(SOURCE_ROOT) not in sys.path:
    sys.path.insert(0, str(SOURCE_ROOT))

RP_PATH = SOURCE_ROOT / 'openlp' / 'plugins' / 'bibles' / 'lib' / 'listener' / 'reference_parser.py'
spec = importlib.util.spec_from_file_location("refparser_under_test", RP_PATH)
rp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rp)


def intent(text, lang=None):
    return rp.detect_intent(text, detected_language=lang)


results = []


def check(name, got, expected):
    ok = (got == expected)
    results.append((name, ok, got, expected))
    print("[{0}] {1}".format("PASS" if ok else "FAIL", name))
    if not ok:
        print("     got={0!r} expected={1!r}".format(got, expected))


# --- detect_reference: Twi + English book names -> canonical English book ---
ref = rp.detect_reference('Yohane 3:16')
check('Twi "Yohane 3:16" -> book John', ref['book'], 'John')
check('Twi "Yohane 3:16" -> chapter 3', ref['chapter'], 3)
check('Twi "Yohane 3:16" -> verse 16', ref['verse'], 16)

ref = rp.detect_reference('John 3:16')
check('English "John 3:16" -> book John', ref['book'], 'John')

ref = rp.detect_reference('Nwomkro 23:1')
check('Twi "Nwomkro 23:1" -> book Psalms', ref['book'], 'Psalms')

ref = rp.detect_reference('Romans 8:28-30')
check('English range -> book Romans', ref['book'], 'Romans')
check('English range -> end_verse 30', ref['end_verse'], 30)

# --- detect_intent: language routing using Whisper's detected-language hint ---
check('EN detected en + English token -> en',
      intent('please read John 3:16', 'en')['language'], 'en')
check('Twi token overrides en guess -> ak',
      intent('Yohane 3:16', 'en')['language'], 'ak')
check('Explicit Akan code (ak) -> ak',
      intent('mede asɛm biara', 'ak')['language'], 'ak')
check('Explicit Akan code (tw) -> ak',
      intent('some spoken twi', 'tw')['language'], 'ak')
check('Unrelated language guess is NOT assumed to be Twi',
      intent('mede asɛm biara', 'fr')['language'], None)
check('Unrelated language guess + English book -> en',
      intent('John 3:16', 'fr')['language'], 'en')
check('No hint + English token -> en',
      intent('John 3:16')['language'], 'en')
check('No hint + Twi token -> ak',
      intent('Nwomkro 23:1')['language'], 'ak')
check('Explicit "in twi" beats en guess -> ak',
      intent('read this in twi John 3:16', 'en')['language'], 'ak')
check('Explicit "borofo" (English) keyword -> en',
      intent('in english John 3:16', 'ak')['language'], 'en')
r = intent('show both Yohane 3:16', 'en')
check('"show both" + Twi -> dual', r['dual'], True)
check('"show both" + Twi -> ak', r['language'], 'ak')
r2 = intent('show both John 3:16', 'en')
check('"show both" + English -> dual', r2['dual'], True)
check('"show both" + English -> en', r2['language'], 'en')
check('No signal -> None',
      intent('the sermon was powerful')['language'], None)

# When LP Ghana's authoritative Akan mapping is importable, Twi book names that
# are not in the built-in alias table must still resolve (real-app path).
if rp._HAVE_OPENLP:
    check('Twi "Yesaia 1:18" -> Isaiah',
          (rp.detect_reference('Yesaia 1:18') or {}).get('book'), 'Isaiah')
    check('Twi "Asomafo Nhomakorabea 2:1" -> Acts',
          (rp.detect_reference('Asomafo Nhomakorabea 2:1') or {}).get('book'), 'Acts')
    check('Twi "Yohane 3:16-18" keeps verse range',
          (rp.detect_reference('Yohane 3:16-18') or {}).get('end_verse'), 18)

failed = [r for r in results if not r[1]]
print("-" * 60)
print("{0}/{1} checks PASSED".format(len(results) - len(failed), len(results)))
if failed:
    print("FAILED:")
    for name, _ok, got, expected in failed:
        print("  - {0}: got={1!r} expected={2!r}".format(name, got, expected))
    sys.exit(1)
print("ALL CHECKS PASSED")
sys.exit(0)
