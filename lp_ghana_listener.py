#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
lp_ghana_listener.py - LP Ghana Live AI Audio Listener (Speech-to-Text & Auto-Projection)
==========================================================================================

A background micro-service that listens to a microphone (or a WebSocket STT
stream), transcribes speech with a Ghanaian-English / Akan-Twi aware engine, and
automatically projects detected scripture references onto the operator's
*LP Ghana* display by calling the application's internal HTTP Remote API
(``/api/v2/``).

Pipeline
--------
    microphone @ 16 kHz mono int16 PCM
            |
            v
    sounddevice callback -> bounded queue (never runs model inference)
            |
            v
    sliding / overlapping audio windows (default 4 s, 1 s overlap)
            |
            v
    background faster-whisper worker on CUDA int8
            |
            v
    live terminal transcript + verse extractor
            |
            v
    LP Ghana Remote API  (action=live:   POST /api/v2/controller/display-bible
                                        -> language-aware in-app projector
                          action=preview: GET  /api/v2/plugins/bibles/search?text=...
                                          POST /api/v2/plugins/bibles/add)

``faster-whisper`` executes through CTranslate2, not PyTorch. The default
``cuda`` + ``int8`` + ``beam_size=1`` + ``num_workers=1`` layout is tuned for a
4 GB VRAM Quadro T2000. ``torch`` is installed as a project dependency, but the
Whisper model itself does not import it.

On Windows, CTranslate2 bundles ``cudnn64_9.dll`` but loads ``cublas64_12.dll``
from the system. ``_prepare_cuda_dlls()`` registers the CUDA runtime folders
from the ``nvidia-*-cu12`` pip wheels / ``CUDA_PATH`` before importing the model,
and ``_check_cuda_runtime()`` fails fast with an install hint if cuBLAS is
missing. A CPU-only ``torch`` wheel does **not** provide cuBLAS.

``INITIAL_PROMPT`` primes transcription with Ghanaian theological terms and Akan
book names. This reduces spelling hallucinations; it does **not** make Twi a
native Whisper language, so real Twi accuracy still has to be measured.

Quick start
-----------
    # Dry run the detector on sample phrases (no audio, no network):
    python lp_ghana_listener.py --self-test

    # Real GPU run (microphone + CUDA runtime + LP Ghana Remote API):
    python lp_ghana_listener.py --stt whisper --model large-v3 \
        --asr-device cuda --compute-type int8 --gpu-index 0 --action live

    # Lower-VRAM fallback on the same GPU:
    python lp_ghana_listener.py --stt whisper --model medium \
        --asr-device cuda --compute-type int8 --action live

    # Stream from a WebSocket STT service (e.g. Abena AI / self-hosted):
    python lp_ghana_listener.py --stt websocket --ws-url ws://localhost:9000

The Akan verse parser is imported from the rebranded OpenLP tree
(``openlp/plugins/bibles/lib/akan_books.py``) so the listener and the dual-language
Bible engine share one source of truth for the 1:1 book mapping. For higher
recall on noisy Twi ASR output, ``scripture_parser.py`` provides a rapidfuzz-based
fuzzy book matcher and intent parser; its ``parse_to_payload()`` helper returns
the same ``/api/v2/controller/display-bible`` payload used below and can be
called from ``VerseExtractor.extract()`` / ``Listener._maybe_project()``.

Dependencies (see requirements.txt): sounddevice, numpy, faster-whisper, torch,
websockets, websocket-client, requests. Audio/ASR libraries are imported lazily
so ``--self-test`` and dry runs work without a microphone or GPU model.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import logging
import os
import queue
import re
import sys
import threading
import time
import unicodedata
from pathlib import Path
from typing import Callable, Iterator, Optional, Tuple

# This module is also loaded directly by path in the offline test scripts.
# Make sibling project modules importable in that mode too.
_PROJECT_ROOT = str(Path(__file__).resolve().parent)
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)
import paths  # noqa: E402 - sibling module needs the path inserted above
_PROJECT_ROOT = str(paths.bundled_dir())

logging.basicConfig(level=logging.INFO, format='%(asctime)s [LP Ghana Listener] %(levelname)s: %(message)s')
log = logging.getLogger('lp_ghana_listener')

import asr_decode  # noqa: E402 - needs the sibling path added above

# ---------------------------------------------------------------------------
# Real-time GPU ASR defaults (4 GB VRAM Quadro T2000 layout)
# ---------------------------------------------------------------------------
SAMPLE_RATE = 16000
DEFAULT_ASR_DEVICE = 'cuda'
DEFAULT_COMPUTE_TYPE = 'int8'

# Legacy vocabulary list, kept for callers that import the name. It is NOT
# injected by default: as a Whisper ``initial_prompt`` on every rolling window
# it made the model continue the prompt with unspoken Bible words.  Pass it as
# ``hotwords`` (soft bias) only when LP_GHANA_ASR_PROMPT=1 is set.
INITIAL_PROMPT = (
    "Bible verses, Genesis, Exodus, Yohane, Twerɛ Kronkron, Dwom Mu Dwom, "
    "Mmebusɛm, Korintofo, Asomafo No Nnwuma, chapter, verse, nkyekyɛm, ti, "
    "Mateo, Marko, Luka, Hebriao, Romanfo."
)

AKAN_VOCAB_HINTS = (
    'yohane', 'twere kronkron', 'dwom mu dwom', 'mmebusem', 'korintofo',
    'asomafo no nnwuma', 'nkyekyem', 'mateo', 'marko', 'luka',
    'hebriao', 'romanfo',
)
ENGLISH_VOCAB_HINTS = (
    'bible verses', 'genesis', 'exodus', 'chapter', 'verse',
)


def _fold_text(text: str) -> str:
    """ASCII-fold diacritics so ``Twerɛ`` -> ``twere`` for console labelling."""
    decomposed = unicodedata.normalize('NFKD', text.casefold())
    return ''.join(ch for ch in decomposed if not unicodedata.combining(ch))


class Transcript(str):
    """A transcript string that also carries the recogniser's language guess.

    It behaves exactly like ``str`` so every existing consumer keeps working,
    while the unified listener can read ``item.language`` to choose the Akan
    (Twerɛ Kronkron) or English Bible for projection.
    """

    def __new__(cls, text: str, language: Optional[str] = None):
        obj = str.__new__(cls, text)
        obj.language = language
        return obj


def _speech_mix_label(text: str, detected_language: Optional[str] = None) -> str:
    """Describe whether a transcript shows Akan, English, or mixed vocabulary."""
    folded = _fold_text(text)
    akan = any(token in folded for token in AKAN_VOCAB_HINTS)
    english = any(token in folded for token in ENGLISH_VOCAB_HINTS)
    lang = detected_language or 'unknown'
    if akan and english:
        return f'code-switch lang={lang}'
    if akan:
        return f'Akan/Twi vocabulary lang={lang}'
    return f'English/general lang={lang}'

