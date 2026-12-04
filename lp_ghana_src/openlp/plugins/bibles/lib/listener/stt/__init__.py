##########################################################################
# LP Ghana - Open Source Lyrics Projection                                 #
# ---------------------------------------------------------------------- #
# Copyright (c) 2025 LP Ghana Developers                                   #
#                                                                        #
# This program is free software: you can redistribute it and/or modify   #
# it under the terms of the GNU General Public License as published by   #
# the Free Software Foundation, either version 3 of the License, or      #
# (at your option) any later version.                                    #
#                                                                        #
# This program is distributed in the hope that it will be useful,        #
# but WITHOUT ANY WARRANTY; without even the implied warranty of         #
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the          #
# GNU General Public License for more details.                           #
#                                                                        #
# You should have received a copy of the GNU General Public License      #
# along with this program.  If not, see <https://www.gnu.org/licenses/>. #
##########################################################################
"""
Speech-to-text engine abstraction for the live listener.

Two engines plus an optional model adapter are provided:

* ``whisper`` - local, offline transcription via ``faster-whisper`` (no API key,
  works without internet). The model is downloaded on first use.
* ``manual`` - no microphone / model required; transcripts are injected from the
  UI (a "simulate speech" box) so the rest of the pipeline can be tested.
* ``twi_asr`` - optional ASR adapter; requires a separately configured,
  validated Twi model plus transformers/torch. No model is bundled.
"""
import logging

log = logging.getLogger(__name__)

# Audio format expected by the engines: 16 kHz, mono, float32.
SAMPLE_RATE = 16000


class BaseSTT:
    """Base class for STT engines."""

    name = 'base'

    def transcribe(self, audio):
        """
        Transcribe a single audio chunk (numpy float32 array @ 16 kHz, mono).

        :param audio: numpy array of samples.
        :return: transcript string ('' if nothing useful).
        """
        raise NotImplementedError

    def transcribe_with_info(self, audio):
        """Compatibility wrapper for engines without language metadata."""
        return self.transcribe(audio), None

    def warm_up(self):
        """Optional pre-load (download model, allocate buffers)."""
        return True

    def shutdown(self):
        """Release any resources."""


def create_stt(engine='whisper', **options):
    """
    Factory: build an STT engine by name.

    :param engine: 'whisper' | 'manual' | 'twi_asr'.
    :param options: passed through to the engine constructor.
    :return: a BaseSTT instance.
    """
    engine = (engine or 'whisper').lower()
    if engine == 'manual':
        from .manual import ManualEngine
        return ManualEngine(**options)
    if engine == 'twi_asr':
        from .twi_asr import TwiASREngine
        return TwiASREngine(model_id=options.get('model_id'), device=options.get('device'))
    if engine == 'whisper':
        from .whisper_engine import WhisperEngine
        return WhisperEngine(**options)
    log.warning('Unknown STT engine %r, falling back to whisper', engine)
    from .whisper_engine import WhisperEngine
    return WhisperEngine(**options)
