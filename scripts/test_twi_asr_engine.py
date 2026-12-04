"""
Headless test for the optional pluggable Twi/Akan ASR engine.

Verifies, without transformers/PySide6/mic:
  * the factory (create_stt) builds whisper / manual / twi_asr engines,
  * TwiASREngine is import-safe and reports unavailable when no model id / no transformers,
  * TwiASREngine.transcribe_with_info returns ('', 'ak') gracefully (so the listener still
    routes Twi to the Akan Bible even when the engine isn't loaded yet).

Run:  python3 scripts/test_twi_asr_engine.py
Exit: 0 = PASS, 1 = FAIL
"""
import importlib.util
import sys

STT_INIT = "lp_ghana_src/openlp/plugins/bibles/lib/listener/stt/__init__.py"
TWI_ASR = "lp_ghana_src/openlp/plugins/bibles/lib/listener/stt/twi_asr.py"

# Load the stt package and twi_asr submodule via importlib so the relative
# `from . import` in twi_asr resolves, without pulling in openlp/PySide.
spec = importlib.util.spec_from_file_location('lpstt', STT_INIT)
stt = importlib.util.module_from_spec(spec)
sys.modules['lpstt'] = stt
spec.loader.exec_module(stt)

spec2 = importlib.util.spec_from_file_location('lpstt.twi_asr', TWI_ASR)
twi = importlib.util.module_from_spec(spec2)
sys.modules['lpstt.twi_asr'] = twi
spec2.loader.exec_module(twi)

# Load the whisper/manual engine modules so we can type-check the factory output.
spec_w = importlib.util.spec_from_file_location(
    'lpstt.whisper_engine', "lp_ghana_src/openlp/plugins/bibles/lib/listener/stt/whisper_engine.py")
wmod = importlib.util.module_from_spec(spec_w)
sys.modules['lpstt.whisper_engine'] = wmod
spec_w.loader.exec_module(wmod)

spec_m = importlib.util.spec_from_file_location(
    'lpstt.manual', "lp_ghana_src/openlp/plugins/bibles/lib/listener/stt/manual.py")
mmod = importlib.util.module_from_spec(spec_m)
sys.modules['lpstt.manual'] = mmod
spec_m.loader.exec_module(mmod)

results = []


def check(name, cond, detail=""):
    results.append((name, cond))
    print("[{0}] {1}".format("PASS" if cond else "FAIL", name) + ("" if cond else "  -- " + detail))


# Factory builds each engine type.
e_w = stt.create_stt('whisper', model_size='large-v3')
check('factory whisper -> WhisperEngine', isinstance(e_w, wmod.WhisperEngine))
e_m = stt.create_stt('manual')
check('factory manual -> ManualEngine', isinstance(e_m, mmod.ManualEngine))
e_t = stt.create_stt('twi_asr', model_id='some/user-twi-model')
check('factory twi_asr -> TwiASREngine', isinstance(e_t, twi.TwiASREngine))
check('twi_asr carries model_id through factory', e_t.model_id == 'some/user-twi-model')

# TwiASREngine is import-safe and unavailable without a model id / transformers.
eng = twi.TwiASREngine()
check('TwiASREngine no model_id -> not available', eng.is_available() is False)
text, lang = eng.transcribe_with_info(b'')
check('TwiASREngine graceful transcript', text == '')
check('TwiASREngine flags language as Akan (ak)', lang == 'ak')

# With a model id but no transformers installed, still safe (no crash, not available).
eng2 = twi.TwiASREngine(model_id='some/model')
check('TwiASREngine with id but no transformers -> not available', eng2.is_available() is False)
t2, l2 = eng2.transcribe_with_info(b'')
check('TwiASREngine with id graceful transcript', t2 == '' and l2 == 'ak')

failed = [n for n, c in results if not c]
print("-" * 60)
print("{0}/{1} checks PASSED".format(len(results) - len(failed), len(results)))
sys.exit(1 if failed else 0)