# ---------------------------------------------------------------------------
# Locate and load the shared Akan book-name parser from the rebranded source tree.
# ---------------------------------------------------------------------------
def _load_akan_module(akan_module_path: Optional[str] = None):
    """Load ``akan_books`` (the 1:1 Akan<->English mapping + reference parser).

    Tries, in order:
      1. an explicit path supplied via --akan-module,
      2. the rebranded tree next to this script (lp_ghana_src/.../akan_books.py),
      3. an installed ``openlp`` package.
    Returns the module object.
    """
    candidates = []
    if akan_module_path:
        candidates.append(Path(akan_module_path))
    here = Path(__file__).resolve().parent
    candidates += [
        paths.bundled_path('lp_ghana_src', 'openlp', 'plugins', 'bibles',
                           'lib', 'akan_books.py'),
        paths.bundled_path('openlp', 'plugins', 'bibles', 'lib',
                           'akan_books.py'),
        here / 'lp_ghana_src' / 'openlp' / 'plugins' / 'bibles' / 'lib' / 'akan_books.py',
        here / 'openlp' / 'plugins' / 'bibles' / 'lib' / 'akan_books.py',
    ]
    for path in candidates:
        if path and path.exists():
            spec = importlib.util.spec_from_file_location('akan_books', str(path))
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            log.info('Loaded Akan book map from %s', path)
            return mod
    # Fall back to an installed openlp package if present.
    try:
        import openlp.plugins.bibles.lib.akan_books as mod  # type: ignore
        log.info('Loaded Akan book map from installed openlp package')
        return mod
    except Exception:
        raise RuntimeError(
            'Could not locate akan_books.py. Pass --akan-module /path/to/akan_books.py '
            'or run this script from the workspace that contains lp_ghana_src/.')


class VerseExtractor:
    """Detect scripture references in transcribed (English or Akan) text."""

    # English fallback for references the shared map does not cover.
    _ENG_BOOK_RE = re.compile(
        r'\b(Genesis|Exodus|Leviticus|Numbers|Deuteronomy|Joshua|Judges|Ruth|'
        r'Samuel|Kings|Chronicles|Ezra|Nehemiah|Esther|Job|Psalms?|Proverbs|'
        r'Ecclesiastes|Song of Solomon|Isaiah|Jeremiah|Lamentations|Ezekiel|'
        r'Daniel|Hosea|Joel|Amos|Obadiah|Jonah|Micah|Nahum|Habakkuk|'
        r'Zephaniah|Haggai|Zechariah|Malachi|Matthew|Mark|Luke|John|Acts|'
        r'Romans|Corinthians|Galatians|Ephesians|Philippians|Colossians|'
        r'Thessalonians|Timothy|Titus|Philemon|Hebrews|James|Peter|Jude|'
        r'Revelation)\b', re.IGNORECASE)

    def __init__(self, akan_module, dialect: str = 'asante_twi'):
        self.akan = akan_module
        self.dialect = dialect

    def _detect_language(self, text: str, english: str) -> str:
        """Return 'ak' when an Akan book name was spoken, otherwise 'en'."""
        try:
            folded = self.akan.normalize(text)
        except Exception:
            return 'en'
        if any(k in folded for k in ('english', 'borofo')):
            return 'en'
        try:
            akan_name = self.akan.normalize(
                self.akan.english_to_akan(english, self.dialect) or '')
        except Exception:
            akan_name = ''
        return 'ak' if akan_name and akan_name in folded else 'en'

    def extract(self, text: str) -> Optional[dict]:
        """Return a normalised reference dict or ``None``.

        The dict contains::

            {
              'book_reference_id': 43,
              'english_book': 'John',
              'chapter': 3,
              'verse': 16,
              'raw': 'Yohane 3:16',          # the matched span
              'search_text': 'John 3:16'      # canonical form for the API
            }
        """
        if not text:
            return None
        # Primary: the shared Akan/English parser. It understands ranges,
        # chapter-only references, number words and code-switching, and is the
        # same parser used by the unified Studio listener pipeline.
        try:
            import scripture_parser as shared_parser
            match = shared_parser.parse_transcript(
                text, dialect=self.dialect,
                threshold=shared_parser.FUZZY_THRESHOLD)
        except Exception:  # pragma: no cover - defensive: keep legacy fallback
            match = None
        if match is not None:
            return {
                'book_reference_id': match.book_reference_id,
                'english_book': match.book,
                'chapter': match.chapter,
                'verse': match.verse,
                'end_verse': getattr(match, 'end_verse', None),
                'raw': text.strip(),
                'search_text': match.search_text,
                'language': match.language,
                'matched_language': match.matched_language,
                'dual': bool(getattr(match, 'dual', False)),
                'verse_inferred': bool(getattr(match, 'verse_inferred', False)),
                'match': match,
            }
        # Fallback: the older bundled akan helper (kept for custom dialects).
        try:
            parsed = self.akan.parse_akan_reference(text, self.dialect)
        except Exception:
            parsed = None
        if parsed:
            book_ref_id, english, chapter, verse = parsed
            return {
                'book_reference_id': book_ref_id,
                'english_book': english,
                'chapter': chapter,
                'verse': verse,
                'end_verse': None,
                'raw': text.strip(),
                'search_text': f'{english} {chapter}:{verse}',
                'language': self._detect_language(text, english),
            }
        # Secondary: a permissive English regex (book + chapter:verse).
        m = re.search(r'\b([1-3]?\s*[A-Za-z ]+?)\s+(\d{1,3})[:\.](\d{1,3})', text)
        if m:
            book = m.group(1).strip()
            if self._ENG_BOOK_RE.search(book):
                # Re-run through the shared parser with the cleaned English form.
                parsed = self.akan.parse_akan_reference(f'{book} {m.group(2)}:{m.group(3)}', self.dialect)
                if parsed:
                    book_ref_id, english, chapter, verse = parsed
                    return {
                        'book_reference_id': book_ref_id,
                        'english_book': english,
                        'chapter': chapter,
                        'verse': verse,
                        'raw': text.strip(),
                        'search_text': f'{english} {chapter}:{verse}',
                        'language': self._detect_language(text, english),
                    }
        return None


# ---------------------------------------------------------------------------
# Audio capture: 16 kHz mono int16 PCM, callback never blocks on inference
# ---------------------------------------------------------------------------
class MicrophoneCapture:
    """Capture mono 16 kHz audio into a bounded queue using sounddevice."""

    def __init__(self, sample_rate: int = SAMPLE_RATE, block_seconds: float = 0.1,
                 device=None, max_queue_blocks: int = 32):
        if sample_rate != SAMPLE_RATE:
            log.warning('Whisper expects %d Hz; capture was set to %d Hz.', SAMPLE_RATE, sample_rate)
        self.sample_rate = sample_rate
        self.block_seconds = block_seconds
        self.device = device
        self.max_queue_blocks = max_queue_blocks
        self._queue = queue.Queue(maxsize=max_queue_blocks)
        self._closed = threading.Event()
        self._stream = None
        self._sd = None
        self._dropped_blocks = 0

    def __enter__(self):
        try:
            import sounddevice as sd  # lazy import
        except ImportError as exc:  # pragma: no cover - optional dep
            raise RuntimeError('sounddevice is required for live microphone capture. '
                               'Install it (see requirements.txt) or use --stt mock.') from exc
        self._sd = sd
        self._closed.clear()
        self._queue = queue.Queue(maxsize=self.max_queue_blocks)

        def callback(indata, frames, time_info, status):
            # Realtime audio thread: copy only. Never run Whisper here.
            if status:
                log.warning('Audio status: %s', status)
            block = bytes(indata)
            try:
                self._queue.put_nowait(block)
            except queue.Full:
                # Keep the newest audio and drop the oldest block rather than
                # blocking the device callback.
                try:
                    self._queue.get_nowait()
                except queue.Empty:
                    pass
                try:
                    self._queue.put_nowait(block)
                except queue.Full:
                    pass
                self._dropped_blocks += 1

        self._stream = sd.RawInputStream(
            samplerate=self.sample_rate,
            blocksize=int(self.sample_rate * self.block_seconds),
            dtype='int16', channels=1, device=self.device,
            callback=callback, latency='low')
        self._stream.__enter__()
        log.info('Microphone capture started @ %d Hz, mono int16 PCM, %.2fs blocks.',
                 self.sample_rate, self.block_seconds)
        return self

    def stop(self):
        """Unblock ``blocks()`` without closing the stream (the context does that)."""
        self._closed.set()
        try:
            self._queue.put_nowait(None)
        except queue.Full:
            try:
                self._queue.get_nowait()
            except queue.Empty:
                pass
            try:
                self._queue.put_nowait(None)
            except queue.Full:
                pass

    def __exit__(self, *exc):
        self.stop()
        if self._stream:
            try:
                self._stream.__exit__(*exc)
            finally:
                self._stream = None

    def blocks(self) -> Iterator[bytes]:
        """Yield raw int16 PCM blocks as they arrive."""
        while not self._closed.is_set():
            try:
                block = self._queue.get(timeout=0.2)
            except queue.Empty:
                continue
            if block is None:
                break
            yield block


