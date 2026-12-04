# -*- coding: utf-8 -*-
"""
LP Ghana AI — Unified Master Pipeline
=====================================

Ties the three Phase 2/3 modules into one non-blocking application::

    lp_ghana_listener.py      16 kHz mono mic -> GPU faster-whisper (CUDA int8)
            |                 sliding 4 s windows / 1 s overlap, background ASR
            v  live transcript
    scripture_parser.py       rapidfuzz 66-book match + chapter/verse + COMMAND GATE
            |                 AUTO-LIVE (command) | PREVIEW (passive mention)
            v  ScriptureMatch
    lp_dispatcher.py          /api/v2/controller/display-bible, auth, 8 s cooldown
            |
            v  dual Akan (top) + English (bottom) slide in LP Ghana

Thread layout (no inference or HTTP on the realtime audio callback)
------------------------------------------------------------------
    sounddevice callback  -> bounded queue            (copies bytes only)
    LPGhanaAudioReader    -> sliding windows         (daemon)
    LPGhanaWhisperWorker  -> faster-whisper decode   (daemon)
    LPGhanaASRDriver      -> submit(transcript)      (daemon, non-blocking)
    LPGhanaDispatchWorker -> parse + HTTP POST       (daemon, non-blocking)
    main thread           -> terminal status / Ctrl+C shutdown

Quick start
-----------
    python run_lp_ghana_ai.py --check
    python run_lp_ghana_ai.py --test "Yɛnkan Yohane ti 3 nkyekyɛm 16"
    python run_lp_ghana_ai.py --test "Turn to John 3:16" --dry-run --json
    python run_lp_ghana_ai.py --mock --phrases "Yohane 3:16" "Yɛnkan Yohane 3:16"
    python run_lp_ghana_ai.py                       # live microphone + GPU ASR
    python run_lp_ghana_ai.py --asr-device cpu --model medium

Configuration: ``.env`` / ``lp_ghana_ai.json`` / environment variables
(see ``lp_dispatcher.py`` for the full list). CLI flags always win.
"""

from __future__ import annotations

import argparse
import io
import json
import logging
import queue
import sys
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

import lp_dispatcher as dispatcher_module
import lp_ghana_listener as listener_module
import scripture_parser as parser_module

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
DEFAULT_MODEL = 'large-v3'
DEFAULT_ASR_DEVICE = listener_module.DEFAULT_ASR_DEVICE       # 'cuda'
DEFAULT_COMPUTE_TYPE = listener_module.DEFAULT_COMPUTE_TYPE   # 'int8'
DEFAULT_WINDOW_SECONDS = 4.0
DEFAULT_OVERLAP_SECONDS = 1.0
DISPATCH_QUEUE_MAX = 64
STATUS_TICK_SECONDS = 0.25

ANSI = {
    'reset': '\033[0m', 'dim': '\033[2m', 'bold': '\033[1m',
    'green': '\033[32m', 'red': '\033[31m', 'yellow': '\033[33m',
    'cyan': '\033[36m', 'blue': '\033[34m',
}


