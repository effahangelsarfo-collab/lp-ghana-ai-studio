"""
Standalone listener tests (run with venv/Scripts/python.exe).

Verifies the external ``lp_ghana_listener.py`` path:
  * English and Twi references resolve and are tagged with the right language,
  * action=live posts a structured reference to /api/v2/controller/display-bible
    (the endpoint that calls the in-app language-aware projector),
  * HTTP success/failure is handled correctly,
  * the legacy preview path still works.

A tiny local HTTP server stands in for the LP Ghana Remote API - no app, mic or
network access is required.
"""
import importlib.util
import inspect
import json
import os
import sys
import tempfile
import threading
import types
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SPEC = os.path.join(ROOT, 'lp_ghana_listener.py')
spec = importlib.util.spec_from_file_location('lp_ghana_listener', SPEC)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

results = []


def check(name, cond, detail=''):
    results.append((name, bool(cond)))
    print('[{0}] {1}'.format('PASS' if cond else 'FAIL', name) +
          ('' if cond else '  -- ' + str(detail)))


received = []


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        length = int(self.headers.get('Content-Length', 0))
        body = json.loads(self.rfile.read(length) or b'{}')
        received.append((self.path, body, dict(self.headers)))
        code = 404 if 'force-fail' in self.path else 204
        self.send_response(code)
        self.end_headers()
        if code != 204:
            self.wfile.write(b'not found')

    def log_message(self, *args):
        pass


server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
thread = threading.Thread(target=server.serve_forever, daemon=True)
thread.start()
base = 'http://127.0.0.1:{0}'.format(server.server_port)