class SlidingAudioBuffer:
    """Turn a stream of int16 PCM bytes into overlapping fixed-size windows."""

    def __init__(self, sample_rate: int = SAMPLE_RATE, window_seconds: float = 4.0,
                 overlap_seconds: float = 1.0, min_tail_seconds: float = 1.0,
                 bytes_per_sample: int = 2):
        if window_seconds <= 0:
            raise ValueError('window_seconds must be positive')
        if not 0 <= overlap_seconds < window_seconds:
            raise ValueError('overlap_seconds must be >= 0 and < window_seconds')
        self.sample_rate = sample_rate
        self.window_seconds = window_seconds
        self.overlap_seconds = overlap_seconds
        self.window_bytes = int(sample_rate * bytes_per_sample * window_seconds)
        self.hop_bytes = int(sample_rate * bytes_per_sample * (window_seconds - overlap_seconds))
        self.min_tail_bytes = int(sample_rate * bytes_per_sample * min_tail_seconds)
        if self.hop_bytes <= 0:
            raise ValueError('window_seconds - overlap_seconds is too small for this sample rate')
        self._buffer = bytearray()

    def feed(self, audio: bytes) -> list[bytes]:
        """Append audio and return every complete overlapping window."""
        chunks = []
        if not audio:
            return chunks
        self._buffer.extend(audio)
        while len(self._buffer) >= self.window_bytes:
            chunks.append(bytes(self._buffer[:self.window_bytes]))
            del self._buffer[:self.hop_bytes]
        return chunks

    def flush_tail(self) -> Optional[bytes]:
        """Return a short final window so the last phrase is not lost on stop."""
        if len(self._buffer) >= self.min_tail_bytes:
            chunk = bytes(self._buffer)
            self._buffer.clear()
            return chunk
        self._buffer.clear()
        return None

    def __len__(self) -> int:
        return len(self._buffer)


# ---------------------------------------------------------------------------
# STT backends
# ---------------------------------------------------------------------------
class STTBackend:
    """Base class. Subclasses yield transcript strings."""

    def transcribe_segment(self, audio: bytes) -> Optional[str]:  # pragma: no cover - interface
        raise NotImplementedError

    def stream(self) -> Iterator[str]:  # pragma: no cover - interface
        raise NotImplementedError

    def close(self):
        """Release background workers, if any."""

    def stop(self):
        self.close()


# ---------------------------------------------------------------------------
# Windows CUDA runtime bootstrap. CTranslate2 bundles cudnn64_9.dll itself but
# loads cublas64_12.dll from the system at inference time. A CPU-only PyTorch
# wheel does NOT provide that DLL, so register the pip CUDA runtime folders.
# ---------------------------------------------------------------------------
_CUDA_DLL_HANDLES = []
CUBLAS_INSTALL_HINT = (
    'CTranslate2 needs the CUDA 12 cuBLAS runtime (cublas64_12.dll). Install it with: '
    'pip install "nvidia-cublas-cu12==12.9.1.4" (or install a CUDA 12.x toolkit), '
    'then restart the listener. Use --asr-device cpu to run without the GPU.'
)


def _needs_cuda(device: str) -> bool:
    """``auto`` can also resolve to CUDA, so it needs the same DLL preparation."""
    return (device or '').lower() in ('cuda', 'auto')


def _cuda_dll_directories() -> list[str]:
    """Find folders likely to hold CUDA 12 runtime DLLs on Windows."""
    folders: list[str] = []

    def add(folder):
        path = str(folder)
        if path and Path(path).is_dir() and path not in folders:
            folders.append(path)

    roots = set()
    try:
        import site
        for entry in site.getsitepackages():
            roots.add(entry)
        user_site = site.getusersitepackages()
        if isinstance(user_site, str):
            roots.add(user_site)
    except Exception:  # pragma: no cover - unusual Python installs
        pass
    roots.add(str(Path(sys.prefix) / 'Lib' / 'site-packages'))
    for root in roots:
        nvidia_root = Path(root) / 'nvidia'
        if nvidia_root.is_dir():
            for bin_dir in sorted(nvidia_root.glob('*/bin')):
                add(bin_dir)

    # A locally installed CUDA 12.x toolkit advertises itself via CUDA_PATH.
    for name, value in sorted(os.environ.items()):
        if name.upper().startswith('CUDA_PATH') and value:
            add(Path(value) / 'bin')
    return folders


def _sanitize_cuda_path() -> None:
    """Drop CUDA 13+/Nsight PATH entries that abort CTranslate2 CUDA init.

    This machine has a CUDA 13.4 toolkit on PATH while CTranslate2 ships its
    own CUDA 12 cuBLAS runtime.  Mixing the two makes ``get_cuda_device_count``
    hard-abort the process (exit code 3) on some launches.  CUDA 12 toolkit
    entries and the venv ``nvidia/*/bin`` folders are kept; only the newer
    toolkit and Nsight analyzer folders are removed.
    """
    parts = os.environ.get('PATH', '').split(os.pathsep)
    kept = []
    for part in parts:
        upper = part.upper()
        is_new_cuda = 'CUDA' in upper and ('V13' in upper or 'V14' in upper)
        is_nsight = 'NSIGHT' in upper
        if not is_new_cuda and not is_nsight:
            kept.append(part)
    if len(kept) != len(parts):
        os.environ['PATH'] = os.pathsep.join(kept)
        log.debug('Removed %d conflicting CUDA/Nsight PATH entries.',
                  len(parts) - len(kept))


def _prepare_cuda_dlls(device: str) -> list[str]:
    """Register CUDA DLL directories before CTranslate2 resolves cuBLAS."""
    if not _needs_cuda(device) or not sys.platform.startswith('win'):
        return []
    _sanitize_cuda_path()
    add_dll_directory = getattr(os, 'add_dll_directory', None)
    if add_dll_directory is None:  # pragma: no cover - Python < 3.8
        return []
    for folder in _cuda_dll_directories():
        if any(known == folder for known, _ in _CUDA_DLL_HANDLES):
            continue
        try:
            handle = add_dll_directory(folder)
        except OSError as exc:
            log.debug('Skipping CUDA DLL directory %s: %s', folder, exc)
            continue
        # Keep the handle alive: closing it removes the DLL search path.
        _CUDA_DLL_HANDLES.append((folder, handle))
    if _CUDA_DLL_HANDLES:
        current = os.environ.get('PATH', '')
        known_paths = set(current.split(os.pathsep))
        extra = [folder for folder, _ in _CUDA_DLL_HANDLES if folder not in known_paths]
        if extra:
            os.environ['PATH'] = os.pathsep.join(extra + [current])
    return [folder for folder, _ in _CUDA_DLL_HANDLES]


def _find_cublas_dll(folders=None, include_path: bool = True) -> Optional[Path]:
    """Return the path of a CUDA 12 cuBLAS DLL, if one is installed."""
    candidates = list(folders if folders is not None else _cuda_dll_directories())
    if include_path:
        candidates.extend(os.environ.get('PATH', '').split(os.pathsep))
    for folder in candidates:
        if not folder:
            continue
        candidate = Path(folder) / 'cublas64_12.dll'
        if candidate.is_file():
            return candidate
    return None