@dataclass
class PipelineConfig:
    host: str = dispatcher_module.DEFAULT_API_BASE
    model: str = DEFAULT_MODEL
    device: str = DEFAULT_ASR_DEVICE
    compute_type: str = DEFAULT_COMPUTE_TYPE
    gpu_index: int = 0
    beam_size: int = 1
    window_seconds: float = DEFAULT_WINDOW_SECONDS
    overlap_seconds: float = DEFAULT_OVERLAP_SECONDS
    language: Optional[str] = None
    max_pending_chunks: int = 2
    microphone: Optional[str] = None
    cooldown: float = dispatcher_module.DEFAULT_COOLDOWN_SECONDS
    timeout: float = dispatcher_module.DEFAULT_TIMEOUT
    threshold: float = parser_module.FUZZY_THRESHOLD
    dialect: str = parser_module.DEFAULT_DIALECT
    dual: bool = False
    single: bool = False
    version: Optional[str] = None
    require_explicit_verse: bool = False
    dry_run: bool = False
    dashboard: bool = False
    ansi: bool = True
    console_asr: bool = True
    token: Optional[str] = None
    username: Optional[str] = None
    password: Optional[str] = None
    credentials: Dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_args(cls, args) -> 'PipelineConfig':
        cfg = dispatcher_module.DispatcherConfig.from_env()
        return cls(
            host=args.host or cfg.host,
            model=args.model,
            device=args.asr_device,
            compute_type=args.compute_type,
            gpu_index=args.gpu_index,
            beam_size=args.beam_size,
            window_seconds=args.window_seconds,
            overlap_seconds=args.overlap_seconds,
            language=args.language,
            max_pending_chunks=args.max_pending_chunks,
            microphone=args.microphone,
            cooldown=cfg.cooldown if args.cooldown is None else args.cooldown,
            timeout=cfg.timeout if args.timeout is None else args.timeout,
            threshold=args.threshold,
            dialect=args.dialect,
            dual=args.dual or cfg.dual,
            single=args.single,
            version=args.version,
            require_explicit_verse=args.require_explicit_verse,
            dry_run=args.dry_run or cfg.dry_run,
            dashboard=args.dashboard,
            ansi=not args.no_ansi,
            console_asr=not args.no_console_asr,
            token=args.token or cfg.token,
            username=args.username or cfg.username,
            password=args.password or cfg.password,
            credentials={'auth': cfg.auth, 'english_bible': cfg.english_bible,
                         'akan_bible': cfg.akan_bible},
        )


