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
The live listener thread: capture speech -> transcribe (STT) -> detect a Bible
reference -> project it to Live.

Threading contract
------------------
* The realtime audio callback only copies samples into a bounded queue. Model
  inference never runs there, so a slow model cannot cause audio dropouts.
* ``run()`` (the QThread worker) performs transcription and reference parsing.
* Projection touches Qt widgets and OpenLP's database, so it is emitted as a
  signal and executed by ``ProjectionDispatcher`` on the GUI thread.
"""
import logging
import queue
import threading
import time
import uuid

import numpy as np
from PySide6.QtCore import QCoreApplication, QObject, Qt, QThread, Signal, Slot

from .reference_parser import detect_reference, format_reference, detect_intent
from .projector import project_reference
from .stt import SAMPLE_RATE, create_stt

log = logging.getLogger(__name__)

# 4 s analysis windows with 1 s of overlap, so a reference split across two
# windows still has a chance to be recognised.
CHUNK_SECONDS = 4
OVERLAP_SECONDS = 1
AUDIO_QUEUE_MAX = 64


def _concat(chunks):
    if not chunks:
        return np.zeros(0, dtype='float32')
    return np.concatenate(chunks)


class ProjectionDispatcher(QObject):
    """
    Lives on the GUI thread and executes ``project_reference``.

    ``LiveListener`` emits ``projection_requested`` from its worker thread;
    Qt's AutoConnection queues the call here, keeping all widget/database work
    in the thread that owns it.
    """

    projection_done = Signal(bool, str, str)

    @Slot(dict)
    def project(self, payload):
        # ``_token`` lets a synchronous HTTP caller pick its own result out of
        # the shared completion signal.
        token = payload.pop('_token', '')
        try:
            ok = bool(project_reference(**payload))
        except Exception as exc:
            log.exception('Projection failed: %s', exc)
            self.projection_done.emit(False, str(exc), token)
            return
        ref = payload.get('reference')
        label = format_reference(ref) if isinstance(ref, dict) else str(ref)
        self.projection_done.emit(ok, label, token)


class _ProjectionRequest(QObject):
    """Emitter created in a worker thread so Qt can queue a dict to the GUI slot."""

    request = Signal(dict)


def _gui_dispatcher():
    """Return a ProjectionDispatcher owned by the GUI thread (create if needed)."""
    try:
        from openlp.core.common.registry import Registry
        plugin = Registry().get('bibles_plugin')
    except Exception:
        plugin = None
    dispatcher = getattr(plugin, '_projection_dispatcher', None) if plugin else None
    if dispatcher is not None:
        return dispatcher
    app = QCoreApplication.instance()
    if app is None:
        return None
    dispatcher = ProjectionDispatcher()
    dispatcher.moveToThread(app.thread())
    if plugin is not None:
        plugin._projection_dispatcher = dispatcher
    return dispatcher


def project_reference_threadsafe(**payload):
    """
    Project a reference from any thread and return the outcome.

    The HTTP Remote API runs on a Flask worker thread; ``project_reference``
    touches Qt widgets and OpenLP's database, so it must execute on the GUI
    thread. This queues the work onto ``ProjectionDispatcher`` and waits for the
    matching completion token (5 s timeout).
    """
    app = QCoreApplication.instance()
    if app is None or QThread.currentThread() == app.thread():
        return project_reference(**payload)
    dispatcher = _gui_dispatcher()
    if dispatcher is None:
        return project_reference(**payload)
    token = uuid.uuid4().hex
    payload = dict(payload, _token=token)
    done = threading.Event()
    outcome = []

    def on_done(ok, _label, done_token):
        if done_token == token:
            outcome.append(bool(ok))
            done.set()

    dispatcher.projection_done.connect(on_done, Qt.ConnectionType.DirectConnection)
    emitter = _ProjectionRequest()
    emitter.request.connect(dispatcher.project, Qt.ConnectionType.QueuedConnection)
    try:
        emitter.request.emit(payload)
        if not done.wait(timeout=5.0):
            log.warning('Timed out waiting for GUI thread to project a reference')
    finally:
        try:
            emitter.request.disconnect(dispatcher.project)
        except Exception:
            pass
        try:
            dispatcher.projection_done.disconnect(on_done)
        except Exception:
            pass
    return bool(outcome[0]) if outcome else False


class LiveListener(QThread):
    """Background worker that listens for Bible references and projects them."""

    transcript_ready = Signal(str)
    reference_detected = Signal(str)
    status_changed = Signal(str)
    error_occurred = Signal(str)
    projection_requested = Signal(dict)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.engine = None
        self.audio_capture = None
        self._running = False
        self._manual_queue = queue.Queue()
        self._audio_queue = queue.Queue(maxsize=AUDIO_QUEUE_MAX)
        self._last_projection = (None, 0.0)
        self.config = {
            'stt_engine': 'whisper',
            'whisper_model': 'large-v3',
            'twi_model': '',
            'microphone': '',
            'bible_version': '',
            'english_version': '',
            'akan_version': '',
            'auto_project': True,
            'dedupe_seconds': 2.0,
        }

    def configure(self, **kwargs):
        self.config.update(kwargs)

    def push_text(self, text):
        """Inject a transcript (used by manual mode / UI simulation)."""
        self._manual_queue.put(text)

    def _drain_audio_queue(self):
        while True:
            try:
                self._audio_queue.get_nowait()
            except queue.Empty:
                return

    def run(self):
        self._running = True
        self._drain_audio_queue()
        engine_name = self.config.get('stt_engine', 'whisper')
        # Only the Whisper engine accepts model_size; passing unknown kwargs to
        # ManualEngine would raise TypeError before the listener ever starts.
        opts = {}
        if engine_name == 'whisper':
            opts['model_size'] = self.config.get('whisper_model', 'large-v3')
        elif engine_name == 'twi_asr':
            opts['model_id'] = self.config.get('twi_model') or ''
        try:
            self.engine = create_stt(engine_name, **opts)
        except Exception as exc:
            log.exception('Could not create STT engine %r: %s', engine_name, exc)
            self.error_occurred.emit('Could not create speech engine: {0}'.format(exc))
            self._running = False
            return
        self.status_changed.emit('Listener started ({0})'.format(engine_name))
        try:
            if engine_name == 'manual':
                self._run_manual()
            else:
                self._run_audio()
        except Exception as exc:
            log.exception('Listener crashed: %s', exc)
            self.error_occurred.emit('Listener error: {0}'.format(exc))
        finally:
            self._running = False
            if self.audio_capture is not None:
                try:
                    self.audio_capture.stop()
                except Exception:
                    pass
                self.audio_capture = None
            if self.engine is not None:
                try:
                    self.engine.shutdown()
                except Exception:
                    pass
                self.engine = None
            self.status_changed.emit('Listener stopped')

    def _run_manual(self):
        while self._running:
            try:
                text = self._manual_queue.get(timeout=0.5)
            except queue.Empty:
                continue
            if text is None:
                break
            self._process(text)

    def _run_audio(self):
        if not self.engine.warm_up():
            self.error_occurred.emit('Speech model failed to load ({0})'.format(
                self.config.get('stt_engine', 'whisper')))
            return
        from .audio_capture import AudioCapture

        def callback(audio):
            # Realtime callback: copy and enqueue only. Never run the model here.
            if not self._running:
                return
            try:
                self._audio_queue.put_nowait(np.array(audio, dtype='float32', copy=True))
            except queue.Full:
                log.warning('Audio queue full; dropping a block (model is too slow)')

        cap = AudioCapture(device=self.config.get('microphone'), callback=callback)
        self.audio_capture = cap
        if not cap.start():
            self.error_occurred.emit('Could not open microphone')
            return
        buffer = []
        buffered = 0
        carry = np.zeros(0, dtype='float32')
        try:
            while self._running:
                try:
                    block = self._audio_queue.get(timeout=0.2)
                except queue.Empty:
                    continue
                if block is None:
                    break
                buffer.append(block)
                buffered += len(block)
                if buffered < SAMPLE_RATE * CHUNK_SECONDS:
                    continue
                parts = ([carry] if carry.size else []) + buffer
                chunk = _concat(parts)
                buffer = []
                buffered = 0
                keep = SAMPLE_RATE * OVERLAP_SECONDS
                carry = chunk[-keep:] if len(chunk) > keep else chunk.copy()
                text, lang = self.engine.transcribe_with_info(chunk)
                if text:
                    self._process(text, detected_language=lang)
        finally:
            cap.stop()
            self.audio_capture = None

    def _process(self, text, detected_language=None):
        self.transcript_ready.emit(text)
        ref = detect_reference(text)
        if not ref:
            self.status_changed.emit('No reference in: {0}'.format(text[:60]))
            return
        formatted = format_reference(ref)
        self.reference_detected.emit(formatted)
        if not self.config.get('auto_project', True):
            return
        intent = detect_intent(text, detected_language=detected_language)
        language = intent.get('language') or 'en'
        dual = intent.get('dual', False)
        # Overlapping windows can re-detect the same verse; avoid flicker.
        key = (formatted, language, bool(dual))
        now = time.monotonic()
        last_key, last_at = self._last_projection
        if key == last_key and now - last_at < float(self.config.get('dedupe_seconds', 2.0)):
            return
        self._last_projection = (key, now)
        self.projection_requested.emit({
            'reference': ref,
            'language': language,
            'dual': dual,
            'english_version': self.config.get('english_version'),
            'akan_version': self.config.get('akan_version'),
        })

    def stop(self):
        """Ask the worker to stop. Never stop the audio stream from the GUI thread."""
        self._running = False
        self._manual_queue.put(None)
        try:
            self._audio_queue.put_nowait(None)
        except queue.Full:
            try:
                self._audio_queue.get_nowait()
                self._audio_queue.put_nowait(None)
            except queue.Empty:
                pass
