"""Optional Akan/Twi ASR adapter using the local CTranslate2 Whisper model.

The model is the offline CT2 conversion of ``GiftMark/akan-whisper-model`` at
``LP_GHANA_AKAN_CT2_MODEL`` (default: the Desktop ``models/akan-whisper-ct2``
folder).  It runs **on CUDA only**:

* the installed ``torch`` wheel is ``2.15.0+cpu`` and cannot use the GPU;
* CPU inference of this model was the source of the intermittent hard crash;
* the app already depends on CTranslate2/faster-whisper, which sees the Quadro
  T2000 and supports ``int8_float16`` on CUDA.

The adapter is lazy: model weights stay on disk until a non-English chunk
actually needs an Akan re-check.  No CPU fallback is attempted - if CUDA is
unavailable the adapter reports the error and the primary recogniser continues.

Public API
----------
``AkanWhisper.cached()``
    True when the local CT2 model files exist (no download attempted).
``AkanWhisper.transcribe(audio)``
    Transcribe a float32/int16 PCM window; return ``(text, "ak")`` or None.
``AkanWhisper.is_akan(text)``
    Cheap orthography check used as the "matches the Akan language" gate.
"""

from __future__ import annotations

import logging
import os
import threading
from pathlib import Path
from typing import Optional, Tuple

import asr_decode

log = logging.getLogger(__name__)

AKAN_CT2_MODEL = Path(os.environ.get(
    'LP_GHANA_AKAN_CT2_MODEL',
    r'C:\Users\DELL\Desktop\LP Ghana AI\models\akan-whisper-ct2'))
AKAN_DEVICE = os.environ.get('LP_GHANA_AKAN_DEVICE', 'cuda')
AKAN_COMPUTE_TYPE = os.environ.get(
    'LP_GHANA_AKAN_COMPUTE_TYPE', 'int8_float16')
# Keep the old import name used by callers/tests that refer to the source model.
AKAN_MODEL_ID = os.environ.get('LP_GHANA_AKAN_WHISPER_MODEL',
                               str(AKAN_CT2_MODEL))

# Twi orthography that the base Whisper model frequently mangles.  These code
# points are the most reliable cheap signal that the Akan model actually ran.
_AKAN_MARKS = ('ɛ', 'Ɛ', 'ɔ', 'Ɔ', 'ŋ', 'Ŋ')
_AKAN_MARK_THRESHOLD = 1  # one distinct Twi letter is enough for a 4 s window

# Additional Akan words that can appear without diacritics in noisy output.
_AKAN_WORDS = (
    'nkyekyem', 'nkyekɛm', 'yohane', 'onyankopɔn', 'onyankopon',
    'mfitiaseɛ', 'mfitiase', 'twerɛ', 'twere', 'kronkron', 'asomafo',
    'mmebusɛm', 'mmebusem', 'nwom', 'dwom', 'yesu', 'kristo', 'wɔ', 'wo',
    'sɛ', 'se', 'na', 'ne', 'ɔno', 'ono', 'akwan', 'nyansa', 'tɛtea',
)


