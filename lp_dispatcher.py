# -*- coding: utf-8 -*-
"""
LP Ghana API Dispatcher
=======================

The HTTP boundary between the fuzzy Scripture parser and LP Ghana's local
Remote API v2.  It owns *all* network concerns so the master pipeline
(``run_lp_ghana_ai.py``) can stay non-blocking and testable.

Verified endpoints (read from ``lp_ghana_src/openlp/core/api/versions/v2/``)
--------------------------------------------------------------------------
    GET  /api/v2/core/system             -> {"login_required": bool, "api_version": 2, ...}
    GET  /api/v2/core/plugins           -> [{"key": "bibles", "name": "Bibles"}, ...]
    POST /api/v2/core/login             -> {"token": "<raw token>"}
    POST /api/v2/controller/display-bible  -> 204 (structured reference, added earlier)
    GET  /api/v2/plugins/bibles/search  -> [{"id": ..., ...}, ...]
    POST /api/v2/plugins/bibles/add     -> 204
    POST /api/v2/plugins/bibles/live    -> 204

Authentication
--------------
``@login_required`` in ``openlp/core/api/lib.py`` compares the **raw**
``Authorization`` header against ``Registry().get('authentication_token')``.
There is no ``Bearer`` prefix.  When ``api/authentication enabled`` is False
(the shipped default) no header is needed at all.  This module therefore:

* probes ``/core/system`` (undecorated, so it always answers) to learn whether
  authentication is enabled;
* only calls ``/core/login`` when credentials were supplied and are needed;
* sends unauthenticated requests otherwise.

Credentials are read, in increasing priority, from an optional JSON config
file, a ``.env`` file, and the process environment.  CLI flags win over all.

     LP_GHANA_API_HOST        http://localhost:4316/api/v2/
     LP_GHANA_API_TOKEN       raw token (skip login entirely)
     LP_GHANA_API_USERNAME    default "openlp"
     LP_GHANA_API_PASSWORD    default "password"
     LP_GHANA_API_AUTH        auto | on | off      (default auto)
     LP_GHANA_API_TIMEOUT     seconds (default 5)
     LP_GHANA_API_COOLDOWN    seconds (default 8)
     LP_GHANA_DUAL_BIBLES     true / false
     LP_GHANA_ENGLISH_BIBLE   optional explicit version name
     LP_GHANA_AKAN_BIBLE      optional explicit version name

Live vs Preview
---------------
``send_live()``    -> POST /controller/display-bible with ``target: "live"``
``send_preview()`` -> POST /controller/display-bible with ``target: "preview"``

``target`` is honoured by the patched LP Ghana controller (it routes the
generated service item to ``preview_controller`` instead of ``live_controller``
but is marshalled onto the GUI thread by the same
``project_reference_threadsafe`` helper).  On an older LP Ghana build that
rejects ``target``, preview falls back to the verified plugin endpoints
``/plugins/bibles/search`` + ``/plugins/bibles/add``.

Quick start
-----------
    python lp_dispatcher.py --check
    python lp_dispatcher.py --test
    python lp_dispatcher.py --text "Yohane 3:16" --mode preview --dry-run
    python lp_dispatcher.py --text "Turn to John 3:16" --mode live
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import urlparse

import paths

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
DEFAULT_API_HOST = 'http://localhost:4316'
DEFAULT_API_BASE = f'{DEFAULT_API_HOST}/api/v2/'
DEFAULT_TIMEOUT = 5.0
DEFAULT_COOLDOWN_SECONDS = 8.0

SYSTEM_ENDPOINT = 'core/system'
PLUGINS_ENDPOINT = 'core/plugins'
LOGIN_ENDPOINT = 'core/login'
DISPLAY_BIBLE_ENDPOINT = 'controller/display-bible'
THEME_ENDPOINT = 'controller/theme'
THEME_RELOAD_ENDPOINT = 'controller/themes/reload'
BIBLE_SEARCH_ENDPOINT = 'plugins/bibles/search'
BIBLE_ADD_ENDPOINT = 'plugins/bibles/add'
BIBLE_LIVE_ENDPOINT = 'plugins/bibles/live'

MODE_LIVE = 'live'
MODE_PREVIEW = 'preview'
MODES = (MODE_LIVE, MODE_PREVIEW)

ENV_HOST = 'LP_GHANA_API_HOST'
ENV_TOKEN = 'LP_GHANA_API_TOKEN'
ENV_USERNAME = 'LP_GHANA_API_USERNAME'
ENV_PASSWORD = 'LP_GHANA_API_PASSWORD'
ENV_AUTH = 'LP_GHANA_API_AUTH'
ENV_TIMEOUT = 'LP_GHANA_API_TIMEOUT'
ENV_COOLDOWN = 'LP_GHANA_API_COOLDOWN'
ENV_DUAL = 'LP_GHANA_DUAL_BIBLES'
ENV_ENGLISH_BIBLE = 'LP_GHANA_ENGLISH_BIBLE'
ENV_AKAN_BIBLE = 'LP_GHANA_AKAN_BIBLE'

DEFAULT_DOTENV = '.env'
DEFAULT_CONFIG = 'lp_ghana_ai.json'


def _as_bool(value: Any, default: Optional[bool] = None) -> Optional[bool]:
    if value is None or value == '':
        return default
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in ('1', 'true', 'yes', 'on', 'enabled'):
        return True
    if text in ('0', 'false', 'no', 'off', 'disabled'):
        return False
    if text in ('auto', 'detect', ''):
        return None
    return default


def _as_float(value: Any, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _parse_dotenv(path: str) -> Dict[str, str]:
    """Minimal ``KEY=VALUE`` reader; no python-dotenv dependency required."""
    values: Dict[str, str] = {}
    try:
        with open(path, 'r', encoding='utf-8-sig') as handle:
            for raw in handle:
                line = raw.strip()
                if not line or line.startswith('#'):
                    continue
                if line.startswith('export '):
                    line = line[7:].strip()
                if '=' not in line:
                    continue
                key, value = line.split('=', 1)
                key = key.strip()
                value = value.strip().strip('"').strip("'")
                if key:
                    values[key] = value
    except (OSError, UnicodeError):
        pass
    return values


def load_config(dotenv_path: Optional[str] = DEFAULT_DOTENV,
                config_path: Optional[str] = DEFAULT_CONFIG,
                environ: Optional[Dict[str, str]] = None,
                search_paths: Tuple[str, ...] = ()) -> Dict[str, str]:
    """Merge JSON config < ``.env`` < process environment.

    ``search_paths`` lets callers place config next to a specific entrypoint;
    the current working directory and this file's directory are always tried.
    """
    here = os.path.dirname(os.path.abspath(__file__))
    roots = tuple(search_paths) + (os.getcwd(), here)
    if paths.is_frozen():
        roots = (str(paths.user_data_root() / 'config'),
                 str(paths.bundled_root())) + roots
    merged: Dict[str, str] = {}

    if config_path:
        for root in roots:
            candidate = config_path if os.path.isabs(config_path) else os.path.join(root, config_path)
            if not os.path.isfile(candidate):
                continue
            try:
                with open(candidate, 'r', encoding='utf-8-sig') as handle:
                    data = json.load(handle)
                if isinstance(data, dict):
                    merged.update({str(k): str(v) for k, v in data.items() if v is not None})
            except (OSError, UnicodeError, ValueError):
                pass
            break

    if dotenv_path:
        for root in roots:
            candidate = dotenv_path if os.path.isabs(dotenv_path) else os.path.join(root, dotenv_path)
            if os.path.isfile(candidate):
                merged.update(_parse_dotenv(candidate))
                break

    env = dict(os.environ if environ is None else environ)
    for key, value in env.items():
        if key.startswith('LP_GHANA_') and value is not None:
            merged[key] = value
    return merged


@dataclass
class DispatcherConfig:
    """Everything the dispatcher needs, resolved from config/env/CLI."""
    host: str = DEFAULT_API_BASE
    token: Optional[str] = None
    username: str = ''
    password: str = ''
    auth: Optional[bool] = None            # None = auto-detect via /core/system
    timeout: float = DEFAULT_TIMEOUT
    cooldown: float = DEFAULT_COOLDOWN_SECONDS
    dry_run: bool = False
    dual: bool = False
    english_bible: str = ''
    akan_bible: str = ''
    require_explicit_verse: bool = False

    @classmethod
    def from_env(cls, **overrides) -> 'DispatcherConfig':
        cfg = load_config()
        auth = _as_bool(cfg.get(ENV_AUTH), None)
        obj = cls(
            host=cfg.get(ENV_HOST, DEFAULT_API_BASE),
            token=cfg.get(ENV_TOKEN) or None,
            username=cfg.get(ENV_USERNAME, ''),
            password=cfg.get(ENV_PASSWORD, ''),
            auth=auth,
            timeout=_as_float(cfg.get(ENV_TIMEOUT), DEFAULT_TIMEOUT),
            cooldown=_as_float(cfg.get(ENV_COOLDOWN), DEFAULT_COOLDOWN_SECONDS),
            dual=bool(_as_bool(cfg.get(ENV_DUAL), False)),
            english_bible=cfg.get(ENV_ENGLISH_BIBLE, ''),
            akan_bible=cfg.get(ENV_AKAN_BIBLE, ''),
        )
        for key, value in overrides.items():
            if value is not None and hasattr(obj, key):
                setattr(obj, key, value)
        return obj


def _normalise_base(host: str) -> str:
    """Accept ``localhost:4316``, a bare host, or a full ``/api/v2/`` URL."""
    text = (host or DEFAULT_API_BASE).strip().rstrip('/')
    if not text:
        text = DEFAULT_API_HOST
    if '://' not in text:
        text = 'http://' + text
    if not text.endswith('/api/v2'):
        text += '/api/v2'
    return text + '/'


# ---------------------------------------------------------------------------
# Result / lightweight response stand-in
# ---------------------------------------------------------------------------
@dataclass
class DispatchResult:
    """Outcome of one dispatch attempt, suitable for the terminal dashboard."""
    ok: bool
    mode: str
    reference: str = ''
    status_code: Optional[int] = None
    message: str = ''
    suppressed: bool = False
    dry_run: bool = False
    url: str = ''
    payload: Dict[str, Any] = field(default_factory=dict)
    latency_ms: float = 0.0

    @property
    def label(self) -> str:
        if self.suppressed:
            return 'SUPPRESSED (cooldown)'
        if self.dry_run:
            return 'DRY-RUN'
        if self.ok:
            return f'HTTP {self.status_code}'
        return f'FAILED ({self.message or f"HTTP {self.status_code}"})'

    def to_dict(self) -> dict:
        return {
            'ok': self.ok, 'mode': self.mode, 'reference': self.reference,
            'status_code': self.status_code, 'message': self.message,
            'suppressed': self.suppressed, 'dry_run': self.dry_run,
            'url': self.url, 'payload': self.payload,
            'latency_ms': round(self.latency_ms, 2), 'label': self.label,
        }


class _Response:
    """Tiny adapter so dry-run and tests do not need ``requests.Response``."""

    def __init__(self, status_code: int = 204, body: Any = None, text: str = ''):
        self.status_code = status_code
        self._body = body if body is not None else {}
        self.text = text or ('' if body is None else json.dumps(body))

    @property
    def ok(self) -> bool:
        return 200 <= self.status_code < 300

    def json(self):
        return self._body


# ---------------------------------------------------------------------------
# Dispatcher
# ---------------------------------------------------------------------------
class LPGhanaDispatcher:
    """Thread-safe LP Ghana Remote API v2 client with an 8 s dedupe cooldown."""

    def __init__(self, base_url: str = DEFAULT_API_BASE, *, token: Optional[str] = None,
                 username: str = '', password: str = '', auth: Optional[bool] = None,
                 timeout: float = DEFAULT_TIMEOUT,
                 cooldown_seconds: float = DEFAULT_COOLDOWN_SECONDS,
                 dry_run: bool = False, dual: bool = False,
                 english_bible: str = '', akan_bible: str = '',
                 auto_login: bool = True, fallback_to_plugins: bool = True,
                 session=None, clock: Callable[[], float] = time.monotonic,
                 console: Optional[Callable[[str], None]] = None):
        self.base_url = _normalise_base(base_url)
        self.token = token or None
        self.username = username or ''
        self.password = password or ''
        self.auth_override = auth
        self.timeout = max(0.1, float(timeout))
        self.cooldown_seconds = max(0.0, float(cooldown_seconds))
        self.dry_run = bool(dry_run)
        self.dual = bool(dual)
        self.english_bible = english_bible or ''
        self.akan_bible = akan_bible or ''
        self.auto_login = bool(auto_login)
        self.fallback_to_plugins = bool(fallback_to_plugins)
        self._session = session
        self._clock = clock
        self._console = console or (lambda _line: None)
        self._lock = threading.Lock()
        # Connection/auth state is written from projection, theme and probe
        # workers concurrently. Keep it separate from the cooldown lock so a
        # status read can never interleave with a token update.
        self._state_lock = threading.RLock()
        self._last_sent: Dict[Tuple[Any, ...], float] = {}
        self._requests = None
        # requests.Session is NOT thread-safe. Store loopback sessions per
        # calling thread so the theme worker, listener and GUI probes cannot
        # corrupt urllib3's native connection pool.
        self._thread_local = threading.local()

        self.connected = False
        self.auth_required = False
        self.target_supported = False
        self.system_info: Dict[str, Any] = {}
        self.active_plugins: list = []
        self.last_result: Optional[DispatchResult] = None
        self.stats = {MODE_LIVE: 0, MODE_PREVIEW: 0, 'suppressed': 0, 'errors': 0}

    # -- infrastructure -----------------------------------------------------
    def url(self, endpoint: str) -> str:
        return self.base_url + endpoint.lstrip('/')

    def _http(self):
        if self._session is not None:
            return self._session
        if self._requests is None:
            try:
                import requests
            except ImportError as exc:  # pragma: no cover - optional dependency
                raise RuntimeError('The "requests" package is required to call the '
                                   'LP Ghana Remote API. Install it or use --dry-run.') from exc
            self._requests = requests
        # LP Ghana's Remote API is local. A machine-wide HTTP_PROXY would
        # otherwise swallow loopback requests (and can add seconds of latency
        # to every probe), so bypass environment proxies for loopback hosts.
        hostname = (urlparse(self.base_url).hostname or '').lower()
        if hostname in ('localhost', '127.0.0.1', '::1'):
            session = getattr(self._thread_local, 'session', None)
            if session is None:
                session = self._requests.Session()
                session.trust_env = False
                self._thread_local.session = session
            return session
        # For a non-loopback host there is no shared Session state to corrupt.
        return self._requests

    def _headers(self) -> Dict[str, str]:
        headers = {'Content-Type': 'application/json', 'Accept': 'application/json'}
        if self.token:
            # LP Ghana's @login_required compares the raw header to the raw token.
            headers['Authorization'] = self.token
        return headers

    def _request(self, method: str, endpoint: str, *, params=None,
                 json_body=None, retry: bool = True) -> Optional[_Response]:
        """One HTTP call. Returns ``None`` on transport failure, never raises."""
        url = self.url(endpoint)
        if self.dry_run:
            if method == 'GET':
                return _Response(200, {SYSTEM_ENDPOINT: {}}) if endpoint == SYSTEM_ENDPOINT else _Response(200, [])
            return _Response(204, {})
        try:
            http = self._http()
            response = http.request(method, url, params=params, json=json_body,
                                    headers=self._headers(), timeout=self.timeout)
        except Exception as exc:
            self._console(f'[API] {method} {url} failed: {exc}')
            return None
        status = getattr(response, 'status_code', 0)
        text = getattr(response, 'text', '') or ''
        body = None
        try:
            body = response.json()
        except Exception:
            body = None
        # A 401 means the token expired or auth was switched on. Log in once
        # and retry the same call with the fresh raw token.
        if status == 401 and retry and self.auto_login and self.login():
            return self._request(method, endpoint, params=params,
                                 json_body=json_body, retry=False)
        return _Response(status, body if body is not None else {}, text)

    # -- connection / auth --------------------------------------------------
    def check_connection(self) -> Dict[str, Any]:
        """Probe the unauthenticated /core/system endpoint and plugin list."""
        with self._state_lock:
            if self.dry_run:
                self.connected = False
                self.auth_required = False
                self.target_supported = True
                self.system_info = {'dry_run': True, 'api_version': 2,
                                    'display_bible_target': True}
                self.active_plugins = []
                return self.system_info
            response = self._request('GET', SYSTEM_ENDPOINT, retry=False)
            if response is None or not response.ok:
                self.connected = False
                self.system_info = {}
                self._console(f'[API] LP Ghana is not reachable at {self.base_url}')
                return {}
            info = response.json() if isinstance(response.json(), dict) else {}
            self.system_info = info
            self.connected = True
            self.target_supported = bool(info.get('display_bible_target', False))
            self.auth_required = bool(info.get('login_required', False))
            if self.auth_override is not None:
                self.auth_required = bool(self.auth_override)
            plugins = self._request('GET', PLUGINS_ENDPOINT, retry=False)
            try:
                self.active_plugins = list(plugins.json()) if plugins and plugins.ok else []
            except Exception:
                self.active_plugins = []
            return info

    def bibles_plugin_active(self) -> bool:
        with self._state_lock:
            return any(str(p.get('key', '')).lower() == 'bibles'
                       for p in self.active_plugins if isinstance(p, dict))

    def login(self) -> bool:
        """POST /core/login and store the **raw** token. No Bearer prefix."""
        with self._state_lock:
            if not (self.username and self.password):
                self._console('[API] Remote Auth is on but no credentials were '
                              'supplied (set LP_GHANA_API_USERNAME / '
                              'LP_GHANA_API_PASSWORD).')
                return False
            if self.dry_run:
                self.token = 'dry-run-token'
                return True
            response = self._request('POST', LOGIN_ENDPOINT, retry=False,
                                     json_body={'username': self.username,
                                                'password': self.password})
            if response is None or not response.ok:
                self._console(f'[API] Login rejected (HTTP '
                              f'{response.status_code if response else "no response"}).')
                return False
            try:
                token = (response.json() or {}).get('token')
            except Exception:
                token = None
            if not token:
                self._console('[API] /core/login returned no token.')
                return False
            self.token = token
            self._console('[API] Authenticated with /api/v2/core/login (raw token).')
            return True

    def prepare(self) -> Dict[str, Any]:
        """Connect and (only if required) log in. Safe to call more than once."""
        with self._state_lock:
            info = self.check_connection()
            if (self.connected and self.auth_required and not self.token
                    and self.auto_login):
                self.login()
            return {'connected': self.connected,
                    'auth_required': self.auth_required,
                    'authenticated': bool(self.token), 'system': info,
                    'target_supported': self.target_supported,
                    'bibles_plugin': self.bibles_plugin_active()}

    # -- verified Bible plugin endpoints -----------------------------------
    def search_bible(self, text: str):
        url = self.url(BIBLE_SEARCH_ENDPOINT)
        response = self._request('GET', BIBLE_SEARCH_ENDPOINT, params={'text': text})
        if response is None or not response.ok:
            return []
        try:
            return response.json() or []
        except Exception:
            return []

    def add_to_service(self, item_id) -> bool:
        response = self._request('POST', BIBLE_ADD_ENDPOINT, json_body={'id': item_id})
        return bool(response and response.ok)

    def go_live(self, item_id) -> bool:
        response = self._request('POST', BIBLE_LIVE_ENDPOINT, json_body={'id': item_id})
        return bool(response and response.ok)

    @staticmethod
    def _search_item_id(result) -> object:
        """Extract the value OpenLP's /plugins/<name>/add endpoint expects.

        The Bibles plugin returns ``[[reference, text], ...]`` and its
        ``create_item_from_id()`` feeds that first value straight into
        ``parse_ref()``. Passing a numeric search id there raises
        ``TypeError: expected string or bytes-like object`` (HTTP 500), so
        prefer the reference string. Other plugins return dicts with an id.
        """
        if isinstance(result, dict):
            return result.get('id', result.get('title', result.get('reference')))
        if isinstance(result, (list, tuple)) and result:
            return result[0]
        return result

    def _plugin_fallback(self, reference_text: str, mode: str) -> bool:
        """Compatibility path for LP Ghana builds without ``target`` support."""
        results = self.search_bible(reference_text)
        if not results:
            return False
        item_id = self._search_item_id(results[0])
        if not isinstance(item_id, (str, int)) or not str(item_id).strip():
            return False
        if mode == MODE_PREVIEW:
            return self.add_to_service(item_id)
        return bool(self.add_to_service(item_id) and self.go_live(item_id))

    # -- payload building ---------------------------------------------------
    @staticmethod
    def _from_match(match) -> Dict[str, Any]:
        return {
            'reference': {
                'book': match.book,
                'chapter': int(match.chapter),
                'verse': int(match.verse),
                'end_verse': match.end_verse,
            },
            'language': getattr(match, 'language', 'en'),
            'dual': bool(getattr(match, 'dual', False)),
        }

    def build_payload(self, reference, mode: str = MODE_LIVE, *,
                      dual: Optional[bool] = None, version: Optional[str] = None,
                      language: Optional[str] = None,
                      highlights: Optional[List[str]] = None,
                      emphasis_tag: Optional[str] = None) -> Dict[str, Any]:
        """Normalise a ``ScriptureMatch`` / payload dict / ref dict / string."""
        if mode not in MODES:
            raise ValueError(f'mode must be one of {MODES}')
        if hasattr(reference, 'book') and hasattr(reference, 'chapter'):
            payload = self._from_match(reference)
        elif isinstance(reference, dict) and isinstance(reference.get('reference'), dict):
            payload = {
                'reference': dict(reference['reference']),
                'language': reference.get('language', 'en'),
                'dual': bool(reference.get('dual', False)),
            }
            if reference.get('version'):
                payload['version'] = reference['version']
        elif isinstance(reference, dict) and 'book' in reference:
            # A bare reference dict may also carry routing keys. Keep only the
            # four reference fields nested; lift language/dual to the top level
            # so the LP Ghana controller never receives unknown nested keys.
            payload = {
                'reference': {k: reference.get(k) for k in
                              ('book', 'chapter', 'verse', 'end_verse')
                              if k in reference},
                'language': reference.get('language', 'en'),
                'dual': bool(reference.get('dual', False)),
            }
            if reference.get('version'):
                payload['version'] = reference['version']
        elif isinstance(reference, str):
            from scripture_parser import parse_transcript
            match = parse_transcript(reference)
            if match is None:
                raise ValueError(f'No scripture reference found in {reference!r}')
            payload = self._from_match(match)
        else:
            raise TypeError(f'Unsupported reference type: {type(reference).__name__}')

        ref = payload['reference']
        if not ref.get('book') or not ref.get('chapter') or not ref.get('verse'):
            raise ValueError(f'Incomplete reference: {ref!r}')
        ref.setdefault('end_verse', None)
        if language:
            payload['language'] = language
        if dual is None:
            dual = self.dual or payload.get('dual', False)
        payload['dual'] = bool(dual)
        if version:
            payload['version'] = version
        elif payload.get('dual') and self.english_bible and self.akan_bible:
            # The patched projector already auto-detects; explicit names are
            # only sent when the operator configured both.
            payload['english_version'] = self.english_bible
            payload['akan_version'] = self.akan_bible
        if highlights:
            payload['highlights'] = [str(term) for term in highlights if str(term or '').strip()]
        if emphasis_tag:
            payload['emphasis_tag'] = str(emphasis_tag)
        payload['target'] = mode
        return payload

    @staticmethod
    def reference_label(payload: Dict[str, Any]) -> str:
        ref = payload.get('reference', {})
        label = f"{ref.get('book', '?')} {ref.get('chapter', '?')}:{ref.get('verse', '?')}"
        if ref.get('end_verse'):
            label += f"-{ref['end_verse']}"
        return label

    @staticmethod
    def _dedupe_key(payload: Dict[str, Any]) -> Tuple[Any, ...]:
        ref = payload.get('reference', {})
        return (ref.get('book'), ref.get('chapter'), ref.get('verse'),
                ref.get('end_verse'), payload.get('language'), payload.get('dual'),
                payload.get('version'), payload.get('target'))

    def _suppressed(self, key: Tuple[Any, ...]) -> bool:
        now = self._clock()
        with self._lock:
            expired = [k for k, sent in self._last_sent.items()
                       if now - sent >= self.cooldown_seconds]
            for k in expired:
                self._last_sent.pop(k, None)
            previous = self._last_sent.get(key)
            if previous is not None and now - previous < self.cooldown_seconds:
                return True
            self._last_sent[key] = now
            return False

    def reset_cooldown(self):
        with self._lock:
            self._last_sent.clear()

    # -- dispatch -----------------------------------------------------------
    def send(self, reference, mode: str = MODE_LIVE, *, dual: Optional[bool] = None,
             version: Optional[str] = None, language: Optional[str] = None,
             highlights: Optional[List[str]] = None,
             emphasis_tag: Optional[str] = None,
             ignore_cooldown: bool = False) -> DispatchResult:
        """Resolve, deduplicate and POST one scripture reference."""
        started = self._clock()
        try:
            payload = self.build_payload(
                reference, mode, dual=dual, version=version, language=language,
                highlights=highlights, emphasis_tag=emphasis_tag)
        except (TypeError, ValueError) as exc:
            result = DispatchResult(False, mode, message=str(exc))
            self._finish(result, started)
            return result
        label = self.reference_label(payload)
        if not ignore_cooldown and self._suppressed(self._dedupe_key(payload)):
            result = DispatchResult(True, mode, label, message='Duplicate inside '
                                    f'{self.cooldown_seconds:g}s cooldown',
                                    suppressed=True, url=self.url(DISPLAY_BIBLE_ENDPOINT),
                                    payload=payload)
            self.stats['suppressed'] += 1
            self._finish(result, started)
            return result

        url = self.url(DISPLAY_BIBLE_ENDPOINT)
        if self.dry_run:
            result = DispatchResult(True, mode, label, status_code=204,
                                    dry_run=True, url=url, payload=payload,
                                    message='dry-run: no HTTP request sent')
            self._finish(result, started)
            return result

        # SAFETY: LP Ghana builds predating the Phase 4 patch ignore the
        # ``target`` key and always send /display-bible to LIVE. A passive
        # mention must never interrupt the service, so route PREVIEW through
        # the older verified plugin endpoints instead.
        if mode == MODE_PREVIEW and self.connected and not self.target_supported:
            ok = self._plugin_fallback(label, mode) if self.fallback_to_plugins else False
            message = ('preview staged via /plugins/bibles/add (server has no '
                       'target support)' if ok else
                       'LP Ghana predates display-bible target support; install '
                       'the Phase 4 controller patch to enable safe previews')
            result = DispatchResult(ok, mode, label, message=message,
                                    url=self.url(BIBLE_ADD_ENDPOINT),
                                    payload=payload)
            self._finish(result, started)
            return result

        response = self._request('POST', DISPLAY_BIBLE_ENDPOINT, json_body=payload)
        ok = bool(response and response.ok)
        message = ''
        if not ok and self.fallback_to_plugins:
            # Older LP Ghana builds ignore/reject the ``target`` key. Try the
            # verified plugin endpoints before reporting a failure.
            if self._plugin_fallback(label, mode):
                ok, message = True, f'{mode} via /plugins/bibles fallback'
        if not ok:
            message = message or (response.text[:180] if response else
                                  'LP Ghana Remote API is not reachable')
        result = DispatchResult(ok, mode, label,
                                status_code=response.status_code if response else None,
                                message=message, url=url, payload=payload)
        self._finish(result, started)
        return result

    def send_live(self, reference, **kwargs) -> DispatchResult:
        """AUTO-LIVE: push the resolved verse to the projector."""
        return self.send(reference, MODE_LIVE, **kwargs)

    def send_preview(self, reference, **kwargs) -> DispatchResult:
        """PREVIEW: stage the verse for the operator, never go live."""
        return self.send(reference, MODE_PREVIEW, **kwargs)

    def set_theme(self, theme: str) -> DispatchResult:
        """Activate an installed audience theme on the second screen.

        A freshly generated theme must be reloaded by the running LP Ghana
        instance before ``/controller/theme`` can select it. Both calls are
        local and authenticated in exactly the same way as verse projection.
        """
        started = self._clock()
        name = str(theme or '').strip()
        if not name:
            result = DispatchResult(False, MODE_LIVE, message='Missing theme name')
            self._finish(result, started)
            return result
        # Do NOT call prepare() here. It probes /core/system and /core/plugins
        # on every theme switch, which previously logged through a GUI widget
        # from this worker thread. _request() already handles 401 re-login.
        reload_response = self._request('POST', THEME_RELOAD_ENDPOINT, json_body={})
        response = self._request('POST', THEME_ENDPOINT,
                                 json_body={'theme': name})
        ok = bool(response and response.ok)
        message = ('Audience theme active' if ok else
                   (response.text[:180] if response else
                    'LP Ghana Remote API is not reachable'))
        result = DispatchResult(
            ok, MODE_LIVE, name,
            status_code=response.status_code if response else None,
            message=message, url=self.url(THEME_ENDPOINT),
            payload={'theme': name, 'reloaded': bool(
                reload_response and reload_response.ok)})
        self._finish(result, started)
        return result

    def _finish(self, result: DispatchResult, started: float):
        result.latency_ms = max(0.0, (self._clock() - started) * 1000.0)
        with self._lock:
            self.last_result = result
            if result.mode in self.stats:
                self.stats[result.mode] += 1
            if not result.ok:
                self.stats['errors'] += 1

    def status(self) -> Dict[str, Any]:
        with self._lock:
            last = self.last_result.to_dict() if self.last_result else None
            stats = dict(self.stats)
        with self._state_lock:
            connected = self.connected
            auth_required = self.auth_required
            authenticated = bool(self.token)
            bibles_plugin = self.bibles_plugin_active()
            target_supported = self.target_supported
        return {
            'base_url': self.base_url,
            'connected': connected,
            'auth_required': auth_required,
            'authenticated': authenticated,
            'bibles_plugin': bibles_plugin,
            'target_supported': target_supported,
            'dry_run': self.dry_run,
            'cooldown_seconds': self.cooldown_seconds,
            'dual': self.dual,
            'stats': stats,
            'last': last,
        }


# ---------------------------------------------------------------------------
# Built-in deterministic test suite (no LP Ghana instance required)
# ---------------------------------------------------------------------------
def test_suite(verbose: bool = True) -> bool:
    """Exercise config, auth, payloads, cooldown and error handling offline."""
    import tempfile
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    results = []

    def check(name, condition, detail=''):
        results.append((name, bool(condition), detail))
        if verbose:
            print(f"[{'PASS' if condition else 'FAIL'}] {name}" +
                  ('' if condition else f'  -- {detail}'))

    state = {'auth': False, 'requests': [], 'token': 'raw-token-123',
             'display_status': 204, 'login_ok': True, 'target_support': True}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def _send(self, code, body=None):
            payload = json.dumps(body if body is not None else {}).encode('utf-8')
            self.send_response(code)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def _body(self):
            length = int(self.headers.get('Content-Length', 0) or 0)
            raw = self.rfile.read(length) if length else b'{}'
            try:
                return json.loads(raw.decode('utf-8'))
            except ValueError:
                return {}

        def do_GET(self):
            state['requests'].append(('GET', self.path, self.headers.get('Authorization')))
            if self.path.startswith('/api/v2/core/system'):
                return self._send(200, {'login_required': state['auth'],
                                        'api_version': 2, 'websocket_port': 4317,
                                        'display_bible_target': state['target_support']})
            if self.path.startswith('/api/v2/core/plugins'):
                return self._send(200, [{'key': 'bibles', 'name': 'Bibles'}])
            if self.path.startswith('/api/v2/plugins/bibles/search'):
                return self._send(200, [{'id': 77, 'text': 'search hit'}])
            return self._send(404, {'error': 'not found'})

        def do_POST(self):
            body = self._body()
            state['requests'].append(('POST', self.path,
                                      self.headers.get('Authorization'), body))
            if self.path.endswith('/core/login'):
                if state['login_ok'] and body.get('username') == 'openlp':
                    return self._send(200, {'token': state['token']})
                return self._send(401, {'error': 'unauthorised'})
            if self.path.endswith('/controller/display-bible'):
                if state['auth'] and self.headers.get('Authorization') != state['token']:
                    return self._send(401, {'error': 'login required'})
                if 'force-fail' in json.dumps(body):
                    return self._send(404, {'error': 'not found'})
                return self._send(state['display_status'], {})
            if self.path.endswith('/plugins/bibles/add') or self.path.endswith('/plugins/bibles/live'):
                if state['auth'] and self.headers.get('Authorization') != state['token']:
                    return self._send(401, {'error': 'login required'})
                return self._send(204, {})
            return self._send(404, {'error': 'not found'})

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host = f'http://127.0.0.1:{server.server_address[1]}/api/v2/'
    try:
        check('base URL normalises bare host',
              _normalise_base('localhost:4316') == 'http://localhost:4316/api/v2/')
        check('base URL normalises full host',
              _normalise_base('http://localhost:4316') == 'http://localhost:4316/api/v2/')
        check('base URL keeps an explicit /api/v2/ prefix',
              _normalise_base('http://localhost:9999/api/v2/') ==
              'http://localhost:9999/api/v2/')

        # --- config loading --------------------------------------------------
        with tempfile.TemporaryDirectory() as folder:
            dotenv = os.path.join(folder, '.env')
            with open(dotenv, 'w', encoding='utf-8') as handle:
                handle.write('# LP Ghana config\nLP_GHANA_API_HOST=http://env-host:5000\n'
                             'LP_GHANA_API_USERNAME=choirmaster\n'
                             'LP_GHANA_DUAL_BIBLES=true\n')
            cfg = load_config(dotenv_path=dotenv, config_path=None,
                              environ={}, search_paths=(folder,))
            check('.env is parsed', cfg.get('LP_GHANA_API_HOST') == 'http://env-host:5000')
            check('.env booleans parse', _as_bool(cfg.get('LP_GHANA_DUAL_BIBLES')) is True)
            cfg2 = load_config(dotenv_path=dotenv, config_path=None,
                               environ={'LP_GHANA_API_HOST': 'http://cli-override:1'},
                               search_paths=(folder,))
            check('process environment overrides .env',
                  cfg2.get('LP_GHANA_API_HOST') == 'http://cli-override:1')
            config_json = os.path.join(folder, 'lp_ghana_ai.json')
            with open(config_json, 'w', encoding='utf-8') as handle:
                json.dump({'LP_GHANA_API_COOLDOWN': '12'}, handle)
            cfg3 = load_config(dotenv_path=None, config_path=config_json,
                               environ={}, search_paths=(folder,))
            check('JSON config is read', cfg3.get('LP_GHANA_API_COOLDOWN') == '12')

        # --- unauthenticated path -------------------------------------------
        state['auth'] = False
        state['requests'] = []
        clock = {'now': 1000.0}
        disp = LPGhanaDispatcher(host, clock=lambda: clock['now'])
        info = disp.prepare()
        check('/core/system connection probe succeeds', info['connected'] is True)
        check('auth disabled -> no login call',
              not any(p.endswith('/core/login') for _, p, *_ in state['requests']))
        check('auth disabled -> no token needed', disp.token is None)
        check('bibles plugin detected as active', disp.bibles_plugin_active())
        check('display-bible target support is advertised',
              disp.target_supported is True)

        payload = disp.build_payload({'book': 'John', 'chapter': 3, 'verse': 16,
                                      'end_verse': None, 'language': 'ak'}, MODE_LIVE)
        check('live payload has target=live', payload['target'] == MODE_LIVE)
        check('live payload keeps structured reference',
              payload['reference'] == {'book': 'John', 'chapter': 3, 'verse': 16,
                                       'end_verse': None})
        check('live payload keeps Akan routing', payload['language'] == 'ak')
        check('display-bible URL is correct',
              disp.url(DISPLAY_BIBLE_ENDPOINT) ==
              host + DISPLAY_BIBLE_ENDPOINT)

        result = disp.send_live(payload)
        check('send_live returns HTTP 204', result.ok and result.status_code == 204)
        check('send_live posts to /controller/display-bible',
              any(p.endswith('/controller/display-bible') for _, p, *_ in state['requests']))
        check('unauthenticated request has no Authorization header',
              all(h is None for _, p, h, *_ in state['requests']
                  if p.endswith('/controller/display-bible')))

        duplicate = disp.send_live(payload)
        check('duplicate within 8 s is suppressed', duplicate.suppressed is True)
        clock['now'] += 7.9
        check('duplicate at 7.9 s is still suppressed',
              disp.send_live(payload).suppressed is True)
        clock['now'] += 0.2
        check('same reference after 8 s is sent again',
              disp.send_live(payload).suppressed is False)
        check('preview of the same reference is not suppressed by a live send',
              disp.send_preview(payload).suppressed is False)
        preview_payload = disp.build_payload(payload, MODE_PREVIEW)
        check('preview payload has target=preview',
              preview_payload['target'] == MODE_PREVIEW)
        check('stats track live/preview/suppressed',
              disp.stats['live'] >= 3 and disp.stats['preview'] >= 1
              and disp.stats['suppressed'] >= 2)

        # --- authenticated path ---------------------------------------------
        state['auth'] = True
        state['requests'] = []
        auth_disp = LPGhanaDispatcher(host, username='openlp', password='password')
        state_prep = auth_disp.prepare()
        check('auth enabled is detected', state_prep['auth_required'] is True)
        check('auth enabled triggers /core/login',
              any(p.endswith('/core/login') for _, p, *_ in state['requests']))
        check('login stores the raw token', auth_disp.token == state['token'])
        auth_result = auth_disp.send_live(payload)
        check('authenticated send_live succeeds', auth_result.ok)
        sent = [r for r in state['requests'] if r[1].endswith('/controller/display-bible')]
        check('Authorization header is the raw token, not Bearer',
              bool(sent) and sent[-1][2] == state['token'], sent)
        check('no "Bearer " prefix anywhere',
              not any(isinstance(h, str) and h.startswith('Bearer')
                      for _, _, h, *_ in state['requests']))

        # --- 401 -> automatic re-login --------------------------------------
        state['requests'] = []
        stale = LPGhanaDispatcher(host, token='expired-token', username='openlp',
                                  password='password')
        stale_result = stale.send_live(payload, ignore_cooldown=True)
        check('expired token triggers re-login and succeeds', stale_result.ok)
        check('re-login used /core/login',
              any(p.endswith('/core/login') for _, p, *_ in state['requests']))

        # --- plugin endpoint fallback ---------------------------------------
        state['auth'] = False
        state['requests'] = []
        failing = LPGhanaDispatcher(host, dry_run=False)
        bad_payload = dict(payload, reference=dict(payload['reference'], book='force-fail'))
        fallback = failing.send_preview(bad_payload, ignore_cooldown=True)
        check('preview falls back to verified plugin endpoints', fallback.ok,
              fallback.message)
        check('fallback calls /plugins/bibles/search + /add',
              any(p.startswith('/api/v2/plugins/bibles/search') for _, p, *_ in state['requests'])
              and any(p.endswith('/plugins/bibles/add') for _, p, *_ in state['requests']))

        # --- legacy LP Ghana build (no target support) ----------------------
        state['target_support'] = False
        state['requests'] = []
        legacy = LPGhanaDispatcher(host)
        legacy.prepare()
        check('legacy build is detected as lacking target support',
              legacy.target_supported is False)
        legacy_result = legacy.send_preview(payload, ignore_cooldown=True)
        check('legacy PREVIEW stages via plugin endpoints', legacy_result.ok,
              legacy_result.message)
        check('legacy PREVIEW never posts to /display-bible',
              not any(p.endswith('/controller/display-bible')
                      for _, p, *_ in state['requests']))
        check('legacy PREVIEW calls /plugins/bibles/search + /add',
              any(p.startswith('/api/v2/plugins/bibles/search') for _, p, *_ in state['requests'])
              and any(p.endswith('/plugins/bibles/add') for _, p, *_ in state['requests']))
        state['target_support'] = True

        # --- dry run ---------------------------------------------------------
        dry = LPGhanaDispatcher('http://localhost:4316', dry_run=True)
        dry_result = dry.send_live(payload)
        check('dry-run never needs a live server', dry_result.ok and dry_result.dry_run)
        check('dry-run still produces the correct URL',
              dry_result.url == 'http://localhost:4316/api/v2/controller/display-bible')
        check('dry-run connection probe reports offline without network',
              dry.check_connection().get('dry_run') is True)

        # --- parser integration ---------------------------------------------
        from scripture_parser import build_api_payload, parse_transcript
        match = parse_transcript('Yɛnkan Yohane ti 3 nkyekyɛm 16')
        check('sample phrase resolves to John 3:16',
              match is not None and match.book == 'John' and match.chapter == 3
              and match.verse == 16)
        from_match = disp.build_payload(match)
        check('ScriptureMatch payload matches parser payload',
              {k: v for k, v in from_match.items() if k != 'target'} ==
              build_api_payload(match))
        from_string = disp.build_payload('Turn to John 3:16')
        check('plain transcript string is parseable by the dispatcher',
              from_string['reference']['book'] == 'John')
        try:
            disp.build_payload('no reference here at all')
            check('unparseable text is rejected', False)
        except ValueError:
            check('unparseable text is rejected', True)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)

    passed = sum(1 for _, ok, _ in results if ok)
    if verbose:
        print('-' * 60)
        print(f'{passed}/{len(results)} checks PASSED')
        print('ALL CHECKS PASSED' if passed == len(results) else 'SOME CHECKS FAILED')
    return passed == len(results)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description='LP Ghana Remote API v2 dispatcher')
    parser.add_argument('--test', action='store_true', help='Run the offline test suite.')
    parser.add_argument('--check', action='store_true', help='Probe the LP Ghana Remote API.')
    parser.add_argument('--text', help='Scripture transcript/reference to send.')
    parser.add_argument('--mode', choices=MODES, default=MODE_LIVE)
    parser.add_argument('--host', default=None, help='API base URL or bare host.')
    parser.add_argument('--token', default=None, help='Raw authentication token.')
    parser.add_argument('--username', default=None)
    parser.add_argument('--password', default=None)
    parser.add_argument('--timeout', type=float, default=None)
    parser.add_argument('--cooldown', type=float, default=None)
    parser.add_argument('--dual', action='store_true', help='Force dual Akan/English display.')
    parser.add_argument('--version', default=None, help='Explicit Bible version name.')
    parser.add_argument('--dry-run', action='store_true', help='Never send HTTP requests.')
    parser.add_argument('--json', action='store_true', help='Machine-readable output.')
    args = parser.parse_args(argv)

    if args.test:
        return 0 if test_suite() else 1

    config = DispatcherConfig.from_env()
    host = args.host or config.host
    dispatcher = LPGhanaDispatcher(
        host, token=args.token or config.token,
        username=args.username or config.username,
        password=args.password or config.password,
        auth=config.auth, timeout=args.timeout or config.timeout,
        cooldown_seconds=config.cooldown if args.cooldown is None else args.cooldown,
        dry_run=args.dry_run or config.dry_run, dual=args.dual or config.dual,
        console=lambda line: print(line, flush=True))

    if args.check or not args.text:
        status = dispatcher.prepare()
        status.update(dispatcher.status())
        if args.json:
            print(json.dumps(status, ensure_ascii=False, indent=2))
        else:
            print(f'LP Ghana Remote API : {dispatcher.base_url}')
            print(f'  connection       : {"OK" if status["connected"] else "OFFLINE"}')
            print(f'  auth required    : {status["auth_required"]}')
            print(f'  authenticated    : {status["authenticated"]}')
            print(f'  Bibles plugin    : {"active" if status["bibles_plugin"] else "NOT active"}')
            print(f'  dry run          : {dispatcher.dry_run}')
            print(f'  cooldown         : {dispatcher.cooldown_seconds:g}s')
        if not args.text:
            return 0 if (status['connected'] or dispatcher.dry_run) else 1

    result = dispatcher.send(args.text, args.mode,
                             dual=True if args.dual else None,
                             version=args.version, ignore_cooldown=True)
    if args.json:
        print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
    else:
        print(f'[{result.mode.upper():7}] {result.reference}  ->  {result.label}')
        print('  payload: ' + json.dumps(result.payload, ensure_ascii=False))
    return 0 if result.ok else 1


if __name__ == '__main__':
    raise SystemExit(main())
