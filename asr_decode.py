"""Shared anti-hallucination decoding settings for every Whisper call site.

Why the old setup invented words
--------------------------------
* A long ``initial_prompt`` (Bible book names) was injected into *every*
  rolling 4-second window. Whisper treats it as previous conversation and
  happily continues it with scripture that was never spoken.
* Decoding was greedy: ``beam_size=1, best_of=1, temperature=0.0``. One bad
  first token could not be recovered, and failed decodes had no retry path.
* Silence and noise were decoded as speech (VAD off on the Akan re-check),
  which is the classic source of "the Lord says..." hallucinations.
* Every segment was accepted, including low-log-probability and repetitive
  loops.

These helpers apply the same guards to the English listener, the Akan
specialist and the offline Akan bridge. All thresholds can be overridden with
environment variables without touching code.
"""
from __future__ import annotations

import os
import re
from typing import Iterable, Optional


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, str(default)))
    except (TypeError, ValueError):
        return default


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, str(default)))
    except (TypeError, ValueError):
        return default


# Decoding defaults.  beam/best_of/temperature replace the old greedy path;
# the thresholds let faster-whisper reject bad segments instead of printing
# them as transcript text.
BEAM_SIZE = max(1, _env_int("LP_GHANA_ASR_BEAM", 5))
BEST_OF = max(1, _env_int("LP_GHANA_ASR_BEST_OF", 5))
LOG_PROB_THRESHOLD = _env_float("LP_GHANA_ASR_MIN_LOGPROB", -0.8)
NO_SPEECH_THRESHOLD = _env_float("LP_GHANA_ASR_NO_SPEECH", 0.6)
COMPRESSION_RATIO_THRESHOLD = _env_float("LP_GHANA_ASR_MAX_COMPRESSION", 2.4)
HALLUCINATION_SILENCE_THRESHOLD = _env_float(
    "LP_GHANA_ASR_HALLUCINATION_GAP", 1.0)
REPETITION_PENALTY = _env_float("LP_GHANA_ASR_REPETITION_PENALTY", 1.1)
NO_REPEAT_NGRAM = max(0, _env_int("LP_GHANA_ASR_NO_REPEAT_NGRAM", 3))

# Optional vocabulary hint.  It is passed as ``hotwords`` (a soft bias) and
# NEVER as ``initial_prompt`` (which Whisper continues as prior text).
# Empty by default: a long prompt is the biggest hallucination driver here.
HOTWORDS = os.environ.get("LP_GHANA_ASR_HOTWORDS", "").strip()

# Legacy opt-in: restore the old Ghanaian theological terms as *hotwords*
# only.  Previously they were injected as initial_prompt on every chunk.
LEGACY_HOTWORDS = (
    "Yohane Mateo Marko Luka Twerɛ Kronkron nkyekyɛm Mmebusɛm Dwom Mu Dwom"
)
if os.environ.get("LP_GHANA_ASR_PROMPT", "").strip().lower() in (
        "1", "true", "yes", "on") and not HOTWORDS:
    HOTWORDS = LEGACY_HOTWORDS

# Ghanaian English is still English, so Whisper has no separate language code
# for it. A SHORT hotword list nudges the decoder toward the book names and
# navigation words a Ghanaian preacher actually says. It is deliberately not
# an initial_prompt and contains no verse text: a long prompt on a rolling
# 4-second window was the original source of fabricated scripture.
GHANAIAN_ENGLISH_HOTWORDS = (
    "chapter verse next verse previous verse go to verse read verse "
    "John Matthew Mark Luke Romans Proverbs Psalms"
)


def accent_hotwords(accent: Optional[str]) -> str:
    """Return the soft bias for an English accent profile, if any.

    ``ghanaian`` is the Studio default. ``neutral``/``off`` restores the old
    accent-agnostic English decoder. Explicit ``LP_GHANA_ASR_HOTWORDS`` takes
    priority everywhere via :data:`HOTWORDS`.
    """
    key = str(accent or "").strip().casefold()
    if key in ("ghanaian", "ghana", "ghanaian english", "gh"):
        return GHANAIAN_ENGLISH_HOTWORDS
    return ""