class AkanWhisper:
    """Lazy, thread-safe CUDA wrapper around the local Akan CT2 Whisper model."""

    def __init__(self, model_id: str = '', device: Optional[str] = None,
                 max_new_tokens: int = 96,
                 compute_type: Optional[str] = None):
        # ``model_id`` is accepted for API compatibility; callers may pass the
        # CT2 folder path.  Anything else falls back to the configured model.
        candidate = Path(str(model_id)) if model_id else AKAN_CT2_MODEL
        self.model_id = str(candidate if candidate.is_dir() else AKAN_CT2_MODEL)
        self.device = str(device or AKAN_DEVICE)
        self.compute_type = str(compute_type or AKAN_COMPUTE_TYPE)
        self.max_new_tokens = max_new_tokens
        self._model = None
        self._load_lock = threading.Lock()
        self._last_error: Optional[str] = None

    # -- availability ------------------------------------------------------
    @classmethod
    def cached(cls, model_id: str = '') -> bool:
        """Check the local CT2 model without importing heavyweight libraries."""
        path = Path(model_id) if model_id else AKAN_CT2_MODEL
        return ((path / 'model.bin').is_file() and
                (path / 'config.json').is_file())

    @property
    def loaded(self) -> bool:
        return self._model is not None

    @property
    def last_error(self) -> Optional[str]:
        return self._last_error

    # -- lifecycle ---------------------------------------------------------
    def _require_cuda(self) -> None:
        """Prepare CUDA 12 DLL paths and fail clearly if the GPU is missing."""
        import lp_ghana_listener as listener
        listener._prepare_cuda_dlls(self.device)
        import ctranslate2 as ct2
        if str(self.device).lower().startswith('cuda'):
            count = ct2.get_cuda_device_count()
            if count < 1:
                raise RuntimeError(
                    'Akan Whisper requires CUDA but CTranslate2 sees no GPU. '
                    'Check the NVIDIA driver and CUDA runtime.')
            supported = set(ct2.get_supported_compute_types('cuda') or [])
            if self.compute_type not in supported:
                raise RuntimeError(
                    f'CTranslate2 CUDA does not support '
                    f'compute_type={self.compute_type!r}; '
                    f'supported: {sorted(supported)}')

    def load(self) -> bool:
        """Load the CT2 model on the GPU once. Safe from multiple threads."""
        if self._model is not None:
            return True
        with self._load_lock:
            if self._model is not None:
                return True
            try:
                if not self.cached(self.model_id):
                    raise FileNotFoundError(
                        f'Local Akan CT2 model not found: {self.model_id}')
                self._require_cuda()
                from faster_whisper import WhisperModel
                log.info('Loading Akan Whisper (CT2) on %s/%s: %s',
                         self.device, self.compute_type, self.model_id)
                self._model = WhisperModel(
                    self.model_id, device=self.device,
                    compute_type=self.compute_type, local_files_only=True)
                self._last_error = None
                log.info('Akan Whisper ready on %s.', self.device)
                return True
            except Exception as exc:
                self._last_error = str(exc)
                log.warning('Akan Whisper unavailable on %s (%s); '
                            'keeping primary ASR (no CPU fallback).',
                            self.device, exc)
                return False

    def close(self) -> None:
        self._model = None

    # -- transcription -----------------------------------------------------
    def transcribe(self, audio) -> Optional[Tuple[str, str]]:
        """Transcribe one 16 kHz PCM window; return ``(text, 'ak')`` or None.

        ``audio`` may be int16 bytes/np.ndarray or float32 np.ndarray.  This
        method is intentionally synchronous - the caller's background ASR
        worker thread is already off the GUI thread.
        """
        if not self.load():
            return None
        try:
            import numpy as np
            if hasattr(audio, 'dtype') and audio.dtype.kind == 'f':
                samples = np.asarray(audio, dtype=np.float32).reshape(-1)
            elif hasattr(audio, 'dtype'):
                samples = (np.asarray(audio, dtype=np.int16).astype(np.float32)
                           / 32768.0).reshape(-1)
            else:
                samples = (np.frombuffer(audio, dtype='<i2').astype(np.float32)
                           / 32768.0)
            if samples.size < 1600:  # < 0.1 s - not enough speech
                return None
            segments, _info = self._model.transcribe(
                samples, **asr_decode.decode_options(
                    language=None, vad_filter=True))
            text = asr_decode.clean_transcript(segments)
            return (text, 'ak') if text else None
        except Exception as exc:
            self._last_error = str(exc)
            log.debug('Akan Whisper transcription failed: %s', exc)
            return None

    # -- language gate -----------------------------------------------------
    @staticmethod
    def is_akan(text: object) -> bool:
        """True when Akan Whisper output actually looks like Akan/Twi."""
        clean = str(text or '').strip()
        if len(clean) < 4:
            return False
        if sum(1 for mark in _AKAN_MARKS if mark in clean) >= _AKAN_MARK_THRESHOLD:
            return True
        folded = clean.casefold()
        hits = sum(1 for word in _AKAN_WORDS if word in folded)
        return hits >= 2