def _verify_cublas_runtime(device: str, folders, strict: bool):
    """Warn (or fail fast) when the cuBLAS runtime is missing."""
    if not _needs_cuda(device) or not sys.platform.startswith('win'):
        return
    cublas = _find_cublas_dll(folders)
    if cublas is None:
        if strict:
            raise RuntimeError(CUBLAS_INSTALL_HINT)
        log.warning('%s (CUDA inference may still fail at runtime.)', CUBLAS_INSTALL_HINT)
        return
    log.info('CUDA cuBLAS runtime found: %s', cublas)


def _check_cuda_runtime(device: str, compute_type: str):
    """Fail early with an actionable message when CUDA int8 is unavailable."""
    if not _needs_cuda(device):
        return
    folders = _prepare_cuda_dlls(device)
    try:
        import ctranslate2 as ct2
    except ImportError as exc:  # pragma: no cover - faster-whisper dependency
        raise RuntimeError('CTranslate2 is required for faster-whisper CUDA execution.') from exc
    count = ct2.get_cuda_device_count()
    if count < 1:
        if device == 'auto':
            log.info('No CUDA device visible; CTranslate2 will fall back to CPU.')
            return
        raise RuntimeError(
            'faster-whisper was configured for CUDA but CTranslate2 sees no CUDA device. '
            'Check the NVIDIA driver and CUDA/cuDNN runtime, or use --asr-device cpu.')
    supported = set(ct2.get_supported_compute_types('cuda') or [])
    if compute_type not in supported:
        message = (f'CTranslate2 does not support compute_type={compute_type!r} on CUDA. '
                   f'Supported: {sorted(supported)}')
        if device == 'auto':
            log.warning(message)
            return
        raise RuntimeError(message)
    log.info('CTranslate2 sees %d CUDA device(s); compute_type=%s is supported.',
             count, compute_type)
    # A shim/stub ctranslate2 (used by deterministic tests) has no package
    # location; only enforce the DLL check against a real installation.
    _verify_cublas_runtime(device, folders, strict=bool(getattr(ct2, '__file__', None)))


class AsyncStreamingASR:
    """Non-blocking capture -> sliding windows -> background STT -> transcripts."""

    def __init__(self, transcribe_fn: Callable[[bytes], object],
                 sample_rate: int = SAMPLE_RATE, window_seconds: float = 4.0,
                 overlap_seconds: float = 1.0, min_tail_seconds: float = 1.0,
                 max_pending_chunks: int = 2, console_output: bool = True,
                 dedupe_seconds: float = 2.0):
        self._transcribe_fn = transcribe_fn
        self._sliding = SlidingAudioBuffer(sample_rate, window_seconds,
                                           overlap_seconds, min_tail_seconds)
        self._chunks: queue.Queue[bytes] = queue.Queue(maxsize=max(1, max_pending_chunks))
        self._transcripts: queue.Queue[str] = queue.Queue()
        self._stop = threading.Event()
        self._reader_done = threading.Event()
        self._lock = threading.Lock()
        self._capture = None
        self._reader_thread: Optional[threading.Thread] = None
        self._worker_thread: Optional[threading.Thread] = None
        self.console_output = console_output
        self.dedupe_seconds = dedupe_seconds
        self.dropped_chunks = 0
        self._last_norm = ''
        self._last_time = 0.0

    def _enqueue_chunk(self, chunk: bytes):
        if not chunk:
            return
        try:
            self._chunks.put_nowait(chunk)
        except queue.Full:
            try:
                self._chunks.get_nowait()
            except queue.Empty:
                pass
            try:
                self._chunks.put_nowait(chunk)
            except queue.Full:
                pass
            self.dropped_chunks += 1
            log.warning('ASR backlog: dropped an older chunk to stay real-time.')

    def feed(self, audio: bytes):
        """Called by the audio-reader thread; returns immediately."""
        if not audio or self._stop.is_set():
            return
        with self._lock:
            chunks = self._sliding.feed(audio)
        for chunk in chunks:
            self._enqueue_chunk(chunk)

    def flush_tail(self):
        with self._lock:
            tail = self._sliding.flush_tail()
        if tail:
            self._enqueue_chunk(tail)

    def buffer_size(self) -> int:
        with self._lock:
            return len(self._sliding)

    def next_transcript(self, block: bool = False, timeout: Optional[float] = None) -> Optional[str]:
        try:
            return self._transcripts.get(block=block, timeout=timeout)
        except queue.Empty:
            return None

    def _is_duplicate(self, text: str) -> bool:
        norm = _fold_text(' '.join(text.split()))
        now = time.time()
        if (self._last_norm and now - self._last_time < self.dedupe_seconds and
                (norm == self._last_norm or norm in self._last_norm or
                 self._last_norm in norm)):
            return True
        self._last_norm, self._last_time = norm, now
        return False

    def _reader_loop(self):
        try:
            for block in self._capture.blocks():
                if self._stop.is_set():
                    break
                self.feed(block)
        except Exception as exc:
            log.exception('Audio reader failed: %s', exc)
        finally:
            if not self._stop.is_set():
                self.flush_tail()
            self._reader_done.set()

    def _worker_loop(self):
        while True:
            # Once capture ends or stop() is called, drain pending chunks and exit.
            # Without the reader-completion signal the worker would wait forever
            # for audio that a finite/file capture will never produce.
            if self._chunks.empty() and (self._stop.is_set() or self._reader_done.is_set()):
                break
            try:
                chunk = self._chunks.get(timeout=0.2)
            except queue.Empty:
                continue
            try:
                result = self._transcribe_fn(chunk)
                if isinstance(result, tuple):
                    text = result[0] if result else None
                    lang = result[1] if len(result) > 1 else None
                else:
                    text, lang = result, None
            except Exception as exc:
                log.exception('Background transcription failed: %s', exc)
                continue
            if not text or self._is_duplicate(text):
                continue
            if self.console_output:
                print(f'[ASR {_speech_mix_label(text, lang)}] {text}', flush=True)
            self._transcripts.put(Transcript(text, lang))

    def _stream_exhausted(self) -> bool:
        reader_done = self._reader_thread is None or not self._reader_thread.is_alive()
        worker_done = self._worker_thread is None or not self._worker_thread.is_alive()
        return (reader_done and worker_done and self._chunks.empty() and
                self._transcripts.empty())

    def stream(self, capture) -> Iterator[str]:
        """Start reader + worker threads and yield live transcripts."""
        self._capture = capture
        self._stop.clear()
        self._reader_done.clear()
        self._reader_thread = threading.Thread(target=self._reader_loop,
                                              name='LPGhanaAudioReader', daemon=True)
        self._worker_thread = threading.Thread(target=self._worker_loop,
                                              name='LPGhanaWhisperWorker', daemon=True)
        self._reader_thread.start()
        self._worker_thread.start()
        try:
            while not self._stop.is_set():
                text = self.next_transcript(block=True, timeout=0.2)
                if text:
                    yield text
                    continue
                if self._stream_exhausted():
                    break
        finally:
            self.stop()

    def stop(self):
        if self._stop.is_set():
            return
        self.flush_tail()
        self._stop.set()
        if self._capture is not None and hasattr(self._capture, 'stop'):
            try:
                self._capture.stop()
            except Exception as exc:  # pragma: no cover - defensive
                log.debug('Capture stop reported: %s', exc)
        for thread, timeout in ((self._reader_thread, 1.0),
                                (self._worker_thread, 5.0)):
            if thread and thread.is_alive():
                thread.join(timeout=timeout)
                if thread.is_alive():
                    log.warning('%s did not stop within %gs; leaving daemon alive.',
                                thread.name, timeout)

    def close(self):
        self.stop()


