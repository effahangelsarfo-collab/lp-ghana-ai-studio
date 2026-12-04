# -*- coding: utf-8 -*-
"""
Phase 4 end-to-end regression
=============================

Runs the full ``listener -> parser -> command gate -> dispatcher -> LP Ghana
Remote API v2`` chain against an in-process mock of LP Ghana's HTTP API, so no
GUI, microphone, GPU or running LP Ghana instance is required.

    python scripts/test_phase4.py

Checks
------
* the dispatcher's own offline suite (config/auth/cooldown/fallback)
* the parser's own offline suite (65+ checks, now including the command gate)
* live vs preview targets over real HTTP (with a real socket)
* dual Akan/English payload, raw token auth, 8 s deduplication
* ``run_lp_ghana_ai.py --test`` end-to-end dry run and auto dry-run offline
* ``run_lp_ghana_ai.py --mock`` non-blocking pipeline
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import lp_dispatcher as dispatcher_module          # noqa: E402
import lp_ghana_listener as listener_module        # noqa: E402
import run_lp_ghana_ai as master                   # noqa: E402
import scripture_parser as parser_module           # noqa: E402

results = []


def check(name, condition, detail=''):
    results.append((name, bool(condition), detail))
    print(f"[{'PASS' if condition else 'FAIL'}] {name}" +
          ('' if condition else f'  -- {detail}'))


def capture(fn, *args, **kwargs):
    """Run fn with stdout redirected; return (return_value, printed_text)."""
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        value = fn(*args, **kwargs)
    return value, buffer.getvalue()


# ---------------------------------------------------------------------------
# Mock LP Ghana Remote API v2
# ---------------------------------------------------------------------------
class MockState:
    def __init__(self):
        self.auth = False
        self.token = 'lp-ghana-raw-token'
        self.posts = []          # (path, body, authorization)
        self.gets = []
        self.display_status = 204

    def reset(self):
        self.posts.clear()
        self.gets.clear()


STATE = MockState()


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

    def _authorised(self):
        return not STATE.auth or self.headers.get('Authorization') == STATE.token

    def do_GET(self):
        STATE.gets.append((self.path, self.headers.get('Authorization')))
        if self.path.startswith('/api/v2/core/system'):
            return self._send(200, {'login_required': STATE.auth,
                                    'api_version': 2, 'api_revision': 7,
                                    'websocket_port': 4317,
                                    'display_bible_target': True})
        if self.path.startswith('/api/v2/core/plugins'):
            return self._send(200, [{'key': 'bibles', 'name': 'Bibles'},
                                    {'key': 'songs', 'name': 'Songs'}])
        if self.path.startswith('/api/v2/plugins/bibles/search'):
            return self._send(200, [{'id': 55, 'text': 'John 3:16'}])
        return self._send(404, {'error': 'not found'})

    def do_POST(self):
        length = int(self.headers.get('Content-Length', 0) or 0)
        raw = self.rfile.read(length) if length else b'{}'
        try:
            body = json.loads(raw.decode('utf-8'))
        except ValueError:
            body = {}
        auth_header = self.headers.get('Authorization')
        STATE.posts.append((self.path, body, auth_header))
        if self.path.endswith('/core/login'):
            if body.get('username') == 'openlp' and body.get('password') == 'password':
                return self._send(200, {'token': STATE.token})
            return self._send(401, {'error': 'unauthorised'})
        if not self._authorised():
            return self._send(401, {'error': 'login required'})
        if self.path.endswith('/controller/display-bible'):
            # Mirror the real controller's target validation.
            if body.get('target', 'live') not in ('live', 'preview'):
                return self._send(400, {'error': 'unsupported target'})
            return self._send(STATE.display_status, {})
        if self.path.endswith(('/plugins/bibles/add', '/plugins/bibles/live')):
            return self._send(204, {})
        return self._send(404, {'error': 'not found'})


server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
server_thread = threading.Thread(target=server.serve_forever, daemon=True)
server_thread.start()
HOST = f'http://127.0.0.1:{server.server_address[1]}/api/v2/'

try:
    # -----------------------------------------------------------------------
    print('=== 1. Component suites ===')
    ok, _ = capture(dispatcher_module.test_suite, verbose=False)
    check('lp_dispatcher.test_suite() passes', ok)
    ok, _ = capture(parser_module.test_suite, verbose=False, with_http=True)
    check('scripture_parser.test_suite() passes (incl. command gate)', ok)
    check('parser exposes INTENT_AUTO_LIVE / INTENT_PREVIEW',
          parser_module.INTENT_AUTO_LIVE == 'AUTO-LIVE'
          and parser_module.INTENT_PREVIEW == 'PREVIEW')
    check('cooldown default is 8 seconds',
          dispatcher_module.DEFAULT_COOLDOWN_SECONDS == 8.0)
    check('default API base is localhost:4316 /api/v2/',
          dispatcher_module.DEFAULT_API_BASE == 'http://localhost:4316/api/v2/')

    # -----------------------------------------------------------------------
    print('\n=== 2. Command gate -> dispatch mode ===')
    for phrase, expected in (
        ("let's read John 3:16", 'AUTO-LIVE'),
        ('turn to John 3:16', 'AUTO-LIVE'),
        ('Yɛnkan Yohane ti 3 nkyekyɛm 16', 'AUTO-LIVE'),
        ('John 3:16', 'PREVIEW'),
        ('The preacher mentioned Romans 8:28 today', 'PREVIEW'),
    ):
        match, intent = parser_module.parse_with_intent(phrase)
        check(f'{phrase!r} -> {expected}',
              match is not None and intent.mode == expected,
              intent.to_dict() if match else None)

    # -----------------------------------------------------------------------
    print('\n=== 3. Unified master pipeline over real HTTP ===')
    STATE.auth = False
    STATE.reset()
    config = master.PipelineConfig(
        host=HOST, dry_run=False, dual=True, single=False, ansi=False,
        cooldown=8.0, timeout=2.0, threshold=85.0,
        dialect='asante_twi', credentials={'auth': False,
                                           'english_bible': '', 'akan_bible': ''})
    status = master.TerminalStatus(config, stream=io.StringIO())
    dispatcher = master.build_dispatcher(config, status)
    prepared = dispatcher.prepare()
    check('preflight sees LP Ghana online', prepared['connected'] is True)
    check('preflight detects the active Bibles plugin',
          prepared['bibles_plugin'] is True)
    check('preflight confirms display-bible target support',
          prepared['target_supported'] is True)

    pipeline = master.MasterPipeline(config, dispatcher, status).start()
    utterances = [
        'Yohane 3:16',                                  # passive -> PREVIEW
        'Yɛnkan Yohane ti 3 nkyekyɛm 16',              # command -> AUTO-LIVE
        'Yohane 3:16',                                  # duplicate -> suppressed
        'As Paul wrote in Romans 8:28',                 # passive -> PREVIEW
        'Brothers and sisters, turn to John chapter 3 verse 16',  # AUTO-LIVE
    ]
    for utterance in utterances:
        pipeline.submit(utterance)
    deadline = time.time() + 8
    while len(pipeline.results) < len(utterances) and time.time() < deadline:
        time.sleep(0.05)
    pipeline.stop()
    check('every transcript produced a dispatch result',
          len(pipeline.results) == len(utterances), len(pipeline.results))

    snapshot = pipeline.snapshot()
    check('passive Akan mention -> PREVIEW target',
          snapshot[0]['mode'] == 'preview' and snapshot[0]['intent'] == 'PREVIEW')
    check('Akan command -> AUTO-LIVE target',
          snapshot[1]['mode'] == 'live' and snapshot[1]['intent'] == 'AUTO-LIVE')
    check('duplicate inside 8 s cooldown is suppressed',
          snapshot[2]['result']['suppressed'] is True)
    check('English passive mention -> PREVIEW',
          snapshot[3]['mode'] == 'preview' and snapshot[3]['reference'] == 'Romans 8:28')
    check('English command -> AUTO-LIVE',
          snapshot[4]['mode'] == 'live' and snapshot[4]['intent'] == 'AUTO-LIVE')

    display_posts = [body for path, body, _ in STATE.posts
                     if path.endswith('/controller/display-bible')]
    check('one HTTP POST per non-suppressed reference',
          len(display_posts) == 4, len(display_posts))
    check('all POSTs request dual Akan/English slides',
          all(body.get('dual') is True for body in display_posts))
    check('target values match the command gate',
          [b.get('target') for b in display_posts] ==
          ['preview', 'live', 'preview', 'live'],
          [b.get('target') for b in display_posts])
    check('structured reference reaches the API unchanged',
          display_posts[0]['reference'] == {'book': 'John', 'chapter': 3,
                                            'verse': 16, 'end_verse': None})
    check('unauthenticated calls carry no Authorization header',
          all(h is None for _, _, h in STATE.posts))
    check('no Bearer prefix is used anywhere',
          all(not (isinstance(h, str) and h.startswith('Bearer'))
              for _, _, h in STATE.posts))

    # -----------------------------------------------------------------------
    print('\n=== 4. Remote Auth enabled -> /core/login raw token ===')
    STATE.auth = True
    STATE.reset()
    auth_config = master.PipelineConfig(
        host=HOST, dry_run=False, dual=True, ansi=False, timeout=2.0,
        username='openlp', password='password',
        credentials={'auth': None, 'english_bible': '', 'akan_bible': ''})
    auth_status = master.TerminalStatus(auth_config, stream=io.StringIO())
    auth_dispatcher = master.build_dispatcher(auth_config, auth_status)
    auth_prepared = auth_dispatcher.prepare()
    check('Remote Auth requirement detected', auth_prepared['auth_required'] is True)
    check('/core/login returned the raw token',
          auth_dispatcher.token == STATE.token)
    auth_result = auth_dispatcher.send_live('Turn to John 3:16',
                                            ignore_cooldown=True)
    check('authenticated AUTO-LIVE succeeds', auth_result.ok)
    check('Authorization header is the raw token',
          any(header == STATE.token for path, _, header in STATE.posts
              if path.endswith('/controller/display-bible')))
    STATE.auth = False

    # -----------------------------------------------------------------------
    print('\n=== 5. run_lp_ghana_ai.py --test (real POST to mock LP Ghana) ===')
    STATE.reset()
    code, output = capture(master.main, ['--test', 'Yɛnkan Yohane ti 3 nkyekyɛm 16',
                                         '--host', HOST, '--no-ansi'])
    check('--test exits 0 with LP Ghana reachable', code == 0, output[-400:])
    check('--test prints the dual-slide verification hint',
          'dual slide' in output or 'Akan (top)' in output, output[-400:])
    test_posts = [body for path, body, _ in STATE.posts
                  if path.endswith('/controller/display-bible')]
    check('--test sent exactly one display-bible POST',
          len(test_posts) == 1, STATE.posts)
    if test_posts:
        check('--test payload is dual + live + John 3:16 + Akan routing',
              test_posts[0].get('dual') is True
              and test_posts[0].get('target') == 'live'
              and test_posts[0].get('language') == 'ak'
              and test_posts[0]['reference']['book'] == 'John'
              and test_posts[0]['reference']['chapter'] == 3
              and test_posts[0]['reference']['verse'] == 16,
              test_posts[0])

    STATE.reset()
    code, json_output = capture(master.main, ['--test', 'Turn to John 3:16',
                                              '--host', HOST, '--json', '--no-ansi'])
    try:
        parsed = json.loads(json_output)
    except ValueError:
        parsed = {}
    check('--test --json emits valid JSON', bool(parsed), json_output[-300:])
    check('--test --json reports AUTO-LIVE',
          parsed.get('intent', {}).get('mode') == 'AUTO-LIVE')
    check('--test --json includes the dispatch result',
          bool(parsed.get('results')) and
          parsed['results'][0]['result']['mode'] == 'live')

    # -----------------------------------------------------------------------
    print('\n=== 6. Offline --test auto dry-run ===')
    offline_config = master.PipelineConfig(
        host='http://127.0.0.1:1/api/v2/', dry_run=False, ansi=False,
        timeout=0.4, credentials={})
    code, offline_output = capture(master.run_test, offline_config,
                                   'Yɛnkan Yohane ti 3 nkyekyɛm 16', False)
    check('offline --test still exits 0 via auto dry-run', code == 0)
    check('offline --test clearly says it cannot verify the slide',
          'CANNOT be verified visually' in offline_output
          or 'auto dry-run' in offline_output, offline_output[-500:])

    # -----------------------------------------------------------------------
    print('\n=== 7. Non-blocking --mock pipeline ===')
    code, mock_output = capture(master.main, [
        '--mock', '--dry-run', '--no-ansi', '--phrases',
        'Yohane 3:16', 'Yɛnkan Yohane ti 3 nkyekyɛm 16',
        'As Paul wrote in Romans 8:28'])
    check('--mock pipeline exits cleanly', code == 0)
    check('--mock produced 3 transcripts / 3 verses',
          '3 transcripts, 3 verses' in mock_output, mock_output[-500:])
    check('--mock classified 1 AUTO-LIVE / 2 PREVIEW',
          '1 AUTO-LIVE / 2 PREVIEW' in mock_output, mock_output[-500:])

    # -----------------------------------------------------------------------
    print('\n=== 8. Wiring / contract smoke checks ===')
    check('master pipeline imports the three Phase 2/3 modules',
          master.listener_module is listener_module
          and master.parser_module is parser_module
          and master.dispatcher_module is dispatcher_module)
    check('INITIAL_PROMPT still contains Ghanaian theological terms',
          'Yohane' in listener_module.INITIAL_PROMPT
          and 'nkyekyɛm' in listener_module.INITIAL_PROMPT)
    check('listener defaults to CUDA int8',
          listener_module.DEFAULT_ASR_DEVICE == 'cuda'
          and listener_module.DEFAULT_COMPUTE_TYPE == 'int8')
    check('controller source validates the preview target',
          'preview' in (ROOT / 'lp_ghana_src/openlp/core/api/versions/v2/controller.py')
          .read_text(encoding='utf-8'))
    check('projector source routes to preview_controller',
          'preview_controller' in (ROOT / 'lp_ghana_src/openlp/plugins/bibles/lib/listener/projector.py')
          .read_text(encoding='utf-8'))
    check('/core/system advertises display-bible target support',
          'display_bible_target' in (ROOT / 'lp_ghana_src/openlp/core/api/versions/v2/core.py')
          .read_text(encoding='utf-8'))
finally:
    server.shutdown()
    server.server_close()
    server_thread.join(timeout=2.0)

passed = sum(1 for _, ok, _ in results if ok)
print('-' * 60)
print(f'{passed}/{len(results)} checks PASSED')
if passed != len(results):
    print('FAILED:')
    for name, ok, detail in results:
        if not ok:
            print(f'  - {name}: {detail}')
    sys.exit(1)
print('ALL CHECKS PASSED')
sys.exit(0)
