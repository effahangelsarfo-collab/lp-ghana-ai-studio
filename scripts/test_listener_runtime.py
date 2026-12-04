"""
Runtime test for the LP Ghana live listener, using the project's own venv.

This is stronger than the stub-only tests: it imports the *real* listener
package (PySide6 + numpy are installed in ``venv/``) and drives a real QThread.

Run from the workspace root:
    venv/Scripts/python.exe scripts/test_listener_runtime.py

Covers:
  * reference/intent routing payloads (English, Twi, dual, ranges, unknown language)
  * duplicate suppression across overlapping audio windows
  * ProjectionDispatcher executing project_reference and reporting the result
  * manual engine starting without TypeError
  * audio callback does NOT run inference; transcription happens on the QThread
Exit: 0 = PASS, 1 = FAIL
"""
import os
import sys
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'lp_ghana_src'))

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

app = QApplication([])

import openlp.plugins.bibles.lib.listener.listener as L
import openlp.plugins.bibles.lib.listener.audio_capture as AC

results = []


def check(name, cond, detail=''):
    results.append((name, bool(cond)))
    print('[{0}] {1}'.format('PASS' if cond else 'FAIL', name) +
          ('' if cond else '  -- ' + str(detail)))


# ---------------------------------------------------------------------------
# 1. _process builds the right projection payload (no Qt widgets involved).
# ---------------------------------------------------------------------------
worker = L.LiveListener()
worker.configure(auto_project=True, dedupe_seconds=0,
                 english_version='KJV', akan_version='Twi')
payloads = []
worker.projection_requested.connect(lambda p: payloads.append(p),
                                    Qt.ConnectionType.DirectConnection)

worker._process('John 3:16', detected_language='en')
check('English speech -> language en', payloads[-1]['language'] == 'en', payloads[-1])
check('English speech -> dual False', payloads[-1]['dual'] is False)
check('payload carries English/Akan versions',
      payloads[-1]['english_version'] == 'KJV' and payloads[-1]['akan_version'] == 'Twi')

worker._process('Yohane 3:16', detected_language='en')
check('Twi book name overrides English STT guess -> ak', payloads[-1]['language'] == 'ak',
      payloads[-1])
check('Twi ref normalised to canonical John',
      payloads[-1]['reference']['book'] == 'John', payloads[-1]['reference'])

worker._process('John 3:16', detected_language='fr')
check('Unrelated language guess is not treated as Twi',
      payloads[-1]['language'] == 'en', payloads[-1])

worker._process('show both Yohane 3:16', detected_language=None)
check('"show both" -> dual True', payloads[-1]['dual'] is True, payloads[-1])

worker._process('Romans 8:28-30', detected_language='en')
check('verse range preserved', payloads[-1]['reference']['end_verse'] == 30,
      payloads[-1]['reference'])

worker._process('this is just a sermon', detected_language=None)
count_after_no_ref = len(payloads)
check('non-reference speech does not project',
      count_after_no_ref == 5, 'payload count={0}'.format(count_after_no_ref))

# Duplicate suppression with overlapping windows.
deduper = L.LiveListener()
deduper.configure(auto_project=True, dedupe_seconds=30)
deduped = []
deduper.projection_requested.connect(lambda p: deduped.append(p),
                                     Qt.ConnectionType.DirectConnection)
deduper._process('John 3:16', detected_language='en')
deduper._process('John 3:16', detected_language='en')
check('identical ref inside dedupe window projected once', len(deduped) == 1,
      'count={0}'.format(len(deduped)))
deduper._process('John 3:17', detected_language='en')
check('different verse still projects', len(deduped) == 2)

# ---------------------------------------------------------------------------
# 2. ProjectionDispatcher calls project_reference and reports the outcome.
# ---------------------------------------------------------------------------
original_project = L.project_reference
called = []


def fake_project(**kwargs):
    called.append(kwargs)
    return True


L.project_reference = fake_project
try:
    dispatcher = L.ProjectionDispatcher()
    done = []
    dispatcher.projection_done.connect(
        lambda ok, label, token: done.append((ok, label, token)),
        Qt.ConnectionType.DirectConnection)
    payload = {'reference': {'book': 'John', 'chapter': 3, 'verse': 16,
                             'end_verse': None},
               'language': 'en', 'dual': False,
               'english_version': 'KJV', 'akan_version': 'Twi'}
    dispatcher.project(payload)
    check('dispatcher forwards payload to project_reference', len(called) == 1, called)
    check('dispatcher reports success with formatted label',
          done == [(True, 'John 3:16', '')], done)
finally:
    L.project_reference = original_project

# ---------------------------------------------------------------------------
# 2b. HTTP/Flask-style worker thread marshals projection onto the GUI thread.
# ---------------------------------------------------------------------------
gui_thread_id = threading.get_ident()
execution_threads = []


def fake_project_on_gui(**kwargs):
    execution_threads.append(threading.get_ident())
    return True


L.project_reference = fake_project_on_gui
try:
    outcomes = []
    caller = threading.Thread(
        target=lambda: outcomes.append(L.project_reference_threadsafe(
            reference='John 3:16', language='en', dual=False)),
        daemon=True)
    caller.start()
    deadline = time.time() + 4
    while caller.is_alive() and time.time() < deadline:
        app.processEvents()
        time.sleep(0.01)
    caller.join(timeout=2)
    check('worker-thread projection returns success', outcomes == [True], outcomes)
    check('worker-thread projection ran on the GUI thread',
          execution_threads == [gui_thread_id],
          {'executed_on': execution_threads, 'gui': gui_thread_id})