class WhisperSTT(STTBackend):
    """GPU-accelerated real-time transcription with faster-whisper (CUDA int8)."""

    def __init__(self, model_size: str = 'large-v3', device: str = DEFAULT_ASR_DEVICE,
                 compute_type: str = DEFAULT_COMPUTE_TYPE, device_index: int = 0,
                 sample_rate: int = SAMPLE_RATE, window_seconds: float = 4.0,
                 overlap_seconds: float = 1.0, language: Optional[str] = None,
                 no_vad: bool = False, beam_size: int = asr_decode.BEAM_SIZE,
                 initial_prompt: str = "", console_output: bool = True,
                 max_pending_chunks: int = 2, akan_whisper: bool = True,
                 english_only: bool = False,
                 accent: Optional[str] = None):
        # On Windows, register CUDA 12 DLL folders *before* CTranslate2 is
        # imported; it resolves cublas64_12.dll lazily when encoding audio.
        _prepare_cuda_dlls(device)
        try:
            from faster_whisper import WhisperModel
        except ImportError as exc:
            raise RuntimeError('faster-whisper is required for --stt whisper. '
                               'Install it (see requirements.txt).') from exc
        _check_cuda_runtime(device, compute_type)
        self.model_size = model_size
        self.device = device
        self.compute_type = compute_type
        self.device_index = device_index
        self.language = 'en' if english_only else language
        self.english_only = bool(english_only)
        self.accent = self._resolve_accent(accent)
        self.vad_filter = not no_vad
        self.beam_size = beam_size
        # Explicit prompt > explicit env hotwords > accent profile. All are
        # soft hotwords only; initial_prompt stays disabled in asr_decode.
        self.hotwords = (str(initial_prompt or "").strip()
                         or asr_decode.HOTWORDS
                         or asr_decode.accent_hotwords(self.accent))
        self.sample_rate = sample_rate
        self.window_seconds = window_seconds
        self.overlap_seconds = overlap_seconds
        self.console_output = console_output
        self.max_pending_chunks = max_pending_chunks
        # CTranslate2/faster-whisper is not safe for overlapping native decode
        # calls. Only one worker normally exists, but this lock also protects
        # a stale worker that has not fully stopped during a listener swap.
        self._transcribe_lock = threading.Lock()
        self._runner: Optional[AsyncStreamingASR] = None
        # Optional Akan specialist: created but NOT loaded here.  Model weights
        # stay on disk until a non-English chunk actually needs them.
        self.akan = None
        # An English-only listener must never hand its audio to the Akan
        # model: that adapter replaced English transcripts with Twi text.
        self.akan_whisper_enabled = bool(akan_whisper) and not self.english_only
        if self.akan_whisper_enabled:
            try:
                from akan_whisper import AkanWhisper
                if AkanWhisper.cached():
                    self.akan = AkanWhisper(device='cuda')
                    log.info('Akan Whisper adapter ready (lazy, CUDA) - will '
                             're-check non-English chunks with the local '
                             'CT2 Akan model on the GPU.')
                else:
                    log.info('Akan Whisper model not fully cached; using primary ASR only.')
            except Exception as exc:  # pragma: no cover - optional dependency
                log.info('Akan Whisper adapter unavailable: %s', exc)
        self._compat_sliding = SlidingAudioBuffer(sample_rate, window_seconds,
                                                  overlap_seconds)
        self._compat_chunks: list[bytes] = []
        log.info('Loading Whisper "%s" on %s:%s (compute_type=%s, beam_size=%s, VAD=%s) ...',
                 model_size, device, device_index, compute_type, beam_size, self.vad_filter)
        try:
            # num_workers=1 keeps a 4 GB VRAM GPU usable; beam settings come
            # from asr_decode (anti-hallucination profile).
            # All shipped models are already cached; never let a flaky HF hub
            # (502/proxy errors) block startup. Opt in with
            # LP_GHANA_ASR_ALLOW_DOWNLOAD=1 if a new model is wanted.
            allow_download = os.environ.get(
                'LP_GHANA_ASR_ALLOW_DOWNLOAD', '').strip().lower() in (
                    '1', 'true', 'yes', 'on')
            self.model = WhisperModel(
                model_size, device=device, device_index=device_index,
                compute_type=compute_type, cpu_threads=2, num_workers=1,
                local_files_only=not allow_download)
        except Exception as exc:
            raise RuntimeError(
                f'Could not load Whisper model {model_size!r} on {device} with '
                f'compute_type={compute_type}. For CUDA, verify the NVIDIA driver '
                'and CUDA/cuDNN runtime. Models are loaded offline only; set '
                'LP_GHANA_ASR_ALLOW_DOWNLOAD=1 to fetch a missing model. On a '
                '4 GB GPU try --model small.') from exc
        if self.hotwords:
            log.info('Soft vocabulary hint enabled (%d chars, accent=%s, '
                     'hotwords only - no initial_prompt).',
                     len(self.hotwords), self.accent or 'neutral')
        else:
            log.info('No vocabulary hint (accent=%s): initial_prompt disabled '
                     'to avoid scripture hallucinations.',
                     self.accent or 'neutral')

    def _resolve_accent(self, accent: Optional[str]) -> str:
        """Select the English accent profile; Akan paths stay neutral."""
        requested = str(accent or os.environ.get(
            'LP_GHANA_ENGLISH_ACCENT', 'ghanaian')).strip().casefold()
        language = str(self.language or '').strip().casefold()
        english_path = (self.english_only or
                        language in ('en', 'eng', 'english'))
        if not english_path:
            return ''
        if requested in ('neutral', 'off', 'none', 'us', 'uk',
                         'american', 'british'):
            return 'neutral'
        return 'ghanaian'

    def transcribe_options(self) -> dict:
        """Options passed to every real-time Whisper decode."""
        return asr_decode.decode_options(
            language=self.language, beam_size=self.beam_size,
            vad_filter=self.vad_filter, hotwords=self.hotwords,
            accent=self.accent)

    def transcribe_segment_with_info(self, audio: bytes) -> Tuple[Optional[str], Optional[str]]:
        """Transcribe one int16 PCM window and return (text, Whisper language guess)."""
        import numpy as np
        if hasattr(audio, 'dtype'):
            samples = np.asarray(audio, dtype=np.float32)
        else:
            samples = np.frombuffer(audio, dtype='<i2').astype(np.float32) / 32768.0
        try:
            with self._transcribe_lock:
                segments, info = self.model.transcribe(
                    samples, **self.transcribe_options())
                text = asr_decode.clean_transcript(segments)
                lang = getattr(info, 'language', None)
        except RuntimeError as exc:
            message = str(exc).lower()
            if any(name in message for name in ('cublas', 'cudnn', 'cudart', 'nvcuda')):
                raise RuntimeError(f'{exc}\n{CUBLAS_INSTALL_HINT}') from exc
            raise

        if self.english_only:
            return self._english_only_result(text, lang)

        # Standalone/mixed mode only: if the primary recogniser heard anything
        # other than English, verify the same audio with the Akan Whisper
        # fine-tune.  Only replace the transcript when that model's output
        # actually looks like Akan, so an unrelated language (or silence
        # hallucination) cannot hijack the project.  The adapter is lazy: no
        # extra load for English speech.
        if self.akan is not None and self._needs_akan_check(text, lang):
            try:
                result = self.akan.transcribe(samples)
                if result and self.akan.is_akan(result[0]):
                    log.info('Akan Whisper accepted chunk (primary lang=%s): %s',
                             lang, result[0][:90])
                    text, lang = result[0], 'ak'
            except Exception as exc:  # pragma: no cover - defensive
                log.debug('Akan re-check skipped: %s', exc)
        return (text or None, lang)

    @staticmethod
    def _english_only_result(text: Optional[str],
                             lang: Optional[str]) -> Tuple[Optional[str], str]:
        """The English listener emits English text and an ``en`` tag only.

        Twi speech picked up by this listener is dropped, not translated into
        invented English and not handed to the Akan model. The dedicated Akan
        listener is the one that handles it.
        """
        if asr_decode.looks_like_akan(text):
            log.debug('English listener dropped Akan chunk: %s',
                      str(text or '')[:80])
            return None, 'en'
        return (text or None), 'en'

    @staticmethod
    def _needs_akan_check(text: str, lang: Optional[str]) -> bool:
        """True when a chunk should be re-transcribed with Akan Whisper."""
        folded_lang = str(lang or '').strip().casefold()
        if folded_lang and folded_lang not in ('en', 'eng', 'english'):
            return True
        # Whisper sometimes labels Twi as English; visible Twi orthography is
        # a strong enough hint to justify the extra pass.
        return any(mark in str(text or '') for mark in ('ɛ', 'Ɛ', 'ɔ', 'Ɔ', 'ŋ', 'Ŋ'))

    def transcribe_segment(self, audio: bytes) -> Optional[str]:
        return self.transcribe_segment_with_info(audio)[0]

    def feed(self, audio: bytes):
        """Synchronous compatibility API; ``stream()`` uses the async runner."""
        self._compat_chunks.extend(self._compat_sliding.feed(audio))

    def flush_if_due(self) -> Optional[str]:
        """Synchronous compatibility API for callers not using ``stream()``."""
        if self._runner is not None:
            return self._runner.next_transcript(block=False)
        if self._compat_chunks:
            return self.transcribe_segment(self._compat_chunks.pop(0))
        tail = self._compat_sliding.flush_tail()
        if tail:
            return self.transcribe_segment(tail)
        return None

    def stream(self, capture) -> Iterator[str]:
        self._runner = AsyncStreamingASR(
            self.transcribe_segment_with_info,
            sample_rate=self.sample_rate,
            window_seconds=self.window_seconds,
            overlap_seconds=self.overlap_seconds,
            max_pending_chunks=self.max_pending_chunks,
            console_output=self.console_output)
        log.info('Real-time ASR: %.1fs windows / %.1fs overlap, %d Hz mono int16; '
                 'inference runs in a background worker.', self.window_seconds,
                 self.overlap_seconds, self.sample_rate)
        yield from self._runner.stream(capture)

    def stop(self):
        if self._runner is not None:
            self._runner.stop()

    def close(self):
        self.stop()
        if self.akan is not None:
            try:
                self.akan.close()
            except Exception:
                pass