# ---------------------------------------------------------------------------
# Terminal status
# ---------------------------------------------------------------------------
class TerminalStatus:
    """Thread-safe, low-noise terminal renderer. No full-screen redraws."""

    def __init__(self, config: PipelineConfig, stream=None):
        self.config = config
        self.stream = stream or sys.stdout
        self.lock = threading.Lock()
        self.colour = bool(config.ansi and getattr(self.stream, 'isatty', lambda: False)())
        self.connection = 'CHECKING'
        self.auth = 'auto'
        self.last_asr = ''
        self.last_verse = ''
        self.last_intent = ''
        self.last_api = ''
        self.counts = {'asr': 0, 'verses': 0, 'live': 0, 'preview': 0,
                       'suppressed': 0, 'errors': 0}

    def _c(self, name: str, text: str) -> str:
        if not self.colour or name not in ANSI:
            return text
        return f'{ANSI[name]}{text}{ANSI["reset"]}'

    def line(self, text: str, colour: Optional[str] = None):
        with self.lock:
            print(self._c(colour, text) if colour else text, file=self.stream, flush=True)

    def banner(self, dispatcher):
        with self.lock:
            print('=' * 72, file=self.stream)
            print(self._c('bold', '  LP Ghana AI  |  Live Bilingual Scripture Listener'),
                  file=self.stream)
            print('=' * 72, file=self.stream)
            print(f'  Remote API   : {dispatcher.base_url}', file=self.stream)
            print(f'  ASR          : faster-whisper {self.config.model} on '
                  f'{self.config.device}:{self.config.gpu_index} / '
                  f'{self.config.compute_type} (beam {self.config.beam_size})',
                  file=self.stream)
            print(f'  Audio        : 16 kHz mono int16, {self.config.window_seconds:g}s '
                  f'window / {self.config.overlap_seconds:g}s overlap', file=self.stream)
            print(f'  Command Gate : AUTO-LIVE on explicit commands, PREVIEW on mentions',
                  file=self.stream)
            print(f'  Cooldown     : {self.config.cooldown:g}s   Dual: '
                  f'{self.config.dual and not self.config.single}', file=self.stream)
            print('-' * 72, file=self.stream)
            self.stream.flush()

    def set_connection(self, connected: bool, auth_required: bool, authenticated: bool,
                       bibles_plugin: bool, dry_run: bool,
                       target_supported: bool = True):
        self.connection = 'DRY-RUN' if dry_run else ('ONLINE' if connected else 'OFFLINE')
        self.auth = ('raw token' if authenticated else
                     ('required (no token)' if auth_required else 'disabled'))
        colour = 'green' if connected or dry_run else 'yellow'
        self.line(f'[CONN ] {self.connection}  |  auth: {self.auth}  |  '
                  f'Bibles plugin: {"active" if bibles_plugin else "NOT active"}  |  '
                  f'preview API: {"yes" if target_supported else "legacy"}', colour)
        if not connected and not dry_run:
            self.line('[CONN ] Start LP Ghana, enable the Remote plugin (port 4316), '
                      'then re-run. Verse detection still works offline.', 'yellow')
        elif connected and not target_supported:
            self.line('[CONN ] Older LP Ghana build: PREVIEW will use the plugin '
                      'endpoints so passive mentions cannot go Live.', 'yellow')

    def asr(self, text: str):
        with self.lock:
            self.last_asr = text
            self.counts['asr'] += 1
        mix = listener_module._speech_mix_label(text)
        self.line(f'[ASR  ] {text}  ({mix})', 'dim')

    def no_verse(self, text: str):
        self.line(f'[SKIP ] no scripture reference in {text[:78]!r}', 'dim')

    def verse(self, match, intent):
        with self.lock:
            self.last_verse = match.search_text
            self.last_intent = intent.mode
            self.counts['verses'] += 1
            self.counts['live' if intent.auto_live else 'preview'] += 1
        colour = 'green' if intent.auto_live else 'cyan'
        trigger = f' trigger={intent.trigger!r}/{intent.language}' if intent.trigger else ''
        self.line(f'[VERSE] {match.search_text}  |  {match.akan_display}  |  '
                  f'lang={match.language} dual={match.dual} '
                  f'score={match.score}{trigger}', colour)
        self.line(f'[MODE ] {intent.mode}' + ('  -> projector' if intent.auto_live
                                              else '  -> operator preview only'), colour)

    def api(self, result):
        with self.lock:
            self.last_api = result.label
            if result.suppressed:
                self.counts['suppressed'] += 1
            if not result.ok:
                self.counts['errors'] += 1
        colour = 'green' if result.ok and not result.suppressed else 'yellow'
        self.line(f'[API  ] {result.mode.upper():7} {result.reference:<18} -> '
                  f'{result.label}  ({result.latency_ms:.0f} ms)', colour)
        if result.message and not result.ok:
            self.line(f'         {result.message[:150]}', 'yellow')

    def error(self, text: str):
        with self.lock:
            self.counts['errors'] += 1
        self.line(f'[ERROR] {text}', 'red')

    def bar(self):
        with self.lock:
            counts = dict(self.counts)
            if self.config.dashboard:
                sys.stdout.write(
                    '\r' + ' ' * 110 + '\r' +
                    f'  {self.connection} | ASR {counts["asr"]} | verses {counts["verses"]} '
                    f'| LIVE {counts["live"]} | PREVIEW {counts["preview"]} '
                    f'| suppressed {counts["suppressed"]} | errors {counts["errors"]} '
                    f'| last: {self.last_verse or "-"} [{self.last_intent or "-"}] '
                    f'{self.last_api}   ')
                sys.stdout.flush()

    def summary(self):
        with self.lock:
            counts = dict(self.counts)
        print('-' * 72, file=self.stream)
        print(f'  Session summary: {counts["asr"]} transcripts, {counts["verses"]} verses '
              f'({counts["live"]} AUTO-LIVE / {counts["preview"]} PREVIEW), '
              f'{counts["suppressed"]} suppressed, {counts["errors"]} errors',
              file=self.stream, flush=True)


