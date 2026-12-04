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
Local, offline speech-to-text via ``faster-whisper``.

The dependency is imported lazily and the model is downloaded on first use, so
the rest of LP Ghana still starts instantly and works without internet.

Multilingual checkpoints are used without forcing the language. Twi (Akan)
is not a natively supported Whisper language: neither a larger checkpoint nor
a non-English language guess establishes Twi accuracy. The reference parser
can recognise Twi book names only if the transcript preserves them. Actual
English/Twi accuracy and live latency must be measured on representative audio.
"""
import logging

from . import BaseSTT, SAMPLE_RATE

log = logging.getLogger(__name__)


class WhisperEngine(BaseSTT):
    name = 'whisper'

    # All listed sizes are multilingual; only '.en' variants are English-only.
    # large-v3 is the accuracy-oriented default, not a claim of Twi support.
    MULTILINGUAL_SIZES = ('tiny', 'base', 'small', 'medium', 'large-v2', 'large-v3')

    def __init__(self, model_size='large-v3', device=None, language=None, **kwargs):
        """
        :param model_size: tiny|base|small|medium|large-v2|large-v3
            (multilingual; smaller = faster, less accurate).
        :param device: 'cpu' or 'cuda' (auto-detected if None).
        :param language: force a language code (None = auto-detect, recommended
            for bilingual English/Akan listening).
        """
        self.model_size = model_size or 'large-v3'
        self.device = device
        self.language = language
        self._model = None

    def warm_up(self):
        """Load (and if needed download) the Whisper model."""
        if self._model is not None:
            return True
        try:
            from faster_whisper import WhisperModel
        except ImportError:
            log.error('faster-whisper is not installed. Run: pip install faster-whisper')
            return False
        compute = self.device or 'cpu'
        try:
            self._model = WhisperModel(self.model_size, device=compute)
            log.info('Loaded Whisper model "%s" on %s', self.model_size, compute)
            return True
        except Exception as exc:  # download failure, disk, etc.
            log.exception('Failed to load Whisper model: %s', exc)
            return False

    def transcribe_with_info(self, audio):
        """
        Transcribe a 16 kHz mono float32 numpy array and report the detected language.

        :param audio: numpy array of samples.
        :return: tuple ``(transcript, language_code)``. ``language_code`` is the
            Whisper-detected code (e.g. ``'en'``) or ``None`` on failure.
        """
        if self._model is None and not self.warm_up():
            return ('', None)
        try:
            segments, info = self._model.transcribe(
                audio, language=self.language, beam_size=5, vad_filter=True)
            text = ' '.join(seg.text for seg in segments).strip()
            lang = getattr(info, 'language', None)
            return (text, lang)
        except Exception as exc:
            log.exception('Whisper transcription error: %s', exc)
            return ('', None)

    def transcribe(self, audio):
        """
        Transcribe a 16 kHz mono float32 numpy array.

        :param audio: numpy array of samples.
        :return: transcript string.
        """
        return self.transcribe_with_info(audio)[0]

    def shutdown(self):
        self._model = None