class WebSocketSTT(STTBackend):
    """Receive transcripts from a streaming WebSocket STT endpoint."""

    def __init__(self, ws_url: str, audio_capture: Optional[MicrophoneCapture] = None):
        self.ws_url = ws_url
        self.capture = audio_capture

    def stream(self) -> Iterator[str]:
        try:
            import websocket  # websocket-client (lazy)
        except ImportError as exc:
            raise RuntimeError('websocket-client is required for --stt websocket.') from exc
        # Many STT services accept a JSON frame {"type":"transcript","text": "..."}
        # and/or accept raw audio upload. Here we consume transcript frames.
        ws = websocket.create_connection(self.ws_url)
        log.info('Connected to STT WebSocket %s', self.ws_url)
        try:
            while True:
                msg = ws.recv()
                if not msg:
                    continue
                try:
                    payload = json.loads(msg)
                except json.JSONDecodeError:
                    payload = {'text': msg}
                text = payload.get('text') or payload.get('transcript') or ''
                if text:
                    yield text
        finally:
            ws.close()


class MockSTT(STTBackend):
    """Feed predefined phrases (for --self-test / offline development)."""

    def __init__(self, phrases: list[str]):
        self.phrases = phrases

    def stream(self) -> Iterator[str]:
        for phrase in self.phrases:
            log.info('[mock STT] %s', phrase)
            yield phrase
            time.sleep(0.2)


# ---------------------------------------------------------------------------
# LP Ghana Remote API client
# ---------------------------------------------------------------------------
class LPGhanaRemote:
    """Talks to the LP Ghana HTTP Remote API (/api/v2/)."""

    def __init__(self, host: str = 'http://localhost:4316', timeout: float = 5.0,
                 token: Optional[str] = None, dry_run: bool = False):
        # ``requests`` is imported lazily inside ``_requests()`` so that dry-run
        # / offline usage (e.g. --self-test) never requires the dependency.
        self.base = host.rstrip('/')
        self.timeout = timeout
        self.token = token or os.environ.get('LP_GHANA_API_TOKEN')
        self.dry_run = dry_run
        self.requests = None

    def _requests(self):
        """Lazily import ``requests``; only invoked when a real network call is made."""
        if self.requests is None:
            try:
                import requests
            except ImportError as exc:
                raise RuntimeError(
                    'The "requests" package is required to talk to the LP Ghana '
                    'Remote API. Install it (see requirements.txt) or run with '
                    '--dry-run.') from exc
            self.requests = requests
        return self.requests

    def _headers(self) -> dict:
        headers = {'Content-Type': 'application/json'}
        if self.token:
            # LP Ghana's @login_required compares this header to the raw
            # authentication token (not a "Bearer <token>" scheme).
            headers['Authorization'] = self.token
        return headers

    def search_bible(self, text: str):
        """GET /api/v2/plugins/bibles/search?text=... -> list of results."""
        url = f'{self.base}/api/v2/plugins/bibles/search'
        if self.dry_run:
            log.info('[dry-run] GET %s?text=%s', url, text)
            return [{'id': 0, 'text': text}]
        requests = self._requests()
        resp = requests.get(url, params={'text': text}, headers=self._headers(), timeout=self.timeout)
        resp.raise_for_status()
        return resp.json()

    def add_to_service(self, item_id) -> bool:
        """POST /api/v2/plugins/bibles/add -> operator preview card."""
        url = f'{self.base}/api/v2/plugins/bibles/add'
        payload = {'id': item_id}
        if self.dry_run:
            log.info('[dry-run] POST %s %s', url, payload)
            return True
        requests = self._requests()
        resp = requests.post(url, json=payload, headers=self._headers(), timeout=self.timeout)
        return resp.ok

    def go_live(self, item_id) -> bool:
        """POST /api/v2/plugins/bibles/live -> send to projector."""
        url = f'{self.base}/api/v2/plugins/bibles/live'
        payload = {'id': item_id}
        if self.dry_run:
            log.info('[dry-run] POST %s %s', url, payload)
            return True
        requests = self._requests()
        resp = requests.post(url, json=payload, headers=self._headers(), timeout=self.timeout)
        return resp.ok

    def display_reference(self, ref: dict) -> bool:
        """Send a detected reference straight to the LP Ghana Live display.

        Uses ``/api/v2/controller/display-bible``, which calls the same in-app
        ``project_reference`` used by the embedded listener. A *structured*
        reference dict (not a plain English string) is required so the projector
        can translate the book name into the target Akan Bible's own stored name
        when the app's "Book name language" setting is ``Bible``.
        """
        url = f'{self.base}/api/v2/controller/display-bible'
        payload = {
            'reference': {
                'book': ref['english_book'],
                'chapter': ref['chapter'],
                'verse': ref['verse'],
                'end_verse': ref.get('end_verse'),
            },
            'language': ref.get('language', 'en'),
            'dual': False,
        }
        if self.dry_run:
            log.info('[dry-run] POST %s %s', url, payload)
            return True
        requests = self._requests()
        resp = requests.post(url, json=payload, headers=self._headers(), timeout=self.timeout)
        if resp.status_code not in (200, 204):
            log.warning('display-bible returned HTTP %s: %s', resp.status_code, resp.text[:200])
            return False
        return True

    def project_reference(self, search_text: str, action: str = 'preview') -> bool:
        """High-level: search, then add (preview) and/or live."""
        results = self.search_bible(search_text)
        if not results:
            log.warning('No Bible results for "%s"', search_text)
            return False
        item = results[0]
        item_id = item.get('id', 0) if isinstance(item, dict) else 0
        ok = self.add_to_service(item_id)
        if action == 'live' and ok:
            ok = self.go_live(item_id)
        log.info('Projected "%s" -> %s (item id %s)', search_text, action, item_id)
        return ok