# ---------------------------------------------------------------------------
# Master pipeline
# ---------------------------------------------------------------------------
class MasterPipeline:
    """Parse + dispatch in a background worker; never block the ASR stream."""

    def __init__(self, config: PipelineConfig,
                 dispatcher: dispatcher_module.LPGhanaDispatcher,
                 status: TerminalStatus):
        self.config = config
        self.dispatcher = dispatcher
        self.status = status
        self._queue: queue.Queue = queue.Queue(maxsize=DISPATCH_QUEUE_MAX)
        self._stop = threading.Event()
        self._worker: Optional[threading.Thread] = None
        self._lock = threading.Lock()
        self.results: List[DispatchResultLike] = []

    def start(self):
        self._worker = threading.Thread(target=self._worker_loop,
                                        name='LPGhanaDispatchWorker', daemon=True)
        self._worker.start()
        return self

    def submit(self, text: str):
        """Non-blocking: drop the oldest pending transcript if we fall behind."""
        if not text or self._stop.is_set():
            return
        try:
            self._queue.put_nowait(text)
        except queue.Full:
            try:
                self._queue.get_nowait()
            except queue.Empty:
                pass
            try:
                self._queue.put_nowait(text)
            except queue.Full:
                pass
            self.status.error('Dispatch backlog: dropped an older transcript.')

    def _worker_loop(self):
        while True:
            if self._stop.is_set() and self._queue.empty():
                break
            try:
                text = self._queue.get(timeout=0.2)
            except queue.Empty:
                continue
            try:
                self.handle_transcript(text)
            except Exception as exc:  # keep the worker alive on any parser/HTTP error
                self.status.error(f'Transcript handling failed: {exc}')

    def dual_for(self, match) -> Optional[bool]:
        """Dual display is on for --dual/test, off for --single, else follow speech."""
        if self.config.single:
            return False
        if self.config.dual:
            return True
        return None

    def handle_transcript(self, text: str, *, force_mode: Optional[str] = None):
        """One transcript -> parse -> command gate -> dispatch. Returns the result."""
        match, intent = parser_module.parse_with_intent(
            text, threshold=self.config.threshold, dialect=self.config.dialect,
            require_explicit_verse=self.config.require_explicit_verse)
        if match is None:
            self.status.no_verse(text)
            return None
        self.status.verse(match, intent)
        mode = force_mode or (dispatcher_module.MODE_LIVE if intent.auto_live
                              else dispatcher_module.MODE_PREVIEW)
        result = self.dispatcher.send(match, mode, dual=self.dual_for(match),
                                      version=self.config.version)
        self.status.api(result)
        with self._lock:
            self.results.append(DispatchResultLike(text=text, reference=match.search_text,
                                                   mode=mode, intent=intent.mode,
                                                   result=result))
        return result

    def stop(self, timeout: float = 3.0):
        self._stop.set()
        if self._worker and self._worker.is_alive():
            self._worker.join(timeout=timeout)

    def snapshot(self) -> List[dict]:
        with self._lock:
            return [entry.to_dict() for entry in self.results]


@dataclass
class DispatchResultLike:
    text: str
    reference: str
    mode: str
    intent: str
    result: Any

    def to_dict(self) -> dict:
        return {'text': self.text, 'reference': self.reference,
                'mode': self.mode, 'intent': self.intent,
                'result': self.result.to_dict()}


# ---------------------------------------------------------------------------
# Builders / runners
# ---------------------------------------------------------------------------
def build_dispatcher(config: PipelineConfig,
                     status: TerminalStatus) -> dispatcher_module.LPGhanaDispatcher:
    creds = config.credentials or {}
    return dispatcher_module.LPGhanaDispatcher(
        config.host, token=config.token,
        username=config.username or '', password=config.password or '',
        auth=creds.get('auth'), timeout=config.timeout,
        cooldown_seconds=config.cooldown, dry_run=config.dry_run,
        dual=config.dual, english_bible=creds.get('english_bible', ''),
        akan_bible=creds.get('akan_bible', ''),
        console=lambda line: status.line(line, 'yellow'))


