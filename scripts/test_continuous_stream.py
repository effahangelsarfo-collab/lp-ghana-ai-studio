# -*- coding: utf-8 -*-
"""Offline verification for the continuous scripture streaming pipeline.

Run with::

    venv/Scripts/python.exe scripts/test_continuous_stream.py

No microphone and no LP Ghana server are required: projection uses the
dry-run transport so the full parse -> resolve -> LIVE event chain is tested.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import lp_ghana_unified as unified  # noqa: E402
import scripture_parser  # noqa: E402
import verse_lookup  # noqa: E402


def build_streamer(*, cooldown=4.0, grace=0.08, dry_run=True):
    events = []
    config = unified.UnifiedConfig(
        backend="mock", dialect="asante_twi", dry_run=dry_run,
        cooldown=cooldown, chapter_grace_seconds=grace)
    projector = unified.LiveProjector(config, events.append)
    projector.prepare()
    streamer = unified.LivePassageStreamer(
        config, events.append,
        lambda match, intent, passage_text=None: projector.project(
            match, intent, passage_text=passage_text))
    return streamer, events, projector


class UnquotedVerseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_spoken_text_matches_verse_without_reference(self):
        import verse_lookup
        gen = verse_lookup.match_spoken_verse(
            "in the beginning god created the heavens and earth")
        self.assertIsNotNone(gen)
        self.assertEqual(gen.reference, "Genesis 1:1")
        self.assertIn("In the beginning", gen.text)
        prov = verse_lookup.match_spoken_verse("go to the ant you sluggard")
        self.assertIsNotNone(prov)
        self.assertEqual(prov.reference, "Proverbs 6:6")
        self.assertIsNone(verse_lookup.match_spoken_verse(
            "please turn on the light"))

    def test_unquoted_event_is_staged_only_and_shown_in_window(self):
        from lp_ghana_studio import StudioWindow
        streamer, events, projector = build_streamer()
        streamer.process_transcript_chunk(
            "in the beginning god created the heavens and earth")
        unquoted = [e for e in events if e.stage == unified.UNQUOTED]
        self.assertEqual(len(unquoted), 1)
        data = unquoted[0].data
        self.assertEqual(data["reference"], "Genesis 1:1")
        self.assertIn("In the beginning", data["passage_text"])
        # Crucially, nothing was projected to Live.
        self.assertEqual(projector.projected_count
                         if hasattr(projector, "projected_count") else 0, 0)
        self.assertEqual(streamer.projected_count, 0)
        self.assertEqual(streamer.unquoted_count, 1)

        window = StudioWindow()
        window._record_unquoted(data)
        self.assertEqual(len(window.unquoted), 1)
        self.assertEqual(window.unquoted_list.count(), 1)
        self.assertIn("Genesis 1:1", window.unquoted_reference.text())
        self.assertIn("In the beginning", window.unquoted_display.toPlainText())
        # The Live panes must not receive a PARSED/LIVE event for the spoken
        # verse. Only the dedicated unquoted pane may display it.
        self.assertEqual(len(window.detections), 0)
        self.assertEqual(len(window.queue), 0)
        self.assertEqual(len([e for e in events if e.stage in
                              (unified.PARSED, unified.LIVE)]), 0)

    def test_unquoted_twi_verse_is_detected_with_default_dialect(self):
        streamer, events, projector = build_streamer()
        streamer.process_transcript_chunk(
            "Mfitiaseɛ no Onyankopɔn bɔɔ ɔsoro ne asase.")
        unquoted = [e for e in events if e.stage == unified.UNQUOTED]
        self.assertEqual(len(unquoted), 1)
        self.assertEqual(unquoted[0].data["reference"], "Genesis 1:1")
        self.assertEqual(unquoted[0].data["translation"], "ak")
        self.assertIn("Mfitiaseɛ", unquoted[0].data["passage_text"])
        self.assertEqual(streamer.projected_count, 0)

    def test_unquoted_row_buttons_pass_entry_not_click_bool(self):
        """Qt passes the checked flag to clicked slots; do not swallow entries."""
        from PySide6.QtWidgets import QApplication, QPushButton
        from lp_ghana_studio import StudioWindow
        app = QApplication.instance() or QApplication([])
        window = StudioWindow()
        window._record_unquoted({
            'reference': 'Proverbs 6:6', 'book': 'Proverbs',
            'chapter': 6, 'verse': 6, 'translation': 'en',
            'passage_text': 'Go to the ant, you sluggard.',
            'spoken': 'go to the ant you sluggard', 'score': 90.7})
        row = window.unquoted_list.itemWidget(window.unquoted_list.item(0))
        buttons = row.findChildren(QPushButton)
        self.assertEqual([b.text() for b in buttons], ['Preview', 'Live'])
        buttons[0].click()
        app.processEvents()
        self.assertIn('Proverbs 6:6', window.unquoted_reference.text())
        pushed = []
        window._present_match = lambda entry: pushed.append(entry)
        buttons[1].click()
        app.processEvents()
        self.assertEqual(len(pushed), 1)
        self.assertEqual(pushed[0].search_text, 'Proverbs 6:6')


class StartupAndControlsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_default_model_is_cached_small(self):
        self.assertEqual(unified.UnifiedConfig().model, "small")
        cached = unified.cached_whisper_models()
        self.assertIn("small", cached)
        # large-v3 is not downloaded here - selecting it must not stall.
        self.assertEqual(unified.select_whisper_model("large-v3"), "small")

    def test_preview_and_next_previous_have_content(self):
        from lp_ghana_studio import StudioWindow
        window = StudioWindow()
        window.config.dry_run = True  # keep slide navigation purely local in tests
        self.assertGreater(window.book_combo.count(), 0)
        self.assertGreater(window.verse_list.count(), 0)
        self.assertIsNotNone(window.verse_list.currentItem())
        match = window._browser_match()
        self.assertIsNotNone(match)
        window._stage(match)
        self.assertTrue(window.output_verses)
        self.assertTrue(window.preview.toPlainText().strip())
        # A range must produce multiple slides for Next/Previous to move.
        from types import SimpleNamespace
        ranged = SimpleNamespace(book="Romans", chapter=8, verse=28,
                                  end_verse=30, search_text="Romans 8:28-30",
                                  akan_display="", language="en", dual=False)
        window._stage(ranged)
        self.assertGreater(len(window.output_verses), 1)
        before = window.output_text.toPlainText()
        window._change_slide(1)
        self.assertNotEqual(window.output_text.toPlainText(), before)

    def test_plugin_fallback_uses_reference_string_not_numeric_id(self):
        import lp_dispatcher as dispatcher
        # OpenLP's Bible search returns [reference, text] rows; passing the
        # numeric id into /plugins/bibles/add caused an HTTP 500 in OpenLP.
        self.assertEqual(
            dispatcher.LPGhanaDispatcher._search_item_id(["John 3:16", "text"]),
            "John 3:16")
        self.assertEqual(
            dispatcher.LPGhanaDispatcher._search_item_id({'id': 'song-7'}),
            'song-7')


class ListenerOwnershipTests(unittest.TestCase):
    """English/Akan listeners are labelled by language and mutually exclusive."""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    @staticmethod
    def _fake_bridge():
        class FakeBridge:
            def __init__(self):
                self.stopped = False

            def stop_microphone(self):
                self.stopped = True

        return FakeBridge()

    @staticmethod
    def _fake_worker(running=True):
        class FakeSignal:
            def connect(self, *_args, **_kwargs):
                return None

        class FakeWorker:
            def __init__(self, *_args, **_kwargs):
                self.stage = FakeSignal()
                self.finished = FakeSignal()
                self.started = False
                self.stopped = False
                self._running = running

            def start(self):
                self.started = True

            def isRunning(self):
                return self._running

            def request_stop(self):
                self.stopped = True

        return FakeWorker

    def test_buttons_are_named_by_language(self):
        from lp_ghana_studio import StudioWindow
        window = StudioWindow()
        self.assertEqual(window.listen_button.text(), "Start English listener")
        self.assertEqual(window.akan_bridge_button.text(), "Start Akan listener")

    def test_starting_english_releases_akan(self):
        import lp_ghana_studio as studio
        from lp_ghana_studio import StudioWindow
        window = StudioWindow()
        bridge = self._fake_bridge()
        window.akan_bridge = bridge
        window._set_akan_button(True, "Start Akan listener")
        with mock.patch.object(studio, "StudioListenerWorker",
                                        self._fake_worker()):
            window.start_listening()
        self.assertTrue(bridge.stopped, "Akan microphone was not released")
        self.assertIsNone(window.akan_bridge)
        self.assertFalse(window.akan_bridge_button.isChecked())
        self.assertEqual(window.akan_bridge_button.text(), "Start Akan listener")
        self.assertEqual(window.listen_button.text(), "Stop English listener")
        self.assertTrue(window.worker.started)

    def test_starting_akan_stops_english(self):
        from lp_ghana_studio import StudioWindow
        window = StudioWindow()
        worker = self._fake_worker()()
        window.worker = worker
        with mock.patch.object(window, "start_akan_bridge") as start_akan:
            window._toggle_akan_bridge(True)
        self.assertTrue(worker.stopped, "English listener was not requested to stop")
        self.assertFalse(window.listen_button.isChecked())
        self.assertEqual(window.listen_button.text(), "Start English listener")
        start_akan.assert_called_once_with()

    def test_stale_akan_load_cannot_grab_microphone(self):
        from lp_ghana_studio import StudioWindow
        window = StudioWindow()
        stale = self._fake_bridge()
        window._akan_start_token = 7
        window._on_bridge_worker_done("akan_bridge", stale, token=3)
        self.assertTrue(stale.stopped, "superseded bridge kept the microphone")
        self.assertIsNone(window.akan_bridge)

    def test_english_finish_keeps_akan_status(self):
        from lp_ghana_studio import StudioWindow
        window = StudioWindow()
        window.akan_bridge = self._fake_bridge()
        window._listener_finished()
        self.assertEqual(window.listen_button.text(), "Start English listener")
        self.assertFalse(window.listen_button.isChecked())
        self.assertEqual(window.listen_status.text(),
                         "offline Akan listener running")


class ASRDecodeTests(unittest.TestCase):
    """Whisper must reject silence, loops and low-confidence segments."""

    def test_decode_options_remove_harmful_initial_prompt(self):
        import asr_decode
        options = asr_decode.decode_options()
        self.assertIsNone(options["initial_prompt"])
        self.assertNotIn("hotwords", options)  # neutral by default
        ghanaian = asr_decode.decode_options(accent="ghanaian")
        self.assertIsNone(ghanaian["initial_prompt"])
        self.assertIn("verse", ghanaian.get("hotwords", ""))
        self.assertNotIn("hotwords", asr_decode.decode_options(accent="neutral"))
        self.assertGreater(options["beam_size"], 1)
        self.assertIsInstance(options["temperature"], list)
        self.assertFalse(options["condition_on_previous_text"])
        self.assertTrue(options["vad_filter"])
        self.assertTrue(options["word_timestamps"])
        self.assertGreater(options["hallucination_silence_threshold"], 0)
        self.assertLess(options["log_prob_threshold"], 0)

    def test_repetition_loop_detection(self):
        import asr_decode
        # This is what the old greedy decode produced on 4 s of silence.
        self.assertTrue(asr_decode.is_repetition_loop(
            "ʻɛm, ʻɛm, ʻɛm, ʻɛm, ʻɛm, ʻɛm, ʻɛm"))
        self.assertTrue(asr_decode.is_repetition_loop(
            "and the lord said the lord said the lord said"))
        self.assertFalse(asr_decode.is_repetition_loop(
            "Turn to John chapter three verse sixteen"))

    def test_clean_transcript_drops_bad_segments(self):
        from types import SimpleNamespace
        import asr_decode

        def segment(text, logprob=-0.2, compression=1.3, no_speech=0.05):
            return SimpleNamespace(text=text, avg_logprob=logprob,
                                   compression_ratio=compression,
                                   no_speech_prob=no_speech)

        segments = [
            segment("Turn to John three sixteen"),
            segment(" imagined bible verse ", logprob=-3.0),
            segment(" compressed repetition", compression=9.0),
            segment(" silent hallucination", no_speech=0.9),
            segment("ʻɛm, ʻɛm, ʻɛm, ʻɛm, ʻɛm"),
        ]
        self.assertEqual(asr_decode.clean_transcript(segments),
                         "Turn to John three sixteen")

    def test_listener_options_match_shared_profile(self):
        import asr_decode
        import lp_ghana_listener as listener
        stt = object.__new__(listener.WhisperSTT)
        stt.language = None
        stt.beam_size = asr_decode.BEAM_SIZE
        stt.vad_filter = True
        stt.hotwords = ""
        stt.accent = "neutral"
        options = stt.transcribe_options()
        self.assertIsNone(options.get("initial_prompt"))
        self.assertNotIn("hotwords", options)
        self.assertFalse(options["condition_on_previous_text"])
        self.assertTrue(options["vad_filter"])

    def test_ghanaian_english_profile_is_soft_and_en_only(self):
        import asr_decode
        import lp_ghana_listener as listener
        stt = object.__new__(listener.WhisperSTT)
        stt.language = 'en'
        stt.beam_size = asr_decode.BEAM_SIZE
        stt.vad_filter = True
        stt.english_only = True
        stt.accent = stt._resolve_accent('ghanaian')
        stt.hotwords = asr_decode.accent_hotwords(stt.accent)
        options = stt.transcribe_options()
        self.assertEqual(stt.accent, 'ghanaian')
        self.assertIn('chapter', asr_decode.GHANAIAN_ENGLISH_HOTWORDS)
        self.assertIn('verse', options.get('hotwords', ''))
        self.assertIsNone(options['initial_prompt'])
        self.assertFalse(options['condition_on_previous_text'])
        self.assertTrue(options['vad_filter'])
        # The Akan listener must never inherit the English accent bias.
        self.assertEqual(asr_decode.accent_hotwords(''), '')
        akan = asr_decode.decode_options(language='ak')
        self.assertNotIn('hotwords', akan)

    def test_neutral_accent_restores_accent_agnostic_decoder(self):
        import lp_ghana_listener as listener
        stt = object.__new__(listener.WhisperSTT)
        stt.language = 'en'
        stt.beam_size = 5
        stt.vad_filter = True
        stt.english_only = True
        self.assertEqual(stt._resolve_accent('neutral'), 'neutral')
        stt.accent = 'neutral'
        stt.hotwords = ''
        options = stt.transcribe_options()
        self.assertNotIn('hotwords', options)

    def test_english_listener_never_emits_akan_text(self):
        import asr_decode
        import lp_ghana_listener as listener
        self.assertTrue(asr_decode.looks_like_akan(
            "yɛnkan kyerɛw ɔsoro ɛwɔ"))
        self.assertFalse(asr_decode.looks_like_akan("Turn to John 3:16"))
        result = listener.WhisperSTT._english_only_result(
            "yɛnkan kyerɛw ɔsoro", "ak")
        self.assertEqual(result, (None, "en"))
        self.assertEqual(
            listener.WhisperSTT._english_only_result("John 3:16", "ak"),
            ("John 3:16", "en"))

    def test_unified_backend_forces_english_mode(self):
        import lp_ghana_listener as listener
        import lp_ghana_unified as unified
        captured = {}

        class FakeSTT:
            def __init__(self, **kwargs):
                captured.update(kwargs)

        with mock.patch.object(listener, "WhisperSTT", FakeSTT), \
                mock.patch.object(listener, "MicrophoneCapture",
                                  lambda: object()):
            cfg = unified.UnifiedConfig(
                backend="whisper", model="small", device="cuda",
                allow_mock_fallback=False)
            unified.UnifiedListener(cfg, lambda event: None)._make_backend()
        self.assertEqual(captured.get("language"), "en")
        self.assertTrue(captured.get("english_only"))
        self.assertFalse(captured.get("akan_whisper"))
        self.assertEqual(captured.get("accent"), "ghanaian")


class AkanOnlyProjectionTests(unittest.TestCase):
    """Akan listener output must never put English on the projected slide."""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    @staticmethod
    def _match():
        import scripture_parser
        match = scripture_parser.parse_transcript("John 3:16")
        if match is None:
            match = scripture_parser.parse_transcript("Yohane 3:16")
        match.language = "ak"
        match.dual = True
        return match

    def test_akan_resolve_text_ignores_dual_and_english_fallback(self):
        import verse_lookup
        text = unified.LivePassageStreamer._resolve_text(
            self._match(), unified.UnifiedConfig(dual=True))
        twi = verse_lookup.reference_text(
            self._match(), translation="ak", project_root=ROOT)
        english = verse_lookup.reference_text(
            self._match(), translation="en", project_root=ROOT)
        self.assertTrue(twi, "Twi Bible text was not found")
        self.assertEqual(text.strip(), twi.strip())
        self.assertNotIn(english.strip()[:40], text)

    def test_akan_projection_forces_single_twi_slide(self):
        events = []
        projector = unified.LiveProjector(
            unified.UnifiedConfig(dual=True, dry_run=True),
            lambda event: events.append(event))
        projector.project(self._match(), None, passage_text="twi only")
        parsed = next(event for event in events if event.stage == unified.PARSED)
        self.assertEqual(parsed.data.get("language"), "ak")
        self.assertFalse(parsed.data.get("dual"))

    def test_bridge_match_is_staged_not_auto_projected(self):
        from lp_ghana_studio import StudioWindow
        window = StudioWindow()
        pushed = []
        window._stage_and_push = lambda match, passage: pushed.append(passage)
        window._on_bridge_match({
            "verse_id": "John.3.16",
            "twi_text": "TWI ONLY",
            "english_text": "ENGLISH MUST NOT APPEAR",
            "status": "exact", "score": 90,
            "transcript": "phrase spoken without a reference"})
        self.assertEqual(pushed, [])
        self.assertEqual(len(window.unquoted), 1)
        entry = window.unquoted[0]
        self.assertEqual(entry.language, "ak")
        self.assertEqual(entry.passage_text, "TWI ONLY")
        self.assertEqual(entry.search_text, "John 3:16")
        self.assertIn("TWI ONLY", window.unquoted_display.toPlainText())
        # A repeated rolling chunk must not add a duplicate row.
        window._on_bridge_match({
            "verse_id": "John.3.16",
            "twi_text": "TWI ONLY",
            "english_text": "ENGLISH MUST NOT APPEAR",
            "status": "exact", "score": 90,
            "transcript": "phrase spoken without a reference"})
        self.assertEqual(len(window.unquoted), 1)

    def test_studio_resolves_akan_matches_from_twi_bible(self):
        from lp_ghana_studio import StudioWindow
        self.assertEqual(
            StudioWindow._match_translation(self._match(), "en"), "ak")
        self.assertEqual(
            StudioWindow._match_translation(self._match(), "ak"), "ak")


class AkanProjectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = str(ROOT / 'lp_ghana_src')
        if root not in sys.path:
            sys.path.insert(0, root)
        from openlp.plugins.bibles.lib.listener.projector import _resolve_versions
        cls.resolve = staticmethod(_resolve_versions)

    @staticmethod
    def _db(verses, **meta):
        class _Query:
            def __init__(self, n):
                self.n = n

            def count(self):
                return self.n

        class _Session:
            def __init__(self, n):
                self.n = n

            def query(self, _model):
                return _Query(self.n)

        class _DB:
            def __init__(self, n, values):
                self.session = _Session(n)
                self.Verse = object
                self.meta = values

            def get_meta(self, key):
                return self.meta.get(key)

        return _DB(verses, meta)

    def test_full_twi_bible_beats_five_verse_stub(self):
        bibles = {
            'ASV': self._db(0),
            'KJV': self._db(31102),
            'akan bible': self._db(5, name='akan bible',
                                   dual_language_akan='True', language_id='126'),
            'TWERE KRONKRON': self._db(31104, name='TWERE KRONKRON',
                                       dual_language_akan='True', language_id='126'),
        }
        english, akan = self.resolve(bibles)
        self.assertEqual(english, 'KJV')
        self.assertEqual(akan, 'TWERE KRONKRON')
        # Explicit operator choices still win over auto-detection.
        self.assertEqual(self.resolve(bibles, akan_version='akan bible'),
                         ('KJV', 'akan bible'))


class AkanWhisperRoutingTests(unittest.TestCase):
    """Verify the Akan Whisper adapter is lazy, gated, and routes projection."""

    def test_adapter_is_lazy_and_gates_on_twi_orthography(self):
        import akan_whisper
        adapter = akan_whisper.AkanWhisper()
        self.assertFalse(adapter.loaded)          # no weights loaded at construction
        self.assertTrue(akan_whisper.AkanWhisper.cached())
        self.assertTrue(adapter.is_akan(
            'Mfitiaseɛ no Onyankopɔn bɔɔ ɔsoro ne asase.'))
        self.assertTrue(adapter.is_akan('Na sɛdeɛ Onyankopɔn dɔɔ wiase nie'))
        self.assertFalse(adapter.is_akan(
            'In the beginning God created the heavens and the earth.'))

    def test_transcript_carries_language_without_breaking_str_behavior(self):
        import lp_ghana_listener as listener
        item = listener.Transcript('Yohane ti 3 nkyekyem 16', 'ak')
        self.assertEqual(item.language, 'ak')
        self.assertEqual(item.strip(), 'Yohane ti 3 nkyekyem 16')
        self.assertIn('Yohane', f'{item}')

    def test_needs_akan_check_only_for_non_english_or_twi_marks(self):
        import lp_ghana_listener as listener
        needs = listener.WhisperSTT._needs_akan_check
        self.assertFalse(needs('John 3:16', 'en'))
        self.assertFalse(needs('John 3:16', None))
        self.assertTrue(needs('John 3:16', 'tw'))
        self.assertTrue(needs('John 3:16', 'ak'))
        self.assertTrue(needs('Mfitiaseɛ no ɔsoro', 'en'))  # Whisper mislabel

    def test_akan_language_forces_twerɛ_kronkron_text_and_payload(self):
        streamer, events, projector = build_streamer()
        result = streamer.process_transcript_chunk(
            'Yohane ti 3 nkyekyem 16', language='ak')
        self.assertTrue(result['ok'])
        parsed = [e for e in events if e.stage == unified.PARSED]
        self.assertTrue(parsed)
        self.assertEqual(parsed[-1].data['language'], 'ak')
        # The resolved text must come from the Akan dataset, not the KJV.
        self.assertIn('Onyankopɔn', result['passage_text'])
        self.assertNotIn('For God so loved', result['passage_text'])

    def test_english_language_keeps_kjv_text(self):
        streamer, events, _ = build_streamer()
        result = streamer.process_transcript_chunk('John 3:16', language='en')
        self.assertIn('For God so loved', result['passage_text'])

    def test_config_enables_akan_by_default_and_can_be_disabled(self):
        self.assertTrue(unified.UnifiedConfig().akan_whisper)
        old = os.environ.get('LP_GHANA_NO_AKAN_WHISPER')
        try:
            os.environ['LP_GHANA_NO_AKAN_WHISPER'] = '1'
            self.assertFalse(unified.UnifiedConfig.from_env().akan_whisper)
        finally:
            if old is None:
                os.environ.pop('LP_GHANA_NO_AKAN_WHISPER', None)
            else:
                os.environ['LP_GHANA_NO_AKAN_WHISPER'] = old


class ContinuousStreamTests(unittest.TestCase):
    def test_single_english_verse_projects_with_resolved_text(self):
        streamer, events, _ = build_streamer()
        result = streamer.process_transcript_chunk("John 3:16")
        self.assertTrue(result["ok"])
        self.assertEqual(result["reference"], "John 3:16")
        self.assertIn("For God so loved", result["passage_text"])
        stages = [event.stage for event in events]
        self.assertIn(unified.PARSED, stages)
        self.assertIn(unified.LIVE, stages)
        streamer.close()

    def test_akan_verse_uses_twi_bible_text(self):
        streamer, _, _ = build_streamer()
        result = streamer.process_transcript_chunk("Yohane ti 3 nkyekyem 16")
        self.assertEqual(result["reference"], "John 3:16")
        self.assertTrue(result["passage_text"])
        self.assertTrue(any(ch in result["passage_text"] for ch in "ɛɔ"))
        streamer.close()

    def test_multi_verse_range_resolves_all_verses(self):
        streamer, _, _ = build_streamer()
        result = streamer.process_transcript_chunk("Romans 8:28-30")
        self.assertEqual(result["reference"], "Romans 8:28-30")
        self.assertGreater(len(result["passage_text"]), 150)
        streamer.close()

    def test_chapter_only_reference_flushes_at_stream_end(self):
        streamer, _, _ = build_streamer()
        self.assertIsNone(streamer.process_transcript_chunk("Psalm 23"))
        self.assertEqual(streamer.last_outcome, "awaiting_verse")
        result = streamer.flush_pending()
        self.assertIsNotNone(result)
        self.assertTrue(result["reference"].startswith("Psalms 23"))
        self.assertIn("The Lord is my shepherd", result["passage_text"])
        streamer.close()

    def test_split_reference_waits_for_explicit_verse(self):
        streamer, _, _ = build_streamer(grace=0.5)
        self.assertIsNone(streamer.process_transcript_chunk("Yohane ti 3"))
        self.assertEqual(streamer.last_outcome, "awaiting_verse")
        result = streamer.process_transcript_chunk("nkyekyem 16")
        self.assertIsNotNone(result)
        self.assertEqual(result["reference"], "John 3:16")
        self.assertIn("Na sɛdeɛ Onyankopɔn", result["passage_text"])
        streamer.close()

    def test_exact_repeat_is_suppressed_during_cooldown(self):
        streamer, events, _ = build_streamer(cooldown=10.0)
        first = streamer.process_transcript_chunk("John 3:16")
        second = streamer.process_transcript_chunk("John 3:16")
        self.assertIsNotNone(first)
        self.assertIsNone(second)
        self.assertEqual(streamer.last_outcome, "duplicate")
        self.assertTrue(any("Duplicate suppressed" in event.text for event in events))
        streamer.close()

    def test_different_verse_is_not_suppressed(self):
        streamer, _, _ = build_streamer(cooldown=10.0)
        streamer.process_transcript_chunk("John 3:16")
        second = streamer.process_transcript_chunk("John 3:17")
        self.assertIsNotNone(second)
        self.assertEqual(second["reference"], "John 3:17")
        streamer.close()

    def test_timer_flushed_chapter_is_counted(self):
        streamer, _, _ = build_streamer(cooldown=10.0, grace=0.02)
        self.assertIsNone(streamer.process_transcript_chunk("Psalm 23"))
        time.sleep(0.12)
        self.assertEqual(streamer.projected_count, 1)
        self.assertEqual(streamer.failed_count, 0)
        streamer.close()

    def test_no_hardcoded_trigger_needed(self):
        # No "read", "open", "go live" or any other trigger phrase.
        streamer, _, _ = build_streamer()
        result = streamer.process_transcript_chunk("Romans 8:28")
        self.assertIsNotNone(result)
        self.assertEqual(result["reference"], "Romans 8:28")
        streamer.close()

    def test_unified_listener_drives_continuous_stream(self):
        events = []
        config = unified.UnifiedConfig(
            backend="mock", phrases=["John 3:16", "John 3:16", "John 3:17"],
            dialect="asante_twi", dry_run=True, cooldown=10.0)
        projector = unified.LiveProjector(config, events.append)
        listener = unified.UnifiedListener(config, events.append)
        listener.projector = projector
        summary = listener.start()
        self.assertEqual(summary["heard"], 3)
        self.assertEqual(summary["verses"], 2)
        self.assertEqual(summary["duplicates"], 1)
        self.assertEqual(summary["live"], 2)
        self.assertEqual(summary["errors"], 0)

    def test_live_payload_targets_controller_display_bible(self):
        config = unified.UnifiedConfig(dry_run=True, dialect="asante_twi")
        projector = unified.LiveProjector(config, lambda event: None)
        projector.prepare()
        match, intent = scripture_parser.parse_with_intent("John 3:16")
        result = projector.project(
            match, intent,
            passage_text=verse_lookup.reference_text(match, translation="en"))
        self.assertEqual(result["mode"], "live")
        self.assertTrue(result["ok"])
        self.assertEqual(result["transport"], "dry-run")

    def test_http_transport_sends_live_target(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        import lp_dispatcher as dispatcher

        calls = []

        class FakeDispatcher:
            def send(self, reference, mode, **kwargs):
                calls.append((reference, mode, kwargs))
                return SimpleNamespace(
                    ok=True, status_code=200, url="http://localhost:4316/"
                    "api/v2/controller/display-bible",
                    message="ok", label="John 3:16",
                    payload={"reference": reference, "target": "live"})

        config = unified.UnifiedConfig(dry_run=False, dialect="asante_twi",
                                       verify_live=False)
        projector = unified.LiveProjector(config, lambda event: None)
        projector.dispatcher = FakeDispatcher()
        match, intent = scripture_parser.parse_with_intent("John 3:16")
        result = projector.project(match, intent, passage_text="For God so loved")
        self.assertEqual(result["transport"], "http")
        self.assertTrue(result["ok"])
        self.assertEqual(len(calls), 1)
        reference, mode, kwargs = calls[0]
        self.assertEqual(mode, dispatcher.MODE_LIVE)
        self.assertEqual(reference["book"], "John")
        self.assertTrue(kwargs["ignore_cooldown"])


class StudioPaneTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_parsed_event_updates_all_output_panes(self):
        from lp_ghana_studio import StudioWindow
        window = StudioWindow()
        passage = verse_lookup.reference_text(
            scripture_parser.parse_transcript("John 3:16"), translation="en")
        data = {
            "reference": {"book": "John", "chapter": 3, "verse": 16,
                          "end_verse": None},
            "language": "en", "dual": False, "passage_text": passage,
        }
        window._on_stage(unified.PARSED, "Parsed verse: John 3:16",
                         json.dumps(data, ensure_ascii=False))
        self.assertEqual(len(window.detections), 1)
        self.assertIn("For God so loved", window.output_text.toPlainText())
        self.assertIn("For God so loved", window.live_display.toHtml())
        # Confirming the LIVE result keeps the same resolved text on screen.
        window._on_stage(unified.LIVE, "Sent to LP Ghana Live: John 3:16",
                         json.dumps({"result": {"ok": True,
                                                "reference": "John 3:16",
                                                "passage_text": passage}},
                                    ensure_ascii=False))
        self.assertIn("For God so loved", window.output_text.toPlainText())


    def test_scripture_renders_large_bold_without_superscript(self):
        from types import SimpleNamespace
        from lp_ghana_studio import (
            StudioWindow, _scripture_html, SCRIPTURE_TEXT_PT)
        passage = verse_lookup.reference_text(
            scripture_parser.parse_transcript("John 3:16"), translation="en")
        markup = _scripture_html("John 3:16", passage)
        self.assertIn(f"font-size:{SCRIPTURE_TEXT_PT}pt", markup)
        self.assertIn("font-weight:700", markup)
        self.assertNotIn("<sup", markup.lower())
        self.assertNotIn("<sub", markup.lower())
        # OpenLP toggles and HTML sub/sup are flattened to full-size text.
        cleaned = _scripture_html(
            "John 3:16", "x<sup>3</sup>y<sub>4</sub>z{su}5{/su}")
        self.assertIn("x3y4z5", cleaned)
        window = StudioWindow()
        match = SimpleNamespace(book="John", chapter=3, verse=16,
                                end_verse=None, passage_text=passage)
        window._stage(match, passage_text=passage)
        self.assertIn("For God so loved", window.preview.toPlainText())
        self.assertIn("For God so loved", window.output_text.toPlainText())

    def test_passage_font_scales_down_to_fit_long_verse(self):
        from lp_ghana_studio import StudioWindow, ScriptureBrowser
        window = StudioWindow()
        widget = window.preview
        widget.resize(420, 260)
        self.app.processEvents()
        short = "For God so loved the world."
        long = " ".join([short] * 14)
        widget.set_passage("John 3:16", short)
        self.app.processEvents()
        short_pt = widget.fitted_pt
        widget.set_passage("John 3:16", long)
        self.app.processEvents()
        long_pt = widget.fitted_pt
        self.assertLess(long_pt, short_pt)
        self.assertGreaterEqual(long_pt, ScriptureBrowser.MIN_PT)
        self.assertLessEqual(long_pt, ScriptureBrowser.MAX_PT)

    def test_live_event_without_reference_does_not_stage_bogus_match(self):
        from lp_ghana_studio import StudioWindow
        window = StudioWindow()
        before = window.output_reference.text()
        window._on_stage(
            unified.LIVE, "Sent to LP Ghana Live: John 3:16",
            json.dumps({"result": {"ok": True, "reference": "John 3:16",
                                   "passage_text": "For God so loved"}}))
        self.assertEqual(window.output_reference.text(), before)
        self.assertEqual(len(window.detections), 0)


class AkanBibleBridgeTests(unittest.TestCase):
    """Offline bridge: XML alignment, Akan gate, exact/closest, callbacks."""

    @classmethod
    def setUpClass(cls):
        import akan_bible_bridge as bridge
        cls.bridge = bridge
        cls.corpus = bridge.BibleCorpus(ROOT).load()

    def test_corpus_aligns_twi_and_kjv(self):
        self.assertGreater(len(self.corpus.twi), 30000)
        self.assertGreater(len(self.corpus.kjv), 30000)
        twi, kjv = self.corpus.aligned('Genesis.1.1')
        self.assertIn('Onyankopɔn', twi)
        self.assertIn('In the beginning', kjv)

    def test_exact_match_returns_english_and_structured_keys(self):
        result = self.bridge.match_transcript(
            'Mfitiaseɛ no Onyankopɔn bɔɔ ɔsoro ne asase.', self.corpus)
        self.assertEqual(result['status'], 'exact')
        self.assertEqual(result['verse_id'], 'Genesis.1.1')
        self.assertIn('In the beginning', result['english_text'])
        for key in ('status', 'verse_id', 'twi_text', 'english_text',
                    'score', 'transcript'):
            self.assertIn(key, result)

    def test_bible_phrase_without_reference_matches_verse(self):
        # A partial quote (no "Genesis 1:1" spoken) must still find the verse.
        result = self.bridge.match_transcript(
            'Mfitiaseɛ no Onyankopɔn bɔɔ ɔsoro', self.corpus)
        self.assertNotEqual(result['status'], 'none')
        self.assertEqual(result['verse_id'], 'Genesis.1.1')
        self.assertTrue(result['twi_text'])

    def test_closest_and_none_statuses(self):
        closest = self.bridge.match_transcript(
            'Onyankopɔn bɔɔ ɔsoro ne asase a ɛyɛ fɛ', self.corpus)
        self.assertEqual(closest['status'], 'closest')
        self.assertGreater(closest['score'], 55)
        none = self.bridge.match_transcript(
            'please turn on the light in the kitchen', self.corpus)
        self.assertEqual(none['status'], 'none')
        self.assertEqual(none['verse_id'], '')

    def test_akan_gate_requires_twi(self):
        self.assertTrue(self.bridge.is_akan_speech(
            'Na sɛdeɛ Onyankopɔn dɔɔ wiase nie'))
        self.assertFalse(self.bridge.is_akan_speech(
            'For God so loved the world, that he gave his only begotten Son'))

    def test_asr_backend_is_lazy_and_swappable(self):
        asr = self.bridge.FasterWhisperASR()
        self.assertFalse(asr.loaded)
        self.assertTrue(hasattr(asr, 'transcribe_array'))
        self.assertIsInstance(asr, self.bridge.ASRBackend)

    def test_bridge_callbacks_fire_on_process_array(self):
        class FakeASR(self.bridge.ASRBackend):
            def transcribe_array(self, audio):
                return 'Mfitiaseɛ no Onyankopɔn bɔɔ ɔsoro ne asase.'
        bridge = self.bridge.AkanBibleBridge(asr=FakeASR(), root=ROOT)
        transcripts, matches = [], []
        bridge.on_transcript = transcripts.append
        bridge.on_match = matches.append
        result = bridge.process_array(np.zeros(1600, dtype=np.float32))
        self.assertEqual(result['status'], 'exact')
        self.assertEqual(len(transcripts), 1)
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0]['verse_id'], 'Genesis.1.1')

    def test_verse_id_roundtrip(self):
        parsed = self.bridge.parse_verse_id('Song of Solomon.2.1')
        self.assertEqual(parsed, ('Song of Solomon', 2, 1))
        self.assertEqual(self.bridge.normalise_verse_id(*parsed),
                         'Song of Solomon.2.1')


class StudioThemeTests(unittest.TestCase):
    """The visual redesign must stay dark-and-gold and keep every pane."""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_palette_is_dark_gold_and_free_of_neon(self):
        import lp_ghana_studio as studio
        qss = studio.studio_stylesheet("dark").lower()
        for neon in ("#84cc16", "#a3e635", "#65a30d", "#cbdd67"):
            self.assertNotIn(neon, qss)
        for token in (studio.CANVAS, studio.CARD, studio.BORDER,
                      studio.TEXT_PRIMARY, studio.TEXT_MUTED, studio.GOLD):
            self.assertIn(token.lower(), qss)
        # Emerald is confined to the live badge's rich text, never a widget.
        self.assertNotIn(studio.EMERALD.lower(), qss)

    def test_scriptures_page_is_three_columns_with_all_panes(self):
        import lp_ghana_studio as studio
        window = studio.StudioWindow()
        page = window.stack.widget(0)
        self.assertEqual(page.layout().count(), 3)

        def ancestors(widget):
            found = []
            while widget is not None:
                found.append(widget)
                widget = widget.parentWidget()
            return found

        for name in ("verse_list", "live_display", "transcript", "queue_list",
                     "output_text", "detection_list", "unquoted_list"):
            self.assertIn(page, ancestors(getattr(window, name)), name)

    def test_push_actions_use_gold_primary_style(self):
        from PySide6.QtWidgets import QPushButton
        import lp_ghana_studio as studio
        window = studio.StudioWindow()
        pushes = [b for b in window.findChildren(QPushButton)
                  if b.text() in ("Push live", "Push to live")]
        self.assertEqual(len(pushes), 2)
        for button in pushes:
            self.assertEqual(button.objectName(), "primaryButton")

    def test_live_badge_has_one_emerald_dot_and_escapes_text(self):
        import lp_ghana_studio as studio
        window = studio.StudioWindow()
        window._set_live_status("LP Ghana embedded - LIVE ready")
        text = window.top_status.text()
        self.assertEqual(text.count(studio.EMERALD), 1)
        self.assertIn("LP Ghana embedded - LIVE ready", text)
        window._set_live_status("<b>unsafe</b>")
        self.assertNotIn("<b>", window.top_status.text())

    def test_lists_have_zebra_rows_and_status_pill(self):
        import lp_ghana_studio as studio
        window = studio.StudioWindow()
        for name in ("verse_list", "detection_list", "queue_list",
                     "unquoted_list"):
            self.assertTrue(getattr(window, name).alternatingRowColors(), name)
        self.assertEqual(window.listen_status.objectName(), "pill")
        self.assertEqual(window.status_bar.objectName(), "statusBar")


class OperatorModeIsolationTests(unittest.TestCase):
    """Operator Dark/Light mode must never restyle audience projection."""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        import lp_ghana_studio as studio
        cls.app = QApplication.instance() or QApplication([])
        cls.studio = studio
        cls.prefs_path = studio.VIEW_PREFS_FILE
        cls.original_prefs = (cls.prefs_path.read_text(encoding="utf-8")
                              if cls.prefs_path.is_file() else None)

    @classmethod
    def tearDownClass(cls):
        if cls.original_prefs is None:
            try:
                cls.prefs_path.unlink()
            except Exception:
                pass
        else:
            cls.prefs_path.write_text(cls.original_prefs, encoding="utf-8")
        cls.studio.set_active_operator_theme("dark")

    def setUp(self):
        self.studio.set_active_operator_theme("dark")
        self.studio.save_operator_theme("dark")

    def test_theme_menu_exposes_operator_mode_dark_and_light(self):
        window = self.studio.StudioWindow()
        self.assertEqual(window.theme_button.text(), "Theme")
        self.assertEqual(
            [action.text() for action in window.theme_actions.values()],
            ["Operator Mode: Dark", "Operator Mode: Light"])
        self.assertTrue(window.theme_actions[window.operator_theme].isChecked())

    def test_daylight_palette_uses_requested_high_contrast_tokens(self):
        light = self.studio.operator_palette("light")
        self.assertEqual(light["CANVAS"], "#F4F5F7")
        self.assertEqual(light["CARD"], "#FFFFFF")
        self.assertEqual(light["TEXT_PRIMARY"], "#1A1D21")
        self.assertEqual(light["BORDER"], "#D8DCE3")
        self.assertIn("#B8860B", (light["GOLD"], light["GOLD_LIGHT"]))
        self.assertIn("#D4AF37", (light["GOLD"], light["GOLD_LIGHT"]))
        dark_qss = self.studio.studio_stylesheet("dark").lower()
        light_qss = self.studio.studio_stylesheet("light").lower()
        self.assertNotEqual(dark_qss, light_qss)
        for token in ("#f4f5f7", "#ffffff", "#1a1d21", "#d8dce3",
                      "#b8860b", "#d4af37"):
            self.assertIn(token, light_qss)

    def test_switch_styles_operator_roots_but_not_qapplication(self):
        previous_app_sheet = self.app.styleSheet()
        window = self.studio.StudioWindow()
        window.set_operator_theme("dark", persist=False)
        self.assertEqual(self.app.styleSheet(), previous_app_sheet)
        self.assertEqual(window._top_bar.styleSheet(), window.operator_stylesheet)
        self.assertEqual(window._scriptures_page.styleSheet(),
                         window.operator_stylesheet)
        self.assertEqual(window._songs_page.styleSheet(),
                         window.operator_stylesheet)
        slides_sheet = window._slides_page.styleSheet().lower()
        root_sheet = window.styleSheet().lower()
        for selector in ("qpushbutton", "qtextbrowser", "qlistwidget", "qtabbar"):
            self.assertNotIn(selector, slides_sheet)
            self.assertNotIn(selector, root_sheet)
        self.assertIn("qwidget#operatorroot", root_sheet)
        host_sheet = window.lp_host.styleSheet().lower()
        self.assertIn("qwidget#lpghanaembedhost", host_sheet)
        self.assertNotIn("qpushbutton", host_sheet)

    def test_embedded_widget_stylesheet_survives_theme_switch(self):
        from PySide6.QtWidgets import QWidget
        window = self.studio.StudioWindow()
        embedded = QWidget(window.lp_host)
        embedded.setObjectName("fakeOpenLPProjection")
        sentinel = "QWidget { background: rgb(7, 11, 19); }"
        embedded.setStyleSheet(sentinel)
        window.lp_host.layout().addWidget(embedded)
        window.set_operator_theme("light", persist=False)
        self.assertEqual(embedded.styleSheet(), sentinel)
        self.assertIn("#f4f5f7", window._top_bar.styleSheet().lower())
        self.assertNotIn("#f4f5f7", embedded.styleSheet().lower())

    def test_operator_theme_persists_without_dropping_view_prefs(self):
        window = self.studio.StudioWindow()
        window.view_actions["queue"].setChecked(True)
        window.set_operator_theme("light")
        saved = json.loads(self.prefs_path.read_text(encoding="utf-8"))
        self.assertEqual(saved[self.studio.OPERATOR_THEME_KEY], "light")
        self.assertTrue(saved["queue"])
        reopened = self.studio.StudioWindow()
        self.assertEqual(reopened.operator_theme, "light")
        self.assertTrue(reopened.theme_actions["light"].isChecked())
        window.view_actions["queue"].setChecked(False)

    def test_scripture_html_and_safety_controls_follow_theme(self):
        window = self.studio.StudioWindow()
        window.set_operator_theme("dark", persist=False)
        dark_html = self.studio._scripture_html("John 3:16", "For God so loved")
        dark = self.studio.operator_palette("dark")
        self.assertIn(dark["TEXT_PRIMARY"], dark_html)
        self.assertIn(dark["REFERENCE_GOLD"], dark_html)
        window.set_operator_theme("light", persist=False)
        light_html = self.studio._scripture_html("John 3:16", "For God so loved")
        light = self.studio.operator_palette("light")
        self.assertIn(light["TEXT_PRIMARY"], light_html)
        # References sit on the page, so Daylight uses the darker gold.
        self.assertEqual(light["REFERENCE_GOLD"], "#B8860B")
        self.assertIn(light["REFERENCE_GOLD"], light_html)
        self.assertTrue(window.lock_live_button.isCheckable())
        self.assertEqual(window.restore_last_button.objectName(),
                         "restoreLastButton")

    def test_views_lock_and_translation_controls_survive_switch(self):
        window = self.studio.StudioWindow()
        window.set_operator_theme("light", persist=False)
        window.view_actions["recent_detections"].setChecked(True)
        self.assertTrue(window._detections_panel.isVisibleTo(window))
        window.lock_live_button.setChecked(True)
        self.assertTrue(window._live_locked)
        window.lock_live_button.setChecked(False)
        self.assertFalse(window._live_locked)
        self.assertEqual(window.translation_en_button.objectName(),
                         "translationEnButton")
        self.assertEqual(window.translation_twi_button.objectName(),
                         "translationTwiButton")


class StudioWorkflowTests(unittest.TestCase):
    """Views toggles, Preview metadata and live browser search hand-off."""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        import lp_ghana_studio as studio
        cls.app = QApplication.instance() or QApplication([])
        cls.studio = studio
        cls.prefs_path = studio.VIEW_PREFS_FILE
        cls.original_prefs = (cls.prefs_path.read_text(encoding="utf-8")
                              if cls.prefs_path.is_file() else None)

    @classmethod
    def tearDownClass(cls):
        if cls.original_prefs is None:
            try:
                cls.prefs_path.unlink()
            except Exception:
                pass
        else:
            cls.prefs_path.write_text(cls.original_prefs, encoding="utf-8")

    def setUp(self):
        self.studio.save_view_prefs(dict(self.studio.DEFAULT_VIEW_PREFS))

    def test_view_defaults_and_spoken_sits_under_preview(self):
        window = self.studio.StudioWindow()
        self.assertEqual(
            {key: action.isChecked()
             for key, action in window.view_actions.items()},
            self.studio.DEFAULT_VIEW_PREFS)
        self.assertTrue(window._transcript_panel.isVisibleTo(window))
        self.assertFalse(window._queue_panel.isVisibleTo(window))
        self.assertFalse(window._detections_panel.isVisibleTo(window))
        # Spoken Scripture is always visible, directly after Preview.
        self.assertTrue(window._spoken_panel.isVisibleTo(window))
        right = window._right_layout
        self.assertIs(right.itemAt(0).widget(), window._preview_panel)
        self.assertIs(right.itemAt(1).widget(), window._spoken_panel)
        self.assertIs(right.itemAt(2).widget(), window._detections_panel)
        self.assertGreater(right.stretch(0), right.stretch(1))
        window.view_actions["recent_detections"].setChecked(True)
        self.assertTrue(window._detections_panel.isVisibleTo(window))
        self.assertTrue(window._spoken_panel.isVisibleTo(window))
        window.view_actions["recent_detections"].setChecked(False)
        self.assertFalse(window._detections_panel.isVisibleTo(window))
        self.assertTrue(window._spoken_panel.isVisibleTo(window))

    def test_panels_use_tight_margins_and_no_heavy_bezel(self):
        import lp_ghana_studio as studio
        window = studio.StudioWindow()
        margins = window._transcript_panel.layout().getContentsMargins()
        self.assertLessEqual(max(margins), 6)
        self.assertLessEqual(window._transcript_panel.layout().spacing(), 4)
        self.assertLessEqual(window._right_layout.spacing(), 4)
        qss = studio.studio_stylesheet("dark").lower()
        self.assertIn(studio.CARD.lower(), qss)
        self.assertIn("qgroupbox", qss)
        self.assertIn("border: none", qss)

    def test_view_toggle_persists_and_preserves_panel_state(self):
        window = self.studio.StudioWindow()
        window.queue_list.addItem("row must survive hiding")
        window.view_actions["queue"].setChecked(True)
        self.assertTrue(window._queue_panel.isVisibleTo(window))
        window.view_actions["queue"].setChecked(False)
        self.assertFalse(window._queue_panel.isVisibleTo(window))
        self.assertEqual(window.queue_list.count(), 1)
        saved = json.loads(self.prefs_path.read_text(encoding="utf-8"))
        self.assertFalse(saved["queue"])
        self.assertFalse(self.studio.StudioWindow().view_actions["queue"].isChecked())

    def test_preview_metadata_is_inline_and_reference_updates(self):
        from types import SimpleNamespace
        window = self.studio.StudioWindow()
        self.assertEqual(window.output_badge.objectName(), "metaBadge")
        self.assertEqual(window.output_reference.objectName(), "metaBadgeGold")
        self.assertEqual(window._preview_panel.title(), "")
        self.assertIs(window.preview, window.output_text)
        match = SimpleNamespace(
            book="John", chapter=3, verse=16, end_verse=None,
            language="en", dual=False, passage_text="For God so loved the world")
        window._stage(match, "For God so loved the world")
        self.assertEqual(window.output_reference.text(), "STAGED: John 3:16")

    def test_listener_lookup_updates_browser_without_staging(self):
        from PySide6.QtCore import Qt
        window = self.studio.StudioWindow()
        before = window.output_reference.text()
        window._sync_browser_search(
            "John 3:16", book="John", chapter=3, verse=16)
        self.assertEqual(window.search_box.text(), "John 3:16")
        self.assertEqual(window.chapter_spin.value(), 3)
        selected = window.verse_list.currentItem()
        self.assertIsNotNone(selected)
        self.assertEqual(selected.data(Qt.ItemDataRole.UserRole), 16)
        self.assertEqual(window.output_reference.text(), before)

    def test_manual_search_never_overwritten_by_listener(self):
        window = self.studio.StudioWindow()
        window.search_box.setText("my own query")
        window._on_manual_search_edited("my own query")
        window._sync_browser_search(
            "John 3:16", book="John", chapter=3, verse=16)
        self.assertEqual(window.search_box.text(), "my own query")

    def test_parsed_and_akan_events_sync_search(self):
        window = self.studio.StudioWindow()
        window._on_stage(unified.PARSED, "", json.dumps({
            "reference": {"book": "John", "chapter": 3, "verse": 16},
            "passage_text": "For God so loved the world",
            "language": "en"}))
        self.assertEqual(window.search_box.text(), "John 3:16")
        window._on_bridge_match({
            "verse_id": "Genesis.1.1", "twi_text": "TWI",
            "transcript": "Mfitiaseɛ", "status": "exact", "score": 95})
        self.assertEqual(window.search_box.text(), "Genesis 1:1")


class EmphasisAndOrderingTests(unittest.TestCase):
    """Repetition highlighting, newest-first rows, reference-only spoken pane."""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    @staticmethod
    def _match(book, chapter, verse, text):
        from types import SimpleNamespace
        return SimpleNamespace(
            book=book, chapter=chapter, verse=verse, end_verse=None,
            language="en", dual=False, passage_text=text)

    def test_repetition_tracker_ignores_stop_words_and_finds_phrases(self):
        import lp_ghana_studio as studio
        tracker = studio.RepetitionTracker()
        self.assertEqual(tracker.observe("For God so loved the world"), [])
        terms = tracker.observe("for God so loved the world")
        self.assertTrue(any("god so loved" in term for term in terms))
        self.assertIn("world", terms)
        self.assertNotIn("the", terms)
        self.assertNotIn("for", terms)

    def test_repeated_phrase_highlights_only_the_matching_verse(self):
        import lp_ghana_studio as studio
        window = studio.StudioWindow()
        passage = "For God so loved the world, that he gave his only begotten Son."
        window._stage(self._match("John", 3, 16, passage), passage)
        window._observe_spoken_transcript("For God so loved the world")
        window._observe_spoken_transcript("For God so loved the world")
        self.assertTrue(window.preview.active_highlights)
        self.assertTrue(any("god so loved" in term.lower()
                            for term in window.preview.active_highlights))
        markup = window.preview.toHtml().lower()
        # Emphasis now follows the active audience theme so it stays readable
        # over the mirrored background instead of using operator gold.
        self.assertIn(window.preview._colors["highlight"].lower(), markup)
        self.assertIn(window.preview._colors["highlight_bg"].lower(), markup)
        # A different verse in the other pane must not be highlighted.
        window.live_display.set_passage(
            "Genesis 1:1", "In the beginning God created")
        self.assertEqual(window.live_display.active_highlights, [])

    def test_emphasis_clears_on_verse_switch_and_manual_button(self):
        import lp_ghana_studio as studio
        window = studio.StudioWindow()
        passage = "For God so loved the world, that he gave his only begotten Son."
        window._stage(self._match("John", 3, 16, passage), passage)
        window._observe_spoken_transcript("for God so loved the world")
        window._observe_spoken_transcript("for God so loved the world")
        self.assertTrue(window.preview.active_highlights)
        other = "In the beginning God created the heaven and the earth."
        window._stage(self._match("Genesis", 1, 1, other), other)
        self.assertEqual(window.preview.active_highlights, [])
        window._stage(self._match("John", 3, 16, passage), passage)
        window._observe_spoken_transcript("for God so loved the world")
        window._observe_spoken_transcript("for God so loved the world")
        self.assertTrue(window.preview.active_highlights)
        self.assertEqual(window.clear_highlight_button.objectName(),
                         "clearHighlightButton")
        window.clear_highlight_button.click()
        self.app.processEvents()
        self.assertEqual(window.preview.active_highlights, [])

    def test_next_slide_clears_emphasis(self):
        import lp_ghana_studio as studio
        window = studio.StudioWindow()
        window.config.dry_run = True
        ranged = self._match("Romans", 8, 28, "")
        ranged.end_verse = 29
        window._stage(ranged)
        self.assertGreater(len(window.output_verses), 1)
        token = window.preview._passage.split()[0].strip(",.;:")
        window.preview.set_highlights([token])
        self.assertTrue(window.preview.active_highlights)
        window._change_slide(1)
        self.assertEqual(window.preview.active_highlights, [])

    def test_recent_detections_newest_first_without_consecutive_duplicate(self):
        import lp_ghana_studio as studio
        from PySide6.QtWidgets import QLabel
        window = studio.StudioWindow()
        window._record_detection(
            self._match("John", 3, 16, "For God so loved the world"))
        window._record_detection(
            self._match("Genesis", 1, 1, "In the beginning God created"))
        self.assertEqual(window.detection_list.count(), 2)
        top = window.detection_list.itemWidget(window.detection_list.item(0))
        self.assertIn("Genesis 1:1", top.findChildren(QLabel)[0].text())
        window._record_detection(
            self._match("Genesis", 1, 1, "In the beginning God created"))
        self.assertEqual(window.detection_list.count(), 2)
        self.assertEqual(len(window.detections), 2)

    def test_spoken_rows_show_reference_only_but_stage_full_passage(self):
        import lp_ghana_studio as studio
        from PySide6.QtWidgets import QLabel, QPushButton
        window = studio.StudioWindow()
        passage = "For God so loved the world, that he gave his only begotten Son."
        window._record_unquoted({
            "reference": "John 3:16", "book": "John", "chapter": 3, "verse": 16,
            "translation": "en", "passage_text": passage,
            "spoken": "for god so loved", "score": 90.0})
        row = window.unquoted_list.itemWidget(window.unquoted_list.item(0))
        label = row.findChildren(QLabel)[0].text()
        self.assertIn("John 3:16", label)
        self.assertNotIn("For God so loved", label)
        self.assertEqual(window.unquoted[0].passage_text, passage)
        # The panel's Stage in Preview action must load the full passage even
        # though the row itself shows only the reference.
        window._stage_unquoted_preview()
        self.app.processEvents()
        self.assertIn("For God so loved", window.output_text.toPlainText())
        buttons = {b.text(): b for b in row.findChildren(QPushButton)}
        pushed = []
        window._present_match = lambda entry: pushed.append(entry)
        buttons["Live"].click()
        self.app.processEvents()
        self.assertEqual(len(pushed), 1)
        self.assertEqual(pushed[0].passage_text, passage)


class LiveLockAndRestoreTests(unittest.TestCase):
    """Lock Live freezes projection; Restore Last is a one-step undo."""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    @staticmethod
    def _match(book, chapter, verse, text, language="en"):
        from types import SimpleNamespace
        return SimpleNamespace(
            book=book, chapter=chapter, verse=verse, end_verse=None,
            search_text=f"{book} {chapter}:{verse}", akan_display="",
            language=language, dual=False, passage_text=text)

    def test_lock_controls_are_compact_and_gold_when_checked(self):
        import lp_ghana_studio as studio
        window = studio.StudioWindow()
        self.assertEqual(window.lock_live_button.text(), "Lock Live")
        self.assertTrue(window.lock_live_button.isCheckable())
        self.assertEqual(window.lock_live_button.objectName(), "lockLiveButton")
        self.assertEqual(window.restore_last_button.text(), "Restore Last")
        self.assertEqual(window.restore_last_button.objectName(),
                         "restoreLastButton")
        qss = studio.studio_stylesheet("dark").lower()
        self.assertIn("#locklivebutton:checked", qss)
        self.assertIn(studio.GOLD.lower(), qss)

    def test_gate_blocks_projection_until_unlocked(self):
        import lp_ghana_studio as studio
        window = studio.StudioWindow()
        calls = []

        class FakeProjector:
            def project(self, *args, **kwargs):
                calls.append((args, kwargs))
                return {"ok": True}

        gate = studio.LiveProjectionGate(FakeProjector(),
                                         lambda: window._live_locked)
        match = self._match("John", 3, 16, "For God so loved")
        window._live_locked = True
        blocked = gate.project(match, None, passage_text="For God so loved")
        self.assertTrue(blocked["locked"])
        self.assertEqual(calls, [])
        window._live_locked = False
        allowed = gate.project(match, None, passage_text="For God so loved")
        self.assertTrue(allowed["ok"])
        self.assertEqual(len(calls), 1)

    def test_locked_manual_push_stages_preview_without_dispatch(self):
        import lp_ghana_studio as studio
        window = studio.StudioWindow()
        window.config.dry_run = True
        match = self._match("John", 3, 16, "For God so loved the world")
        window.lock_live_button.setChecked(True)
        self.app.processEvents()
        dispatched = []
        window.fast_gate.project = (
            lambda *a, **k: dispatched.append((a, k)) or {"ok": True})
        window._present_match(match)
        self.app.processEvents()
        self.assertEqual(dispatched, [])
        self.assertIn("STAGED: John 3:16", window.output_reference.text())
        self.assertIn("For God so loved", window.output_text.toPlainText())
        self.assertIn("locked", window.status_bar.text().lower())

    def test_locked_live_event_keeps_live_but_stages_preview(self):
        import lp_ghana_studio as studio
        window = studio.StudioWindow()
        first = self._match("Genesis", 1, 1, "In the beginning God created")
        window._set_live_display(
            "Genesis 1:1", "In the beginning God created", first)
        window.lock_live_button.setChecked(True)
        data = {"result": {
            "ok": True, "reference": "John 3:16",
            "passage_text": "For God so loved the world",
            "payload": {"reference": {"book": "John", "chapter": 3,
                                      "verse": 16}}}}
        window._on_stage(unified.LIVE, "Sent to LP Ghana Live: John 3:16",
                         json.dumps(data))
        self.assertIn("In the beginning", window.live_display.toPlainText())
        self.assertNotIn("For God so loved", window.live_display.toPlainText())
        self.assertEqual(window.output_reference.text(), "STAGED: John 3:16")
        self.assertIn("For God so loved", window.output_text.toPlainText())

    def test_backup_captures_previous_verse_and_restore_swaps(self):
        import lp_ghana_studio as studio
        window = studio.StudioWindow()
        first = self._match("Genesis", 1, 1, "In the beginning God created")
        second = self._match("John", 3, 16, "For God so loved the world")
        window._set_live_display(
            "Genesis 1:1", "In the beginning God created", first)
        window._set_live_display(
            "John 3:16", "For God so loved the world", second)
        self.assertEqual(window._restore_last["reference"], "Genesis 1:1")
        self.assertTrue(window.restore_last_button.isEnabled())
        dispatched = []
        window.fast_gate.project = (
            lambda *a, **k: dispatched.append(k) or {"ok": True})
        window._restore_last_live()
        worker = window.action_worker
        self.assertIsNotNone(worker)
        self.assertTrue(worker.wait(3000))
        self.app.processEvents()
        self.assertIn("In the beginning", window.live_display.toPlainText())
        self.assertEqual(window._restore_last["reference"], "John 3:16")
        self.assertEqual(len(dispatched), 1)
        self.assertEqual(dispatched[0]["passage_text"],
                         "In the beginning God created")

    def test_restore_disabled_without_backup_and_while_locked(self):
        import lp_ghana_studio as studio
        window = studio.StudioWindow()
        self.assertFalse(window.restore_last_button.isEnabled())
        window._set_live_display("Genesis 1:1", "In the beginning", None)
        self.assertFalse(window.restore_last_button.isEnabled())
        window._set_live_display("John 3:16", "For God so loved", None)
        self.assertTrue(window.restore_last_button.isEnabled())
        window.lock_live_button.setChecked(True)
        self.assertFalse(window.restore_last_button.isEnabled())
        window.lock_live_button.setChecked(False)
        self.assertTrue(window.restore_last_button.isEnabled())

    def test_next_slide_while_locked_only_moves_preview(self):
        import lp_ghana_studio as studio
        window = studio.StudioWindow()
        window.config.dry_run = False
        ranged = self._match("Romans", 8, 28, "")
        ranged.end_verse = 29
        window._stage(ranged)
        self.assertGreater(len(window.output_verses), 1)
        window.lock_live_button.setChecked(True)
        called = []
        window._progress_request = (
            lambda action: called.append(action) or {"ok": True})
        window._change_slide(1)
        self.assertEqual(called, [])
        self.assertIn("locked", window.status_bar.text().lower())

    def test_listener_worker_receives_the_gate(self):
        import lp_ghana_studio as studio
        from lp_ghana_studio import StudioWindow
        window = StudioWindow()
        captured = {}

        class FakeSignal:
            def connect(self, *_args, **_kwargs):
                return None

        class FakeWorker:
            def __init__(self, settings, projector):
                captured["projector"] = projector
                self.stage = FakeSignal()
                self.finished = FakeSignal()

            def start(self):
                return None

            def isRunning(self):
                return False

        with mock.patch.object(studio, "StudioListenerWorker", FakeWorker):
            window.start_listening()
        self.assertIs(captured["projector"], window.projector_gate)
        self.assertIsNot(captured["projector"], window.projector)


class VoiceVerseNavigationTests(unittest.TestCase):
    """Explicit spoken commands step or jump inside the active chapter."""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    @staticmethod
    def _match(book, chapter, verse, passage=""):
        from types import SimpleNamespace
        return SimpleNamespace(
            book=book, chapter=chapter, verse=verse, end_verse=None,
            search_text=f"{book} {chapter}:{verse}", akan_display="",
            language="en", dual=False, passage_text=passage)

    @staticmethod
    def _text(match):
        return verse_lookup.reference_text(
            match, translation="en", project_root=ROOT)

    def _primed_window(self):
        import lp_ghana_studio as studio
        window = studio.StudioWindow()
        window.config.dry_run = True
        window.fast_projector.config.dry_run = True
        window.projector.config.dry_run = True
        match = self._match("John", 3, 16)
        passage = self._text(match)
        window._stage(match, passage_text=passage)
        window._set_live_display("John 3:16", passage, match)
        return window, match, passage

    def test_parser_requires_verse_context_and_supports_number_words(self):
        import lp_ghana_studio as studio
        parse = studio.parse_voice_verse_command
        for phrase in ("next verse", "go to the next verse",
                       "read the next verse"):
            self.assertEqual(parse(phrase), {"action": "next"})
        for phrase in ("previous verse", "go back to the previous verse",
                       "bring back the previous verse", "go back one verse"):
            self.assertEqual(parse(phrase), {"action": "previous"})
        self.assertEqual(parse("verse 3"), {"action": "jump", "number": 3})
        self.assertEqual(parse("verse ten"), {"action": "jump", "number": 10})
        self.assertEqual(parse("go to verse 20"),
                         {"action": "jump", "number": 20})
        self.assertEqual(parse("read verse 14"),
                         {"action": "jump", "number": 14})
        self.assertEqual(parse("nkyekyem du"),
                         {"action": "jump", "number": 10})
        for loose in ("go forward", "go back", "come back", "next", "verse",
                      "turn to John 3:16"):
            self.assertIsNone(parse(loose), loose)

    def test_next_verse_unlocked_updates_live_preview_and_browser(self):
        window, _match, _passage = self._primed_window()
        self.assertTrue(window._handle_voice_navigation("read the next verse"))
        worker = window.action_worker
        self.assertIsNotNone(worker)
        self.assertTrue(worker.wait(3000))
        self.app.processEvents()
        expected = self._text(self._match("John", 3, 17))
        self.assertEqual(window.output_reference.text(), "STAGED: John 3:17")
        self.assertIn(expected[:40], window.live_display.toPlainText())
        self.assertIn(expected[:40], window.output_text.toPlainText())
        self.assertEqual(window.search_box.text(), "John 3:17")

    def test_previous_verse_while_locked_only_stages_preview(self):
        window, _match, passage = self._primed_window()
        window.lock_live_button.setChecked(True)
        self.assertTrue(window._handle_voice_navigation("go back one verse"))
        expected = self._text(self._match("John", 3, 15))
        self.assertIn(passage[:40], window.live_display.toPlainText())
        self.assertEqual(window.output_reference.text(), "STAGED: John 3:15")
        self.assertIn(expected[:40], window.output_text.toPlainText())
        self.assertEqual(window.search_box.text(), "John 3:15")
        self.assertIsNone(window.action_worker)

    def test_direct_jump_ignores_out_of_range_verse(self):
        window, _match, passage = self._primed_window()
        self.assertFalse(window._handle_voice_navigation("verse 999"))
        self.assertEqual(window.output_reference.text(), "STAGED: John 3:16")
        self.assertIn(passage[:40], window.live_display.toPlainText())
        self.assertIn("not found", window.status_bar.text().lower())
        self.assertIsNone(window.action_worker)

    def test_direct_jump_uses_active_chapter_for_spoken_number(self):
        window, _match, _passage = self._primed_window()
        self.assertTrue(window._handle_voice_navigation("go to verse twenty"))
        worker = window.action_worker
        self.assertTrue(worker.wait(3000))
        self.app.processEvents()
        expected = self._text(self._match("John", 3, 20))
        self.assertEqual(window.output_reference.text(), "STAGED: John 3:20")
        self.assertIn(expected[:40], window.live_display.toPlainText())
        self.assertEqual(window.search_box.text(), "John 3:20")

    def test_loose_utterances_never_move_the_verse(self):
        window, _match, passage = self._primed_window()
        for phrase in ("go forward", "go back", "come back", "verse", "next"):
            self.assertFalse(window._handle_voice_navigation(phrase))
        self.assertEqual(window.output_reference.text(), "STAGED: John 3:16")
        self.assertIn(passage[:40], window.live_display.toPlainText())
        self.assertIsNone(window.action_worker)

    def test_heard_and_akan_transcripts_call_navigation_handler(self):
        import lp_ghana_studio as studio
        window = studio.StudioWindow()
        window._handle_voice_navigation = mock.Mock(return_value=False)
        window._on_stage(unified.HEARD, "next verse", "{}")
        window._handle_voice_navigation.assert_called_once_with("next verse")
        window._handle_voice_navigation = mock.Mock(return_value=False)
        window._on_bridge_transcript("verse ten")
        window._handle_voice_navigation.assert_called_once_with("verse ten")


class BilingualTranslationSwitchTests(unittest.TestCase):
    """Voice cues and the EN/TWI pill swap the same verse safely."""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    @staticmethod
    def _match(book, chapter, verse, passage=""):
        from types import SimpleNamespace
        return SimpleNamespace(
            book=book, chapter=chapter, verse=verse, end_verse=None,
            search_text=f"{book} {chapter}:{verse}", akan_display="",
            language="en", dual=False, passage_text=passage)

    def _primed_window(self):
        import lp_ghana_studio as studio
        window = studio.StudioWindow()
        window.config.dry_run = True
        window.fast_projector.config.dry_run = True
        window.projector.config.dry_run = True
        match = self._match("John", 3, 16)
        english = verse_lookup.reference_text(
            match, translation="en", project_root=ROOT)
        window._stage(match, passage_text=english)
        window._set_live_display("John 3:16", english, match)
        return window, match, english

    def test_translation_cues_require_explicit_cue_phrases(self):
        import lp_ghana_studio as studio
        parse = studio.parse_voice_translation_command
        for cue in ("in Twi", "the Twi says", "read in Twi", "in Akan",
                    "Akan version", "in Twee", "the Tree says",
                    "read in Twee", "Twi version", "switch to Akan"):
            self.assertEqual(parse(cue), "ak", cue)
        for cue in ("in English", "the English says", "read in English",
                    "English version", "switch to English"):
            self.assertEqual(parse(cue), "en", cue)
        for loose in ("tree", "twee", "Twi", "Akan", "English",
                      "go to verse 3", "the book says"):
            self.assertIsNone(parse(loose), loose)

    def test_pill_is_compact_gold_and_starts_on_english(self):
        import lp_ghana_studio as studio
        window = studio.StudioWindow()
        self.assertEqual(window.translation_en_button.text(), "EN")
        self.assertEqual(window.translation_twi_button.text(), "TWI")
        self.assertTrue(window.translation_en_button.isChecked())
        self.assertFalse(window.translation_twi_button.isChecked())
        qss = studio.studio_stylesheet("dark").lower()
        self.assertIn("#translationenbutton:checked", qss)
        self.assertIn(studio.GOLD.lower(), qss)

    def test_manual_pill_swaps_both_ways_on_same_verse(self):
        window, _match, english = self._primed_window()
        twi = verse_lookup.verse_text(
            "John", 3, 16, translation="ak", project_root=ROOT)
        window.translation_twi_button.click()
        worker = window.action_worker
        self.assertTrue(worker.wait(3000))
        self.app.processEvents()
        self.assertIn(twi[:40], window.preview.toPlainText())
        self.assertIn(twi[:40], window.live_display.toPlainText())
        self.assertEqual(window.output_reference.text(), "STAGED: John 3:16")
        self.assertEqual(window.translation_combo.currentData(), "ak")
        self.assertTrue(window.translation_twi_button.isChecked())

        window.translation_en_button.click()
        worker = window.action_worker
        self.assertTrue(worker.wait(3000))
        self.app.processEvents()
        self.assertIn(english[:40], window.preview.toPlainText())
        self.assertIn(english[:40], window.live_display.toPlainText())
        self.assertEqual(window.translation_combo.currentData(), "en")
        self.assertTrue(window.translation_en_button.isChecked())

    def test_voice_cue_switches_active_verse_translation(self):
        window, _match, english = self._primed_window()
        twi = verse_lookup.verse_text(
            "John", 3, 16, translation="ak", project_root=ROOT)
        self.assertTrue(window._handle_voice_translation("read in Twee"))
        worker = window.action_worker
        self.assertTrue(worker.wait(3000))
        self.app.processEvents()
        self.assertIn(twi[:40], window.preview.toPlainText())
        self.assertIn(twi[:40], window.live_display.toPlainText())
        self.assertEqual(window.output_reference.text(), "STAGED: John 3:16")
        self.assertNotIn(english[:40], window.preview.toPlainText())

    def test_locked_live_only_preview_changes_translation(self):
        window, _match, english = self._primed_window()
        twi = verse_lookup.verse_text(
            "John", 3, 16, translation="ak", project_root=ROOT)
        window.lock_live_button.setChecked(True)
        self.assertTrue(window._switch_translation("ak", source="voice"))
        self.assertIn(english[:40], window.live_display.toPlainText())
        self.assertIn(twi[:40], window.preview.toPlainText())
        self.assertEqual(window.output_reference.text(), "STAGED: John 3:16")
        self.assertIsNone(window.action_worker)

    def test_missing_translation_keeps_current_display(self):
        import lp_ghana_studio as studio
        window, _match, english = self._primed_window()
        with mock.patch.object(studio.verse_lookup, "verse_text",
                               return_value=""):
            result = window._switch_translation("ak")
        self.assertFalse(result)
        self.assertIn("unavailable", window.status_bar.text().lower())
        self.assertIn(english[:40], window.preview.toPlainText())
        self.assertIn(english[:40], window.live_display.toPlainText())
        self.assertEqual(window.translation_combo.currentData(), "en")
        self.assertTrue(window.translation_en_button.isChecked())
        self.assertIsNone(window.action_worker)

    def test_heard_and_akan_transcripts_call_translation_handler(self):
        import lp_ghana_studio as studio
        window = studio.StudioWindow()
        window._handle_voice_translation = mock.Mock(return_value=False)
        window._on_stage(unified.HEARD, "in Twi", "{}")
        window._handle_voice_translation.assert_called_once_with("in Twi")
        window._handle_voice_translation = mock.Mock(return_value=False)
        window._on_bridge_transcript("in English")
        window._handle_voice_translation.assert_called_once_with("in English")


class AudienceProjectionThemeTests(unittest.TestCase):
    """Audience themes must stay offline, persistent and operator-isolated."""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        import lp_ghana_studio as studio
        import audience_themes as audience

        cls.app = QApplication.instance() or QApplication([])
        cls.studio = studio
        cls.audience = audience
        cls.prefs_path = studio.VIEW_PREFS_FILE
        cls.original_prefs = (cls.prefs_path.read_text(encoding="utf-8")
                              if cls.prefs_path.is_file() else None)

    @classmethod
    def tearDownClass(cls):
        if cls.original_prefs is None:
            try:
                cls.prefs_path.unlink()
            except Exception:
                pass
        else:
            cls.prefs_path.write_text(cls.original_prefs, encoding="utf-8")
        cls.studio.set_active_operator_theme("dark")

    def setUp(self):
        self.prefs_path.write_text(json.dumps({
            "live_transcript": True,
            "queue": False,
            "recent_detections": False,
            "operator_mode": "dark",
            "audience_theme": "classic_sanctuary",
            "audience_image": "",
            "audience_scrim": True,
        }, indent=2, sort_keys=True), encoding="utf-8")

    def test_five_offline_presets_have_requested_names_and_palette(self):
        labels = [spec["label"] for spec in self.audience.PRESETS.values()]
        self.assertEqual(labels, [
            "Classic Sanctuary Dark",
            "Open Bible Parchment",
            "Cathedral Royal Blue",
            "Warm Worship Amber",
            "Pure High-Contrast Black",
        ])
        self.assertEqual(self.audience.preset("pure_high_contrast_black")["stops"][0][1],
                         (0, 0, 0))
        self.assertEqual(self.audience.preset("open_bible_parchment")["kind"],
                         "light")
        self.assertIn("#2B2118", self.audience.preset("open_bible_parchment")["text"])

    def test_backgrounds_render_locally_and_scrim_changes_pixels(self):
        selection = self.audience.resolve_selection({})
        plain = self.audience.build_background(
            selection, size=(320, 180), scrim=False)
        scrimmed = self.audience.build_background(
            selection, size=(320, 180), scrim=True)
        self.assertEqual(plain.size(), scrimmed.size())
        self.assertNotEqual(plain.pixel(160, 90), scrimmed.pixel(160, 90))

    def test_custom_image_validation_and_missing_fallback(self):
        from PySide6.QtGui import QImage

        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            image_path = folder / "church.jpg"
            image = QImage(64, 64, QImage.Format.Format_RGB888)
            image.fill(0xFF243A5A)
            self.assertTrue(image.save(str(image_path), "JPG"))
            self.assertEqual(
                self.audience.validate_custom_image(image_path), image_path)
            self.assertIsNone(self.audience.validate_custom_image(folder / "church.gif"))
            selection = self.audience.resolve_selection({
                "audience_theme": "classic_sanctuary",
                "audience_image": str(image_path),
            })
            self.assertEqual(selection["key"], "custom")
            self.assertEqual(selection["image"], image_path)
            fallback = self.audience.resolve_selection({
                "audience_theme": "warm_worship_amber",
                "audience_image": str(folder / "moved.jpg"),
            })
            self.assertEqual(fallback["key"], "warm_worship_amber")
            self.assertTrue(fallback["missing_custom"])
            self.assertIsNone(fallback["image"])

    def test_installed_openlp_theme_uses_image_and_contrast_text(self):
        from types import SimpleNamespace

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            theme_root = root / "themes"
            manager = SimpleNamespace(theme_path=theme_root,
                                      load_themes=lambda: None)
            selection = self.audience.resolve_selection({
                "audience_theme": "open_bible_parchment"})
            background = self.audience.ensure_background(
                selection, root, scrim=True, size=(320, 180))
            name = self.audience.install_theme(
                selection, background, root, theme_manager=manager)
            payload = json.loads(
                (theme_root / name / f"{name}.json").read_text(encoding="utf-8"))
            self.assertEqual(payload["background"]["type"], "image")
            self.assertEqual(payload["font"]["main"]["color"], "#2B2118")
            self.assertEqual(
                payload["background"]["filename"]["json_meta"]["class"],
                "Path")
            self.assertTrue((theme_root / background.name).is_file())

    def test_emphasis_markup_uses_theme_readable_tag(self):
        parchment = self.audience.resolve_selection({
            "audience_theme": "open_bible_parchment"})
        black = self.audience.resolve_selection({
            "audience_theme": "pure_high_contrast_black"})
        marked = self.audience.wrap_projection_emphasis(
            "For God so loved the world", ["so loved"],
            self.audience.emphasis_tag(parchment))
        self.assertIn("{r}{st}so loved{/st}{/r}", marked)
        dark_marked = self.audience.wrap_projection_emphasis(
            "God so loved", ["God"], self.audience.emphasis_tag(black))
        self.assertIn("{y}{st}God{/st}{/y}", dark_marked)
        self.assertEqual(
            self.audience.wrap_projection_emphasis("John 3:16", [], "y"),
            "John 3:16")

    def test_theme_menu_and_dialog_show_all_presets_without_cockpit_images(self):
        window = self.studio.StudioWindow()
        self.assertIn("Audience / Second Screen Themes",
                      window.audience_theme_action.text())
        with mock.patch.object(window, "_apply_audience_theme", return_value=True):
            dialog = window.open_audience_theme_dialog()
        self.assertEqual(len(dialog.preset_buttons), 5)
        self.assertFalse(dialog.preview_label.pixmap().isNull())
        self.assertNotIn("url(", window._scriptures_page.styleSheet().lower())
        self.assertNotIn("background-image", window._top_bar.styleSheet().lower())
        dialog.close()

    def test_audience_prefs_persist_alongside_views_and_operator_mode(self):
        window = self.studio.StudioWindow()
        with mock.patch.object(window, "_apply_audience_theme", return_value=True):
            window._select_audience_preset("cathedral_royal_blue")
        saved = json.loads(self.prefs_path.read_text(encoding="utf-8"))
        self.assertEqual(saved["audience_theme"], "cathedral_royal_blue")
        self.assertEqual(saved["audience_image"], "")
        self.assertEqual(saved["operator_mode"], "dark")
        self.assertIn("live_transcript", saved)
        reopened = self.studio.StudioWindow()
        self.assertEqual(reopened.audience_selection["key"],
                         "cathedral_royal_blue")
        self.assertTrue(reopened.theme_actions["dark"].isChecked())

    def test_dispatcher_can_activate_installed_theme(self):
        import lp_dispatcher as dispatcher

        disp = dispatcher.LPGhanaDispatcher(dry_run=True)
        result = disp.set_theme("LPGHANA-AI-classic_sanctuary")
        self.assertTrue(result.ok)
        self.assertEqual(result.payload["theme"],
                         "LPGHANA-AI-classic_sanctuary")

    def test_projection_worker_sends_emphasis_to_second_screen(self):
        from types import SimpleNamespace

        window = self.studio.StudioWindow()
        passage = "For God so loved"
        window.preview.set_passage("John 3:16", passage)
        window.preview.set_highlights(["God"])
        seen = {}

        def fake_project(match, intent=None, passage_text=None,
                         highlights=None, emphasis_tag=None):
            seen.update({"passage": passage_text,
                         "highlights": list(highlights or []),
                         "emphasis_tag": emphasis_tag})
            return {"ok": True}

        window.fast_gate.project = fake_project
        window._start_projection_worker(
            SimpleNamespace(search_text="John 3:16"), passage)
        self.assertTrue(window.action_worker.wait(3000))
        self.app.processEvents()
        self.assertEqual(seen["passage"], passage)
        self.assertEqual(seen["highlights"], ["God"])
        self.assertEqual(seen["emphasis_tag"], "y")

    def test_emphasis_change_refreshes_the_projected_verse(self):
        from types import SimpleNamespace

        window = self.studio.StudioWindow()
        passage = "For God so loved"
        window.preview.set_passage("Other", "Different passage")
        window.live_display.set_passage("John 3:16", passage)
        window.live_display.set_highlights(["God"])
        window._current_live = {
            "reference": "John 3:16",
            "passage_text": passage,
            "match": SimpleNamespace(search_text="John 3:16"),
        }
        window._projected_highlights = []
        window._schedule_emphasis_projection()
        self.assertTrue(window._emphasis_timer.isActive())
        seen = {}

        def fake_project(match, intent=None, passage_text=None,
                         highlights=None, emphasis_tag=None):
            seen.update({"passage": passage_text,
                         "highlights": list(highlights or [])})
            return {"ok": True}

        window.fast_gate.project = fake_project
        window._push_emphasis_update()
        self.assertTrue(window.action_worker.wait(3000))
        self.app.processEvents()
        self.assertEqual(window.action_worker.action, "emphasis")
        self.assertEqual(seen["passage"], passage)
        self.assertEqual(seen["highlights"], ["God"])


class DirectMonitorOutputTests(unittest.TestCase):
    """Direct monitors must work without Remote API or operator-theme leakage."""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        import lp_ghana_studio as studio

        cls.app = QApplication.instance() or QApplication([])
        cls.studio = studio
        cls.prefs_path = studio.VIEW_PREFS_FILE
        cls.original_prefs = (cls.prefs_path.read_text(encoding="utf-8")
                              if cls.prefs_path.is_file() else None)

    @classmethod
    def tearDownClass(cls):
        if cls.original_prefs is None:
            try:
                cls.prefs_path.unlink()
            except Exception:
                pass
        else:
            cls.prefs_path.write_text(cls.original_prefs, encoding="utf-8")
        cls.studio.set_active_operator_theme("dark")

    def setUp(self):
        self.windows = []
        self.prefs_path.write_text(json.dumps({
            "live_transcript": True,
            "queue": False,
            "recent_detections": False,
            "operator_mode": "dark",
            "audience_theme": "classic_sanctuary",
            "audience_image": "",
            "audience_scrim": True,
            "direct_live_screen": None,
            "direct_preview_screen": None,
        }, indent=2, sort_keys=True), encoding="utf-8")

    def tearDown(self):
        for window in self.windows:
            try:
                window.close()
            except Exception:
                pass
        self.windows = []

    def new_window(self):
        window = self.studio.StudioWindow()
        self.windows.append(window)
        return window

    def test_screen_labels_and_assignment_normalisation(self):
        from types import SimpleNamespace

        screens = [SimpleNamespace(geometry=lambda: None) for _ in range(3)]
        entries = self.studio.output_screen_entries(screens, primary=screens[0])
        self.assertEqual([entry["label"] for entry in entries], [
            "Screen 1 (Primary)", "Screen 2", "Screen 3"])
        self.assertEqual(self.studio.normalise_output_screen(0, 3), 0)
        self.assertEqual(self.studio.normalise_output_screen("2", 3), 2)
        self.assertIsNone(self.studio.normalise_output_screen(3, 3))
        self.assertIsNone(self.studio.normalise_output_screen(-1, 3))
        self.assertIsNone(self.studio.normalise_output_screen(False, 3))
        self.assertIsNone(self.studio.normalise_output_screen("  ", 3))

    def test_outputs_menu_lists_live_and_preview_screens_dynamically(self):
        from PySide6.QtGui import QGuiApplication

        window = self.new_window()
        count = len(QGuiApplication.screens())
        self.assertGreaterEqual(count, 1)
        labels = {action.text(): action
                  for action in window.outputs_menu.actions()}
        live_menu = labels["Send Live to..."].menu()
        preview_menu = labels["Send Preview to..."].menu()
        self.assertIsNotNone(live_menu)
        self.assertIsNotNone(preview_menu)
        self.assertIn("Send Live to Screen 1 (Primary)",
                      [action.text() for action in live_menu.actions()])
        self.assertIn("Send Preview to Screen 1 (Primary)",
                      [action.text() for action in preview_menu.actions()])
        self.assertIn("Close / Hide Live Screen",
                      [action.text() for action in live_menu.actions()])
        self.assertIn("Close / Hide Preview Screen",
                      [action.text() for action in preview_menu.actions()])

        live_option = next(action for action in live_menu.actions()
                           if action.text().startswith("Send Live to Screen 1"))
        self.assertTrue(live_option.isCheckable())
        self.assertFalse(live_option.isChecked())
        self.assertTrue(window._assign_output_screen("live", 0, persist=False))
        self.assertTrue(window._live_screen == 0)
        self.assertIn("LIVE: Display 1", window.top_status.text())
        self.assertTrue(window.direct_live_window.isVisible())

    def test_panes_and_outputs_button_accept_right_click_menus(self):
        from PySide6.QtCore import Qt

        window = self.new_window()
        for widget in (window._live_panel, window._preview_panel):
            self.assertIn(widget, window._output_context_widgets)
            self.assertEqual(widget.contextMenuPolicy(),
                             Qt.ContextMenuPolicy.CustomContextMenu)
        self.assertTrue(any(
            widget.text() == "Outputs"
            for widget in window._output_context_widgets
            if hasattr(widget, "text")))
        from PySide6.QtCore import QPoint

        with mock.patch.object(window, "_show_output_context_menu") as show:
            window._live_panel.customContextMenuRequested.emit(QPoint(3, 4))
            show.assert_called_once()
            self.assertEqual(show.call_args.args[0], "live")

    def test_both_windows_mirror_staged_and_live_verses_with_emphasis(self):
        from types import SimpleNamespace

        window = self.new_window()
        match = SimpleNamespace(
            book="John", chapter=3, verse=16, end_verse=None,
            search_text="John 3:16", passage_text="For God so loved",
            language="en", dual=False)
        window._stage(match, passage_text="For God so loved")
        self.assertEqual(window.direct_preview_window.browser._reference,
                         "John 3:16")
        self.assertEqual(window.direct_preview_window.browser._passage,
                         "For God so loved")

        window._set_live_display("John 3:16", "For God so loved", match)
        self.assertEqual(window.direct_live_window.browser._passage,
                         "For God so loved")
        self.assertEqual(window.direct_live_window.browser._reference,
                         "John 3:16")
        window.live_display.set_highlights(["God"])
        window._sync_direct_outputs()
        self.assertEqual(
            window.direct_live_window.browser.active_highlights, ["God"])
        self.assertIn("God", window.direct_live_window.browser.toHtml())
        window._clear_highlights()
        self.assertEqual(
            window.direct_live_window.browser.active_highlights, [])

    def test_escape_hides_only_the_projection_window(self):
        from PySide6.QtCore import QEvent, Qt
        from PySide6.QtGui import QKeyEvent

        window = self.new_window()
        self.assertTrue(window._assign_output_screen("live", 0, persist=False))
        projection = window.direct_live_window
        self.assertTrue(projection.isVisible())
        escape = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape,
                           Qt.KeyboardModifier.NoModifier)
        projection.keyPressEvent(escape)
        self.app.processEvents()
        self.assertFalse(projection.isVisible())
        self.assertIsNone(window._live_screen)
        # The operator window object is untouched and still usable.
        self.assertTrue(window.isEnabled())
        self.assertEqual(window.windowTitle(),
                         "LP Ghana AI Studio - Unified Live Projection")

    def test_remote_failure_is_silent_while_a_local_live_screen_is_active(self):
        window = self.new_window()
        window._on_action_done("push", {
            "ok": False, "message": "localhost:4316 connection refused"})
        self.assertIn("LIVE FAILED", window.top_status.text())

        window._assign_output_screen("live", 0, persist=False)
        window._on_action_done("push", {
            "ok": False, "message": "localhost:4316 connection refused"})
        self.assertNotIn("LIVE FAILED", window.top_status.text())
        self.assertIn("remote offline - local Live active",
                      window.top_status.text())
        self.assertIn("LIVE: Display 1", window.top_status.text())
        self.assertIn("Audience Live remains on Display 1",
                      window.status_bar.text())

    def test_screen_assignments_persist_alongside_other_preferences(self):
        window = self.new_window()
        self.assertTrue(window._assign_output_screen("preview", 0))
        saved = json.loads(self.prefs_path.read_text(encoding="utf-8"))
        self.assertEqual(saved["direct_preview_screen"], 0)
        self.assertEqual(saved["operator_mode"], "dark")
        self.assertEqual(saved["audience_theme"], "classic_sanctuary")
        self.assertIn("live_transcript", saved)

        window._hide_output("preview", persist=True)
        saved = json.loads(self.prefs_path.read_text(encoding="utf-8"))
        self.assertIsNone(saved["direct_preview_screen"])
        self.assertTrue(window.outputs_menu.actions())

    def test_saved_assignment_reopens_only_for_connected_monitors(self):
        from PySide6.QtGui import QGuiApplication

        self.prefs_path.write_text(json.dumps({
            "live_transcript": True,
            "operator_mode": "light",
            "audience_theme": "cathedral_royal_blue",
            "direct_live_screen": 0,
            "direct_preview_screen": 99,
        }), encoding="utf-8")
        window = self.new_window()
        self.assertEqual(window._live_screen, 0)
        self.assertIsNone(window._preview_screen)
        window._restore_saved_outputs()
        self.assertTrue(window.direct_live_window.isVisible())
        self.assertIsNone(window._preview_screen)
        self.assertIn("LIVE: Display 1", window.top_status.text())
        self.assertEqual(len(QGuiApplication.screens()) >= 1, True)

    def test_live_window_uses_audience_theme_colours_and_background(self):
        window = self.new_window()
        import audience_themes as audience
        window.audience_selection = audience.resolve_selection(
            {"audience_theme": "open_bible_parchment"})
        self.studio.set_active_operator_theme("light")
        window._refresh_direct_output_theme()
        self.assertEqual(
            window.direct_live_window.browser._colors["text"], "#2B2118")
        self.assertFalse(window.direct_live_window._background.isNull())
        self.assertNotIn("background-image",
                         window.direct_live_window.browser.styleSheet().lower())


class StabilityAndCrashDiagnosticTests(unittest.TestCase):
    """Crash capture and thread-affinity regressions for long Studio sessions."""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        import lp_ghana_studio as studio

        cls.app = QApplication.instance() or QApplication([])
        cls.studio = studio

    def setUp(self):
        self.windows = []

    def tearDown(self):
        for window in self.windows:
            try:
                window.close()
            except Exception:
                pass
        self.windows = []

    def new_window(self):
        window = self.studio.StudioWindow()
        self.windows.append(window)
        return window

    def test_crash_diagnostics_are_installed_and_writable(self):
        import studio_diagnostics

        path = studio_diagnostics.crash_log_path()
        self.assertIsNotNone(path)
        self.assertEqual(path.name, "crash_debug.log")
        studio_diagnostics.write_crash_event(
            "TEST", "stability diagnostic write check")
        self.assertIn("stability diagnostic write check",
                      path.read_text(encoding="utf-8"))

    def test_dispatcher_console_is_delivered_on_gui_thread(self):
        from PySide6.QtCore import QThread, Qt

        window = self.new_window()
        seen = []
        window.consoleLine.connect(
            lambda line: seen.append((line, QThread.currentThread())),
            Qt.ConnectionType.QueuedConnection)
        window.dispatcher._console("hello")
        self.assertEqual(seen, [])
        self.app.processEvents()
        self.assertEqual(len(seen), 1)
        self.assertEqual(seen[0][0], "[API] hello")
        self.assertEqual(seen[0][1], self.app.thread())
        self.assertIn("[API] hello", window.transcript.toPlainText())

    def test_set_theme_does_not_run_a_full_connection_probe(self):
        import lp_dispatcher as dispatcher
        from types import SimpleNamespace

        disp = dispatcher.LPGhanaDispatcher(
            "http://127.0.0.1:4316/api/v2/", console=lambda _line: None)
        ok_response = SimpleNamespace(status_code=204, text="", ok=True)
        with mock.patch.object(disp, "prepare") as prepare:
            with mock.patch.object(disp, "_request",
                                   return_value=ok_response) as request:
                result = disp.set_theme("LPGHANA-AI-test")
        prepare.assert_not_called()
        self.assertEqual(request.call_count, 2)
        self.assertEqual(request.call_args_list[0].args[:2],
                         ("POST", "controller/themes/reload"))
        self.assertEqual(request.call_args_list[1].args[:2],
                         ("POST", "controller/theme"))
        self.assertTrue(result.ok)

    def test_loopback_http_sessions_are_thread_local(self):
        import lp_dispatcher as dispatcher
        import threading

        disp = dispatcher.LPGhanaDispatcher(
            "http://127.0.0.1:4316/api/v2/")
        main_session = disp._http()
        worker_session = {}

        def grab():
            worker_session["session"] = disp._http()

        worker = threading.Thread(target=grab, name="SessionProbe")
        worker.start()
        worker.join(3)
        self.assertIn("session", worker_session)
        self.assertIsNot(main_session, worker_session["session"])
        self.assertFalse(main_session.trust_env)
        self.assertFalse(worker_session["session"].trust_env)

    def test_openlp_theme_slots_are_queued_from_worker_threads(self):
        import sys
        import threading

        src = ROOT / "lp_ghana_src"
        if str(src) not in sys.path:
            sys.path.insert(0, str(src))
        from openlp.core.api.versions.v2 import controller as ctrl

        with mock.patch.object(ctrl._THEME_API_BRIDGE,
                               "reload_themes") as reload:
            ctrl._run_theme_slot("reload_themes")
            reload.assert_called_once()

        called = threading.Event()
        with mock.patch.object(ctrl.QtCore.QMetaObject, "invokeMethod",
                               side_effect=lambda *a, **k: called.set()):
            worker = threading.Thread(
                target=lambda: ctrl._run_theme_slot("reload_themes"),
                name="ApiThemeProbe")
            worker.start()
            worker.join(3)
        self.assertTrue(called.is_set())

    def test_akan_callbacks_hold_only_a_weak_studio_reference(self):
        import weakref
        import akan_bible_bridge as bridge_module

        window = self.new_window()
        with mock.patch.object(bridge_module, "AkanBibleBridge") as Bridge:
            Bridge.return_value.start_microphone = mock.Mock()
            bridge = window._load_akan_bridge()
        callback = bridge.on_transcript
        emit_fn = next(cell.cell_contents for cell in callback.__closure__
                       if callable(cell.cell_contents))
        owner_ref = next(cell.cell_contents for cell in emit_fn.__closure__
                         if isinstance(cell.cell_contents, weakref.ReferenceType))
        self.assertIs(owner_ref(), window)


class AudienceImagePoolTests(unittest.TestCase):
    """Manual image pools must be persistent, bounded and analysis-once."""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        import lp_ghana_studio as studio
        import audience_themes as audience

        cls.app = QApplication.instance() or QApplication([])
        cls.studio = studio
        cls.audience = audience
        cls.prefs_path = studio.VIEW_PREFS_FILE
        cls.original_prefs = (cls.prefs_path.read_text(encoding="utf-8")
                              if cls.prefs_path.is_file() else None)

    @classmethod
    def tearDownClass(cls):
        if cls.original_prefs is None:
            try:
                cls.prefs_path.unlink()
            except Exception:
                pass
        else:
            cls.prefs_path.write_text(cls.original_prefs, encoding="utf-8")
        cls.studio.set_active_operator_theme("dark")

    def setUp(self):
        self.windows = []
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        cache = self.audience.cache_dir(self.studio.PROJECT_DIR) / "pool"
        cache.mkdir(parents=True, exist_ok=True)
        self.cache_before = {path.name for path in cache.iterdir()}
        self.prefs_path.write_text(json.dumps({
            "live_transcript": True,
            "queue": False,
            "recent_detections": False,
            "operator_mode": "dark",
            "audience_theme": "classic_sanctuary",
            "audience_image": "",
            "audience_scrim": True,
            "audience_image_pool": [],
            "audience_image_index": 0,
            "audience_pool_active": True,
            "audience_placement": "auto",
        }, indent=2, sort_keys=True), encoding="utf-8")

    def tearDown(self):
        for window in self.windows:
            try:
                window.close()
            except Exception:
                pass
        self.windows = []
        cache = self.audience.cache_dir(self.studio.PROJECT_DIR) / "pool"
        for path in cache.iterdir():
            if path.name not in self.cache_before:
                try:
                    path.unlink()
                except OSError:
                    pass
        self.temp.cleanup()

    def new_window(self):
        window = self.studio.StudioWindow()
        self.windows.append(window)
        return window

    def make_image(self, name, *, size=(360, 240), busy_bottom=False):
        from PySide6.QtGui import QColor, QImage

        path = self.root / name
        image = QImage(size[0], size[1], QImage.Format.Format_RGB888)
        image.fill(QColor("#162033"))
        if busy_bottom:
            for y in range(size[1] // 2, size[1]):
                for x in range(0, size[0], 6):
                    color = QColor("#F3F4F6") if (x // 6) % 2 else QColor("#000000")
                    image.setPixelColor(x, y, color)
        self.assertTrue(image.save(str(path), "PNG"))
        return path

    def test_import_downscales_once_and_stores_one_time_analysis(self):
        source = self.make_image("large.jpg", size=(2400, 1350))
        with mock.patch.object(self.audience, "analyse_placement",
                               wraps=self.audience.analyse_placement) as analyse:
            first = self.audience.prepare_pool_image(source, self.root)
            second = self.audience.prepare_pool_image(source, self.root)
        self.assertEqual(analyse.call_count, 1)
        self.assertEqual(first["cache"], second["cache"])
        self.assertLessEqual(first["width"], self.audience.IMPORT_MAX_SIZE[0])
        self.assertLessEqual(first["height"], self.audience.IMPORT_MAX_SIZE[1])
        cached = self.audience.cache_dir(self.root) / "pool" / first["cache"]
        self.assertTrue(cached.is_file())
        self.assertTrue(cached.with_suffix(".json").is_file())

    def test_smart_analysis_prefers_calm_top_over_busy_bottom(self):
        from PySide6.QtGui import QImage

        source = self.make_image("busy_bottom.png", busy_bottom=True)
        image = QImage(str(source))
        result = self.audience.analyse_placement(image)
        self.assertEqual(result["zone"], "top")
        self.assertIn("center", result["scores"])
        self.assertIn("bottom", result["scores"])

    def test_multi_add_persists_pool_index_and_manual_rotation(self):
        first = self.make_image("church_a.png")
        second = self.make_image("church_b.png")
        window = self.new_window()
        with mock.patch.object(window, "_apply_audience_theme", return_value=True):
            with mock.patch.object(self.studio.QFileDialog, "getOpenFileNames",
                                   return_value=([str(first), str(second)], "")):
                self.assertEqual(window._add_audience_images(), 2)
            self.assertTrue(window._rotate_audience_image(1))
        saved = json.loads(self.prefs_path.read_text(encoding="utf-8"))
        self.assertEqual(len(saved["audience_image_pool"]), 2)
        self.assertEqual(saved["audience_image_index"], 1)
        self.assertTrue(saved["audience_pool_active"])
        self.assertEqual(window.top_pool_index_label.text(), "BG 2/2")
        self.assertEqual(window.audience_selection["image"], second.resolve())

        with mock.patch.object(window, "_apply_audience_theme", return_value=True):
            self.assertTrue(window._rotate_audience_image(-1))
        self.assertEqual(window.audience_selection["image"], first.resolve())
        self.assertEqual(window.top_pool_index_label.text(), "BG 1/2")

    def test_bottom_override_reaches_direct_output_and_openlp_json(self):
        source = self.make_image("bible.png")
        entry = self.audience.prepare_pool_image(source, self.studio.PROJECT_DIR)
        self.prefs_path.write_text(json.dumps({
            "audience_theme": "classic_sanctuary",
            "audience_image_pool": [entry],
            "audience_image_index": 0,
            "audience_pool_active": True,
            "audience_placement": "auto",
        }), encoding="utf-8")
        window = self.new_window()
        self.assertEqual(
            window.direct_live_window.browser._placement,
            entry["detected_zone"])
        with mock.patch.object(window, "_apply_audience_theme", return_value=True):
            window._set_audience_placement("bottom")
        window._refresh_direct_output_theme()
        self.assertEqual(window.direct_live_window.browser._placement, "bottom")
        saved = json.loads(self.prefs_path.read_text(encoding="utf-8"))
        self.assertEqual(saved["audience_placement"], "bottom")
        self.assertEqual(
            self.audience.theme_payload(
                "probe", self.root / "bg.png", self.audience.preset("classic_sanctuary"),
                placement="bottom")["display"]["vertical_align"], 2)

    def test_theme_dialog_exposes_pool_controls_and_plain_override_labels(self):
        source = self.make_image("swatch.png")
        entry = self.audience.prepare_pool_image(source, self.studio.PROJECT_DIR)
        self.prefs_path.write_text(json.dumps({
            "audience_theme": "classic_sanctuary",
            "audience_image_pool": [entry],
            "audience_image_index": 0,
            "audience_pool_active": True,
            "audience_placement": "auto",
        }), encoding="utf-8")
        window = self.new_window()
        with mock.patch.object(window, "_apply_audience_theme", return_value=True):
            dialog = window.open_audience_theme_dialog()
        self.assertEqual(dialog.add_images_button.text(), "Add Images...")
        self.assertEqual(dialog.pool_list.count(), 1)
        self.assertEqual(dialog.pool_index_label.text(), "BG 1/1")
        self.assertEqual([
            dialog.placement_combo.itemData(row)
            for row in range(dialog.placement_combo.count())
        ], ["auto", "top", "bottom", "center"])
        self.assertTrue(dialog.next_image_button.isEnabled())
        dialog.close()

    def test_verse_changes_never_rotate_pool(self):
        from types import SimpleNamespace

        first = self.make_image("verse_a.png")
        second = self.make_image("verse_b.png")
        window = self.new_window()
        with mock.patch.object(window, "_apply_audience_theme", return_value=True):
            with mock.patch.object(self.studio.QFileDialog, "getOpenFileNames",
                                   return_value=([str(first), str(second)], "")):
                window._add_audience_images()
        before = window.audience_selection["image"]
        match = SimpleNamespace(
            book="John", chapter=3, verse=16, end_verse=None,
            search_text="John 3:16", passage_text="For God so loved",
            language="en", dual=False)
        window._stage(match, passage_text="For God so loved")
        window._set_live_display("John 3:16", "For God so loved", match)
        self.app.processEvents()
        self.assertEqual(window.audience_selection["image"], before)
        self.assertEqual(window.top_pool_index_label.text(), "BG 1/2")

    def test_missing_pool_files_are_skipped_and_preset_stays_active(self):
        first = self.make_image("kept.png")
        missing = self.root / "moved.png"
        entry = self.audience.prepare_pool_image(first, self.studio.PROJECT_DIR)
        self.prefs_path.write_text(json.dumps({
            "audience_theme": "cathedral_royal_blue",
            "audience_image_pool": [entry, {
                "path": str(missing), "cache": entry["cache"],
                "detected_zone": "top"}],
            "audience_image_index": 1,
            "audience_pool_active": True,
            "audience_placement": "auto",
        }), encoding="utf-8")
        selection = self.studio.load_audience_prefs()
        resolved = self.audience.resolve_selection(
            selection, project_root=self.studio.PROJECT_DIR)
        self.assertEqual(resolved["key"], "custom")
        self.assertEqual(len(resolved["pool"]), 1)
        self.assertEqual(resolved["pool_index"], 0)
        self.assertEqual(resolved["image"], first.resolve())

        self.prefs_path.write_text(json.dumps({
            "audience_theme": "cathedral_royal_blue",
            "audience_image_pool": [{
                "path": str(missing), "cache": entry["cache"],
                "detected_zone": "top"}],
            "audience_image_index": 0,
            "audience_pool_active": True,
        }), encoding="utf-8")
        fallback = self.audience.resolve_selection(
            self.studio.load_audience_prefs(),
            project_root=self.studio.PROJECT_DIR)
        self.assertEqual(fallback["key"], "cathedral_royal_blue")
        self.assertTrue(fallback["missing_custom"])
        self.assertIsNone(fallback["image"])

    def test_pixmap_cache_stays_bounded_after_many_rotations(self):
        with self.audience._PIXMAP_LOCK:
            self.audience._PIXMAP_CACHE.clear()
        entries = []
        for index in range(self.audience.PIXMAP_CACHE_LIMIT + 3):
            source = self.make_image(f"cache_{index}.png")
            entries.append(
                self.audience.prepare_pool_image(source, self.root))
        for entry in entries:
            self.assertFalse(
                self.audience.cached_pool_pixmap(entry, self.root).isNull())
        with self.audience._PIXMAP_LOCK:
            self.assertLessEqual(
                len(self.audience._PIXMAP_CACHE),
                self.audience.PIXMAP_CACHE_LIMIT)
        with self.audience._PIXMAP_LOCK:
            self.audience._PIXMAP_CACHE.clear()


class OperatorStageThemeMirrorTests(unittest.TestCase):
    """Operator Preview/Live must mirror the audience stage, not operator QSS."""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        import lp_ghana_studio as studio
        import audience_themes as audience

        cls.app = QApplication.instance() or QApplication([])
        cls.studio = studio
        cls.audience = audience
        cls.prefs_path = studio.VIEW_PREFS_FILE
        cls.original_prefs = (cls.prefs_path.read_text(encoding="utf-8")
                              if cls.prefs_path.is_file() else None)

    @classmethod
    def tearDownClass(cls):
        if cls.original_prefs is None:
            try:
                cls.prefs_path.unlink()
            except Exception:
                pass
        else:
            cls.prefs_path.write_text(cls.original_prefs, encoding="utf-8")
        cls.studio.set_active_operator_theme("dark")

    def setUp(self):
        self.windows = []
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        cache = self.audience.cache_dir(self.studio.PROJECT_DIR) / "pool"
        cache.mkdir(parents=True, exist_ok=True)
        self.cache_before = {path.name for path in cache.iterdir()}
        with self.studio._STAGE_PIXMAP_LOCK:
            self.studio._STAGE_PIXMAP_CACHE.clear()
        self.prefs_path.write_text(json.dumps({
            "live_transcript": True,
            "queue": False,
            "recent_detections": False,
            "operator_mode": "dark",
            "audience_theme": "classic_sanctuary",
            "audience_image": "",
            "audience_scrim": True,
            "audience_image_pool": [],
            "audience_image_index": 0,
            "audience_pool_active": True,
            "audience_placement": "auto",
        }, indent=2, sort_keys=True), encoding="utf-8")

    def tearDown(self):
        for window in self.windows:
            try:
                window.close()
            except Exception:
                pass
        self.windows = []
        cache = self.audience.cache_dir(self.studio.PROJECT_DIR) / "pool"
        for path in cache.iterdir():
            if path.name not in self.cache_before:
                try:
                    path.unlink()
                except OSError:
                    pass
        with self.studio._STAGE_PIXMAP_LOCK:
            self.studio._STAGE_PIXMAP_CACHE.clear()
        self.temp.cleanup()

    def new_window(self):
        window = self.studio.StudioWindow()
        self.windows.append(window)
        return window

    def write_prefs(self, patch):
        data = json.loads(self.prefs_path.read_text(encoding="utf-8"))
        data.update(patch)
        self.prefs_path.write_text(
            json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")

    def make_image(self, name):
        from PySide6.QtGui import QColor, QImage

        path = self.root / name
        image = QImage(480, 320, QImage.Format.Format_RGB888)
        image.fill(QColor("#243A5A"))
        self.assertTrue(image.save(str(path), "PNG"))
        return path

    def test_preview_and_live_use_audience_stage_surfaces(self):
        window = self.new_window()
        for stage in (window.preview, window.live_display):
            self.assertIsInstance(stage, self.studio.AudienceStageBrowser)
            self.assertEqual(stage.objectName(), "stageCanvas")
            self.assertFalse(stage.background_pixmap.isNull())
            self.assertTrue(stage._scrim)
            style = stage.styleSheet().lower()
            self.assertIn("background: transparent", style)
        self.assertEqual(window.preview.audience_placement, "center")
        self.assertEqual(window.live_display.audience_placement, "center")

    def test_pool_image_and_placement_are_mirrored_into_both_stage_panes(self):
        source = self.make_image("stage_pool.png")
        entry = self.audience.prepare_pool_image(
            source, self.studio.PROJECT_DIR)
        self.write_prefs({
            "audience_image_pool": [entry],
            "audience_image_index": 0,
            "audience_pool_active": True,
            "audience_placement": "top",
        })
        window = self.new_window()
        for stage in (window.preview, window.live_display):
            self.assertEqual(stage.audience_placement, "top")
            self.assertEqual(stage._audience_selection["image"], source.resolve())
            self.assertIn('valign="top"', stage._markup_for(24))
            self.assertFalse(stage.background_pixmap.isNull())

    def test_operator_light_mode_restyles_chrome_but_not_the_stage(self):
        window = self.new_window()
        window.set_operator_theme("light")
        page_style = window._scriptures_page.styleSheet().lower()
        self.assertIn("#f4f5f7", page_style)
        for stage in (window.preview, window.live_display):
            self.assertEqual(stage._colors["text"], "#FFF7E6")
            style = stage.styleSheet().lower()
            self.assertIn("background: transparent", style)
            self.assertIn("#fff7e6", style)
            self.assertNotIn("#f4f5f7", style)
            self.assertIn("#fff7e6", stage._markup_for(24).lower())
        self.assertEqual(window.lock_live_button.isChecked(), False)

    def test_emphasis_uses_audience_contrast_over_the_stage_background(self):
        self.write_prefs({"audience_theme": "open_bible_parchment"})
        window = self.new_window()
        window.preview.set_passage("John 3:16", "For God so loved")
        window.preview.set_highlights(["God"])
        markup = window.preview.toHtml().lower()
        self.assertIn("#2b2118", markup)
        self.assertIn("#3b2410", markup)
        self.assertIn("#f0d98c", markup)
        self.assertIn("background: transparent",
                      window.preview.styleSheet().lower())

    def test_stage_pixmaps_are_reused_across_operator_theme_switches(self):
        window = self.new_window()
        first = window.preview.background_pixmap
        window.set_operator_theme("light")
        second = window.preview.background_pixmap
        self.assertIs(first, second)
        for mode in ("dark", "light", "dark"):
            window.set_operator_theme(mode)
        with self.studio._STAGE_PIXMAP_LOCK:
            self.assertLessEqual(
                len(self.studio._STAGE_PIXMAP_CACHE),
                self.studio._STAGE_PIXMAP_LIMIT)

    def test_locked_live_keeps_verse_while_theme_changes(self):
        window = self.new_window()
        window.live_display.set_passage("John 3:16", "For God so loved")
        before = window.live_display.toPlainText()
        window.lock_live_button.setChecked(True)
        with mock.patch.object(window, "_apply_audience_theme", return_value=True):
            window._set_audience_placement("bottom")
        self.app.processEvents()
        self.assertEqual(window.live_display.toPlainText(), before)
        self.assertEqual(window.live_display.audience_placement, "bottom")
        self.assertFalse(window.live_display.background_pixmap.isNull())


class ContextualChapterModeTests(unittest.TestCase):
    """Standalone chapter cues navigate only inside the active Bible book."""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])
        cls.prefs_path = Path(__file__).resolve().parents[1] / "studio_view_prefs.json"
        cls.original_prefs = (cls.prefs_path.read_text(encoding="utf-8")
                              if cls.prefs_path.is_file() else None)

    @classmethod
    def tearDownClass(cls):
        if cls.original_prefs is None:
            try:
                cls.prefs_path.unlink()
            except Exception:
                pass
        else:
            cls.prefs_path.write_text(cls.original_prefs, encoding="utf-8")

    @staticmethod
    def _match(book, chapter, verse, passage=""):
        from types import SimpleNamespace
        return SimpleNamespace(
            book=book, chapter=chapter, verse=verse, end_verse=None,
            search_text=f"{book} {chapter}:{verse}", akan_display="",
            language="en", dual=False, passage_text=passage)

    def _text(self, book, chapter, verse):
        return verse_lookup.reference_text(
            self._match(book, chapter, verse),
            translation="en", project_root=ROOT)

    def _primed_window(self):
        import lp_ghana_studio as studio
        window = studio.StudioWindow()
        window.config.dry_run = True
        window.fast_projector.config.dry_run = True
        window.projector.config.dry_run = True
        match = self._match("Galatians", 5, 19)
        passage = self._text("Galatians", 5, 19)
        window._stage(match, passage_text=passage)
        window._set_live_display("Galatians 5:19", passage, match)
        return window, passage

    def _wait(self, window):
        worker = getattr(window, "action_worker", None)
        if worker is not None:
            self.assertTrue(worker.wait(3000))
            self.app.processEvents()

    def test_parser_accepts_english_and_twi_chapter_cues_only(self):
        import lp_ghana_studio as studio
        parse = studio.parse_voice_chapter_command
        for phrase in ("chapter 6", "chapter six", "go to chapter 3",
                       "ti 6", "ti asia", "read chapter six"):
            chapter = 3 if "chapter 3" in phrase else 6
            self.assertEqual(parse(phrase), {
                "action": "chapter", "chapter": chapter, "verse": 1}, phrase)
        for phrase in ("chapter 6 verse 2", "chapter six verse two",
                       "chapter 6:2", "ti 6 nkyekyemu 2",
                       "ti asia kyekyemu mmienu"):
            self.assertEqual(parse(phrase), {
                "action": "chapter", "chapter": 6, "verse": 2}, phrase)
        for loose in ("verse five", "go forward", "next verse",
                      "Galatians chapter six", "turn to John 3:16"):
            self.assertIsNone(parse(loose), loose)

    def test_chapter_only_then_verse_five_updates_active_chapter(self):
        window, _passage = self._primed_window()
        self.assertTrue(window._handle_voice_navigation("chapter six"))
        self._wait(window)
        self.assertEqual(window.output_reference.text(), "STAGED: Galatians 6:1")
        self.assertIn(self._text("Galatians", 6, 1)[:40],
                      window.live_display.toPlainText())
        self.assertEqual(window.unquoted[0].search_text, "Galatians 6:1")
        self.assertEqual(window.search_box.text(), "Galatians 6:1")

        self.assertTrue(window._handle_voice_navigation("verse five"))
        self._wait(window)
        self.assertEqual(window.output_reference.text(), "STAGED: Galatians 6:5")
        self.assertIn(self._text("Galatians", 6, 5)[:40],
                      window.live_display.toPlainText())
        self.assertEqual(window.search_box.text(), "Galatians 6:5")

    def test_chapter_and_verse_jump_directly(self):
        window, _passage = self._primed_window()
        for phrase in ("chapter six verse two", "chapter 6:2",
                       "ti asia kyekyemu mmienu"):
            fresh, _p = self._primed_window()
            self.assertTrue(fresh._handle_voice_navigation(phrase), phrase)
            self._wait(fresh)
            self.assertEqual(fresh.output_reference.text(),
                             "STAGED: Galatians 6:2", phrase)
            fresh.close()
        window.close()

    def test_out_of_range_chapter_is_ignored_without_clearing_display(self):
        window, passage = self._primed_window()
        self.assertFalse(window._handle_voice_navigation("chapter 9"))
        self.assertEqual(window.output_reference.text(), "STAGED: Galatians 5:19")
        self.assertIn(passage[:40], window.live_display.toPlainText())
        self.assertIn("not found", window.status_bar.text().lower())
        self.assertIsNone(window.action_worker)

    def test_no_active_book_ignores_standalone_chapter(self):
        import lp_ghana_studio as studio
        window = studio.StudioWindow()
        window._active_preview_match = None
        window._current_live = None
        with mock.patch.object(window, "_browser_match", return_value=None):
            self.assertFalse(window._handle_voice_navigation("chapter six"))
        self.assertIn("no active book", window.status_bar.text().lower())
        self.assertIsNone(window.action_worker)

    def test_overlapping_chunks_are_deduplicated(self):
        window, _passage = self._primed_window()
        self.assertTrue(window._handle_voice_navigation("chapter six"))
        self._wait(window)
        worker = window.action_worker
        self.assertFalse(window._handle_voice_navigation("chapter six"))
        self.assertIs(window.action_worker, worker)
        self.assertEqual(window.output_reference.text(), "STAGED: Galatians 6:1")

    def test_locked_live_stages_preview_and_logs_spoken_reference(self):
        window, passage = self._primed_window()
        window.lock_live_button.setChecked(True)
        self.assertTrue(
            window._handle_voice_navigation("chapter six verse two"))
        self.assertEqual(window.output_reference.text(),
                         "STAGED: Galatians 6:2")
        self.assertIn(passage[:40], window.live_display.toPlainText())
        self.assertIn(self._text("Galatians", 6, 2)[:40],
                      window.output_text.toPlainText())
        self.assertEqual(window.unquoted[0].search_text, "Galatians 6:2")
        self.assertIsNone(window.action_worker)
        self.assertIn("live locked", window.status_bar.text().lower())


class NDIAndStageOutputTests(unittest.TestCase):
    """NDI output must be optional, alpha-safe and state-change driven."""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        import lp_ghana_studio as studio
        import audience_themes as audience
        import ndi_output

        cls.app = QApplication.instance() or QApplication([])
        cls.studio = studio
        cls.audience = audience
        cls.ndi = ndi_output
        cls.prefs_path = studio.VIEW_PREFS_FILE
        cls.original_prefs = (cls.prefs_path.read_text(encoding="utf-8")
                              if cls.prefs_path.is_file() else None)

    @classmethod
    def tearDownClass(cls):
        if cls.original_prefs is None:
            try:
                cls.prefs_path.unlink()
            except Exception:
                pass
        else:
            cls.prefs_path.write_text(cls.original_prefs, encoding="utf-8")
        cls.studio.set_active_operator_theme("dark")

    def setUp(self):
        from types import SimpleNamespace

        self.windows = []
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.prefs_path.write_text(json.dumps({
            "live_transcript": True,
            "queue": False,
            "recent_detections": False,
            "operator_mode": "dark",
            "audience_theme": "classic_sanctuary",
            "audience_image": "",
            "audience_scrim": True,
            "audience_image_pool": [],
            "audience_image_index": 0,
            "audience_pool_active": True,
            "audience_placement": "auto",
            "ndi_enabled": False,
            "layout_mode": "full",
            "lower_third_theme": "transparent",
            "output_resolution": "auto",
            "output_text_size": "auto",
        }, indent=2, sort_keys=True), encoding="utf-8")
        self.fake_sender = None

        class FakeVideoFrame:
            def __init__(self):
                self.resolution = None
                self.fourcc = None
                self.frame_rate = None

            def set_resolution(self, width, height):
                self.resolution = (width, height)

            def set_frame_rate(self, rate):
                self.frame_rate = rate

            def set_fourcc(self, value):
                self.fourcc = value

        class FakeSender:
            def __init__(self, name, discovery=None):
                self.name = name
                self.discovery = discovery
                self.frame = None
                self.sent = []
                self.closed = False

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                self.closed = True

            def set_video_frame(self, frame):
                self.frame = frame

            def write_video_async(self, data):
                self.sent.append(bytes(data))

        class FakeLibrary:
            FourCC = SimpleNamespace(RGBA=SimpleNamespace(value=0x41424752))
            Sender = FakeSender
            VideoSendFrame = FakeVideoFrame

        self.fake_library = FakeLibrary

    def tearDown(self):
        for window in self.windows:
            try:
                manager = getattr(window, "ndi", None)
                if manager is not None:
                    manager.stop()
                window.close()
            except Exception:
                pass
        self.windows = []
        self.temp.cleanup()

    def new_window(self):
        window = self.studio.StudioWindow()
        self.windows.append(window)
        return window

    def fake_manager(self, window):
        window.ndi = self.ndi.NDIOutputManager(library=self.fake_library)
        return window.ndi

    def test_missing_library_never_crashes_and_reports_clear_message(self):
        with mock.patch.dict(sys.modules, {"cyndilib": None}):
            manager = self.ndi.NDIOutputManager()
        self.assertFalse(manager.available)
        self.assertFalse(manager.start(320, 240))
        self.assertIn("pip install cyndilib", manager.error)
        self.assertFalse(manager.send_cached())

    def test_sender_lifecycle_uses_rgba_and_preserves_alpha_bytes(self):
        from PySide6.QtGui import QColor, QImage

        manager = self.ndi.NDIOutputManager(library=self.fake_library)
        self.assertTrue(manager.start(320, 240))
        sender = manager._sender
        self.assertEqual(sender.name, self.ndi.NDI_STREAM_NAME)
        self.assertEqual(sender.frame.resolution, (320, 240))
        self.assertEqual(sender.frame.fourcc, 0x41424752)
        self.assertEqual(str(sender.frame.frame_rate), "2")

        image = QImage(320, 240, QImage.Format.Format_RGBA8888)
        image.fill(QColor(12, 34, 56, 0))
        image.setPixelColor(5, 5, QColor(200, 100, 50, 255))
        self.assertTrue(manager.send_image(image))
        self.assertEqual(len(manager.last_frame), 320 * 240 * 4)
        first = manager.last_frame[(5 * 320 + 5) * 4:(5 * 320 + 5) * 4 + 4]
        self.assertEqual(tuple(first), (200, 100, 50, 255))
        self.assertEqual(manager.last_frame[3], 0)
        self.assertEqual(len(sender.sent[0]), 320 * 240 * 4)
        manager.stop()
        self.assertFalse(manager.active)
        self.assertTrue(sender.closed)

    def test_wrong_frame_size_is_rejected_instead_of_corrupt_stream(self):
        from PySide6.QtGui import QImage

        manager = self.ndi.NDIOutputManager(library=self.fake_library)
        self.assertTrue(manager.start(320, 240))
        self.assertFalse(manager.send_image(
            QImage(640, 480, QImage.Format.Format_RGBA8888)))
        self.assertIn("does not match", manager.error)
        manager.stop()

    def test_keepalive_resends_cached_bytes_without_a_new_render(self):
        from PySide6.QtGui import QImage

        manager = self.ndi.NDIOutputManager(library=self.fake_library)
        manager.start(320, 240)
        sender = manager._sender
        manager.send_image(QImage(320, 240, QImage.Format.Format_RGBA8888))
        self.assertEqual(len(sender.sent), 1)
        with mock.patch.object(manager, "send_image", return_value=False) as send:
            self.assertTrue(manager.send_cached())
            self.assertTrue(manager.send_cached())
        send.assert_not_called()
        self.assertEqual(len(sender.sent), 3)
        manager.stop()

    def test_outputs_menu_exposes_ndi_layout_resolution_controls(self):
        window = self.new_window()
        actions = {action.text(): action
                   for action in window.outputs_menu.actions()}
        labels = list(actions)
        self.assertIn("Enable NDI Output (LP-Ghana-Live)", labels)
        layout = actions["Output Mode"].menu()
        self.assertEqual([a.text() for a in layout.actions()],
                         ["Full Screen", "Lower Third"])
        lower = actions["Lower-Third Theme"].menu()
        self.assertEqual(lower.actions()[0].text(), "Transparent (NDI Alpha)")
        self.assertNotIn("Choose Custom Image...",
                         [a.text() for a in lower.actions()])
        resolution = actions["Output Resolution"].menu()
        labels = [a.text() for a in resolution.actions()]
        self.assertIn("Auto (Match Assigned Screen)", labels)
        self.assertIn("1920x1080", labels)
        self.assertIn("Custom Width x Height...", labels)

    def test_lower_third_drops_pool_image_but_full_screen_restores_it(self):
        from PySide6.QtGui import QColor, QImage

        source = self.root / "ndi_pool.png"
        image = QImage(480, 320, QImage.Format.Format_RGB888)
        image.fill(QColor("#243A5A"))
        self.assertTrue(image.save(str(source), "PNG"))
        entry = self.audience.prepare_pool_image(
            source, self.studio.PROJECT_DIR)
        self.prefs_path.write_text(json.dumps({
            "live_transcript": True, "operator_mode": "dark",
            "audience_theme": "classic_sanctuary", "audience_scrim": True,
            "audience_image_pool": [entry], "audience_image_index": 0,
            "audience_pool_active": True, "audience_placement": "top",
            "ndi_enabled": False, "layout_mode": "full",
            "lower_third_theme": "transparent", "output_resolution": "auto",
            "output_text_size": "auto",
        }, indent=2, sort_keys=True), encoding="utf-8")
        window = self.new_window()
        self.assertEqual(window.audience_selection["image"], source.resolve())
        with mock.patch.object(window, "_activate_layout_theme",
                               return_value=True):
            window._set_layout_mode("lower")
            self.app.processEvents()
            lower = window._active_audience_selection()
            self.assertIsNone(lower["image"])
            self.assertEqual(lower["pool"], [])
            self.assertEqual(lower["placement"], "bottom")
            self.assertEqual(window.direct_live_window._audience_selection,
                             lower)
            # Operator Preview is deliberately locked to Full Screen so the
            # staged verse still shows the saved pool image and placement.
            self.assertEqual(window.preview.layout_mode, "full")
            self.assertEqual(window.preview._audience_selection["image"],
                             source.resolve())
            self.assertEqual(window.preview.audience_placement, "top")
            self.assertFalse(window.preview.background_pixmap.isNull())
            self.assertIn('valign="top"', window.preview._markup_for(24))
            # Live display follows the active Lower Third output.
            self.assertEqual(window.live_display.layout_mode, "lower")
            self.assertTrue(window.live_display.background_pixmap.isNull())
            self.assertIn('valign="bottom"',
                          window.live_display._markup_for(24))
            window._set_layout_mode("full")
            self.app.processEvents()
        restored = window._active_audience_selection()
        self.assertEqual(restored["image"], source.resolve())
        self.assertEqual(restored["pool_index"], 0)
        self.assertEqual(restored["placement"], "top")
        self.assertEqual(window.direct_live_window._audience_selection["image"],
                         source.resolve())

    def test_transparent_lower_third_frame_keeps_alpha_outside_text(self):
        self.prefs_path.write_text(json.dumps({
            "live_transcript": True, "operator_mode": "dark",
            "audience_theme": "classic_sanctuary", "audience_scrim": True,
            "layout_mode": "lower", "lower_third_theme": "transparent",
            "ndi_enabled": False, "output_resolution": "auto",
            "output_text_size": "auto",
        }, indent=2, sort_keys=True), encoding="utf-8")
        window = self.new_window()
        window._set_live_display("John 3:16", "For God so loved the world")
        self.app.processEvents()
        output = window.direct_live_window
        self.assertTrue(output._transparent_lower)
        self.assertTrue(output._background.isNull())
        frame = output.render_frame((320, 240))
        self.assertEqual(frame.format(),
                         self.studio.QImage.Format.Format_RGBA8888)
        self.assertEqual(frame.pixelColor(4, 4).alpha(), 0)
        self.assertEqual(frame.pixelColor(160, 20).alpha(), 0)
        self.assertEqual(frame.pixelColor(4, 220).alpha(), 0)

    def test_built_in_lower_third_theme_selection_persists(self):
        window = self.new_window()
        with mock.patch.object(window, "_activate_layout_theme",
                               return_value=True):
            window._set_layout_mode("lower")
            window._set_lower_third_theme("cathedral_royal_blue")
            self.app.processEvents()
        saved = self.studio.load_output_prefs()
        self.assertEqual(saved[self.studio.LAYOUT_MODE_KEY], "lower")
        self.assertEqual(saved[self.studio.LOWER_THIRD_THEME_KEY],
                         "cathedral_royal_blue")
        selection = window._active_audience_selection()
        self.assertEqual(selection["key"], "cathedral_royal_blue")
        self.assertIsNone(selection["image"])
        self.assertEqual(window.live_display.layout_mode, "lower")
        self.assertEqual(window.preview.layout_mode, "full")

    def test_preview_stays_full_screen_across_theme_live_and_operator_changes(self):
        window = self.new_window()
        with mock.patch.object(window, "_activate_layout_theme",
                               return_value=True):
            window._set_layout_mode("lower")
            window._select_audience_preset("open_bible_parchment")
            window._set_live_display(
                "John 3:16", "For God so loved the world")
            window.set_operator_theme("light")
            self.app.processEvents()
        self.assertEqual(window.preview.layout_mode, "full")
        self.assertEqual(window.preview._audience_selection["key"],
                         "open_bible_parchment")
        self.assertIn("#2b2118", window.preview._markup_for(24).lower())
        self.assertFalse(window.preview.background_pixmap.isNull())
        self.assertEqual(window.live_display.layout_mode, "lower")
        self.assertEqual(window.live_display._audience_selection["key"],
                         "transparent")
        self.assertIn("For God so loved",
                      window.live_display.toPlainText())

    def test_resolution_persists_and_drives_both_window_and_sender(self):
        from PySide6.QtGui import QColor, QImage

        window = self.new_window()
        manager = self.fake_manager(window)
        window._set_output_resolution("1280x720")
        self.assertTrue(window._set_ndi_enabled(True))
        self.app.processEvents()
        self.assertEqual(manager.resolution, (1280, 720))
        self.assertEqual(window.direct_live_window._output_size, (1280, 720))
        self.assertEqual(manager._sender.frame.resolution, (1280, 720))
        self.assertEqual(self.studio.load_output_prefs()[
            self.studio.OUTPUT_RESOLUTION_KEY], "1280x720")
        window._set_live_display("John 3:16", "For God so loved the world")
        self.app.processEvents()
        self.assertTrue(manager.last_frame is not None)
        self.assertEqual(len(manager.last_frame), 1280 * 720 * 4)
        window._set_output_resolution("640x480")
        self.app.processEvents()
        self.assertEqual(manager.resolution, (640, 480))
        self.assertEqual(manager._sender.frame.resolution, (640, 480))

    def test_clear_text_and_text_size_controls_only_affect_outputs(self):
        window = self.new_window()
        window._set_live_display("John 3:16", "For God so loved the world")
        window.clear_text_button.click()
        self.app.processEvents()
        self.assertTrue(window.clear_text_button.isChecked())
        self.assertTrue(window.direct_live_window.clear_text)
        self.assertEqual(
            window.direct_live_window.browser._markup_for(28), "")
        self.assertIn("For God so loved", window.live_display.toPlainText())
        window.clear_text_button.click()
        self.app.processEvents()
        self.assertFalse(window.direct_live_window.clear_text)

        window.text_size_plus.click()
        self.app.processEvents()
        self.assertEqual(window.text_size_label.text(), "Text: 40pt")
        self.assertEqual(window.direct_live_window.browser.manual_size, 40)
        self.assertEqual(self.studio.load_output_prefs()[
            self.studio.OUTPUT_TEXT_SIZE_KEY], 40)
        window.text_size_minus.click()
        self.app.processEvents()
        self.assertEqual(window.text_size_label.text(), "Text: 36pt")
        window.text_size_label.click()
        self.app.processEvents()
        self.assertEqual(window.text_size_label.text(), "Text: Auto")
        self.assertIsNone(window.direct_live_window.browser.manual_size)

    def test_ndi_badge_and_state_change_republish(self):
        window = self.new_window()
        manager = self.fake_manager(window)
        window._set_live_display("John 3:16", "For God so loved the world")
        self.app.processEvents()
        self.assertTrue(window._set_ndi_enabled(True))
        self.app.processEvents()
        sender = manager._sender
        self.assertIn("NDI: ON", window.top_status.text())
        self.assertEqual(len(sender.sent), 1)
        window._send_ndi_keepalive()
        self.assertEqual(len(sender.sent), 2)
        window._set_clear_text(True)
        self.app.processEvents()
        self.assertEqual(len(sender.sent), 3)
        window._set_ndi_enabled(False)
        self.app.processEvents()
        self.assertNotIn("NDI: ON", window.top_status.text())
        self.assertTrue(sender.closed)
        self.assertFalse(manager.active)

    def test_lower_band_geometry_is_bottom_safe(self):
        band, text = self.studio.lower_band_geometry(1920, 1080)
        self.assertGreaterEqual(band.y(), 700)
        self.assertLessEqual(band.y() + band.height(), 1080)
        self.assertTrue(band.contains(text))
        self.assertGreaterEqual(text.x(), 24)
        self.assertLessEqual(text.x() + text.width(), 1920 - 24)
        self.assertLessEqual(text.y() + text.height(), 1080)

    def test_upper_canvas_is_alpha_zero_for_every_lower_theme(self):
        from PySide6.QtGui import QColor, QImage, QPainter

        for theme_key in ("transparent", "cathedral_royal_blue"):
            with self.subTest(theme=theme_key):
                self.prefs_path.write_text(json.dumps({
                    "live_transcript": True, "operator_mode": "dark",
                    "audience_theme": "classic_sanctuary",
                    "audience_scrim": True, "layout_mode": "lower",
                    "lower_third_theme": theme_key, "ndi_enabled": False,
                    "output_resolution": "auto", "output_text_size": "auto",
                }, indent=2, sort_keys=True), encoding="utf-8")
                window = self.new_window()
                window._set_live_display("John 3:16", "For God so loved")
                self.app.processEvents()
                width, height = 640, 480
                band, _text = self.studio.lower_band_geometry(width, height)

                # NDI RGBA frame: nothing above the band may be painted.
                frame = window.direct_live_window.render_frame((width, height))
                for y in range(0, band.y(), 8):
                    for x in range(0, width, 8):
                        self.assertEqual(frame.pixelColor(x, y).alpha(), 0,
                                         f"NDI leak at {theme_key} {x},{y}")

                # Audience Live paint path uses the same surface routine.
                surface = QImage(width, height,
                                 QImage.Format.Format_RGBA8888)
                surface.fill(QColor(0, 0, 0, 0))
                painter = QPainter(surface)
                try:
                    window.direct_live_window._paint_surface(
                        painter, surface.rect())
                finally:
                    painter.end()
                for y in range(0, band.y(), 8):
                    for x in range(0, width, 8):
                        self.assertEqual(surface.pixelColor(x, y).alpha(), 0,
                                         f"window leak at {theme_key} {x},{y}")

                # Operator Live display: only the band is painted, so the
                # surrounding operator surface shows through above it.
                stage = window.live_display
                operator_surface = QImage(width, height,
                                          QImage.Format.Format_RGBA8888)
                operator_surface.fill(QColor(0, 0, 0, 0))
                painter = QPainter(operator_surface)
                try:
                    stage._paint_lower_surface(painter, operator_surface.rect())
                finally:
                    painter.end()
                for y in range(0, band.y(), 8):
                    for x in range(0, width, 8):
                        self.assertEqual(
                            operator_surface.pixelColor(x, y).alpha(), 0,
                            f"operator leak at {theme_key} {x},{y}")
                if theme_key != "transparent":
                    self.assertGreater(
                        surface.pixelColor(width // 2,
                                           band.y() + band.height() // 2
                                           ).alpha(), 0)

    def test_operator_live_lower_viewport_is_confined_to_the_band(self):
        from PySide6.QtGui import QTextDocument

        self.prefs_path.write_text(json.dumps({
            "live_transcript": True, "operator_mode": "dark",
            "audience_theme": "classic_sanctuary", "audience_scrim": True,
            "layout_mode": "lower", "lower_third_theme": "transparent",
            "ndi_enabled": False, "output_resolution": "auto",
            "output_text_size": "auto",
        }, indent=2, sort_keys=True), encoding="utf-8")
        window = self.new_window()
        passage = ("For God so loved the world, that he gave his only "
                   "begotten Son, that whosoever believeth in him should not "
                   "perish, but have everlasting life. For God sent not his "
                   "Son into the world to condemn the world; but that the "
                   "world through him might be saved.")
        window._set_live_display("John 3:16", passage)
        window.preview.set_passage("John 3:16", passage)
        self.app.processEvents()

        live = window.live_display
        band, text = self.studio.lower_band_geometry(
            live.width(), live.height())
        viewport = live.viewport()
        top_left = viewport.mapTo(live, viewport.rect().topLeft())
        bottom_right = viewport.mapTo(live, viewport.rect().bottomRight())
        self.assertGreaterEqual(top_left.y(), band.y() - 2)
        self.assertLessEqual(bottom_right.y(), band.y() + band.height() + 2)
        self.assertLessEqual(viewport.height(), text.height() + 2)
        document = QTextDocument()
        document.setHtml(live._markup_for(live.fitted_pt))
        document.setTextWidth(max(80, viewport.width()))
        self.assertLessEqual(document.size().height(), text.height() + 2)
        self.assertEqual(live.layout_mode, "lower")
        self.assertEqual(window.preview.layout_mode, "full")
        self.assertGreater(window.preview.viewport().height(),
                           viewport.height())

    def test_ndi_frame_and_manual_text_size_stay_inside_lower_band(self):
        from PySide6.QtGui import QTextDocument

        self.prefs_path.write_text(json.dumps({
            "live_transcript": True, "operator_mode": "dark",
            "audience_theme": "classic_sanctuary", "audience_scrim": True,
            "layout_mode": "lower", "lower_third_theme": "transparent",
            "ndi_enabled": False, "output_resolution": "auto",
            "output_text_size": "auto",
        }, indent=2, sort_keys=True), encoding="utf-8")
        window = self.new_window()
        passage = ("For God so loved the world, that he gave his only "
                   "begotten Son, that whosoever believeth in him should not "
                   "perish, but have everlasting life. For God sent not his "
                   "Son into the world to condemn the world; but that the "
                   "world through him might be saved.")
        window._set_live_display("John 3:16", passage)
        window.live_display.set_highlights(["God", "believeth"])
        window._set_text_size(96)   # deliberately oversized manual override
        self.app.processEvents()

        output = window.direct_live_window
        width, height = 640, 480
        frame = output.render_frame((width, height))
        band, text = self.studio.lower_band_geometry(width, height)
        for y in range(0, band.y(), 8):
            for x in range(0, width, 8):
                self.assertEqual(frame.pixelColor(x, y).alpha(), 0,
                                 f"text leaked above band at {x},{y}")
            for x in range(0, width, 8):
                self.assertEqual(frame.pixelColor(x, height - 2).alpha(), 0,
                                 f"text clipped at bottom edge x={x}")
        size = output.browser.point_size_for(text.width(), text.height())
        document = QTextDocument()
        document.setHtml(output.browser._markup_for(size))
        document.setTextWidth(text.width())
        self.assertLessEqual(document.size().height(), text.height() + 2)
        self.assertLess(size, 96)


class ScriptureTypographyTests(unittest.TestCase):
    """Typography must reach every scripture surface, never operator chrome."""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        import lp_ghana_studio as studio

        cls.app = QApplication.instance() or QApplication([])
        cls.studio = studio
        cls.prefs_path = studio.VIEW_PREFS_FILE
        cls.original_prefs = (cls.prefs_path.read_text(encoding="utf-8")
                              if cls.prefs_path.is_file() else None)

    @classmethod
    def tearDownClass(cls):
        if cls.original_prefs is None:
            try:
                cls.prefs_path.unlink()
            except Exception:
                pass
        else:
            cls.prefs_path.write_text(cls.original_prefs, encoding="utf-8")
        cls.studio.set_active_operator_theme("dark")

    def setUp(self):
        self.windows = []
        self.write_prefs({})

    def tearDown(self):
        for window in self.windows:
            try:
                window.close()
            except Exception:
                pass
        self.windows = []

    def write_prefs(self, patch):
        data = {
            "live_transcript": True,
            "queue": False,
            "recent_detections": False,
            "operator_mode": "dark",
            "audience_theme": "classic_sanctuary",
            "audience_scrim": True,
            "layout_mode": "full",
            "lower_third_theme": "transparent",
            "ndi_enabled": False,
            "output_resolution": "auto",
            "output_text_size": "auto",
            "scripture_font_family": self.studio.DEFAULT_FONT_FAMILY,
            "scripture_font_style": "bold",
        }
        data.update(patch)
        self.prefs_path.write_text(
            json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")

    def new_window(self):
        window = self.studio.StudioWindow()
        self.windows.append(window)
        return window

    def test_font_normalisers_and_markup_include_family_and_style(self):
        studio = self.studio
        self.assertEqual(studio.normalise_font_style("Bold Italic"),
                         "bold italic")
        self.assertEqual(studio.normalise_font_style("oblique"), "italic")
        self.assertEqual(studio.normalise_font_style(""), "bold")
        self.assertEqual(studio.font_css("regular"), ("400", "normal"))
        self.assertEqual(studio.font_css("bold italic"), ("700", "italic"))
        markup = studio._projection_html(
            "John 3:16", "For God so loved", font_family="DejaVu Sans",
            font_style="italic")
        self.assertIn("'DejaVu Sans'", markup)
        self.assertIn("font-weight:400", markup)
        self.assertIn("font-style:italic", markup)
        self.assertIn("font-weight:700", markup)   # reference stays legible

    def test_typography_settings_persist_and_reach_all_four_surfaces(self):
        window = self.new_window()
        window._set_font_family("DejaVu Sans")
        window._set_font_style("italic")
        window._set_text_size(44)
        self.app.processEvents()

        saved = self.studio.load_output_prefs()
        self.assertEqual(saved[self.studio.FONT_FAMILY_KEY], "DejaVu Sans")
        self.assertEqual(saved[self.studio.FONT_STYLE_KEY], "italic")
        self.assertEqual(saved[self.studio.OUTPUT_TEXT_SIZE_KEY], 44)
        for stage in (window.live_display, window.preview):
            self.assertEqual(stage._font_family, "DejaVu Sans")
            self.assertEqual(stage._font_style, "italic")
            self.assertEqual(stage._manual_size, 44)
            markup = stage._markup_for(24).lower()
            self.assertIn("dejavu sans", markup)
            self.assertIn("font-style:italic", markup)
            self.assertIn("font-weight:400", markup)
        for output in (window.direct_live_window, window.direct_preview_window):
            self.assertEqual(output.browser._font_family, "DejaVu Sans")
            self.assertEqual(output.browser._font_style, "italic")
            self.assertEqual(output.browser.manual_size, 44)
            self.assertIn("dejavu sans", output.browser._markup_for(24).lower())
        self.assertEqual(window.text_size_label.text(), "Text: 44pt")

    def test_operator_light_mode_is_not_affected_by_scripture_font(self):
        self.write_prefs({
            "scripture_font_family": "DejaVu Sans",
            "scripture_font_style": "bold italic",
            "output_text_size": "auto",
        })
        window = self.new_window()
        window.set_operator_theme("light")
        self.app.processEvents()
        page_style = window._scriptures_page.styleSheet().lower()
        self.assertIn("#f4f5f7", page_style)
        self.assertNotIn("dejavu sans", page_style)
        for stage in (window.live_display, window.preview):
            markup = stage._markup_for(24).lower()
            self.assertIn("dejavu sans", markup)
            self.assertIn("font-weight:700", markup)
            self.assertIn("font-style:italic", markup)

    def test_theme_menu_exposes_typography_controls(self):
        window = self.new_window()
        theme = window.theme_button.menu()
        actions = {action.text(): action for action in theme.actions()}
        groups = {action.text(): action for action in theme.actions()
                  if action.menu() is not None}
        self.assertIn("Font Family", groups)
        self.assertIn("Font Style", groups)
        self.assertIn("Font Size", groups)
        self.assertIn("Built-In Themes", groups)
        self.assertIn("Repetition Emphasis", groups)
        styles = [a.text() for a in groups["Font Style"].menu().actions()]
        self.assertEqual(styles, ["Regular", "Bold", "Italic", "Bold Italic"])
        sizes = [a.text() for a in groups["Font Size"].menu().actions()]
        self.assertIn("Auto (fit verse)", sizes)
        self.assertIn("- Decrease", sizes)
        self.assertIn("+ Increase", sizes)
        self.assertIn("Custom Size...", sizes)
        families = [a.text() for a in groups["Font Family"].menu().actions()]
        self.assertIn(self.studio.DEFAULT_FONT_FAMILY, families)

    def test_lower_third_typography_keeps_text_inside_band(self):
        from PySide6.QtGui import QTextDocument

        self.write_prefs({
            "layout_mode": "lower",
            "lower_third_theme": "transparent",
            "scripture_font_family": "DejaVu Sans",
            "scripture_font_style": "bold italic",
            "output_text_size": 96,
        })
        window = self.new_window()
        passage = ("For God so loved the world, that he gave his only "
                   "begotten Son, that whosoever believeth in him should not "
                   "perish, but have everlasting life. For God sent not his "
                   "Son into the world to condemn the world; but that the "
                   "world through him might be saved.")
        window._set_live_display("John 3:16", passage)
        self.app.processEvents()
        width, height = 640, 480
        band, text = self.studio.lower_band_geometry(width, height)
        output = window.direct_live_window
        frame = output.render_frame((width, height))
        for y in range(0, band.y(), 8):
            for x in range(0, width, 8):
                self.assertEqual(frame.pixelColor(x, y).alpha(), 0)
        size = output.browser.point_size_for(text.width(), text.height())
        self.assertLess(size, 96)
        document = QTextDocument()
        document.setHtml(output.browser._markup_for(size))
        document.setTextWidth(text.width())
        self.assertLessEqual(document.size().height(), text.height() + 2)
        self.assertEqual(window.preview.layout_mode, "full")
        self.assertEqual(window.live_display.layout_mode, "lower")


class TopBarMenuTests(unittest.TestCase):
    """Top-bar menus stay focused while keeping all existing live behaviour."""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        import lp_ghana_studio as studio

        cls.app = QApplication.instance() or QApplication([])
        cls.studio = studio
        cls.prefs_path = studio.VIEW_PREFS_FILE
        cls.original_prefs = (cls.prefs_path.read_text(encoding="utf-8")
                              if cls.prefs_path.is_file() else None)

    @classmethod
    def tearDownClass(cls):
        if cls.original_prefs is None:
            try:
                cls.prefs_path.unlink()
            except Exception:
                pass
        else:
            cls.prefs_path.write_text(cls.original_prefs, encoding="utf-8")
        cls.studio.set_active_operator_theme("dark")

    def setUp(self):
        self.windows = []
        self.prefs_path.write_text(json.dumps({
            "live_transcript": True, "queue": False,
            "recent_detections": False, "operator_mode": "dark",
            "audience_theme": "classic_sanctuary", "audience_scrim": True,
            "layout_mode": "full", "ndi_enabled": False,
            "output_resolution": "auto", "output_text_size": "auto",
            "scripture_font_family": self.studio.DEFAULT_FONT_FAMILY,
            "scripture_font_style": "bold",
        }, indent=2, sort_keys=True), encoding="utf-8")

    def tearDown(self):
        for window in self.windows:
            try:
                window.close()
            except Exception:
                pass
        self.windows = []

    def new_window(self):
        window = self.studio.StudioWindow()
        self.windows.append(window)
        return window

    def test_remote_menu_keeps_status_and_verse_push_toggle(self):
        window = self.new_window()
        texts = [action.text() for action in window.remote_menu.actions()]
        self.assertIn(self.studio.REMOTE_OFFLINE_READOUT, texts)
        self.assertIn("Refresh / Check Status", texts)
        self.assertIn(self.studio.VERSE_PUSH_NOTE, texts)
        push = next(action for action in window.remote_menu.actions()
                    if action.text().startswith("Send detected/presented"))
        self.assertTrue(push.isCheckable())
        self.assertTrue(push.isChecked())
        window._set_verse_push_enabled(False)
        self.assertFalse(window._verse_push_enabled)
        match = self.studio.SimpleNamespace(
            book="John", chapter=3, verse=16, search_text="John 3:16")
        self.assertFalse(window._start_projection_worker(match, "For God"))
        self.assertIsNone(window.action_worker)
        window._set_verse_push_enabled(True)
        self.assertTrue(window._verse_push_enabled)

    def test_settings_menu_keeps_endpoint_and_grouped_actions(self):
        window = self.new_window()
        texts = [action.text() for action in window.settings_menu.actions()]
        self.assertIn(self.studio.ASR_ENDPOINT_READOUT, texts)
        self.assertIn(self.studio.VERSE_PUSH_NOTE, texts)
        actions = {action.text(): action
                   for action in window.settings_menu.actions()}
        mode = actions["Operator Mode"].menu()
        self.assertEqual([a.text() for a in mode.actions()],
                         ["Operator Mode: Dark", "Operator Mode: Light"])
        storage = actions["Reset / Save Settings"].menu()
        self.assertEqual([a.text() for a in storage.actions()],
                         ["Save Settings", "Reset Settings..."])

    def test_studio_menu_exposes_listeners_and_stage_status(self):
        window = self.new_window()
        texts = [action.text() for action in window.studio_menu.actions()]
        self.assertIn("Open Scripture Workspace", texts)
        self.assertIn("Show Embedded LP Ghana", texts)
        self.assertIn("Start / Stop English Listener", texts)
        self.assertIn("Start / Stop Akan Listener", texts)
        self.assertIn("Preview: Locked to Full Screen", texts)
        self.assertIn("Live Display: Synced with Output Mode", texts)

    def test_outputs_menu_focuses_on_output_controls(self):
        window = self.new_window()
        texts = [action.text() for action in window.outputs_menu.actions()]
        for label in ("Output Mode", "Output Resolution",
                      "Enable NDI Output (LP-Ghana-Live)", "Clear Text",
                      "Lock Live", "Restore Last", "Send Live to...",
                      "Send Preview to..."):
            self.assertIn(label, texts)
        self.assertNotIn("Check Remote API", texts)

    def test_theme_menu_has_emphasis_toggle_and_built_in_themes(self):
        window = self.new_window()
        actions = {action.text(): action
                   for action in window.theme_button.menu().actions()}
        builtin = actions["Built-In Themes"].menu()
        labels = [action.text() for action in builtin.actions()]
        self.assertIn("Classic Sanctuary Dark", labels)
        self.assertIn("Audience / Second Screen Themes...", labels)
        emphasis = actions["Repetition Emphasis"].menu()
        enabled = emphasis.actions()[0]
        self.assertTrue(enabled.isChecked())
        window._set_emphasis_enabled(False)
        self.assertFalse(window._emphasis_enabled)
        self.assertFalse(enabled.isChecked())
        window._set_emphasis_enabled(True)
        self.assertTrue(window._emphasis_enabled)


class SlideDeckTests(unittest.TestCase):
    """Local decks use the same stage/Live/NDI pipeline without fake verses."""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        import lp_ghana_studio as studio

        cls.app = QApplication.instance() or QApplication([])
        cls.studio = studio
        cls.prefs_path = studio.VIEW_PREFS_FILE
        cls.original_prefs = (cls.prefs_path.read_text(encoding="utf-8")
                              if cls.prefs_path.is_file() else None)

    @classmethod
    def tearDownClass(cls):
        if cls.original_prefs is None:
            try:
                cls.prefs_path.unlink()
            except Exception:
                pass
        else:
            cls.prefs_path.write_text(cls.original_prefs, encoding="utf-8")
        cls.studio.set_active_operator_theme("dark")

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.slides_path = Path(self.temporary.name) / "slides_decks.json"
        self.windows = []
        self.prefs_path.write_text(json.dumps({
            "live_transcript": True, "queue": False,
            "recent_detections": False, "operator_mode": "dark",
            "audience_theme": "classic_sanctuary", "audience_scrim": True,
            "layout_mode": "full", "ndi_enabled": False,
            "output_resolution": "auto", "output_text_size": "auto",
            "scripture_font_family": self.studio.DEFAULT_FONT_FAMILY,
            "scripture_font_style": "bold",
        }, indent=2, sort_keys=True), encoding="utf-8")

    def tearDown(self):
        for window in self.windows:
            try:
                window.close()
            except Exception:
                pass
        self.windows = []
        self.temporary.cleanup()

    def new_window(self, *, decks=None):
        window = self.studio.StudioWindow()
        window._slides_file = self.slides_path
        window.slides_decks = (
            decks if decks is not None
            else self.studio.slides_data.default_decks())
        window._active_deck_index = 0
        window._refresh_slides_ui()
        self.windows.append(window)
        return window

    def test_deck_persistence_and_safe_fallback(self):
        data = self.studio.slides_data
        decks = [data.new_deck("Announcements", "announcement"),
                 data.new_deck("Sermon", "sermon_point")]
        decks[0]["loop"] = True
        decks[0]["slides"].append(data.template_slide("sermon_point"))
        self.assertIsNotNone(data.save_decks(decks, self.slides_path))
        loaded = data.load_decks(self.slides_path)
        self.assertEqual([deck["name"] for deck in loaded],
                         ["Announcements", "Sermon"])
        self.assertTrue(loaded[0]["loop"])
        self.assertIn("Announcement", loaded[0]["slides"][0]["title"])
        self.assertNotEqual(data.unique_deck_name(loaded, "Announcements"),
                            "Announcements")
        self.assertTrue(data.moved_slide(loaded, 0, 0, 1))
        self.assertEqual(loaded[0]["slides"][0]["title"], "Sermon Point")
        self.slides_path.write_text("{not json", encoding="utf-8")
        self.assertEqual(len(data.load_decks(self.slides_path)), 1)

    def test_templates_and_split_helper(self):
        data = self.studio.slides_data
        labels = [label for _key, label in data.template_choices()]
        for expected in ("Announcement", "Sermon Point", "Welcome / Closing",
                         "Giving / Info"):
            self.assertIn(expected, labels)
        self.assertIn("Point 1", data.template_slide("sermon_point")["body"])
        self.assertEqual(data.split_body("One\nTwo\nThree\nFour\nFive"),
                         ["One\nTwo\nThree\nFour", "Five"])
        self.assertEqual(data.split_body("A\nB\n---\nC\nD"),
                         ["A\nB", "C\nD"])
        self.assertEqual(data.numbered_title("Welcome", 0, 3),
                         "Welcome (1/3)")
        self.assertEqual(data.numbered_title("Welcome", 0, 1), "Welcome")

    def test_deck_and_slide_crud_reorders_and_persists(self):
        window = self.new_window()
        data = self.studio.slides_data
        with mock.patch.object(self.studio.QInputDialog, "getText",
                               return_value=("Youth", True)):
            window._new_deck()
        self.assertEqual(window.deck_list.count(), 2)
        self.assertEqual(window.slides_decks[-1]["name"], "Youth")
        with mock.patch.object(self.studio.QInputDialog, "getText",
                               return_value=("Youth 2", True)):
            window._rename_deck()
        self.assertEqual(window.slides_decks[-1]["name"], "Youth 2")
        window._duplicate_deck()
        self.assertEqual(len(window.slides_decks), 3)
        self.assertEqual(window.slides_decks[-1]["name"], "Youth 2 Copy")
        with mock.patch.object(self.studio.QMessageBox, "question",
                               return_value=self.studio.QMessageBox.StandardButton.Yes):
            window._delete_deck()
        self.assertEqual(len(window.slides_decks), 2)

        window._on_deck_selected(0)
        window.slide_template_combo.setCurrentIndex(1)
        window._add_slide()
        self.assertEqual(len(window.slides_decks[0]["slides"]), 2)
        window.slide_list.setCurrentRow(0)
        window._move_slide(1)
        titles = [slide["title"]
                  for slide in window.slides_decks[0]["slides"]]
        self.assertEqual(titles[0], "Sermon Point")
        saved = json.loads(self.slides_path.read_text(encoding="utf-8"))
        self.assertEqual(
            [slide["title"] for slide in saved["decks"][0]["slides"]],
            titles)

        window.slide_body_edit.setPlainText("Line one\n---\nLine two")
        window._split_slide_text()
        self.assertEqual(len(window.slides_decks[0]["slides"]), 3)
        self.assertIn("(1/2)", window.slides_decks[0]["slides"][1]["title"])

    def test_loop_wraps_navigation_without_changing_live(self):
        data = self.studio.slides_data
        decks = data.default_decks()
        decks[0]["slides"] = [
            data.template_slide("announcement"),
            data.template_slide("sermon_point"),
        ]
        window = self.new_window(decks=decks)
        window._push_slide_live()
        self.assertEqual(window.live_display._reference, "Announcement")

        window.loop_slides_check.setChecked(True)
        self.assertTrue(window.slides_decks[0]["loop"])
        window.slide_list.setCurrentRow(1)
        window._stage_slide()
        self.assertEqual(window.preview._reference, "Sermon Point")
        self.assertEqual(window.live_display._reference, "Announcement")
        window._step_slide(1)
        self.assertEqual(window.slide_list.currentRow(), 0)
        self.assertEqual(window.preview._reference, "Announcement")

        window.loop_slides_check.setChecked(False)
        window._step_slide(-1)
        self.assertEqual(window.slide_list.currentRow(), 0)
        self.assertEqual(window.live_display._reference, "Announcement")

    def test_slide_stage_live_lock_and_restore_use_shared_pipeline(self):
        data = self.studio.slides_data
        decks = data.default_decks()
        decks[0]["slides"].append(data.template_slide("announcement"))
        window = self.new_window(decks=decks)

        window._stage_slide()
        self.assertEqual(window.preview._reference, "Welcome")
        self.assertEqual(window.direct_preview_window.browser._reference,
                         "Welcome")
        self.assertIsNone(window.action_worker)

        window._push_slide_live()
        self.assertEqual(window.live_display._reference, "Welcome")
        self.assertEqual(window.direct_live_window.browser._reference,
                         "Welcome")
        self.assertTrue(window._current_live["match"].is_slide)
        # No fake scripture verse is ever sent to the LP Ghana controller.
        self.assertIsNone(window.action_worker)

        window.slide_list.setCurrentRow(1)
        window._push_slide_live()
        self.assertEqual(window.live_display._reference, "Announcement")
        backup = window._restore_last
        self.assertIsNotNone(backup)

        window.lock_live_button.setChecked(True)
        window.slide_list.setCurrentRow(0)
        window._push_slide_live()
        self.assertEqual(window.live_display._reference, "Announcement")
        self.assertEqual(window.preview._reference, "Welcome")
        window.lock_live_button.setChecked(False)

        window._restore_last_live()
        self.assertEqual(window.live_display._reference, "Welcome")
        self.assertIsNone(window.action_worker)

    def test_clear_text_and_typography_apply_to_slide_outputs(self):
        window = self.new_window()
        window._push_slide_live()
        window._set_font_style("italic")
        self.assertEqual(window.direct_live_window.browser._font_style,
                         "italic")
        self.assertEqual(window.preview._font_style, "italic")
        self.assertTrue(window.direct_live_window.browser._text_visible)

        window._set_clear_text(True)
        self.assertFalse(window.direct_live_window.browser._text_visible)
        # Clear Text hides only audience/NDI output; the operator still holds
        # the slide in both stage panes.
        self.assertEqual(window.live_display._reference, "Welcome")
        self.assertEqual(window.preview._reference, "Welcome")
        window._set_clear_text(False)
        self.assertTrue(window.direct_live_window.browser._text_visible)

    def test_lower_third_slides_are_builtin_only_and_alpha_safe(self):
        from PySide6.QtGui import QColor, QImage, QPainter

        self.prefs_path.write_text(json.dumps({
            "live_transcript": True, "operator_mode": "light",
            "audience_theme": "classic_sanctuary", "audience_scrim": True,
            "layout_mode": "lower", "lower_third_theme": "transparent",
            "ndi_enabled": False, "output_resolution": "auto",
            "output_text_size": "auto",
            "scripture_font_family": "Segoe UI",
            "scripture_font_style": "italic",
        }, indent=2, sort_keys=True), encoding="utf-8")
        window = self.new_window()
        window._push_slide_live()
        self.app.processEvents()

        selection = window._active_audience_selection()
        self.assertIsNone(selection.get("image"))
        self.assertEqual(selection.get("pool"), [])
        self.assertEqual(selection.get("placement"), "bottom")
        self.assertEqual(window.preview.layout_mode, "full")
        self.assertEqual(window.live_display.layout_mode, "lower")

        width, height = 640, 480
        band, _text = self.studio.lower_band_geometry(width, height)
        frame = window.direct_live_window.render_frame((width, height))
        for y in range(0, band.y(), 8):
            for x in range(0, width, 8):
                self.assertEqual(frame.pixelColor(x, y).alpha(), 0,
                                 f"upper alpha leak at {x},{y}")

        surface = QImage(width, height, QImage.Format.Format_RGBA8888)
        surface.fill(QColor(0, 0, 0, 0))
        painter = QPainter(surface)
        try:
            window.direct_live_window._paint_surface(painter, surface.rect())
        finally:
            painter.end()
        for y in range(0, band.y(), 8):
            for x in range(0, width, 8):
                self.assertEqual(surface.pixelColor(x, y).alpha(), 0)

        # Operator Light chrome stays on the cockpit, not the projection.
        self.assertIn("#ffffff", window.slide_workspace.styleSheet().lower())
        self.assertNotIn("qpushbutton",
                         window._slides_page.styleSheet().lower())


class SongLibraryTests(unittest.TestCase):
    """Songs are local data projected through the shared stage pipeline."""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        import lp_ghana_studio as studio

        cls.app = QApplication.instance() or QApplication([])
        cls.studio = studio
        cls.prefs_path = studio.VIEW_PREFS_FILE
        cls.original_prefs = (cls.prefs_path.read_text(encoding="utf-8")
                              if cls.prefs_path.is_file() else None)

    @classmethod
    def tearDownClass(cls):
        if cls.original_prefs is None:
            try:
                cls.prefs_path.unlink()
            except Exception:
                pass
        else:
            cls.prefs_path.write_text(cls.original_prefs, encoding="utf-8")
        cls.studio.set_active_operator_theme("dark")

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.songs_path = Path(self.temporary.name) / "songs" / "songs.json"
        self.windows = []
        self.prefs_path.write_text(json.dumps({
            "live_transcript": True, "queue": False,
            "recent_detections": False, "operator_mode": "dark",
            "audience_theme": "classic_sanctuary", "audience_scrim": True,
            "layout_mode": "full", "ndi_enabled": False,
            "output_resolution": "auto", "output_text_size": "auto",
            "scripture_font_family": self.studio.DEFAULT_FONT_FAMILY,
            "scripture_font_style": "bold",
        }, indent=2, sort_keys=True), encoding="utf-8")

    def tearDown(self):
        for window in self.windows:
            try:
                window.close()
            except Exception:
                pass
        self.windows = []
        self.temporary.cleanup()

    def new_window(self, *, songs=None):
        window = self.studio.StudioWindow()
        window._songs_file = self.songs_path
        window.songs = (songs if songs is not None
                        else self.studio.songs_data.load_songs(self.songs_path))
        window._active_song = None
        window._refresh_songs_ui()
        self.windows.append(window)
        return window

    @staticmethod
    def sample_song(title="Amazing Grace", category="Hymns"):
        return {
            "title": title,
            "category": category,
            "stanzas": [
                {"label": "Verse 1", "text": "Amazing grace how sweet the sound"},
                {"label": "Chorus", "text": "I once was lost but now am found"},
            ],
        }

    def test_lyrics_parsing_filtering_and_persistence(self):
        data = self.studio.songs_data
        stanzas = data.parse_lyrics(
            "[Verse 1]\nline one\n\n[Chorus]\nline two\nmore")
        self.assertEqual([s["label"] for s in stanzas],
                         ["Verse 1", "Chorus"])
        self.assertEqual(len(data.parse_lyrics("a\nb\n\nc\nd")), 2)
        self.assertEqual(
            [s["label"] for s in data.parse_lyrics(
                "[verse 1]\na\n\n[chorus]\nb\n\n[bridge]\nc\n\n[outro]\nd")],
            ["Verse 1", "Chorus", "Bridge", "Outro"])
        songs = [self.sample_song(), self.sample_song(
            "Wowo Nyame", "Akan/Twi")]
        songs[1]["stanzas"] = [{"label": "Verse 1",
                                "text": "Wowo Nyame na ɔwɔ ɔsoro"}]
        self.assertIsNotNone(data.save_songs(songs, self.songs_path))
        loaded = data.load_songs(self.songs_path)
        self.assertEqual(len(loaded), 2)
        self.assertEqual(len(data.filter_songs(loaded, "sweet")), 1)
        self.assertEqual(len(data.filter_songs(loaded, "", "Akan/Twi")), 1)
        self.assertEqual(len(data.filter_songs(loaded, "nyame", "Hymns")), 0)
        self.assertIn("Akan/Twi", data.categories(loaded))
        self.slugs = data.unique_song_title(loaded, "Amazing Grace")
        self.assertEqual(self.slugs, "Amazing Grace (2)")
        self.songs_path.write_text("{bad", encoding="utf-8")
        self.assertEqual(data.load_songs(self.songs_path), [])

    def test_text_files_and_folder_import(self):
        data = self.studio.songs_data
        folder = Path(self.temporary.name) / "sheets"
        folder.mkdir()
        (folder / "Song A.txt").write_text(
            "[Verse 1]\nalpha\n\n[Chorus]\nbeta", encoding="utf-8")
        (folder / "Song B.txt").write_text(
            "gamma\n\ndelta", encoding="utf-8")
        (folder / "Empty.txt").write_text("  ", encoding="utf-8")
        result = data.import_folder(folder)
        self.assertTrue(result["ok"])
        self.assertEqual([song["title"] for song in result["songs"]],
                         ["Song A", "Song B"])
        self.assertEqual(len(result["songs"][0]["stanzas"]), 2)
        self.assertIn("skipped 1", result["message"])
        single = data.import_text_files([folder / "Song B.txt"])
        self.assertEqual(single["songs"][0]["title"], "Song B")

    def test_xlsx_sheet_import_and_missing_library_fallback(self):
        from types import SimpleNamespace

        data = self.studio.songs_data

        class Sheet:
            def __init__(self, title, rows):
                self.title = title
                self._rows = rows

            def iter_rows(self, values_only=True):
                return iter(self._rows)

        class Workbook:
            def __init__(self, sheets):
                self.worksheets = sheets
                self.closed = False

            def close(self):
                self.closed = True

        workbook = Workbook([
            Sheet("Morning Hymn", [("first line",), (), ("second line",)]),
            Sheet("Sheet1", [("Header Song",), (), ("[Chorus]",),
                             ("sing along",)]),
            Sheet("Blank", []),
        ])
        library = SimpleNamespace(
            load_workbook=lambda *_a, **_k: workbook)
        result = data.import_xlsx("songs.xlsx", library=library)
        self.assertTrue(result["ok"])
        self.assertTrue(workbook.closed)
        self.assertEqual([song["title"] for song in result["songs"]],
                         ["Morning Hymn", "Header Song"])
        self.assertEqual(len(result["songs"][1]["stanzas"]), 1)
        fallback = data.import_xlsx("songs.xlsx", library=object())
        self.assertFalse(fallback["ok"])
        self.assertIn("unavailable", fallback["message"])
        self.assertFalse(data.openpyxl_available(library=object()))

    def test_library_crud_search_and_cards(self):
        window = self.new_window(songs=[self.sample_song()])
        self.assertEqual(window.song_list.count(), 1)
        cards = [window.stanza_cards_layout.itemAt(i).widget()
                 for i in range(window.stanza_cards_layout.count())]
        self.assertEqual(len(cards), 2)
        labels = [card.findChildren(self.studio.QLabel)[0].text()
                  for card in cards]
        self.assertEqual(labels, ["<b>Verse 1</b>", "<b>Chorus</b>"])
        self.assertIn("Amazing Grace", window.song_header.text())
        window.song_search.setText("lost")
        self.assertEqual(window.song_list.count(), 1)
        window.song_search.setText("not present")
        self.assertEqual(window.song_list.count(), 0)
        self.assertEqual(window._active_song, None)
        window.song_search.clear()
        self.assertEqual(window.song_list.count(), 1)

        new_song = self.sample_song("New Tune", "Worship")
        accepted = self.studio.QDialog.DialogCode.Accepted

        def fake_dialog(values):
            class Dialog:
                def __init__(self, song=None, parent=None):
                    pass

                def exec(self):
                    return accepted

                def values(self):
                    return values

            return Dialog

        with mock.patch.object(self.studio, "SongEditorDialog",
                               fake_dialog(new_song)):
            window._new_song()
        self.assertEqual(len(window.songs), 2)
        saved = json.loads(self.songs_path.read_text(encoding="utf-8"))
        self.assertEqual(len(saved["songs"]), 2)

        with mock.patch.object(
                self.studio, "SongEditorDialog",
                fake_dialog(self.sample_song("Amazing Grace", "Hymns"))):
            window._edit_song()
        with mock.patch.object(self.studio.QMessageBox, "question",
                               return_value=self.studio.QMessageBox.StandardButton.Yes):
            window._delete_song()
        self.assertEqual(len(window.songs), 1)

    def test_stanza_stage_live_lock_and_restore(self):
        window = self.new_window(songs=[self.sample_song()])
        match = window._stage_stanza(0)
        self.assertTrue(match.is_song)
        self.assertIn("Verse 1", window.preview._reference)
        self.assertEqual(window.direct_preview_window.browser._reference,
                         window.preview._reference)
        self.assertIsNone(window.action_worker)

        window._push_stanza_live(0)
        self.assertIn("Verse 1", window.live_display._reference)
        self.assertEqual(window.direct_live_window.browser._reference,
                         window.live_display._reference)
        self.assertTrue(window._current_live["match"].is_song)
        self.assertIsNone(window.action_worker)

        window._push_stanza_live(1)
        self.assertIn("Chorus", window.live_display._reference)
        self.assertIsNotNone(window._restore_last)

        window.lock_live_button.setChecked(True)
        window._stage_stanza(0)
        window._push_stanza_live(0)
        self.assertIn("Chorus", window.live_display._reference)
        self.assertIn("Verse 1", window.preview._reference)
        window.lock_live_button.setChecked(False)

        window._restore_last_live()
        self.assertIn("Verse 1", window.live_display._reference)
        self.assertIsNone(window.action_worker)

    def test_clear_text_typography_and_lower_third_alpha(self):
        from PySide6.QtGui import QColor, QImage, QPainter

        self.prefs_path.write_text(json.dumps({
            "live_transcript": True, "operator_mode": "light",
            "audience_theme": "classic_sanctuary", "audience_scrim": True,
            "layout_mode": "lower", "lower_third_theme": "transparent",
            "ndi_enabled": False, "output_resolution": "auto",
            "output_text_size": "auto",
            "scripture_font_family": "Segoe UI",
            "scripture_font_style": "italic",
        }, indent=2, sort_keys=True), encoding="utf-8")
        window = self.new_window(songs=[self.sample_song()])
        window._push_stanza_live(0)
        self.app.processEvents()

        selection = window._active_audience_selection()
        self.assertIsNone(selection.get("image"))
        self.assertEqual(selection.get("pool"), [])
        self.assertEqual(window.preview.layout_mode, "full")
        self.assertEqual(window.live_display.layout_mode, "lower")

        width, height = 640, 480
        band, _text = self.studio.lower_band_geometry(width, height)
        frame = window.direct_live_window.render_frame((width, height))
        for y in range(0, band.y(), 8):
            for x in range(0, width, 8):
                self.assertEqual(frame.pixelColor(x, y).alpha(), 0)

        surface = QImage(width, height, QImage.Format.Format_RGBA8888)
        surface.fill(QColor(0, 0, 0, 0))
        painter = QPainter(surface)
        try:
            window.direct_live_window._paint_surface(painter, surface.rect())
        finally:
            painter.end()
        for y in range(0, band.y(), 8):
            for x in range(0, width, 8):
                self.assertEqual(surface.pixelColor(x, y).alpha(), 0)

        window._set_font_style("italic")
        self.assertEqual(window.direct_live_window.browser._font_style,
                         "italic")
        window._set_clear_text(True)
        self.assertFalse(window.direct_live_window.browser._text_visible)
        self.assertIn("Verse 1", window.live_display._reference)
        self.assertIn("Verse 1", window.preview._reference)
        self.assertIn("#ffffff", window._songs_page.styleSheet().lower())


    def test_two_panels_stanza_cards_and_double_click_live(self):
        from PySide6.QtCore import Qt

        song = self.sample_song()
        song["stanzas"].append({"label": "Bridge", "text": "bridge line"})
        window = self.new_window(songs=[song])
        self.assertEqual(window.song_list.parent().title(), "Song Library")
        self.assertEqual(window.stanza_scroll.parent().title(),
                         "Song Sections / Stanzas")
        self.assertFalse(hasattr(window, "song_splitter"))
        self.assertFalse(hasattr(window, "song_preview"))
        self.assertFalse(hasattr(window, "song_live"))
        cards = [window.stanza_cards_layout.itemAt(i).widget()
                 for i in range(window.stanza_cards_layout.count())]
        labels = [card.findChildren(self.studio.QLabel)[0].text()
                  for card in cards]
        self.assertEqual(labels, ["<b>Verse 1</b>", "<b>Chorus</b>",
                                  "<b>Bridge</b>"])
        self.assertEqual(cards[0].contextMenuPolicy(),
                         Qt.ContextMenuPolicy.CustomContextMenu)

        cards[0].clicked.emit(0)
        self.assertIn("Verse 1", window.preview._reference)
        self.assertEqual(window.live_display._reference, "")

        cards[1].doubleClicked.emit(1)
        self.assertIn("Chorus", window.live_display._reference)
        self.assertEqual(window.direct_live_window.browser._reference,
                         window.live_display._reference)

        window._step_stanza(1)
        self.assertIn("Bridge", window.preview._reference)
        self.assertIn("Chorus", window.live_display._reference)

        window._rename_stanza_label(2, "Outro")
        renamed = window.stanza_cards_layout.itemAt(2).widget()
        self.assertIn("Outro", renamed.findChildren(
            self.studio.QLabel)[0].text())
        self.assertEqual(window.songs[0]["stanzas"][2]["label"], "Outro")

    def test_main_panes_follow_output_mode_and_typography(self):
        from PySide6.QtGui import QImage

        self.prefs_path.write_text(json.dumps({
            "live_transcript": True, "operator_mode": "light",
            "audience_theme": "classic_sanctuary", "audience_scrim": True,
            "layout_mode": "lower", "lower_third_theme": "transparent",
            "ndi_enabled": False, "output_resolution": "auto",
            "output_text_size": "auto",
            "scripture_font_family": "Segoe UI",
            "scripture_font_style": "bold",
        }, indent=2, sort_keys=True), encoding="utf-8")
        window = self.new_window(songs=[self.sample_song()])
        window._push_stanza_live(0)
        self.app.processEvents()

        self.assertEqual(window.preview.layout_mode, "full")
        self.assertEqual(window.live_display.layout_mode, "lower")
        selection = window._active_audience_selection()
        self.assertIsNone(selection.get("image"))
        self.assertEqual(selection.get("pool"), [])

        width, height = 640, 480
        band, _text = self.studio.lower_band_geometry(width, height)
        frame = window.direct_live_window.render_frame((width, height))
        self.assertIsInstance(frame, QImage)
        for y in range(0, band.y(), 8):
            for x in range(0, width, 8):
                self.assertEqual(frame.pixelColor(x, y).alpha(), 0)

        window._set_font_style("italic")
        self.assertEqual(window.live_display._font_style, "italic")
        self.assertEqual(window.direct_live_window.browser._font_style,
                         "italic")
        window._set_clear_text(True)
        self.assertFalse(window.direct_live_window.browser._text_visible)
        self.assertIn("Verse 1", window.preview._reference)
        self.assertIn("Verse 1", window.live_display._reference)


class FrozenPackagingTests(unittest.TestCase):
    """Commercial one-dir packaging must not write into Program Files."""

    @staticmethod
    def _root():
        return Path(__file__).resolve().parents[1]

    def test_development_paths_stay_unchanged(self):
        import paths

        root = self._root()
        with mock.patch.object(paths.sys, "frozen", False, create=True):
            self.assertEqual(paths.bundled_path("assets"), root / "assets")
            self.assertEqual(paths.user_data_root(), root)
            self.assertEqual(paths.log_path("crash_debug.log"),
                             root / "crash_debug.log")

    def test_frozen_resources_and_user_data_are_separate(self):
        import paths

        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary).resolve()
            bundle = base / "bundle"
            appdata = base / "appdata"
            with mock.patch.object(paths.sys, "frozen", True, create=True), \
                    mock.patch.object(paths.sys, "_MEIPASS", str(bundle),
                                      create=True), \
                    mock.patch.dict(os.environ, {"APPDATA": str(appdata)}):
                self.assertEqual(paths.bundled_path("assets", "app.ico"),
                                 bundle / "assets" / "app.ico")
                self.assertEqual(paths.user_data_root(),
                                 appdata / "LP_Ghana_AI_Studio")
                self.assertEqual(
                    paths.log_path("crash_debug.log"),
                    appdata / "LP_Ghana_AI_Studio" / "logs" / "crash_debug.log")

    def test_prepare_user_data_seeds_starters_once(self):
        import paths

        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary).resolve()
            bundle = base / "bundle"
            appdata = base / "appdata"
            (bundle / "songs").mkdir(parents=True)
            (bundle / "config").mkdir(parents=True)
            (bundle / "songs" / "songs.json").write_text(
                json.dumps({"songs": []}), encoding="utf-8")
            (bundle / "slides_decks.json").write_text("[]", encoding="utf-8")
            (bundle / "config" / "settings.json").write_text(
                "{}", encoding="utf-8")

            with mock.patch.object(paths.sys, "frozen", True, create=True), \
                    mock.patch.object(paths.sys, "_MEIPASS", str(bundle),
                                      create=True), \
                    mock.patch.dict(os.environ, {"APPDATA": str(appdata)}):
                root = paths.prepare_user_data()
                self.assertTrue((root / "logs").is_dir())
                self.assertTrue((root / "data" / "audience_themes").is_dir())
                self.assertTrue((root / "songs" / "songs.json").is_file())
                self.assertTrue((root / "slides_decks.json").is_file())
                self.assertTrue((root / "config" / "settings.json").is_file())

                (root / "songs" / "songs.json").write_text(
                    '{"songs": ["user"]}', encoding="utf-8")
                paths.prepare_user_data()
                self.assertIn(
                    "user",
                    (root / "songs" / "songs.json").read_text(encoding="utf-8"))

    def test_song_slide_and_cache_paths_follow_frozen_resolver(self):
        import importlib

        import audience_themes
        import paths
        import songs_data
        import slides_data

        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary).resolve()
            bundle = base / "bundle"
            appdata = base / "appdata"
            with mock.patch.object(paths.sys, "frozen", True, create=True), \
                    mock.patch.object(paths.sys, "_MEIPASS", str(bundle),
                                      create=True), \
                    mock.patch.dict(os.environ, {"APPDATA": str(appdata)}):
                try:
                    importlib.reload(songs_data)
                    importlib.reload(slides_data)
                    user_root = appdata / "LP_Ghana_AI_Studio"
                    self.assertEqual(songs_data.SONGS_FILE,
                                     user_root / "songs" / "songs.json")
                    self.assertEqual(slides_data.SLIDES_FILE,
                                     user_root / "slides_decks.json")
                    cache = audience_themes.cache_dir()
                    self.assertEqual(cache,
                                     user_root / "data" / "audience_themes")
                    self.assertTrue(cache.is_dir())
                finally:
                    importlib.reload(songs_data)
                    importlib.reload(slides_data)

    def test_crash_log_writes_into_frozen_user_logs(self):
        import paths
        import studio_diagnostics

        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary).resolve()
            bundle = base / "bundle"
            appdata = base / "appdata"
            with mock.patch.object(paths.sys, "frozen", True, create=True), \
                    mock.patch.object(paths.sys, "_MEIPASS", str(bundle),
                                      create=True), \
                    mock.patch.dict(os.environ, {"APPDATA": str(appdata)}):
                target = paths.log_path("packaging_test.log")
                with mock.patch.object(studio_diagnostics, "_LOG_PATH", target):
                    studio_diagnostics.write_crash_event("TEST", "packaging")
                self.assertTrue(target.is_file())
                self.assertIn("packaging", target.read_text(encoding="utf-8"))

    def test_spec_and_installer_declare_onedir_and_shortcuts(self):
        root = self._root()
        spec = (root / "LP_Ghana_AI_Studio.spec").read_text(encoding="utf-8")
        installer = (root / "installer.iss").read_text(encoding="utf-8")

        self.assertIn("COLLECT(", spec)
        self.assertIn("console=DEBUG_CONSOLE", spec)
        self.assertIn("assets/app.ico", spec)
        for token in ("faster_whisper", "ctranslate2", "openpyxl",
                      "sounddevice", "PyQt6", "cyndilib"):
            self.assertIn(token, spec)
        self.assertIn('name="LP_Ghana_AI_Studio"', spec)

        self.assertIn(r"dist\LP_Ghana_AI_Studio\*", installer)
        self.assertIn(r"{autopf}\LP Ghana AI Studio", installer)
        self.assertIn("Compression=lzma2/fast", installer)
        self.assertIn("{uninstallexe}", installer)
        self.assertIn("{autodesktop}", installer)
        self.assertIn("{autoprograms}", installer)


if __name__ == "__main__":
    unittest.main(verbosity=2)