# ---------------------------------------------------------------------------
# Orchestrator
# ---------------------------------------------------------------------------
class Listener:
    def __init__(self, akan_module, stt: STTBackend, remote: LPGhanaRemote,
                 dialect: str = 'asante_twi', action: str = 'preview',
                 debounce_seconds: float = 8.0, capture: Optional[MicrophoneCapture] = None):
        self.extractor = VerseExtractor(akan_module, dialect)
        self.stt = stt
        self.remote = remote
        self.action = action
        self.debounce = debounce_seconds
        self.capture = capture
        self._last_ref: tuple = ()
        self._last_time = 0.0
        self._streamer = None

    def _make_streamer(self):
        """Continuous rolling-stream parser shared with the Studio pipeline."""
        project_root = str(paths.bundled_dir())
        if project_root not in sys.path:
            sys.path.insert(0, project_root)
        from lp_ghana_unified import LivePassageStreamer, UnifiedConfig

        config = UnifiedConfig(
            backend='mock', dialect=self.extractor.dialect,
            host=getattr(self.remote, 'base', 'http://localhost:4316'),
            dry_run=bool(getattr(self.remote, 'dry_run', False)),
            cooldown=max(0.0, float(self.debounce or 0.0)))

        def status(event):
            message = f'[{event.stage}] {event.text}'
            if event.stage == 'ERROR':
                log.warning(message)
            else:
                log.debug(message)

        def project(match, intent=None, passage_text=None):
            ref = {
                'book_reference_id': match.book_reference_id,
                'english_book': match.book,
                'chapter': match.chapter,
                'verse': match.verse,
                'end_verse': getattr(match, 'end_verse', None),
                'raw': getattr(match, 'raw_text', ''),
                'search_text': match.search_text,
                'language': getattr(match, 'language', 'en'),
                'matched_language': getattr(match, 'matched_language', ''),
                'dual': bool(getattr(match, 'dual', False)),
                'verse_inferred': bool(getattr(match, 'verse_inferred', False)),
                'text': passage_text or '',
            }
            log.info('Detected reference: %s  (book_ref_id=%s)',
                     ref['search_text'], ref['book_reference_id'])
            try:
                if self.action == 'live':
                    ok = self.remote.display_reference(ref)
                else:
                    ok = self.remote.project_reference(ref['search_text'], self.action)
            except Exception as exc:
                log.error('Could not project "%s" to LP Ghana (is the Remote API '
                          'running on %s?): %s', ref['search_text'],
                          getattr(self.remote, 'base', 'the configured host'), exc)
                ok = False
            if not ok:
                log.warning('Remote projection reported failure for "%s" '
                            '(check LP Ghana Remote API).', ref['search_text'])
            return {'ok': bool(ok), 'reference': ref['search_text'],
                    'passage_text': ref['text']}

        self._streamer = LivePassageStreamer(config, status, project)
        return self._streamer

    def _maybe_project(self, text: str):
        """Feed one ASR segment into the continuous parser/streamer."""
        streamer = self._streamer or self._make_streamer()
        try:
            return streamer.process_transcript_chunk(text)
        except Exception as exc:
            log.error('Verse dispatch error for %r: %s', text, exc)
            return None

    def run(self):
        log.info('LP Ghana listener started (action=%s, dialect=%s).', self.action, self.extractor.dialect)
        try:
            if self.capture:
                with self.capture:
                    for transcript in self.stt.stream(self.capture):
                        log.info('Transcript: %s', transcript)
                        self._maybe_project(transcript)
            else:
                for transcript in self.stt.stream():
                    log.info('Transcript: %s', transcript)
                    self._maybe_project(transcript)
            if self._streamer is not None:
                self._streamer.flush_pending()
        finally:
            if self._streamer is not None:
                self._streamer.close()
            close = getattr(self.stt, 'close', None)
            if close:
                try:
                    close()
                except Exception as exc:  # pragma: no cover - defensive shutdown
                    log.warning('Error while stopping STT backend: %s', exc)


# ---------------------------------------------------------------------------
# Self-test (no audio, no network)
# ---------------------------------------------------------------------------
SELF_TEST_PHRASES = [
    'Yɛnkan Yohane ti 3 nkyekyɛm 16',
    'Brothers and sisters, turn with me to John 3:16',
    'Yohane 3:16',
    'Let us read Romans chapter 8 verse 28',
    'The preacher said Matthew 5:3 is the start of the beatitudes',
    'Genesiso 1:1 tells us about creation',
    'Please open Psalms 23:1',
    'This sentence has no reference at all.',
]