def preflight(dispatcher, status: TerminalStatus) -> dict:
    """Probe the Remote API and print the operator's settings checklist."""
    state = dispatcher.prepare()
    status.set_connection(state['connected'], state['auth_required'],
                          state['authenticated'], state['bibles_plugin'],
                          dispatcher.dry_run, state.get('target_supported', True))
    return state


SETTINGS_CHECKLIST = (
    'Settings > Remote  : tick "Enable remote" / Remote plugin active',
    'Settings > Remote  : Port 4316 (LP Ghana default), IP 0.0.0.0 or localhost',
    'Settings > Remote  : "Enable authentication" off (default), or set '
    'LP_GHANA_API_USERNAME / LP_GHANA_API_PASSWORD in .env',
    'Settings > Bibles  : enable Dual Language display; pick the Akan and English versions',
    'Bibles imported    : KJV.zefania.xml (English) + TwiRevisedBible.xml / '
    'TwiAkuapemBible.xml (Akan)',
    'Slides             : both Bibles must contain John 3:16 to see the dual slide',
)


def run_test(config: PipelineConfig, phrase: str, as_json: bool) -> int:
    """End-to-end dry run: simulate one spoken phrase through the whole chain."""
    # --test is meant to show the dual Akan/English slide, so dual defaults on
    # unless the operator explicitly passes --single.
    if not config.dual and not config.single:
        config.dual = True
    # Keep stdout pure JSON in --json mode; status lines go to a sink there.
    status = TerminalStatus(config, stream=io.StringIO() if as_json else None)
    dispatcher = build_dispatcher(config, status)
    pipeline = MasterPipeline(config, dispatcher, status)
    if not as_json:
        status.banner(dispatcher)
        status.line('[TEST ] Simulated utterance: ' + phrase, 'bold')
        status.line('-' * 72)
        for item in SETTINGS_CHECKLIST:
            status.line('  [ ] ' + item)
        status.line('-' * 72)
    state = dispatcher.prepare()
    status.set_connection(state['connected'], state['auth_required'],
                          state['authenticated'], state['bibles_plugin'],
                          dispatcher.dry_run, state.get('target_supported', True))
    if not state['connected'] and not dispatcher.dry_run:
        # A --test with no running LP Ghana must still verify the full chain
        # instead of failing at the very last HTTP hop.
        dispatcher.dry_run = True
        status.line('[TEST ] LP Ghana not reachable -> auto dry-run for this '
                    'simulated utterance (payload is still fully validated).', 'yellow')

    match, intent = parser_module.parse_with_intent(
        phrase, threshold=config.threshold, dialect=config.dialect,
        require_explicit_verse=config.require_explicit_verse)
    if match is None:
        status.error(f'No scripture reference found in {phrase!r}')
        return 1
    if not as_json:
        status.verse(match, intent)

    force_mode = dispatcher_module.MODE_LIVE if intent.auto_live else dispatcher_module.MODE_PREVIEW
    result = dispatcher.send(match, force_mode, dual=pipeline.dual_for(match),
                             version=config.version, ignore_cooldown=True)
    pipeline.results.append(DispatchResultLike(phrase, match.search_text,
                                               force_mode, intent.mode, result))
    if not as_json:
        status.api(result)
        status.line('-' * 72)
        print('  Request URL   : ' + result.url)
        print('  Request body  : ' + json.dumps(result.payload, ensure_ascii=False))
        print(f'  Intent        : {intent.mode}' +
              (f' (trigger {intent.trigger!r} / {intent.language})' if intent.trigger else ''))
        print(f'  Dual display  : {bool(result.payload.get("dual"))}')
        print('-' * 72)
        if state['connected'] and result.ok and not result.dry_run:
            status.line('[TEST ] HTTP accepted. Look at LP Ghana now: the Live pane '
                        'should show Akan (top) + English (bottom) John 3:16.', 'green')
        elif result.dry_run:
            status.line('[TEST ] DRY-RUN: payload verified, nothing was sent. '
                        'Start LP Ghana (Remote plugin on port 4316) and re-run '
                        'without --dry-run to see the dual slide.', 'yellow')
        else:
            status.line('[TEST ] LP Ghana is offline: the payload was generated and '
                        'validated, but the dual slide CANNOT be verified visually '
                        'until the app is running.', 'yellow')
        status.summary()
    else:
        print(json.dumps({'phrase': phrase, 'connection': state,
                          'intent': intent.to_dict(), 'match': match.to_dict(),
                          'results': pipeline.snapshot()},
                         ensure_ascii=False, indent=2))
    return 0 if result.ok else 1


