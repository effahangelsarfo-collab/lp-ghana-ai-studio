#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Offline Akan/Twi voice-to-verse bridge for LP Ghana.

Pipeline (all local, no network, no UI blocking):

    microphone (16 kHz mono float32)  --background threading.Thread-->
    FasterWhisperASR.transcribe_array()  --local CTranslate2 model-->
    AkanBibleBridge.match_transcript()  --Akan gate + rapidfuzz WRatio-->
    on_transcript(text) / on_match(result dict) callbacks

The module has no PySide6 dependency.  The LP Ghana Studio connects the two
callbacks to Qt signals so the GUI thread is never blocked; see the
``connect_bridge`` helper in ``lp_ghana_studio.py``.

Typical use::

    from akan_bible_bridge import AkanBibleBridge
    bridge = AkanBibleBridge()                 # loads XMLs, lazy-loads ASR
    bridge.on_transcript = lambda text: print('HEARD', text)
    bridge.on_match = lambda result: print('MATCH', result)
    bridge.start_microphone()                  # returns immediately
    ...
    bridge.stop_microphone()

Or process a numpy array directly::

    result = bridge.process_array(audio_float32)

``result`` is always a dict with keys: status ('exact' | 'closest' | 'none'),
verse_id ('Book.Chapter.Verse'), twi_text, english_text, score, transcript.
"""

from __future__ import annotations

import logging
import os
import queue
import re
import threading
import time
import unicodedata
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

import numpy as np

import asr_decode
import paths

log = logging.getLogger('LP Ghana Akan Bridge')


def _install_log_file() -> None:
    """Write bridge events to disk so pythonw launches are diagnosable."""
    if any(isinstance(h, logging.FileHandler) for h in log.handlers):
        return
    try:
        target = paths.log_path('akan_bridge.log')
        handler = logging.FileHandler(target, encoding='utf-8')
        handler.setLevel(logging.INFO)
        handler.setFormatter(logging.Formatter(
            '%(asctime)s %(levelname)s %(message)s'))
        log.addHandler(handler)
        if log.level == logging.NOTSET:
            log.setLevel(logging.INFO)
    except Exception:
        pass


_install_log_file()

# ---------------------------------------------------------------------------
# Paths / defaults
# ---------------------------------------------------------------------------
PROJECT_DIR = paths.bundled_dir()
_DEFAULT_CT2_MODEL = paths.bundled_path('models', 'akan-whisper-ct2')
if not _DEFAULT_CT2_MODEL.exists():
    # Legacy development location; frozen builds always use the bundled model.
    _DEFAULT_CT2_MODEL = Path(
        r'C:\Users\DELL\Desktop\LP Ghana AI\models\akan-whisper-ct2')
LOCAL_CT2_MODEL = Path(
    os.environ.get('LP_GHANA_AKAN_CT2_MODEL', str(_DEFAULT_CT2_MODEL)))
SAMPLE_RATE = 16000

# Akan ASR runs on the GPU.  CPU inference of this model was the source of the
# intermittent hard crash, so there is deliberately no automatic CPU fallback.
AKAN_DEVICE = os.environ.get('LP_GHANA_AKAN_DEVICE', 'cuda')
AKAN_COMPUTE_TYPE = os.environ.get(
    'LP_GHANA_AKAN_COMPUTE_TYPE', 'int8_float16')

# Scoring thresholds (WRatio 0-100).  A transcript at/above EXACT is reported
# as 'exact'; between CLOSEST and EXACT it is the best guess ('closest').
EXACT_THRESHOLD = float(os.environ.get('LP_GHANA_BRIDGE_EXACT', '88.0'))
CLOSEST_THRESHOLD = float(os.environ.get('LP_GHANA_BRIDGE_CLOSEST', '55.0'))

# Cheap Akan gate: orthography and common function/religious words.
AKAN_CHARS = ('ɛ', 'Ɛ', 'ɔ', 'Ɔ', 'ŋ', 'Ŋ')
AKAN_MARKERS = (
    'onyankopɔn', 'onyankopon', 'yohane', 'mfitiaseɛ', 'mfitiase',
    'nkyekyem', 'nkyekɛm', 'sɛ', 'na ', ' wɔ ', 'ɔsoro', 'asase',
    'twerɛ', 'twere', 'kronkron', 'asomafo', 'mmebusɛm', 'nwom',
    'yesu', 'kristo', 'nyansa', 'akwan', 'ɛno', 'ɔno',
)
MIN_TRANSCRIPT_CHARS = 8

# OSIS book code -> canonical English name used for the normalised reference.
# Only the codes that actually appear in the Twi/KJV OSIS files matter.
OSIS_BOOKS: Dict[str, str] = {
    'Gen': 'Genesis', 'Exod': 'Exodus', 'Exo': 'Exodus', 'Lev': 'Leviticus',
    'Num': 'Numbers', 'Deut': 'Deuteronomy', 'Josh': 'Joshua',
    'Judg': 'Judges', 'Ruth': 'Ruth', '1Sam': '1 Samuel', '2Sam': '2 Samuel',
    '1Kgs': '1 Kings', '2Kgs': '2 Kings', '1Chr': '1 Chronicles',
    '2Chr': '2 Chronicles', 'Ezra': 'Ezra', 'Neh': 'Nehemiah',
    'Esth': 'Esther', 'Job': 'Job', 'Ps': 'Psalms', 'Prov': 'Proverbs',
    'Eccl': 'Ecclesiastes', 'Song': 'Song of Solomon', 'Isa': 'Isaiah',
    'Jer': 'Jeremiah', 'Lam': 'Lamentations', 'Ezek': 'Ezekiel',
    'Dan': 'Daniel', 'Hos': 'Hosea', 'Joel': 'Joel', 'Amos': 'Amos',
    'Obad': 'Obadiah', 'Jonah': 'Jonah', 'Mic': 'Micah', 'Nah': 'Nahum',
    'Hab': 'Habakkuk', 'Zeph': 'Zephaniah', 'Hag': 'Haggai',
    'Zech': 'Zechariah', 'Mal': 'Malachi', 'Matt': 'Matthew',
    'Mark': 'Mark', 'Luke': 'Luke', 'John': 'John', 'Acts': 'Acts',
    'Rom': 'Romans', '1Cor': '1 Corinthians', '2Cor': '2 Corinthians',
    'Gal': 'Galatians', 'Eph': 'Ephesians', 'Phil': 'Philippians',
    'Col': 'Colossians', '1Thess': '1 Thessalonians',
    '2Thess': '2 Thessalonians', '1Tim': '1 Timothy', '2Tim': '2 Timothy',
    'Titus': 'Titus', 'Philem': 'Philemon', 'Heb': 'Hebrews',
    'Jas': 'James', '1Pet': '1 Peter', '2Pet': '2 Peter',
    '1John': '1 John', '2John': '2 John', '3John': '3 John',
    'Jude': 'Jude', 'Rev': 'Revelation',
}
# Zefania bnumber (1..66) -> canonical English name.
BNUMBER_BOOKS: Dict[int, str] = {
    1: 'Genesis', 2: 'Exodus', 3: 'Leviticus', 4: 'Numbers',
    5: 'Deuteronomy', 6: 'Joshua', 7: 'Judges', 8: 'Ruth',
    9: '1 Samuel', 10: '2 Samuel', 11: '1 Kings', 12: '2 Kings',
    13: '1 Chronicles', 14: '2 Chronicles', 15: 'Ezra', 16: 'Nehemiah',
    17: 'Esther', 18: 'Job', 19: 'Psalms', 20: 'Proverbs',
    21: 'Ecclesiastes', 22: 'Song of Solomon', 23: 'Isaiah',
    24: 'Jeremiah', 25: 'Lamentations', 26: 'Ezekiel', 27: 'Daniel',
    28: 'Hosea', 29: 'Joel', 30: 'Amos', 31: 'Obadiah', 32: 'Jonah',
    33: 'Micah', 34: 'Nahum', 35: 'Habakkuk', 36: 'Zephaniah',
    37: 'Haggai', 38: 'Zechariah', 39: 'Malachi', 40: 'Matthew',
    41: 'Mark', 42: 'Luke', 43: 'John', 44: 'Acts', 45: 'Romans',
    46: '1 Corinthians', 47: '2 Corinthians', 48: 'Galatians',
    49: 'Ephesians', 50: 'Philippians', 51: 'Colossians',
    52: '1 Thessalonians', 53: '2 Thessalonians', 54: '1 Timothy',
    55: '2 Timothy', 56: 'Titus', 57: 'Philemon', 58: 'Hebrews',
    59: 'James', 60: '1 Peter', 61: '2 Peter', 62: '1 John',
    63: '2 John', 64: '3 John', 65: 'Jude', 66: 'Revelation',
}


def fold_text(text: object) -> str:
    """Fold diacritics/whitespace for fuzzy scoring without losing Twi letters."""
    value = str(text or '')
    decomposed = unicodedata.normalize('NFKD', value)
    folded = ''.join(ch for ch in decomposed if not unicodedata.combining(ch))
    return re.sub(r'\s+', ' ', folded).strip().casefold()


def normalise_verse_id(book: object, chapter: object, verse: object) -> str:
    """Return the canonical ``Book.Chapter.Verse`` identifier."""
    name = str(book or '').strip()
    # Strip OSIS numeric prefixes if present (e.g. "1John").
    return f'{name}.{int(chapter)}.{int(verse)}'


def parse_verse_id(verse_id: str) -> Optional[Tuple[str, int, int]]:
    """Split ``Book.Chapter.Verse``; book names may contain spaces/digits."""
    parts = str(verse_id or '').rsplit('.', 2)
    if len(parts) != 3:
        return None
    try:
        return parts[0], int(parts[1]), int(parts[2])
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# 1. Swappable ASR backend
# ---------------------------------------------------------------------------
class ASRBackend:
    """Minimal interface; swap this class to experiment with other models."""

    def transcribe_array(self, audio: np.ndarray) -> str:  # pragma: no cover - interface
        raise NotImplementedError

    def close(self) -> None:
        pass


class FasterWhisperASR(ASRBackend):
    """Local CTranslate2 Akan Whisper backend (no downloads, CUDA only)."""

    def __init__(self, model_path: os.PathLike | str = LOCAL_CT2_MODEL,
                 device: str = AKAN_DEVICE, compute_type: str = AKAN_COMPUTE_TYPE,
                 language: Optional[str] = None,
                 beam_size: int = asr_decode.BEAM_SIZE,
                 local_files_only: bool = True):
        self.model_path = Path(model_path)
        self.device = device
        self.compute_type = compute_type
        self.language = language
        self.beam_size = beam_size
        self.local_files_only = local_files_only
        self._model = None
        # RLock lets transcribe_array hold the model while _ensure_model()
        # re-enters it for a lazy load, and serialises native CT2 decode.
        self._lock = threading.RLock()

    @property
    def loaded(self) -> bool:
        return self._model is not None

    def _ensure_model(self):
        if self._model is not None:
            return self._model
        with self._lock:
            if self._model is None:
                if not self.model_path.exists():
                    raise FileNotFoundError(
                        f'CT2 model not found: {self.model_path}. Set '
                        'LP_GHANA_AKAN_CT2_MODEL to the model folder.')
                # CUDA 12 cuBLAS must win over the CUDA 13 toolkit on PATH,
                # otherwise CTranslate2 can hard-abort during GPU init.
                if str(self.device).lower() in ('cuda', 'auto'):
                    try:
                        import lp_ghana_listener as listener
                        listener._prepare_cuda_dlls(self.device)
                    except Exception as exc:
                        log.debug('CUDA DLL preparation skipped: %s', exc)
                    import ctranslate2 as ct2
                    if ct2.get_cuda_device_count() < 1:
                        raise RuntimeError(
                            'Akan bridge requires CUDA but CTranslate2 sees '
                            'no GPU. Check the NVIDIA driver/runtime.')
                    supported = set(ct2.get_supported_compute_types('cuda') or [])
                    if self.compute_type not in supported:
                        raise RuntimeError(
                            f'CTranslate2 CUDA does not support '
                            f'compute_type={self.compute_type!r}; '
                            f'supported: {sorted(supported)}')
                from faster_whisper import WhisperModel
                log.info('Loading local CT2 ASR: %s (device=%s, compute=%s)',
                         self.model_path, self.device, self.compute_type)
                self._model = WhisperModel(
                    str(self.model_path), device=self.device,
                    compute_type=self.compute_type,
                    local_files_only=self.local_files_only)
                log.info('CT2 ASR ready.')
        return self._model

    def transcribe_array(self, audio: np.ndarray) -> str:
        """Transcribe 16 kHz mono float32 samples; return plain text."""
        samples = np.asarray(audio, dtype=np.float32).reshape(-1)
        if samples.size < SAMPLE_RATE // 10:  # <100 ms
            return ''
        with self._lock:
            segments, _info = self._ensure_model().transcribe(
                samples, **asr_decode.decode_options(
                    language=self.language, beam_size=self.beam_size,
                    vad_filter=True))
            return asr_decode.clean_transcript(segments)

    def close(self) -> None:
        with self._lock:
            self._model = None


# ---------------------------------------------------------------------------
# 2. Background microphone capture
# ---------------------------------------------------------------------------
class MicrophoneCapture:
    """Capture 16 kHz mono float32 chunks on a background thread.

    ``start()`` and ``stop()`` are non-blocking.  Consume chunks with
    ``get_chunk(timeout)`` or iterate ``chunks()`` from the bridge worker.
    """

    def __init__(self, sample_rate: int = SAMPLE_RATE,
                 block_seconds: float = 0.5, device: Optional[int] = None,
                 max_pending: int = 16):
        self.sample_rate = sample_rate
        self.block_seconds = block_seconds
        self.device = device
        self._queue: queue.Queue[np.ndarray] = queue.Queue(maxsize=max_pending)
        self._stream = None
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._ready = threading.Event()
        self._error: Optional[str] = None

    def _callback(self, indata, frames, time_info, status):
        if status:
            log.debug('sounddevice status: %s', status)
        if self._stop.is_set():
            return
        try:
            chunk = np.array(indata, dtype=np.float32, copy=True).reshape(-1)
            try:
                self._queue.put_nowait(chunk)
            except queue.Full:
                try:
                    self._queue.get_nowait()  # drop oldest to stay real-time
                except queue.Empty:
                    pass
                try:
                    self._queue.put_nowait(chunk)
                except queue.Full:
                    pass
        except Exception as exc:  # never let a callback exception kill PortAudio
            log.debug('mic callback error: %s', exc)

    def _run(self):
        """Own the PortAudio stream entirely inside this thread.

        sounddevice/PortAudio is not thread-safe: creating the stream here but
        calling ``stop()`` from the GUI thread can hard-crash the process with
        no Python traceback.  The GUI thread only flips ``_stop``; this thread
        closes the stream when it sees it.
        """
        import sounddevice as sd
        try:
            self._stream = sd.InputStream(
                samplerate=self.sample_rate, channels=1, dtype='float32',
                blocksize=int(self.sample_rate * self.block_seconds),
                device=self.device, callback=self._callback)
            self._stream.start()
            self._ready.set()
            log.info('Microphone capture started (%d Hz mono float32).',
                     self.sample_rate)
            while not self._stop.is_set():
                time.sleep(0.05)
        except Exception as exc:
            self._error = str(exc)
            log.warning('Microphone capture failed: %s', exc)
            self._ready.set()
        finally:
            stream, self._stream = self._stream, None
            if stream is not None:
                try:
                    stream.stop()
                    stream.close()
                except Exception as exc:
                    log.debug('mic close error: %s', exc)

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._ready.clear()
        self._error = None
        self._thread = threading.Thread(
            target=self._run, name='LPGhanaMicCapture', daemon=True)
        self._thread.start()
        # Wait briefly for stream setup so failures surface to the caller
        # instead of silently leaving the bridge with no audio.
        self._ready.wait(timeout=5.0)

    @property
    def error(self) -> Optional[str]:
        return self._error

    def stop(self) -> None:
        """Signal the owning thread to close the stream; never touch PortAudio."""
        self._stop.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=3.0)
        self._thread = None
        self._stream = None
        log.info('Microphone capture stopped.')

    def get_chunk(self, timeout: float = 0.2) -> Optional[np.ndarray]:
        try:
            return self._queue.get(timeout=timeout)
        except queue.Empty:
            return None


# ---------------------------------------------------------------------------
# 3. Bible XML loading + alignment
# ---------------------------------------------------------------------------
class BibleStore:
    """Load Twi/KJV verses from OSIS, Zefania or plain XML into aligned keys."""

    def __init__(self) -> None:
        self.verses: Dict[str, Dict[str, object]] = {}

    def __len__(self) -> int:
        return len(self.verses)

    @staticmethod
    def _local_name(tag: str) -> str:
        return tag.rsplit('}', 1)[-1].rsplit(':', 1)[-1]

    @staticmethod
    def _join_text(element) -> str:
        """Collect all text under an element (handles OSIS <w> wrappers)."""
        try:
            return re.sub(r'\s+', ' ', ''.join(element.itertext())).strip()
        except Exception:
            return ''

    def load(self, path: os.PathLike | str) -> int:
        """Auto-detect the XML shape and load it. Returns verses added."""
        import xml.etree.ElementTree as ET
        path = Path(path)
        if not path.is_file():
            log.warning('Bible XML missing: %s', path)
            return 0
        try:
            root = ET.parse(path).getroot()
        except Exception as exc:
            log.warning('Could not parse %s: %s', path, exc)
            return 0
        root_name = self._local_name(root.tag).casefold()
        before = len(self.verses)
        if 'xmlbible' in root_name:
            self._load_zefania(root, path)
        elif 'osis' in root_name:
            self._load_osis(root, path)
        else:
            self._load_raw(root, path)
        added = len(self.verses) - before
        log.info('Loaded %d verses from %s', added, path.name)
        return added

    def _add(self, key: str, text: str, source: Path) -> None:
        text = str(text or '').strip()
        if not text:
            return
        existing = self.verses.get(key)
        if existing is None:
            self.verses[key] = {
                'verse_id': key, 'text': text,
                'source': source.name,
            }
        elif source.suffix.casefold().endswith('osis.xml') and \
                existing.get('source', '').casefold().endswith('zefania.xml'):
            # Prefer OSIS wording when both formats are present.
            existing['text'] = text
            existing['source'] = source.name

    # -- Zefania -----------------------------------------------------------
    def _load_zefania(self, root, path: Path) -> None:
        for book_el in root.iter():
            if self._local_name(book_el.tag).casefold() != 'biblebook':
                continue
            number = book_el.attrib.get('bnumber')
            book = book_el.attrib.get('bname') or ''
            if number and str(number).isdigit():
                book = BNUMBER_BOOKS.get(int(number), book)
            for chapter_el in book_el:
                if self._local_name(chapter_el.tag).casefold() != 'chapter':
                    continue
                chapter = chapter_el.attrib.get('cnumber', '0')
                for verse_el in chapter_el:
                    if self._local_name(verse_el.tag).casefold() != 'vers':
                        continue
                    verse = verse_el.attrib.get('vnumber', '0')
                    key = normalise_verse_id(book, chapter, verse)
                    self._add(key, self._join_text(verse_el), path)

    # -- OSIS --------------------------------------------------------------
    def _load_osis(self, root, path: Path) -> None:
        parent_map = {child: parent for parent in root.iter()
                      for child in parent}
        for element in root.iter():
            name = self._local_name(element.tag).casefold()
            if name != 'verse':
                continue
            osis_id = element.attrib.get('osisID') or element.attrib.get('osisid') \
                or element.attrib.get('sID') or ''
            if not osis_id:
                continue
            # Skip end markers (<verse eID=.../>).
            if element.attrib.get('eID') and not element.attrib.get('osisID'):
                continue
            parts = osis_id.split('.')
            if len(parts) < 3:
                continue
            code = parts[0]
            try:
                chapter, verse = int(parts[-2]), int(parts[-1])
            except ValueError:
                continue
            book = OSIS_BOOKS.get(code, code)
            # Two OSIS layouts exist: text inside <verse> (Twi) and text in
            # sibling <w> tags between <verse sID> / <verse eID> (KJV).
            text = self._join_text(element)
            if not text:
                text = self._osis_inline_text(element, osis_id, parent_map)
            self._add(normalise_verse_id(book, chapter, verse), text, path)

    def _osis_inline_text(self, verse_el, osis_id: str,
                          parent_map: dict) -> str:
        """Read words between ``<verse sID>`` and ``<verse eID>`` siblings."""
        parent = parent_map.get(verse_el)
        if parent is None:
            return ''
        collecting = False
        pieces: List[str] = []
        for node in parent:
            if self._local_name(node.tag).casefold() == 'verse':
                if collecting and node.attrib.get('eID') == osis_id:
                    break
                if node.attrib.get('sID') == osis_id:
                    collecting = True
                continue
            if collecting:
                pieces.append(self._join_text(node))
        return re.sub(r'\s+', ' ', ' '.join(pieces)).strip()

    def _load_raw(self, root, path: Path) -> None:
        """Fallback for simple <book><chapter><verse> style raw XML."""
        for element in root.iter():
            name = self._local_name(element.tag).casefold()
            if name not in ('verse', 'vers'):
                continue
            ref = (element.attrib.get('osisID') or element.attrib.get('osisid')
                   or element.attrib.get('id') or element.attrib.get('ref') or '')
            if ref.count('.') >= 2:
                parts = ref.split('.')
                key = normalise_verse_id(OSIS_BOOKS.get(parts[0], parts[0]),
                                         parts[-2], parts[-1])
            else:
                book = element.attrib.get('book', '')
                chapter = element.attrib.get('chapter', '0')
                verse = element.attrib.get('verse', '0')
                key = normalise_verse_id(book, chapter, verse)
            self._add(key, self._join_text(element), path)

    # -- aligned lookup ----------------------------------------------------
    def lookup(self, verse_id: str) -> Tuple[str, str]:
        """Return ``(twi_text, english_text)`` for a canonical verse id."""
        entry = self.verses.get(verse_id, {})
        twi = str(entry.get('text', ''))
        english = ''
        # Corpus files are loaded Twi-first, then KJV; the aligned KJV text is
        # stored separately by ``BibleCorpus`` below.
        return twi, english


class BibleCorpus:
    """A Twi verse table aligned to its KJV counterpart by reference id."""

    def __init__(self, root: Optional[os.PathLike | str] = None):
        self.root = Path(root or PROJECT_DIR)
        self.twi: Dict[str, str] = {}
        self.kjv: Dict[str, str] = {}
        self.twi_keys: List[str] = []
        self.twi_folded: List[str] = []

    def load(self) -> 'BibleCorpus':
        data = self.root / 'data' / 'akan_bibles'
        # User-named files first, then the files actually present in deployments.
        candidates_twi = [
            data / 'processed' / 'Twi Revised Bible.osis.xml',
            data / 'processed' / 't-revised-bible.xml',
            data / 'processed' / 'TwiRevisedBible.osis.xml',
            data / 'processed' / 'TwiRevisedBible.zefania.xml',
        ]
        candidates_kjv = [
            data / 'processed' / 'King James.osis.xml',
            data / 'processed' / 'king-james-version.zfania.xml',
            data / 'raw' / 'KJV.zefania.xml',
            self.root / 'lp_ghana_src' / 'tests' / 'resources' / 'bibles' /
            'osis-kjv.xml',
        ]
        twi_store, kjv_store = BibleStore(), BibleStore()
        for path in candidates_twi:
            twi_store.load(path)
            if len(twi_store) >= 1000:
                break
        for path in candidates_kjv:
            kjv_store.load(path)
            if len(kjv_store) >= 1000:
                break
        self.twi = {key: str(value.get('text', ''))
                    for key, value in twi_store.verses.items()}
        self.kjv = {key: str(value.get('text', ''))
                    for key, value in kjv_store.verses.items()}
        self.twi_keys = sorted(self.twi)
        self.twi_folded = [fold_text(self.twi[key]) for key in self.twi_keys]
        log.info('Bible corpus ready: %d Twi verses, %d KJV verses, '
                 '%d aligned references.', len(self.twi), len(self.kjv),
                 len(set(self.twi) & set(self.kjv)))
        return self

    def aligned(self, verse_id: str) -> Tuple[str, str]:
        return self.twi.get(verse_id, ''), self.kjv.get(verse_id, '')


# ---------------------------------------------------------------------------
# 4. Akan gate + exact/closest matching
# ---------------------------------------------------------------------------
def is_akan_speech(text: object) -> bool:
    """Cheap filter for Akan/Twi speech before fuzzy matching."""
    clean = str(text or '').strip()
    if len(clean) < MIN_TRANSCRIPT_CHARS:
        return False
    if any(ch in clean for ch in AKAN_CHARS):
        return True
    folded = f' {fold_text(clean)} '
    return sum(1 for marker in AKAN_MARKERS if marker in folded) >= 2


def match_transcript(text: object, corpus: BibleCorpus, *,
                     exact_threshold: float = EXACT_THRESHOLD,
                     closest_threshold: float = CLOSEST_THRESHOLD) -> Dict[str, object]:
    """Score a transcript against the Twi Bible; return a structured result."""
    transcript = str(text or '').strip()
    result: Dict[str, object] = {
        'status': 'none', 'verse_id': '', 'twi_text': '', 'english_text': '',
        'score': 0.0, 'transcript': transcript,
    }
    if len(transcript) < MIN_TRANSCRIPT_CHARS or not is_akan_speech(transcript):
        return result
    try:
        from rapidfuzz import fuzz
    except ImportError:
        log.warning('rapidfuzz not installed - bridge matching disabled')
        return result

    needle = fold_text(transcript)
    tokens = set(token for token in needle.split() if len(token) > 2)
    best_index = -1
    best_score = 0.0
    for index, verse_folded in enumerate(corpus.twi_folded):
        # Token prefilter avoids ~31k full WRatio calls per chunk.
        if tokens:
            verse_tokens = set(verse_folded.split())
            overlap = len(tokens & verse_tokens)
            if overlap < max(1, int(len(tokens) * 0.25)):
                continue
        score = float(fuzz.WRatio(needle, verse_folded))
        if score > best_score:
            best_score, best_index = score, index
    if best_index < 0 or best_score < closest_threshold:
        return result

    verse_id = corpus.twi_keys[best_index]
    twi_text = corpus.twi[verse_id]
    english_text = corpus.kjv.get(verse_id, '')
    result.update({
        'status': 'exact' if best_score >= exact_threshold else 'closest',
        'verse_id': verse_id,
        'twi_text': twi_text,
        'english_text': english_text,
        'score': round(best_score, 2),
    })
    return result


# ---------------------------------------------------------------------------
# 5. Orchestration with callbacks
# ---------------------------------------------------------------------------
class AkanBibleBridge:
    """Tie ASR, microphone, XML corpus and callbacks together."""

    def __init__(self, *, model_path: os.PathLike | str = LOCAL_CT2_MODEL,
                 root: Optional[os.PathLike | str] = None,
                 asr: Optional[ASRBackend] = None,
                 device: str = AKAN_DEVICE,
                 compute_type: str = AKAN_COMPUTE_TYPE,
                 exact_threshold: float = EXACT_THRESHOLD,
                 closest_threshold: float = CLOSEST_THRESHOLD):
        self.asr = asr or FasterWhisperASR(
            model_path=model_path, device=device,
            compute_type=compute_type, local_files_only=True)
        self.corpus = BibleCorpus(root).load()
        self.exact_threshold = exact_threshold
        self.closest_threshold = closest_threshold
        self.on_transcript: Optional[Callable[[str], None]] = None
        self.on_match: Optional[Callable[[Dict[str, object]], None]] = None
        self._mic: Optional[MicrophoneCapture] = None
        self._worker: Optional[threading.Thread] = None
        self._stop = threading.Event()

    def process_array(self, audio: np.ndarray) -> Dict[str, object]:
        """One-shot transcription + matching (safe on any background thread)."""
        transcript = self.asr.transcribe_array(audio)
        if not transcript:
            return {'status': 'none', 'verse_id': '', 'twi_text': '',
                    'english_text': '', 'score': 0.0, 'transcript': ''}
        if self.on_transcript is not None:
            try:
                self.on_transcript(transcript)
            except Exception as exc:
                log.warning('on_transcript callback failed: %s', exc)
        result = match_transcript(
            transcript, self.corpus, exact_threshold=self.exact_threshold,
            closest_threshold=self.closest_threshold)
        if result['status'] != 'none' and self.on_match is not None:
            try:
                self.on_match(result)
            except Exception as exc:
                log.warning('on_match callback failed: %s', exc)
        return result

    def _worker_loop(self):
        assert self._mic is not None
        while not self._stop.is_set():
            chunk = self._mic.get_chunk(timeout=0.2)
            if chunk is None:
                continue
            try:
                self.process_array(chunk)
            except Exception as exc:
                log.exception('Bridge processing failed: %s', exc)

    def start_microphone(self, device: Optional[int] = None) -> None:
        """Start capture and processing workers; returns immediately.

        Raises ``RuntimeError`` if the microphone could not be opened so the
        caller can show a clear status instead of claiming the bridge is live.
        """
        if self._worker is not None and self._worker.is_alive():
            return
        self._stop.clear()
        self._mic = MicrophoneCapture(device=device)
        self._mic.start()
        if self._mic.error:
            error = self._mic.error
            self._mic = None
            raise RuntimeError(f'Microphone unavailable: {error}')
        self._worker = threading.Thread(
            target=self._worker_loop, name='LPGhanaAkanBridge', daemon=True)
        self._worker.start()
        log.info('Akan voice-to-verse bridge running.')

    def stop_microphone(self) -> None:
        self._stop.set()
        if self._mic is not None:
            self._mic.stop()
        if self._worker is not None and self._worker.is_alive():
            self._worker.join(timeout=2.0)
        self._worker = None
        self._mic = None
        log.info('Akan voice-to-verse bridge stopped.')

    def close(self) -> None:
        self.stop_microphone()
        self.asr.close()


# ---------------------------------------------------------------------------
# CLI self-test (no microphone required)
# ---------------------------------------------------------------------------
def _self_test() -> int:
    logging.basicConfig(level=logging.INFO,
                        format='%(asctime)s %(levelname)s %(name)s: %(message)s')
    corpus = BibleCorpus().load()
    print(f'Corpus: {len(corpus.twi)} Twi / {len(corpus.kjv)} KJV verses')
    cases = [
        'Mfitiaseɛ no Onyankopɔn bɔɔ ɔsoro ne asase.',
        'Na sɛdeɛ Onyankopɔn dɔɔ wiase nie sɛ ɔde ne Ba a ɔwoo no korɔ no maeɛ',
        'please turn on the light in the kitchen',
    ]
    for case in cases:
        print(case[:60], '->', match_transcript(case, corpus))
    print('Akan gate:', is_akan_speech(cases[0]), is_akan_speech(cases[-1]))
    return 0


if __name__ == '__main__':
    raise SystemExit(_self_test())