finally:
    L.project_reference = original_project

# ---------------------------------------------------------------------------
# 3. Real QThread: manual engine starts cleanly (regression for create_stt kwarg).
# ---------------------------------------------------------------------------
manual = L.LiveListener()
manual.configure(stt_engine='manual', auto_project=False)
manual_errors = []
manual.error_occurred.connect(lambda e: manual_errors.append(e),
                              Qt.ConnectionType.DirectConnection)
manual.start()
time.sleep(0.4)
app.processEvents()
manual.stop()
stopped = manual.wait(3000)
check('manual engine thread starts and stops', stopped and not manual.isRunning())
check('manual engine emits no error', manual_errors == [], manual_errors)

# ---------------------------------------------------------------------------
# 4. Real QThread: inference runs on the worker, never in the audio callback.
# ---------------------------------------------------------------------------
class FakeEngine:
    def __init__(self):
        self.thread_ids = []
        self.shutdown_called = False

    def warm_up(self):
        return True

    def transcribe_with_info(self, audio):
        self.thread_ids.append(threading.get_ident())
        return ('John 3:16', 'en')

    def shutdown(self):
        self.shutdown_called = True


class FakeAudioCapture:
    feed_thread_id = None

    def __init__(self, device=None, callback=None):
        self.callback = callback
        self._thread = None

    def start(self):
        def feed():
            FakeAudioCapture.feed_thread_id = threading.get_ident()
            for _ in range(9):  # 9 * 8000 samples = 4.5 s @ 16 kHz
                self.callback(np.ones(8000, dtype='float32'))
                time.sleep(0.01)
        self._thread = threading.Thread(target=feed, daemon=True)
        self._thread.start()
        return True

    def stop(self):
        pass


fake_engine = FakeEngine()
original_create_stt = L.create_stt
original_capture = AC.AudioCapture
L.create_stt = lambda name, **opts: fake_engine
AC.AudioCapture = FakeAudioCapture
try:
    live = L.LiveListener()
    live.configure(stt_engine='whisper', auto_project=True, dedupe_seconds=0)
    observed = []
    live.projection_requested.connect(
        lambda p: observed.append((threading.get_ident(), p)),
        Qt.ConnectionType.DirectConnection)
    live_errors = []
    live.error_occurred.connect(lambda e: live_errors.append(e),
                                Qt.ConnectionType.DirectConnection)
    live.start()
    deadline = time.time() + 6
    while not observed and time.time() < deadline:
        app.processEvents()
        time.sleep(0.02)
    live.stop()
    joined = live.wait(3000)
    check('audio pipeline produced a projection', len(observed) >= 1, live_errors)
    check('worker thread stopped cleanly', joined and not live.isRunning())
    check('engine was shut down', fake_engine.shutdown_called)
    check('no listener errors', live_errors == [], live_errors)
    if fake_engine.thread_ids:
        check('transcription did NOT run in the audio callback thread',
              fake_engine.thread_ids[0] != FakeAudioCapture.feed_thread_id and
              fake_engine.thread_ids[0] != threading.get_ident(),
              {'engine': fake_engine.thread_ids[0],
               'audio': FakeAudioCapture.feed_thread_id,
               'main': threading.get_ident()})
        check('projection emitted from the same worker as transcription',
              observed and observed[0][0] == fake_engine.thread_ids[0],
              (observed[0][0] if observed else None, fake_engine.thread_ids[0]))
        check('projected payload is English John 3:16',
              observed and observed[0][1]['reference']['book'] == 'John' and
              observed[0][1]['language'] == 'en', observed[0][1] if observed else None)
    else:
        check('transcription ran at least once', False, 'engine never called')
finally:
    L.create_stt = original_create_stt
    AC.AudioCapture = original_capture

# ---------------------------------------------------------------------------
# 5. The listener settings tab builds and switches engine-specific controls.
# ---------------------------------------------------------------------------
from openlp.core.lib.settingstab import SettingsTab
SettingsTab._setup = lambda self: None  # skip load(): needs a bootstrapped Registry
from openlp.core.common.registry import Registry
Registry.register_function = lambda *a, **k: None
from openlp.plugins.bibles.lib.biblestab import BiblesTab

tab = BiblesTab(None, 'Bibles', 'Bibles')
tab.setup_ui()
engines = [tab.listener_engine_combo.itemText(i)
           for i in range(tab.listener_engine_combo.count())]
models = [tab.listener_model_combo.itemText(i)
          for i in range(tab.listener_model_combo.count())]
check('settings UI exposes all three engines', len(engines) == 3, engines)
check('settings UI offers large-v3', 'large-v3' in models, models)
tab.on_listener_engine_changed(2)
check('Twi engine enables model id and disables Whisper size',
      tab.listener_twi_model_edit.isEnabled() and not tab.listener_model_combo.isEnabled())
tab.on_listener_engine_changed(1)
check('Manual engine enables simulate controls',
      tab.listener_simulate_button.isEnabled() and tab.listener_simulate_edit.isEnabled())
tab.on_listener_engine_changed(0)
check('Whisper engine enables model-size control', tab.listener_model_combo.isEnabled())
check('UI bridge exists for cross-thread status updates',
      hasattr(tab, '_listener_bridge'))

failed = [name for name, ok in results if not ok]
print('-' * 60)
print('{0}/{1} checks PASSED'.format(len(results) - len(failed), len(results)))
if failed:
    print('FAILED: ' + ', '.join(failed))
    sys.exit(1)
print('ALL CHECKS PASSED')
sys.exit(0)