def run_live(config: PipelineConfig, args) -> int:
    """Start the real-time microphone + GPU ASR + dispatch application."""
    status = TerminalStatus(config)
    dispatcher = build_dispatcher(config, status)
    pipeline = MasterPipeline(config, dispatcher, status)
    status.banner(dispatcher)
    preflight(dispatcher, status)

    if args.mock:
        stt = listener_module.MockSTT(list(args.phrases) if args.phrases else [
            'Yohane 3:16', 'Yɛnkan Yohane ti 3 nkyekyɛm 16',
            'Brothers and sisters, turn to John chapter 3 verse 16',
            'As Paul wrote in Romans 8:28',
        ])
        status.line('[ASR  ] mock backend: replaying scripted transcripts '
                    '(no microphone, no GPU).', 'yellow')
        capture = None
    else:
        # Constructor registers CUDA DLL directories before importing CTranslate2.
        stt = listener_module.WhisperSTT(
            model_size=config.model, device=config.device,
            compute_type=config.compute_type, device_index=config.gpu_index,
            window_seconds=config.window_seconds,
            overlap_seconds=config.overlap_seconds, language=config.language,
            beam_size=config.beam_size,
            console_output=False,   # TerminalStatus renders the [ASR] lines
            max_pending_chunks=config.max_pending_chunks)
        capture = listener_module.MicrophoneCapture(device=config.microphone)

    pipeline.start()
    asr_done = threading.Event()
    stop_event = threading.Event()

    def asr_driver():
        try:
            if capture is None:
                for text in stt.stream():
                    if stop_event.is_set():
                        break
                    if config.console_asr:
                        status.asr(text)
                    pipeline.submit(text)
                    time.sleep(0.05)
            else:
                with capture:
                    for text in stt.stream(capture):
                        if stop_event.is_set():
                            break
                        if config.console_asr:
                            status.asr(text)
                        pipeline.submit(text)
        except Exception as exc:
            status.error(f'ASR stream stopped: {exc}')
        finally:
            asr_done.set()

    driver = threading.Thread(target=asr_driver, name='LPGhanaASRDriver', daemon=True)
    driver.start()
    try:
        while not stop_event.is_set():
            if config.dashboard:
                status.bar()
            if asr_done.is_set() and pipeline._queue.empty():
                break
            time.sleep(STATUS_TICK_SECONDS)
    except KeyboardInterrupt:
        status.line('[STOP ] Ctrl+C received, shutting down ...', 'yellow')
    finally:
        stop_event.set()
        try:
            stt.stop()
        except Exception:
            pass
        if capture is not None:
            capture.stop()
        driver.join(timeout=5.0)
        pipeline.stop()
        if config.dashboard:
            print('')
        status.summary()
    return 0


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description='LP Ghana AI — listener -> fuzzy parser -> Remote API v2 dispatcher',
        formatter_class=argparse.ArgumentDefaultsHelpFormatter)
    p.add_argument('--test', metavar='PHRASE',
                   help='End-to-end dry run: simulate one spoken phrase.')
    p.add_argument('--check', action='store_true',
                   help='Only probe the LP Ghana Remote API and print the checklist.')
    p.add_argument('--mock', action='store_true',
                   help='Replay scripted transcripts instead of using a microphone/GPU.')
    p.add_argument('--phrases', nargs='+', default=None,
                   help='Transcripts for --mock.')
    p.add_argument('--json', action='store_true', help='Machine-readable --test output.')

    api = p.add_argument_group('LP Ghana Remote API')
    api.add_argument('--host', default=None, help='Base URL (default http://localhost:4316/api/v2/).')
    api.add_argument('--token', default=None, help='Raw Remote API token.')
    api.add_argument('--username', default=None)
    api.add_argument('--password', default=None)
    api.add_argument('--timeout', type=float, default=None)
    api.add_argument('--cooldown', type=float, default=None,
                     help='Deduplication window in seconds.')
    api.add_argument('--dual', action='store_true',
                     help='Force dual Akan/English slides (default on for --test).')
    api.add_argument('--single', action='store_true',
                     help='Force single-language slides.')
    api.add_argument('--version', default=None, help='Explicit Bible version name.')
    api.add_argument('--dry-run', action='store_true',
                     help='Build payloads but never send HTTP requests.')

    asr = p.add_argument_group('GPU ASR (faster-whisper)')
    asr.add_argument('--model', default=DEFAULT_MODEL)
    asr.add_argument('--asr-device', choices=['cuda', 'cpu', 'auto'], default=DEFAULT_ASR_DEVICE)
    asr.add_argument('--compute-type', default=DEFAULT_COMPUTE_TYPE)
    asr.add_argument('--gpu-index', type=int, default=0)
    asr.add_argument('--beam-size', type=int, default=1)
    asr.add_argument('--window-seconds', type=float, default=DEFAULT_WINDOW_SECONDS)
    asr.add_argument('--overlap-seconds', type=float, default=DEFAULT_OVERLAP_SECONDS)
    asr.add_argument('--language', default=None, help='Force ASR language; default auto.')
    asr.add_argument('--max-pending-chunks', type=int, default=2)
    asr.add_argument('--microphone', default=None, help='sounddevice input device name/index.')
    asr.add_argument('--no-console-asr', action='store_true')

    parse = p.add_argument_group('Parser / display')
    parse.add_argument('--threshold', type=float, default=parser_module.FUZZY_THRESHOLD)
    parse.add_argument('--dialect', choices=list(parser_module.AKAN_DIALECTS),
                       default=parser_module.DEFAULT_DIALECT)
    parse.add_argument('--require-explicit-verse', action='store_true',
                       help='Never project an inferred verse 1.')
    parse.add_argument('--dashboard', action='store_true',
                       help='Show a refreshing one-line status bar.')
    parse.add_argument('--no-ansi', action='store_true')
    parse.add_argument('--verbose', action='store_true',
                       help='Also show the underlying listener/Whisper log lines.')
    return p


def main(argv=None) -> int:
    args = build_arg_parser().parse_args(argv)
    # lp_ghana_listener configures a root INFO handler on import. Keep the
    # dashboard clean by default; --verbose restores the lower-level logs.
    if not args.verbose:
        logging.getLogger().setLevel(logging.WARNING)
    if args.overlap_seconds >= args.window_seconds:
        raise SystemExit('--overlap-seconds must be less than --window-seconds.')
    if args.beam_size < 1 or args.max_pending_chunks < 1:
        raise SystemExit('--beam-size and --max-pending-chunks must be at least 1.')
    if args.dual and args.single:
        raise SystemExit('--dual and --single are mutually exclusive.')

    config = PipelineConfig.from_args(args)
    if args.test:
        return run_test(config, args.test, args.json)
    if args.check:
        status = TerminalStatus(config)
        dispatcher = build_dispatcher(config, status)
        state = preflight(dispatcher, status)
        for item in SETTINGS_CHECKLIST:
            status.line('  [ ] ' + item)
        return 0 if (state['connected'] or dispatcher.dry_run) else 1
    return run_live(config, args)


if __name__ == '__main__':
    raise SystemExit(main())
