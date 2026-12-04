# -*- coding: utf-8 -*-
"""
LP Ghana Unified Live Listener
==============================

ONE orchestration layer for the whole project:

    microphone / WebSocket / scripted mock
        -> faster-whisper transcripts (cuda/int8, safe CPU + mock fallback)
        -> scripture_parser (RapidFuzz, Akan Twi + English)
        -> LP Ghana LIVE projection

The last step always targets the *live* / broadcast controller:

* Embedded mode (code running inside the LP Ghana / OpenLP process):
  ``openlp.plugins.bibles.lib.listener.listener.project_reference_threadsafe``
  with ``preview=False``, which resolves to ``Registry().get('live_controller')``.
* Alongside mode (the normal dashboard process): LP Ghana's HTTP API v2 at
  ``http://localhost:4316/api/v2/`` -- ``/core/login`` when authentication is
  enabled, then ``/controller/display-bible`` with ``target='live'``, with an
  explicit ``/plugins/bibles/{search,add,live}`` fallback, and finally a
  ``/controller/live-item`` verification read-back.

Every stage is reported through a callback as :class:`LiveEvent` objects so the
Gui can show: Heard phrase -> Parsed verse -> Sent to LP Ghana Live.

Run stand-alone (headless) for verification::

    python lp_ghana_unified.py --check
    python lp_ghana_unified.py --mock --phrases "Yohane 3:16" "John 3:16"
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

import paths

log = logging.getLogger("lp_ghana_unified")

# ---------------------------------------------------------------------------
# UTF-8 safety -- must run before anything prints Akan text (ɛ, ɔ).
# ``reconfigure`` is the documented fix; the detach wrapper and devnull sink
# below are the frozen/console-less fallbacks used by the existing app.
# ---------------------------------------------------------------------------
_FALLBACK_STREAMS: List[object] = []


def ensure_utf8_stdio() -> None:
    """Make stdout/stderr UTF-8 safe on Windows (idempotent, never raises)."""
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    for name in ("stdout", "stderr"):
        stream = getattr(sys, name, None)
        if stream is None:
            try:
                sink = open(os.devnull, "w", encoding="utf-8", errors="replace")
                _FALLBACK_STREAMS.append(sink)
                setattr(sys, name, sink)
            except Exception:
                pass
            continue
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
                continue
            except Exception:
                pass
        # Older streams without reconfigure(): rewrap the binary buffer.
        detach = getattr(stream, "detach", None)
        if callable(detach):
            try:
                import io
                new = io.TextIOWrapper(detach(), encoding="utf-8", errors="replace")
                _FALLBACK_STREAMS.append(stream)
                setattr(sys, name, new)
            except Exception:
                pass


ensure_utf8_stdio()


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
def _truth(value: object, default: bool = False) -> bool:
    if value is None:
        return default
    return str(value).strip().lower() in ("1", "true", "yes", "on", "enabled")


def _number(value: object, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def cached_whisper_models() -> List[str]:
    """Return faster-whisper sizes with a complete local model.bin cache.

    A full model download (large-v3 is about 3 GB) can stall for minutes and
    look like a frozen app. Only sizes whose weights are already on disk are
    safe to load without waiting on the network.
    """
    cached = []
    try:
        from huggingface_hub import try_to_load_from_cache
        for name in ("small", "tiny", "base", "medium", "large-v3", "large-v2"):
            repo = f"Systran/faster-whisper-{name}"
            try:
                path = try_to_load_from_cache(repo_id=repo, filename="model.bin")
            except Exception:
                path = None
            if isinstance(path, str) and path:
                cached.append(name)
    except Exception:
        pass
    return cached


def select_whisper_model(requested: str, *, allow_download: bool = False) -> str:
    """Pick a usable Whisper size, preferring already-cached weights.

    If the requested model is not downloaded, fall back to the largest cached
    model (small > tiny > medium) unless the caller explicitly allows a
    network download via LP_GHANA_UNIFIED_ALLOW_MODEL_DOWNLOAD=1.
    """
    requested = (requested or "small").strip()
    cached = cached_whisper_models()
    if not cached:
        return requested
    if requested in cached:
        return requested
    if allow_download:
        return requested
    preference = ("small", "tiny", "base", "medium", "large-v3", "large-v2")
    for name in preference:
        if name in cached:
            return name
    return cached[0]


@dataclass
class UnifiedConfig:
    """Everything the listener and projector need, in one place."""

    backend: str = "mock"                 # mock | whisper | websocket
    phrases: List[str] = field(default_factory=list)
    model: str = "small"                  # small is fully cached; large-v3 needs ~3GB download
    device: str = "cuda"                  # cuda | cpu | auto
    compute_type: str = "int8"
    dialect: str = "asante_twi"
    host: str = "http://localhost:4316"
    token: Optional[str] = None
    username: str = ""
    password: str = ""
    auth: Optional[bool] = None
    timeout: float = 5.0
    cooldown: float = 4.0                 # exact-repeat dedupe window (seconds)
    chapter_grace_seconds: float = 1.2    # wait for an explicit verse after a chapter
    dual: bool = False
    akan_whisper: bool = True             # re-check non-English chunks with Akan Whisper
    version: Optional[str] = None
    english_bible: str = ""
    akan_bible: str = ""
    dry_run: bool = False
    embedded: bool = False
    autostart: bool = False               # embedded listener starts at bootstrap_completion
    verify_live: bool = True
    allow_mock_fallback: bool = True
    api_wait_seconds: float = 25.0
    ws_url: str = "ws://localhost:9000"
    status_file: str = ""

    @classmethod
    def from_env(cls, **overrides) -> "UnifiedConfig":
        """Merge dispatcher config (.env / JSON / env) and unified env vars."""
        import lp_dispatcher as dispatcher_module

        d = dispatcher_module.DispatcherConfig.from_env()
        raw_phrases = os.environ.get("LP_GHANA_UNIFIED_PHRASES", "")
        phrases = [p.strip() for p in raw_phrases.replace("\n", "|").split("|")
                   if p.strip()]
        cfg = cls(
            backend=os.environ.get("LP_GHANA_UNIFIED_BACKEND", "whisper"),
            phrases=phrases,
            model=os.environ.get("LP_GHANA_UNIFIED_MODEL", "small"),
            device=os.environ.get("LP_GHANA_UNIFIED_DEVICE", "cuda"),
            compute_type=os.environ.get("LP_GHANA_UNIFIED_COMPUTE_TYPE", "int8"),
            dialect=os.environ.get("LP_GHANA_UNIFIED_DIALECT", "asante_twi"),
            host=d.host, token=d.token, username=d.username, password=d.password,
            auth=d.auth, timeout=d.timeout,
            cooldown=_number(os.environ.get("LP_GHANA_UNIFIED_COOLDOWN"), 4.0),
            chapter_grace_seconds=_number(
                os.environ.get("LP_GHANA_UNIFIED_CHAPTER_GRACE"), 1.2),
            dual=d.dual, version=None,
            akan_whisper=not _truth(
                os.environ.get("LP_GHANA_NO_AKAN_WHISPER"), False),
            english_bible=d.english_bible, akan_bible=d.akan_bible,
            dry_run=d.dry_run,
            embedded=_truth(os.environ.get("LP_GHANA_UNIFIED_EMBEDDED")),
            autostart=_truth(os.environ.get("LP_GHANA_UNIFIED_AUTOSTART")),
            verify_live=not _truth(os.environ.get("LP_GHANA_UNIFIED_NO_VERIFY")),
            allow_mock_fallback=not _truth(
                os.environ.get("LP_GHANA_UNIFIED_STRICT_ASR"), False),
            api_wait_seconds=_number(
                os.environ.get("LP_GHANA_UNIFIED_API_WAIT"), 25.0),
            ws_url=os.environ.get("LP_GHANA_UNIFIED_WS_URL", "ws://localhost:9000"),
            status_file=os.environ.get("LP_GHANA_UNIFIED_STATUS_FILE", ""),
        )
        for key, value in overrides.items():
            if value is not None and hasattr(cfg, key):
                setattr(cfg, key, value)
        return cfg


# ---------------------------------------------------------------------------
# Status events
# ---------------------------------------------------------------------------
HEARD = "HEARD"
PARSED = "PARSED"
LIVE = "LIVE"
UNQUOTED = "UNQUOTED"   # Bible text spoken without a reference: staged only
ERROR = "ERROR"
INFO = "INFO"


@dataclass
class LiveEvent:
    stage: str
    text: str
    data: Dict[str, object] = field(default_factory=dict)
    ts: float = field(default_factory=time.time)

    def line(self) -> str:
        return f"[{self.stage:<5}] {self.text}"

    def to_dict(self) -> dict:
        return {"stage": self.stage, "text": self.text,
                "data": self.data, "ts": self.ts}


StatusCallback = Callable[[LiveEvent], None]


def default_status(event: LiveEvent) -> None:
    print(event.line(), flush=True)


class FileStatusSink:
    """Append status events as JSON lines so a parent dashboard can follow an
    embedded listener running in the LP Ghana child process."""

    def __init__(self, path: str):
        self.path = Path(path)

    def __call__(self, event: LiveEvent) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(event.to_dict(), ensure_ascii=False) + "\n")
        except Exception as exc:  # status reporting must never stop projection
            log.debug("status file write failed: %s", exc)


def combine_status(*callbacks: Optional[StatusCallback]) -> StatusCallback:
    sinks = [cb for cb in callbacks if callable(cb)]

    def emit(event: LiveEvent) -> None:
        for sink in sinks:
            try:
                sink(event)
            except Exception as exc:
                log.debug("status sink failed: %s", exc)

    return emit


# ---------------------------------------------------------------------------
# Continuous passage stream
# ---------------------------------------------------------------------------
class LivePassageStreamer:
    """Turn a continuous stream of ASR segments into resolved LIVE passages.

    Every segment is fed to the parser -- there is no trigger-word shortlist.
    A short rolling window lets references split across speech segments still
    resolve (e.g. ``Yohane ti 3`` + ``nkyekyem 16``). A chapter-only reference
    is held briefly so the following verse segment can complete it instead of
    projecting verse 1 too early. An exact-repeat cooldown stops natural
    repetition from spamming the live controller.
    """

    def __init__(self, config: UnifiedConfig, status: StatusCallback,
                 project_live: Callable[..., Dict[str, object]],
                 max_chars: int = 320) -> None:
        self.config = config
        self.status = status
        self.project_live = project_live
        self.max_chars = max(80, int(max_chars))
        self.buffer = ""
        self._last_key: Optional[Tuple[object, ...]] = None
        self._last_time = 0.0
        # no_reference | awaiting_verse | duplicate | projected
        self.last_outcome = ""
        self._lock = threading.RLock()
        self._pending: Optional[Tuple[object, object]] = None
        self._pending_timer: Optional[threading.Timer] = None
        self._buffer_locked = False     # last buffer was already projected
        self._closed = False
        # Counters are authoritative: timer-driven flushes also count.
        self.projected_count = 0
        self.duplicate_count = 0
        self.no_reference_count = 0
        self.awaiting_count = 0
        self.failed_count = 0
        self.unquoted_count = 0
        self.unquoted_duplicate_count = 0
        self._unquoted_key = None
        self._unquoted_time = 0.0
        # Language reported by the ASR for the latest chunk. 'ak' forces the
        # Akan (Twerɛ Kronkron) Bible; anything else keeps parser/default.
        self._asr_language: Optional[str] = None

    def close(self) -> None:
        """Cancel a pending chapter flush; called when the listener stops."""
        with self._lock:
            self._closed = True
            if self._pending_timer is not None:
                self._pending_timer.cancel()
                self._pending_timer = None
            self._pending = None

    @staticmethod
    def _key(match) -> Tuple[object, ...]:
        return (match.book_reference_id, match.chapter, match.verse,
                getattr(match, "end_verse", None))

    @staticmethod
    def _resolve_text(match, config: UnifiedConfig) -> str:
        """Resolve real passage text from local KJV / Akan Bible datasets."""
        try:
            import verse_lookup
            root = paths.bundled_dir()
            language = getattr(match, "language", "en") or "en"
            translation = language if language in ("ak", "akuapem") else "en"
            akan_mode = translation in ("ak", "akuapem")
            text = verse_lookup.reference_text(
                match, translation=translation, project_root=root)
            if akan_mode:
                # Akan projections are Twi-only: no English fallback and no
                # dual-language joining, even if the config requests dual.
                return text.strip()
            if getattr(match, "dual", False):
                english = verse_lookup.reference_text(
                    match, translation="en", project_root=root)
                akan = verse_lookup.reference_text(
                    match, translation="ak", project_root=root)
                parts = [part for part in (english, akan) if part]
                if parts:
                    text = "\n".join(parts)
            return text.strip()
        except Exception as exc:
            log.debug("Passage text lookup failed: %s", exc)
            return ""

    def _parse(self, candidate: str):
        import scripture_parser as parser_module
        match, intent = parser_module.parse_with_intent(
            candidate[-self.max_chars:],
            dialect=self.config.dialect,
            threshold=parser_module.FUZZY_THRESHOLD)
        lang = getattr(self, "_asr_language", None)
        if match is not None and lang in (
                "ak", "akan", "twi", "asante_twi", "akuapem"):
            # Akan Whisper confirmed Twi speech: the projection must use the
            # full Twerɛ Kronkron Bible, regardless of the book-name spelling
            # the parser happened to match (English names stay common in Twi).
            match.language = "ak"
        return match, intent

    def _cancel_pending(self) -> None:
        with self._lock:
            if self._pending_timer is not None:
                self._pending_timer.cancel()
                self._pending_timer = None
            self._pending = None

    def _schedule_pending(self, match, intent) -> None:
        with self._lock:
            if self._pending_timer is not None:
                self._pending_timer.cancel()
            self._pending = (match, intent)
            self._buffer_locked = False
            grace = max(0.0, float(self.config.chapter_grace_seconds))
            self._pending_timer = threading.Timer(grace, self._flush_pending)
            self._pending_timer.daemon = True
            self._pending_timer.start()

    def flush_pending(self) -> Optional[Dict[str, object]]:
        """Project a held chapter-only reference when the stream ends."""
        return self._flush_pending()

    def _flush_pending(self) -> Optional[Dict[str, object]]:
        with self._lock:
            if self._closed:
                return None
            pending = self._pending
            self._pending = None
            self._pending_timer = None
        if pending is None:
            return None
        match, intent = pending
        try:
            return self._project(match, intent)
        except Exception as exc:
            self.status(LiveEvent(ERROR, f"Chapter projection failed: {exc}"))
            self.failed_count += 1
            return None

    def _match_unquoted(self, candidates) -> None:
        """Detect a Bible verse quoted without any spoken reference.

        These are reported in their own window and are NEVER projected to the
        live controller automatically - an operator decides whether to push.
        """
        try:
            import verse_lookup
            root = paths.bundled_dir()
            dialect = str(getattr(self.config, "dialect", "en") or "").strip().casefold()
            asr_lang = str(getattr(self, "_asr_language", "") or "").strip().casefold()
            twi_dialects = ("ak", "akan", "twi", "asante_twi", "akuapem",
                            "akuapem_twi", "asante")
            if asr_lang in twi_dialects or "twi" in asr_lang or "akan" in asr_lang:
                translations = ("ak",)
            elif asr_lang in ("en", "eng", "english"):
                translations = ("en",)
            elif dialect in twi_dialects or "twi" in dialect or "akan" in dialect:
                # No ASR language tag (legacy callers): keep both for spoken
                # quote detection only. These are staged, never auto-projected.
                translations = ("ak", "en")
            else:
                translations = ("en",)
            quote = None
            for candidate in candidates:
                for translation in translations:
                    found = verse_lookup.match_spoken_verse(
                        candidate, translation=translation, project_root=root)
                    if found is not None and (quote is None or found.score > quote.score):
                        quote = found
            if quote is None:
                return
            key = (quote.book_id, quote.chapter, quote.verse, quote.translation)
            now = time.monotonic()
            if key == getattr(self, "_unquoted_key", None) and \
                    (now - getattr(self, "_unquoted_time", 0.0)) < \
                    max(self.config.cooldown, 3.0):
                self.unquoted_duplicate_count += 1
                return
            self._unquoted_key, self._unquoted_time = key, now
            self.last_outcome = "unquoted"
            self.unquoted_count += 1
            self.status(LiveEvent(
                UNQUOTED, f"Spoken Scripture detected: {quote.reference}",
                {"reference": quote.reference,
                 "book": quote.book,
                 "book_id": quote.book_id,
                 "chapter": quote.chapter,
                 "verse": quote.verse,
                 "translation": quote.translation,
                 "passage_text": quote.text,
                 "spoken": quote.spoken,
                 "score": quote.score}))
        except Exception as exc:
            log.debug("Unquoted verse match failed: %s", exc)

    def _project(self, match, intent) -> Optional[Dict[str, object]]:
        key = self._key(match)
        now = time.monotonic()
        if key == self._last_key and (now - self._last_time) < self.config.cooldown:
            self.last_outcome = "duplicate"
            self.duplicate_count += 1
            self.status(LiveEvent(
                INFO,
                f"Duplicate suppressed: {match.search_text} "
                f"({now - self._last_time:.1f}s)",
                {"reference": match.search_text}))
            return None
        self._last_key, self._last_time = key, now
        self.last_outcome = "projected"
        self.projected_count += 1
        self._buffer_locked = True
        passage_text = self._resolve_text(match, self.config)
        try:
            result = self.project_live(match, intent, passage_text=passage_text)
        except Exception:
            self.failed_count += 1
            raise
        if not isinstance(result, dict) or not result.get("ok"):
            self.failed_count += 1
        return result

    def process_transcript_chunk(self, text: str,
                                 language: Optional[str] = None) -> Optional[Dict[str, object]]:
        cleaned = str(text or "").strip()
        self.last_outcome = ""
        if not cleaned:
            return None
        self._asr_language = str(language or "").strip().casefold() or None

        # Prefer a complete reference in the new segment so a fresh book is
        # never hidden behind an older one still in the rolling buffer. After
        # a projection the buffer is locked: ordinary filler words must not
        # re-trigger the same reference. Only explicit continuation markers
        # ("to 30", "nkyekyem 16") are allowed to extend it.
        candidates = [cleaned]
        first_word = cleaned.split()[0].casefold().strip(".,!?")
        continuation = first_word in {
            "to", "through", "until", "till", "thru", "minus", "dash", "and",
            "kosi", "kopem", "pem", "de", "ko", "nkyekyem", "nkyekyɛm",
        }
        if self.buffer and (not self._buffer_locked or continuation):
            candidates.append(f"{self.buffer} {cleaned}".strip())
        parsed_results = []
        for candidate in candidates:
            if not candidate:
                continue
            parsed = self._parse(candidate)
            if parsed[0] is not None:
                parsed_results.append(parsed)

        explicit = next((p for p in parsed_results
                         if not getattr(p[0], "verse_inferred", False)), None)
        match, intent = explicit or (parsed_results[0] if parsed_results
                                     else (None, None))
        # Keep the tail so a range completed in the next segment still parses.
        self.buffer = cleaned[-self.max_chars:]

        if match is None:
            self.last_outcome = "no_reference"
            self.no_reference_count += 1
            self._match_unquoted(candidates)
            return None

        if getattr(match, "verse_inferred", False):
            # "Yohane ti 3" may become "Yohane ti 3 nkyekyem 16" one segment
            # later. Hold it briefly instead of projecting verse 1 too early.
            self.last_outcome = "awaiting_verse"
            self.awaiting_count += 1
            self.status(LiveEvent(
                INFO, f"Chapter reference heard: {match.search_text}; "
                      "waiting for verse ...",
                {"reference": match.search_text}))
            self._schedule_pending(match, intent)
            return None

        self._cancel_pending()
        return self._project(match, intent)


# ---------------------------------------------------------------------------
# LP Ghana LIVE projection
# ---------------------------------------------------------------------------
class LiveProjector:
    """One LIVE-only entry point with embedded and HTTP transports."""

    def __init__(self, config: UnifiedConfig, status: StatusCallback):
        self.config = config
        self.status = status
        self.dispatcher = None
        self.embedded_ready = False
        self.online = False
        self.last_result: Dict[str, object] = {}

    def _emit(self, stage: str, text: str, **data) -> None:
        self.status(LiveEvent(stage, text, data))

    # -- preparation --------------------------------------------------------
    def prepare(self, wait_seconds: Optional[float] = None) -> Dict[str, object]:
        """Wait for LP Ghana and authenticate once. Never raises.

        ``wait_seconds`` lets a scripted/mock run fail fast when LP Ghana is
        offline instead of blocking the UI for the full production timeout.
        """
        if self.config.embedded:
            return self._prepare_embedded()
        return self._prepare_http(wait_seconds)

    def _prepare_embedded(self) -> Dict[str, object]:
        try:
            from openlp.core.common.registry import Registry
            live = Registry().get("live_controller")
            self.embedded_ready = live is not None
            self.online = self.embedded_ready
            state = {"embedded": True, "live_controller": self.embedded_ready}
            self._emit(INFO if self.embedded_ready else ERROR,
                       "Embedded LP Ghana live controller "
                       f"{'ready' if self.embedded_ready else 'not registered yet'}",
                       **state)
            if not self.embedded_ready:
                # bootstrap_completion has not run yet; the projection call
                # itself will be queued by project_reference_threadsafe().
                self.embedded_ready = True
                state["live_controller"] = "pending"
            return state
        except Exception as exc:
            self._emit(ERROR, f"Embedded LP Ghana import failed: {exc}")
            return {"embedded": True, "error": str(exc)}

    def _make_dispatcher(self):
        import lp_dispatcher as dispatcher_module

        if self.dispatcher is None:
            self.dispatcher = dispatcher_module.LPGhanaDispatcher(
                self.config.host, token=self.config.token,
                username=self.config.username, password=self.config.password,
                auth=self.config.auth, timeout=self.config.timeout,
                cooldown_seconds=self.config.cooldown, dry_run=self.config.dry_run,
                dual=self.config.dual, auto_login=True, fallback_to_plugins=True,
                english_bible=self.config.english_bible,
                akan_bible=self.config.akan_bible,
                console=lambda line: self._emit(INFO, line))
        return self.dispatcher

    def _prepare_http(self, wait_seconds: Optional[float] = None) -> Dict[str, object]:
        if self.config.dry_run:
            self.online = True
            self._emit(INFO, "DRY-RUN enabled: no HTTP request will be sent")
            return {"dry_run": True, "connected": False}
        self._emit(INFO, f"Connecting to LP Ghana API at {self.config.host} ...")
        wait = (self.config.api_wait_seconds if wait_seconds is None
                else min(max(0.0, wait_seconds), self.config.api_wait_seconds))
        deadline = time.monotonic() + wait
        while True:
            disp = self._make_dispatcher()
            try:
                state = disp.prepare()
            except Exception as exc:
                state = {"connected": False, "error": str(exc)}
            if state.get("connected"):
                self.online = True
                self._emit(INFO, "LP Ghana API connected"
                           + (" (authentication token acquired)"
                              if state.get("authenticated") else "")
                           + ("; bibles plugin active"
                              if state.get("bibles_plugin") else ""))
                return state
            if time.monotonic() >= deadline:
                detail = state.get("error") or f"no response from {self.config.host}"
                self.online = False
                self._emit(ERROR, "LP Ghana API offline/unreachable: "
                           f"{detail}. Start LP Ghana (Remote API port 4316) "
                           "or enable dry-run for a scripted test.")
                return state
            time.sleep(0.5)

    # -- projection ---------------------------------------------------------
    def project(self, match, intent=None,
                passage_text: Optional[str] = None,
                highlights: Optional[List[str]] = None,
                emphasis_tag: Optional[str] = None) -> Dict[str, object]:
        """Load the verse into LP Ghana and force it to the LIVE controller."""
        if passage_text is None:
            passage_text = LivePassageStreamer._resolve_text(match, self.config)
        reference = {
            "book": match.book,
            "chapter": int(match.chapter),
            "verse": int(match.verse),
            "end_verse": match.end_verse,
        }
        label = match.search_text
        akan = getattr(match, "akan_display", "")
        language = getattr(match, "language", None) or "en"
        akan_language = str(language).strip().casefold() in (
            "ak", "akan", "twi", "asante_twi", "akuapem", "akuapem_twi")
        if akan_language:
            language = "ak"
        # Akan goes to the Live controller as a single Twi slide. Never let a
        # global dual setting put an English slide next to it.
        dual = (bool(self.config.dual or getattr(match, "dual", False))
                and not akan_language)
        self._emit(PARSED, f"Parsed verse: {label}"
                   + (f" ({akan})" if akan and akan != label else "")
                   + f" | language={language}"
                   + (f" | intent={getattr(intent, 'mode', '')}"
                      if intent is not None else ""),
                   reference=reference, language=language, dual=dual,
                   passage_text=passage_text)

        if self.config.dry_run:
            result = {"ok": True, "dry_run": True, "mode": "live",
                      "transport": "dry-run", "reference": label,
                      "message": "dry-run: no HTTP request sent"}
        elif self.config.embedded:
            result = self._project_embedded(
                reference, label, language, dual, highlights, emphasis_tag)
        else:
            result = self._project_http(
                match, reference, label, language, dual, highlights,
                emphasis_tag)

        self.last_result = result
        result["passage_text"] = passage_text or ""
        result["highlights"] = list(highlights or [])
        result["emphasis_tag"] = str(emphasis_tag or "y")
        if result.get("ok"):
            suffix = " [DRY-RUN]" if result.get("dry_run") else ""
            self._emit(LIVE, f"Sent to LP Ghana Live: {label} -> "
                       f"{result.get('message', 'live')}{suffix}", result=result)
        else:
            self._emit(ERROR, f"LP Ghana LIVE projection FAILED for {label}: "
                       f"{result.get('message', 'unknown error')}", result=result)
        return result

    def _project_embedded(self, reference, label, language, dual,
                          highlights=None, emphasis_tag=None) -> Dict[str, object]:
        try:
            from openlp.plugins.bibles.lib.listener.listener import (
                project_reference_threadsafe)
            payload = {
                "reference": reference,
                "preview": False,          # live_controller, never preview_controller
                "dual": dual,
                "language": language,
            }
            if highlights:
                payload["highlights"] = list(highlights)
                payload["emphasis_tag"] = str(emphasis_tag or "y")
            if self.config.version:
                payload["version"] = self.config.version
            if self.config.english_bible:
                payload["english_version"] = self.config.english_bible
            if self.config.akan_bible:
                payload["akan_version"] = self.config.akan_bible
            ok = bool(project_reference_threadsafe(**payload))
            return {"ok": ok, "mode": "live", "reference": label,
                    "transport": "embedded",
                    "message": "embedded live_controller via "
                               "project_reference_threadsafe" if ok else
                               "project_reference_threadsafe returned False"}
        except Exception as exc:
            return {"ok": False, "mode": "live", "reference": label,
                    "transport": "embedded", "message": str(exc)}

    def _project_http(self, match, reference, label, language, dual,
                      highlights=None, emphasis_tag=None) -> Dict[str, object]:
        import lp_dispatcher as dispatcher_module

        disp = self._make_dispatcher()
        try:
            # MODE_LIVE + ignore_cooldown: a detected verse always reaches the
            # projector; intent only affects reporting, never the target.
            res = disp.send(
                reference, dispatcher_module.MODE_LIVE,
                dual=dual, language=language, version=self.config.version,
                highlights=highlights, emphasis_tag=emphasis_tag,
                ignore_cooldown=True)
            result = {"ok": bool(res.ok), "mode": "live", "reference": label,
                      "transport": "http", "status_code": res.status_code,
                      "url": res.url, "message": res.message or res.label,
                      "payload": res.payload}
            if not res.ok:
                fallback = self._explicit_live_fallback(disp, label)
                if fallback.get("ok"):
                    result.update(ok=True, message=fallback["message"],
                                  transport="http-plugin-fallback")
            elif self.config.verify_live:
                verified = self._verify_live(disp, label)
                result["verified_live"] = verified.get("ok", False)
                if verified.get("summary"):
                    result["message"] += "; " + verified["summary"]
            return result
        except Exception as exc:
            return {"ok": False, "mode": "live", "reference": label,
                    "transport": "http", "message": str(exc)}

    @staticmethod
    def _explicit_live_fallback(disp, label) -> Dict[str, object]:
        """Older builds: search -> add -> go_live (the explicit LIVE chain)."""
        try:
            results = disp.search_bible(label)
            item_id = (results[0].get("id", 0) if results
                       and isinstance(results[0], dict) else 0)
            if not item_id:
                return {"ok": False, "message": "Bible search returned no item"}
            if disp.add_to_service(item_id) and disp.go_live(item_id):
                return {"ok": True, "message": f"live via plugin id={item_id}"}
            return {"ok": False, "message": f"plugin live failed for id={item_id}"}
        except Exception as exc:
            return {"ok": False, "message": str(exc)}

    @staticmethod
    def _verify_live(disp, label) -> Dict[str, object]:
        """Read back the live projection so 'Sent' is evidence-based."""
        try:
            response = disp._request("GET", "controller/live-item", retry=False)
            if not response or not response.ok:
                return {"ok": False, "summary": "live-item read-back unavailable"}
            body = response.json() or {}
            slide = body.get("slide") or {}
            text = slide.get("text") or slide.get("title") or ""
            return {"ok": bool(body.get("id") or text),
                    "summary": "verified on LIVE screen"
                    + (f": {str(text)[:90]}" if text else ""),
                    "body": body}
        except Exception as exc:
            return {"ok": False, "summary": f"live verification error: {exc}"}


def project_phrase(text: str, config: UnifiedConfig,
                   status: Optional[StatusCallback] = None) -> Dict[str, object]:
    """Convenience: one typed/spoken phrase -> resolved LIVE projection."""
    emit = status or default_status
    emit(LiveEvent(HEARD, f'Heard phrase: "{text}"'))
    projector = LiveProjector(config, emit)
    projector.prepare()
    streamer = LivePassageStreamer(
        config, emit,
        lambda match, intent, passage_text=None: projector.project(
            match, intent, passage_text=passage_text))
    result = streamer.process_transcript_chunk(text)
    if result is None:
        emit(LiveEvent(INFO, f"No scripture reference in: {text!r}"))
        return {"ok": False, "message": "no reference found", "reference": text}
    return result


# ---------------------------------------------------------------------------
# Listener orchestration
# ---------------------------------------------------------------------------
class UnifiedListener:
    """Start/stop-safe ASR -> parse -> LIVE loop. No PySide6 dependency."""

    def __init__(self, config: UnifiedConfig, status: Optional[StatusCallback] = None):
        self.config = config
        self.status = status or default_status
        self._stop = threading.Event()
        self._stt = None
        self._capture = None
        self._streamer = None
        self.projector = LiveProjector(config, self.status)

    def _emit(self, stage: str, text: str, **data) -> None:
        self.status(LiveEvent(stage, text, data))

    def stop(self) -> None:
        self._stop.set()
        if self._streamer is not None:
            # Cancel a chapter-only grace timer immediately, not only when the
            # listener thread reaches its finally block.
            self._streamer.close()
        if self._stt is not None:
            try:
                self._stt.stop()
            except Exception as exc:
                self._emit(INFO, f"ASR stop: {exc}")
        if self._capture is not None:
            try:
                self._capture.stop()
            except Exception:
                pass

    def _phrases(self) -> List[str]:
        import lp_ghana_listener as listener_module
        return list(self.config.phrases or listener_module.SELF_TEST_PHRASES)

    def _make_backend(self):
        """Return (stt, capture). Falls back cuda -> cpu -> scripted mock."""
        import lp_ghana_listener as listener_module

        backend = self.config.backend
        if backend == "mock":
            self._emit(INFO, f"Scripted/mock STT: {len(self._phrases())} phrases")
            return listener_module.MockSTT(self._phrases()), None
        if backend == "websocket":
            self._emit(INFO, f"WebSocket STT: {self.config.ws_url}")
            return listener_module.WebSocketSTT(self.config.ws_url), None
        if backend != "whisper":
            raise RuntimeError(f"unknown STT backend: {backend!r}")

        allow_download = _truth(
            os.environ.get("LP_GHANA_UNIFIED_ALLOW_MODEL_DOWNLOAD"), False)
        model = select_whisper_model(self.config.model,
                                    allow_download=allow_download)
        if model != self.config.model:
            self._emit(INFO, f"Whisper {self.config.model} is not cached locally; "
                       f"using cached {model} to avoid a multi-GB download "
                       "(set LP_GHANA_UNIFIED_ALLOW_MODEL_DOWNLOAD=1 to override)")

        attempts = [(self.config.device, model)]
        if self.config.device not in ("cpu",):
            attempts.append(("cpu", model))
        # Only add cached alternates - never trigger a surprise download.
        for alternate in cached_whisper_models():
            if alternate not in (m for _, m in attempts):
                attempts.append(("cpu", alternate))
        last_exc = None
        for device, model in attempts:
            try:
                self._emit(INFO, f"Loading faster-whisper {model} on "
                           f"{device}/{self.config.compute_type} ...")
                stt = listener_module.WhisperSTT(
                    model_size=model, device=device,
                    compute_type=self.config.compute_type,
                    language='en', no_vad=False, window_seconds=4.0,
                    overlap_seconds=1.0, max_pending_chunks=2,
                    console_output=False, akan_whisper=False,
                    english_only=True,
                    accent=os.environ.get('LP_GHANA_ENGLISH_ACCENT',
                                          'ghanaian'))
                capture = listener_module.MicrophoneCapture()
                self._emit(INFO, f"Whisper ready on {device}/{model} with microphone")
                return stt, capture
            except Exception as exc:
                last_exc = exc
                self._emit(INFO, f"Whisper on {device}/{model} unavailable: {exc}")
        if self.config.allow_mock_fallback:
            self._emit(INFO, "Falling back to scripted mock phrases "
                       "(set LP_GHANA_UNIFIED_STRICT_ASR=1 to disable)")
            return listener_module.MockSTT(self._phrases()), None
        raise RuntimeError(f"faster-whisper could not start: {last_exc}")

    def start(self) -> Dict[str, object]:
        """Blocking run. Call from a worker thread."""
        self._stop.clear()
        summary = {"heard": 0, "verses": 0, "live": 0, "errors": 0,
                   "duplicates": 0, "no_reference": 0, "awaiting_verse": 0}
        streamer = None
        self._streamer = None
        parse_errors = 0
        try:
            # Scripted replays are offline tests: do not block the UI for the
            # production API timeout when LP Ghana is not running. Real ASR
            # keeps the full wait so an auto-launched LP Ghana can finish
            # booting before the first verse arrives.
            api_wait = (3.0 if self.config.backend == "mock" and not self.config.embedded
                        else None)
            state = self.projector.prepare(api_wait)
            self._stt, self._capture = self._make_backend()
            if self._stop.is_set():
                return summary
            if self._capture is None:
                stream = self._stt.stream()
            else:
                stream = self._stt.stream(self._capture)
                self._capture.__enter__()
            streamer = LivePassageStreamer(
                self.config, self.status,
                lambda match, intent, passage_text=None: self.projector.project(
                    match, intent, passage_text=passage_text))
            self._streamer = streamer
            for text in stream:
                if self._stop.is_set():
                    break
                text = str(text).strip()
                if not text:
                    continue
                summary["heard"] += 1
                detected_language = getattr(text, "language", None)
                text = str(text).strip()
                self._emit(HEARD, f'Heard phrase: "{text}"',
                           phrase=text, language=detected_language)
                try:
                    streamer.process_transcript_chunk(
                        text, language=detected_language)
                except Exception as exc:
                    parse_errors += 1
                    self._emit(ERROR, f"Verse dispatch error: {exc}")
            if streamer is not None and not self._stop.is_set():
                # A final chapter-only utterance still deserves projection.
                streamer.flush_pending()
            if streamer is not None:
                # Counters include timer-driven chapter flushes.
                summary["verses"] = streamer.projected_count
                summary["duplicates"] = streamer.duplicate_count
                summary["no_reference"] = streamer.no_reference_count
                summary["awaiting_verse"] = streamer.awaiting_count
                summary["errors"] += streamer.failed_count + parse_errors
                summary["live"] = (streamer.projected_count
                                   - streamer.failed_count)
        except Exception as exc:
            summary["errors"] += 1
            self._emit(ERROR, f"Live listener stopped: {exc}")
        finally:
            self._stop.set()
            if streamer is not None:
                streamer.close()
                self._streamer = None
            try:
                if self._capture is not None:
                    self._capture.__exit__(None, None, None)
            except Exception:
                pass
            try:
                if self._stt is not None:
                    self._stt.stop()
            except Exception:
                pass
            self._emit(INFO, "Live listener stopped: "
                       f"{summary['heard']} heard, {summary['verses']} verses, "
                       f"{summary['live']} sent LIVE, "
                       f"{summary['duplicates']} duplicates suppressed, "
                       f"{summary['errors']} errors")
        return summary


# ---------------------------------------------------------------------------
# Embedded mode: register the listener inside the LP Ghana process
# ---------------------------------------------------------------------------
def embedded_environment(settings: Optional[dict] = None,
                         status_file: str = "") -> Dict[str, str]:
    """Environment for the LP Ghana child that hosts the embedded listener.

    The dashboard's single Start control configures the listener once. These
    variables carry that configuration into the LP Ghana process so its
    ``bootstrap_completion`` callback builds the *same* backend, dialect and
    scripted phrases, and reports status back to the dashboard JSON-lines log.
    """
    settings = settings or {}
    env: Dict[str, str] = {
        "LP_GHANA_UNIFIED_AUTOSTART": "1",
        "PYTHONIOENCODING": "utf-8",
    }
    mapping = {
        "backend": "LP_GHANA_UNIFIED_BACKEND",
        "model": "LP_GHANA_UNIFIED_MODEL",
        "device": "LP_GHANA_UNIFIED_DEVICE",
        "compute_type": "LP_GHANA_UNIFIED_COMPUTE_TYPE",
        "dialect": "LP_GHANA_UNIFIED_DIALECT",
        "ws_url": "LP_GHANA_UNIFIED_WS_URL",
        "cooldown": "LP_GHANA_UNIFIED_COOLDOWN",
        "chapter_grace_seconds": "LP_GHANA_UNIFIED_CHAPTER_GRACE",
    }
    for key, variable in mapping.items():
        value = settings.get(key)
        if value not in (None, ""):
            env[variable] = str(value)
    phrases = settings.get("phrases") or []
    if isinstance(phrases, str):
        phrases = [p.strip() for p in phrases.replace("\n", "|").split("|")
                   if p.strip()]
    if phrases:
        env["LP_GHANA_UNIFIED_PHRASES"] = "|".join(str(p) for p in phrases)
    if status_file:
        env["LP_GHANA_UNIFIED_STATUS_FILE"] = str(status_file)
    return env


def install_embedded_listener(config: Optional[UnifiedConfig] = None) -> bool:
    """Call inside the --run-lp-ghana process BEFORE openlp starts.

    Registers a ``bootstrap_completion`` callback so all OpenLP registries
    (live_controller, bibles plugin) exist before the first projection.
    """
    from openlp.core.common.registry import Registry

    cfg = config or UnifiedConfig.from_env()
    cfg.embedded = True
    status = combine_status(default_status,
                            FileStatusSink(cfg.status_file) if cfg.status_file else None)
    autostart = cfg.autostart or _truth(
        os.environ.get("LP_GHANA_UNIFIED_AUTOSTART"))

    def _on_bootstrap_completion():
        if not autostart:
            status(LiveEvent(INFO, "Embedded listener installed (autostart off). "
                             "Set LP_GHANA_UNIFIED_AUTOSTART=1 to start it."))
            return
        status(LiveEvent(INFO, "Starting embedded LP Ghana AI live listener"))
        worker = threading.Thread(target=UnifiedListener(cfg, status).start,
                                  name="LPGhanaUnifiedListener", daemon=True)
        worker.start()

    Registry().register_function("bootstrap_completion", _on_bootstrap_completion)
    log.info("embedded listener installed inside LP Ghana")
    return True


def wait_for_api(host: str, timeout: float = 30.0) -> bool:
    """Poll /api/v2/core/system; returns True if LP Ghana is reachable."""
    import lp_dispatcher as dispatcher_module

    deadline = time.monotonic() + max(0.0, timeout)
    while True:
        disp = dispatcher_module.LPGhanaDispatcher(host, timeout=2.0)
        if disp.check_connection().get("connected"):
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.5)


# ---------------------------------------------------------------------------
# CLI (verification / headless runs)
# ---------------------------------------------------------------------------
def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    p.add_argument("--check", action="store_true",
                   help="offline parse -> LIVE projection self-check (no HTTP)")
    p.add_argument("--mock", action="store_true", help="use scripted phrases")
    p.add_argument("--whisper", action="store_true", help="use faster-whisper + mic")
    p.add_argument("--phrases", nargs="*", default=[], help="scripted phrases")
    p.add_argument("--dry-run", action="store_true", help="never send HTTP")
    p.add_argument("--host", default=None, help="LP Ghana API base URL")
    return p


def main(argv=None) -> int:
    args = build_arg_parser().parse_args(argv)
    cfg = UnifiedConfig.from_env()
    if args.mock:
        cfg.backend = "mock"
    if args.whisper:
        cfg.backend = "whisper"
    if args.phrases:
        cfg.phrases = args.phrases
    if args.dry_run:
        cfg.dry_run = True
    if args.host:
        cfg.host = args.host
    if args.check:
        cfg.backend, cfg.dry_run = "mock", True
        result = project_phrase("Yenkan Yohane ti 3 nkyekyem 16", cfg)
        ok = bool(result.get("ok")) and result.get("reference") == "John 3:16"
        print("UNIFIED CHECK:", "PASSED" if ok else "FAILED", json.dumps(
            result, ensure_ascii=False, default=str))
        return 0 if ok else 1
    UnifiedListener(cfg).start()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