try:
    akan = mod._load_akan_module()
    extractor = mod.VerseExtractor(akan)

    en = extractor.extract('Please read John 3:16')
    ak = extractor.extract('Yohane 3:16')
    ak2 = extractor.extract('Genesiso 1:1 tells us about creation')
    check('English phrase resolves', en and en['search_text'] == 'John 3:16', en)
    check('English phrase tagged en', en and en['language'] == 'en', en)
    check('Twi phrase resolves', ak and ak['search_text'] == 'John 3:16', ak)
    check('Twi phrase tagged ak', ak and ak['language'] == 'ak', ak)
    check('Twi Genesiso tagged ak', ak2 and ak2['language'] == 'ak', ak2)
    check('no-reference phrase returns None',
          extractor.extract('this sentence has no reference') is None)

    remote = mod.LPGhanaRemote(host=base, timeout=3)
    ok = remote.display_reference(ak)
    check('display_reference reports success', ok)
    check('one HTTP request was made', len(received) == 1, received)
    path, payload, _headers = received[-1]
    check('posts to /api/v2/controller/display-bible',
          path == '/api/v2/controller/display-bible', path)
    check('sends structured reference dict',
          isinstance(payload.get('reference'), dict) and
          payload['reference']['book'] == 'John', payload)
    check('sends Akan language routing',
          payload.get('language') == 'ak', payload)
    check('dual is false for single-language projection',
          payload.get('dual') is False, payload)

    # Structured refs (not plain English strings) are what let the projector
    # translate the book name into the Akan Bible's own stored name.
    check('reference carries chapter/verse keys',
          payload['reference']['chapter'] == 3 and payload['reference']['verse'] == 16,
          payload)

    authed = mod.LPGhanaRemote(host=base, timeout=3, token='raw-token-123')
    check('authenticated request succeeds', authed.display_reference(en))
    check('Authorization header is the raw token',
          received[-1][2].get('Authorization') == 'raw-token-123',
          received[-1][2].get('Authorization'))

    failing = mod.LPGhanaRemote(host=base + '/force-fail', timeout=3)
    check('non-2xx response returns False', failing.display_reference(en) is False)

    dry = mod.LPGhanaRemote(host=base, dry_run=True)
    before = len(received)
    check('dry-run succeeds without HTTP call',
          dry.display_reference(en) and len(received) == before)

    # Legacy preview path (search + add) remains available.
    preview = mod.LPGhanaRemote(host=base, dry_run=True)
    check('legacy preview path still callable',
          preview.project_reference('John 3:16', 'preview') is True)

    # Orchestrator end-to-end with a mock STT stream and dry-run remote.
    seen = []

    class SpyRemote(mod.LPGhanaRemote):
        def display_reference(self, ref):
            seen.append(ref)
            return True

    listener = mod.Listener(akan, mod.MockSTT([
        'Yohane 3:16', 'Please read Romans 8:28', 'no reference here']),
        SpyRemote(host=base, dry_run=True), action='live', debounce_seconds=0)
    listener.run()
    check('orchestrator projected two references', len(seen) == 2, seen)
    check('orchestrator routes Twi to ak',
          seen and seen[0]['language'] == 'ak', seen)
    check('orchestrator routes English to en',
          len(seen) == 2 and seen[1]['language'] == 'en', seen)

    # --- GPU ASR configuration / vocabulary priming -------------------------
    expected_prompt = (
        "Bible verses, Genesis, Exodus, Yohane, Twerɛ Kronkron, Dwom Mu Dwom, "
        "Mmebusɛm, Korintofo, Asomafo No Nnwuma, chapter, verse, nkyekyɛm, ti, "
        "Mateo, Marko, Luka, Hebriao, Romanfo."
    )
    check('INITIAL_PROMPT matches requested vocabulary',
          mod.INITIAL_PROMPT == expected_prompt, mod.INITIAL_PROMPT)
    sig = inspect.signature(mod.WhisperSTT.__init__)
    check('Whisper defaults to CUDA', sig.parameters['device'].default == 'cuda',
          sig.parameters['device'].default)
    check('Whisper defaults to int8', sig.parameters['compute_type'].default == 'int8',
          sig.parameters['compute_type'].default)
    check('Whisper defaults to beam_size 1', sig.parameters['beam_size'].default == 1,
          sig.parameters['beam_size'].default)
    check('code-switch label detects Akan vocabulary',
          'Akan/Twi' in mod._speech_mix_label('Yohane 3:16', 'en'))
    check('code-switch label detects mixed vocabulary',
          'code-switch' in mod._speech_mix_label('Please read Yohane chapter 3', 'en'))

    model_calls = []
    transcribe_calls = []

    class FakeWhisperModel:
        def __init__(self, *args, **kwargs):
            model_calls.append((args, kwargs))

        def transcribe(self, samples, **kwargs):
            transcribe_calls.append(kwargs)
            info = type('Info', (), {'language': 'en'})()
            return [], info

    class FakeRawInputStream:
        last_kwargs = {}

        def __init__(self, **kwargs):
            FakeRawInputStream.last_kwargs = kwargs

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    fake_fw = types.ModuleType('faster_whisper')
    fake_fw.WhisperModel = FakeWhisperModel
    fake_ct2 = types.ModuleType('ctranslate2')
    fake_ct2.get_cuda_device_count = lambda: 1
    fake_ct2.get_supported_compute_types = lambda device: {'int8', 'float16'}
    fake_sd = types.ModuleType('sounddevice')
    fake_sd.RawInputStream = FakeRawInputStream
    old_modules = {
        'faster_whisper': sys.modules.get('faster_whisper'),
        'ctranslate2': sys.modules.get('ctranslate2'),
        'sounddevice': sys.modules.get('sounddevice'),
    }
    try:
        sys.modules['faster_whisper'] = fake_fw
        sys.modules['ctranslate2'] = fake_ct2
        sys.modules['sounddevice'] = fake_sd
        stt = mod.WhisperSTT(model_size='large-v3', console_output=False)
        check('WhisperModel constructed once', len(model_calls) == 1, model_calls)
        model_kwargs = model_calls[0][1] if model_calls else {}
        check('WhisperModel uses cuda', model_kwargs.get('device') == 'cuda', model_kwargs)
        check('WhisperModel uses int8', model_kwargs.get('compute_type') == 'int8', model_kwargs)
        check('WhisperModel uses one worker', model_kwargs.get('num_workers') == 1, model_kwargs)
        check('WhisperModel uses GPU index 0', model_kwargs.get('device_index') == 0, model_kwargs)
        text, lang = stt.transcribe_segment_with_info(b'\x00\x00' * 16000)
        check('transcribe returns Whisper language info', text is None and lang == 'en', (text, lang))
        opts = transcribe_calls[-1] if transcribe_calls else {}
        check('initial_prompt is passed to Whisper',
              opts.get('initial_prompt') == expected_prompt, opts.get('initial_prompt'))
        check('Whisper decode uses beam_size 1', opts.get('beam_size') == 1, opts)
        check('Whisper VAD is enabled by default', opts.get('vad_filter') is True, opts)
        check('Whisper language remains auto-detect', opts.get('language') is None, opts)
        check('previous-text conditioning disabled',
              opts.get('condition_on_previous_text') is False, opts)
        with mod.MicrophoneCapture():
            pass
        stream_kwargs = FakeRawInputStream.last_kwargs
        check('capture uses 16 kHz', stream_kwargs.get('samplerate') == 16000, stream_kwargs)
        check('capture uses mono int16',
              stream_kwargs.get('channels') == 1 and stream_kwargs.get('dtype') == 'int16',
              stream_kwargs)
        check('capture uses 100 ms blocks', stream_kwargs.get('blocksize') == 1600,
              stream_kwargs)
    finally:
        for name, old in old_modules.items():
            if old is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = old

    # --- Windows CUDA runtime bootstrap -------------------------------------
    check('_needs_cuda covers cuda and auto, not cpu',
          mod._needs_cuda('cuda') and mod._needs_cuda('auto')
          and not mod._needs_cuda('cpu'))
    check('CPU device skips CUDA runtime checks',
          mod._check_cuda_runtime('cpu', 'int8') is None)
    dll_dirs = mod._cuda_dll_directories()
    check('CUDA DLL discovery returns a list of folders',
          isinstance(dll_dirs, list), dll_dirs)
    check('installed cuBLAS 12 DLL is discoverable on this machine',
          mod._find_cublas_dll(dll_dirs) is not None, dll_dirs)
    with tempfile.TemporaryDirectory() as tmp:
        fake_dll = Path(tmp) / 'cublas64_12.dll'
        fake_dll.write_bytes(b'')
        check('cuBLAS DLL discovery scans supplied directories',
              mod._find_cublas_dll([tmp], include_path=False) == fake_dll)
    check('missing cuBLAS DLL is reported as None',
          mod._find_cublas_dll([], include_path=False) is None)
    check('cuBLAS install hint names the pip package',
          'nvidia-cublas-cu12' in mod.CUBLAS_INSTALL_HINT)
    check('cuBLAS install hint offers a CPU fallback',
          '--asr-device cpu' in mod.CUBLAS_INSTALL_HINT)

    failing = mod.WhisperSTT.__new__(mod.WhisperSTT)
    failing.transcribe_options = lambda: {}

    class FailingModel:
        def transcribe(self, samples, **kwargs):
            raise RuntimeError('Library cublas64_12.dll is not found or cannot be loaded')

    failing.model = FailingModel()
    try:
        failing.transcribe_segment_with_info(b'\x00\x00' * 1600)
        hinted = False
    except RuntimeError as exc:
        hinted = 'nvidia-cublas-cu12' in str(exc)
    check('cuBLAS failure is reported with an install hint', hinted)

    class OtherFailingModel:
        def transcribe(self, samples, **kwargs):
            raise RuntimeError('unrelated decode failure')

    failing.model = OtherFailingModel()
    try:
        failing.transcribe_segment_with_info(b'\x00\x00' * 1600)
        passthrough = False
    except RuntimeError as exc:
        passthrough = ('unrelated decode failure' in str(exc)
                       and 'nvidia-cublas-cu12' not in str(exc))
    check('unrelated transcribe errors are not rewritten', passthrough)
    check('CLI exposes max-pending-chunks with a real-time default',
          mod.build_arg_parser().get_default('max_pending_chunks') == 2)
    try:
        mod.main(['--max-pending-chunks', '0'])
        rejected = False
    except SystemExit:
        rejected = True
    check('invalid max-pending-chunks is rejected', rejected)

    # --- Sliding buffer -----------------------------------------------------
    sliding = mod.SlidingAudioBuffer(sample_rate=16000, window_seconds=0.5,
                                     overlap_seconds=0.25, min_tail_seconds=0.1)
    chunks = []
    for i in range(8):
        chunks.extend(sliding.feed(bytes([i]) * 3200))  # 0.1 s of int16 PCM
    check('sliding buffer emits two overlapping windows', len(chunks) == 2, len(chunks))
    check('windows are 0.5 s int16 PCM',
          all(len(chunk) == 16000 for chunk in chunks),
          [len(chunk) for chunk in chunks])
    check('windows overlap by 0.25 s',
          len(chunks) == 2 and chunks[0][-8000:] == chunks[1][:8000])
    check('short final tail is flushed', sliding.flush_tail() is not None)

    # --- Async pipeline -----------------------------------------------------
    reader_ids = []
    worker_ids = []
    phrase_bank = [
        'Please read John 3:16',
        'Yohane 3:16',
        'Romans chapter 8 verse 28',
    ]
    state = {'index': 0}

    class FakeCapture:
        def __init__(self):
            self.stopped = False

        def blocks(self):
            for i in range(8):
                reader_ids.append(threading.get_ident())
                yield bytes([i]) * 3200

        def stop(self):
            self.stopped = True

    def fake_transcribe(_audio):
        worker_ids.append(threading.get_ident())
        phrase = phrase_bank[state['index'] % len(phrase_bank)]
        state['index'] += 1
        return phrase, 'en'

    fake_capture = FakeCapture()
    runner = mod.AsyncStreamingASR(
        fake_transcribe, sample_rate=16000, window_seconds=0.5,
        overlap_seconds=0.25, min_tail_seconds=0.1,
        max_pending_chunks=4, console_output=False)
    streamed = list(runner.stream(fake_capture))
    check('async pipeline yields transcripts', len(streamed) >= 2, streamed)
    check('transcription ran off the main thread',
          bool(worker_ids) and worker_ids[0] != threading.get_ident(),
          worker_ids)
    check('transcription did not run in audio reader thread',
          bool(worker_ids) and bool(reader_ids) and
          all(worker_id != reader_ids[0] for worker_id in worker_ids),
          (reader_ids[:1], worker_ids))
    check('capture stop requested on shutdown', fake_capture.stopped)
    check('no chunks dropped with adequate queue depth', runner.dropped_chunks == 0,
          runner.dropped_chunks)
finally:
    server.shutdown()
    server.server_close()

failed = [name for name, ok in results if not ok]
print('-' * 60)
print('{0}/{1} checks PASSED'.format(len(results) - len(failed), len(results)))
if failed:
    print('FAILED: ' + ', '.join(failed))
    sys.exit(1)
print('ALL CHECKS PASSED')
sys.exit(0)