# Twi-specific letters. A decoder forced to English should never emit these;
# if it does, the chunk belongs to the dedicated Akan listener instead.
AKAN_MARKS = ("ɛ", "Ɛ", "ɔ", "Ɔ", "ŋ", "Ŋ")


def looks_like_akan(text: str) -> bool:
    """True when text contains Twi orthography that English output cannot have."""
    return any(mark in str(text or "") for mark in AKAN_MARKS)


def decode_options(*, language: Optional[str] = None,
                   beam_size: Optional[int] = None,
                   vad_filter: bool = True,
                   hotwords: Optional[str] = None,
                   accent: Optional[str] = None,
                   word_timestamps: bool = True) -> dict:
    """Return a complete faster-whisper ``transcribe`` keyword dictionary.

    ``condition_on_previous_text`` stays off: rolling windows with carried
    context are what produce runaway "and Jesus said..." loops.
    """
    options = {
        "language": language,
        "task": "transcribe",
        "beam_size": BEAM_SIZE if beam_size is None else max(1, int(beam_size)),
        "best_of": BEST_OF,
        # A failed greedy decode is retried at higher temperature rather than
        # being emitted as a confident (but invented) transcript.
        "temperature": [0.0, 0.2, 0.4, 0.6, 0.8, 1.0],
        "compression_ratio_threshold": COMPRESSION_RATIO_THRESHOLD,
        "log_prob_threshold": LOG_PROB_THRESHOLD,
        "no_speech_threshold": NO_SPEECH_THRESHOLD,
        "condition_on_previous_text": False,
        "repetition_penalty": REPETITION_PENALTY,
        "no_repeat_ngram_size": NO_REPEAT_NGRAM,
        "word_timestamps": word_timestamps,
        # Requires word_timestamps: drops text after a long silent gap.
        "hallucination_silence_threshold": (
            HALLUCINATION_SILENCE_THRESHOLD if word_timestamps else None),
        "vad_filter": vad_filter,
        "vad_parameters": (
            {"min_silence_duration_ms": 300, "speech_pad_ms": 200}
            if vad_filter else None),
        # Deliberately no initial_prompt. Use hotwords for a soft bias.
        "initial_prompt": None,
    }
    hint = HOTWORDS if hotwords is None else str(hotwords).strip()
    if hotwords is None and not hint:
        hint = accent_hotwords(accent)
    if hint:
        options["hotwords"] = hint
    return options


def is_repetition_loop(text: str) -> bool:
    """True for the self-repeating text Whisper produces during silence.

    Tokenise on whitespace/punctuation instead of ``\\w``: Twi hallucination
    loops such as ``ʻɛm, ʻɛm, ʻɛm`` start with a modifier letter that Python's
    ``\\w`` does not match.
    """
    words = [token for token in re.split(
        r"[\s,.;:!?()\[\]]+", str(text or "").casefold()) if token]
    if len(words) < 4:
        return False
    for index in range(len(words) - 3):
        if (words[index] == words[index + 1] == words[index + 2]
                == words[index + 3]):
            return True
    for size in (2, 3, 4):
        for index in range(len(words) - size * 3 + 1):
            first = words[index:index + size]
            if (words[index + size:index + size * 2] == first and
                    words[index + size * 2:index + size * 3] == first):
                return True
    return False


def clean_transcript(segments: Iterable[object]) -> str:
    """Join only segments that look like real, confident speech.

    ``faster-whisper`` already applies the decode thresholds, but a second
    check here catches segments that slip through (mock backends, unusual
    audio) and removes hallucinated repetition loops.
    """
    kept = []
    for segment in segments or ():
        text = str(getattr(segment, "text", "") or "").strip()
        if not text:
            continue
        try:
            avg_logprob = float(getattr(segment, "avg_logprob", 0.0) or 0.0)
            compression = float(getattr(segment, "compression_ratio", 0.0) or 0.0)
            no_speech = float(getattr(segment, "no_speech_prob", 0.0) or 0.0)
        except (TypeError, ValueError):
            continue
        if avg_logprob < LOG_PROB_THRESHOLD:
            continue
        if compression > COMPRESSION_RATIO_THRESHOLD:
            continue
        if no_speech > NO_SPEECH_THRESHOLD:
            continue
        if is_repetition_loop(text):
            continue
        kept.append(text)
    return " ".join(kept).strip()