def self_test(akan_module, dialect: str):
    extractor = VerseExtractor(akan_module, dialect)
    print('=== LP Ghana Listener self-test: verse extraction ===')
    passed = 0
    for phrase in SELF_TEST_PHRASES:
        ref = extractor.extract(phrase)
        status = 'OK ' if ref else '---'
        detail = (f"{ref['search_text']} (book_ref_id={ref['book_reference_id']}, "
                  f"language={ref['language']})") if ref else 'no reference'
        print(f'  [{status}] {phrase!r:55} -> {detail}')
        if ref:
            passed += 1
    print(f'\nDetected {passed}/{len(SELF_TEST_PHRASES)} phrases with a scripture reference.')

    # Exercise the real-time queue / sliding-buffer / background-worker pipeline
    # with a fake microphone and a fake decoder: no GPU, model or audio device.
    print('\n=== Real-time streaming pipeline dry-run (no microphone/GPU) ===')
    stream_phrases = [
        'Please read John 3:16',
        'Yohane ti 3 nkyekyɛm 16',
        'Brothers and sisters, turn to Romans chapter 8 verse 28',
        'Mmebusɛm ne Dwom Mu Dwom',
    ]
    state = {'index': 0}

    class FakeCapture:
        def __init__(self):
            self.stopped = False

        def blocks(self):
            block = b'\x00\x00' * (SAMPLE_RATE // 10)  # 0.1 s of int16 PCM
            for _ in range(6):
                yield block

        def stop(self):
            self.stopped = True

    def fake_transcribe(_audio):
        phrase = stream_phrases[state['index'] % len(stream_phrases)]
        state['index'] += 1
        return phrase, 'en'

    runner = AsyncStreamingASR(fake_transcribe, sample_rate=SAMPLE_RATE,
                               window_seconds=0.3, overlap_seconds=0.1,
                               min_tail_seconds=0.1, console_output=True)
    streamed = list(runner.stream(FakeCapture()))
    print(f'  Streamed {len(streamed)} transcript(s) through the background worker.')

    # Dry-run both remote paths end-to-end (no network).
    remote = LPGhanaRemote(dry_run=True)
    for action in ('preview', 'live'):
        print(f'\n=== Dry-run remote projection: action={action} (no network) ===')
        listener = Listener(akan_module, MockSTT(SELF_TEST_PHRASES), remote,
                            dialect=dialect, action=action)
        listener.run()
    print('\nSELF_TEST_PASSED')


# ---------------------------------------------------------------------------
# Microphone diagnostics
# ---------------------------------------------------------------------------
def test_mic(device=None, seconds: float = 5.0, sample_rate: int = 16000):
    """Capture a few seconds of microphone audio and print live levels.

    Helps diagnose "speech not detected". If the RMS level stays near 0 the mic
    is not capturing (wrong device / Windows mic permission). If it is high but
    Whisper still finds nothing, the VAD may be too aggressive -- re-run with
    --no-vad.
    """
    try:
        import sounddevice as sd
        import numpy as np
    except ImportError as exc:
        raise RuntimeError('sounddevice + numpy are required for --test-mic.') from exc
    block = int(sample_rate * 0.1)  # 100 ms
    try:
        stream = sd.RawInputStream(samplerate=sample_rate, blocksize=block,
                                   dtype='int16', channels=1, device=device)
    except Exception as exc:
        raise RuntimeError(f'Could not open input device {device!r}: {exc}') from exc
    stream.start()
    print(f'Capturing {seconds:g}s of audio from device {device!r} @ {sample_rate} Hz ...')
    print('Speak now. The level bar should rise above ~0.01 when you talk.')
    peak_rms = 0.0
    try:
        for _ in range(int(seconds * 10)):
            data, _overflow = stream.read(block)
            samples = np.frombuffer(data, dtype=np.int16).astype(np.float32) / 32768.0
            rms = float(np.sqrt(np.mean(samples ** 2)))
            peak_rms = max(peak_rms, rms)
            bar = '#' * int(min(rms * 200, 50))
            print(f'  rms={rms:.4f} {bar}', end='\r', flush=True)
    finally:
        stream.stop()
        stream.close()
    print(f'\nDone. Peak RMS seen: {peak_rms:.4f}')
    if peak_rms < 0.005:
        print('  >>> Mic appears silent. Check Windows microphone privacy settings and the default input device.')
    else:
        print('  >>> Mic is capturing. If Whisper still misses speech, re-run with --no-vad.')


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description='LP Ghana Live AI Audio Listener')
    p.add_argument('--self-test', action='store_true', help='Run offline detection test (no audio/network).')
    p.add_argument('--stt', choices=['whisper', 'websocket', 'mock'], default='mock',
                   help='Speech-to-text backend (default: mock).')
    p.add_argument('--model', default='large-v3',
                   help='Whisper model size for --stt whisper; use medium/small if 4GB VRAM is tight.')
    p.add_argument('--asr-device', choices=['cuda', 'cpu', 'auto'], default=DEFAULT_ASR_DEVICE,
                   help='faster-whisper/CTranslate2 execution device (default: cuda).')
    p.add_argument('--compute-type', default=DEFAULT_COMPUTE_TYPE,
                   help='CTranslate2 quantization (default: int8 for 4GB VRAM).')
    p.add_argument('--gpu-index', type=int, default=0, help='CUDA device index (default: 0).')
    p.add_argument('--beam-size', type=int, default=1,
                   help='Whisper beam size; 1 keeps VRAM/latency low on Quadro T2000.')
    p.add_argument('--window-seconds', type=float, default=4.0,
                   help='Sliding transcription window in seconds (default: 4).')
    p.add_argument('--overlap-seconds', type=float, default=1.0,
                   help='Overlap between consecutive windows in seconds (default: 1).')
    p.add_argument('--language', default=None,
                   help='Force a Whisper language code; omit for English/Akan auto-detection.')
    p.add_argument('--accent', default=os.environ.get(
        'LP_GHANA_ENGLISH_ACCENT', 'ghanaian'),
        help='English accent profile: ghanaian (default) or neutral. '
             'Ghanaian applies a short soft vocabulary bias only.')
    p.add_argument('--no-console-asr', action='store_true',
                   help='Suppress live [ASR ...] terminal lines (projection still works).')
    p.add_argument('--max-pending-chunks', type=int, default=2,
                   help='Max queued audio windows before old ones are dropped to stay live '
                        '(default: 2; raise if the GPU lags, lower for lower latency).')
    p.add_argument('--ws-url', default='ws://localhost:9000', help='WebSocket STT endpoint for --stt websocket.')
    p.add_argument('--action', choices=['preview', 'live'], default='preview',
                   help='"preview" adds a card to the operator display; "live" also sends to projector.')
    p.add_argument('--host', default='http://localhost:4316', help='LP Ghana Remote API base URL.')
    p.add_argument('--token', default=None,
                   help='Raw Remote API token sent in Authorization (or env LP_GHANA_API_TOKEN).')
    p.add_argument('--dialect', default='asante_twi', choices=['asante_twi', 'akuapem_twi', 'fante'])
    p.add_argument('--akan-module', default=None, help='Path to akan_books.py (auto-detected if omitted).')
    p.add_argument('--dry-run', action='store_true', help='Log API calls instead of sending them.')
    p.add_argument('--debounce', type=float, default=8.0, help='Seconds to suppress repeat triggers.')
    p.add_argument('--device', type=int, default=None,
                   help='Audio INPUT device index for the microphone (see --list-devices).')
    p.add_argument('--list-devices', action='store_true', help='List audio input devices and exit.')
    p.add_argument('--no-vad', action='store_true',
                   help='Disable voice-activity detection (transcribe all captured audio).')
    p.add_argument('--test-mic', action='store_true',
                   help='Capture ~5s of mic audio and print levels to diagnose input.')
    return p


def main(argv=None):
    args = build_arg_parser().parse_args(argv)
    if args.overlap_seconds >= args.window_seconds:
        raise SystemExit('--overlap-seconds must be less than --window-seconds.')
    if args.beam_size < 1:
        raise SystemExit('--beam-size must be at least 1.')
    if args.max_pending_chunks < 1:
        raise SystemExit('--max-pending-chunks must be at least 1.')
    akan = _load_akan_module(args.akan_module)

    if args.list_devices:
        try:
            import sounddevice as sd
        except ImportError:
            print('sounddevice is not installed. Run: pip install sounddevice')
            return
        print(sd.query_devices())
        return

    if args.test_mic:
        test_mic(device=args.device, sample_rate=SAMPLE_RATE)
        return

    if args.self_test:
        self_test(akan, args.dialect)
        return

    # Build STT backend.
    if args.stt == 'whisper':
        stt = WhisperSTT(
            model_size=args.model,
            device=args.asr_device,
            compute_type=args.compute_type,
            device_index=args.gpu_index,
            language=args.language,
            no_vad=args.no_vad,
            beam_size=args.beam_size,
            window_seconds=args.window_seconds,
            overlap_seconds=args.overlap_seconds,
            max_pending_chunks=args.max_pending_chunks,
            console_output=not args.no_console_asr,
            accent=args.accent)
        capture = MicrophoneCapture(sample_rate=SAMPLE_RATE, block_seconds=0.1,
                                    device=args.device)
    elif args.stt == 'websocket':
        stt = WebSocketSTT(args.ws_url)
        capture = None
    else:  # mock
        stt = MockSTT(SELF_TEST_PHRASES)
        capture = None

    remote = LPGhanaRemote(host=args.host, token=args.token, dry_run=args.dry_run)
    listener = Listener(akan, stt, remote, dialect=args.dialect, action=args.action,
                        debounce_seconds=args.debounce, capture=capture)
    try:
        listener.run()
    except KeyboardInterrupt:
        log.info('Listener stopped by user.')
    finally:
        close = getattr(stt, 'close', None)
        if close:
            close()


if __name__ == '__main__':
    main()
