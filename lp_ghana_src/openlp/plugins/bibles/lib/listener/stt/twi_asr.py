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
Optional Akan/Twi-specific ASR via a HuggingFace ``automatic-speech-recognition``
model.

This is an optional adapter, not a bundled or validated Twi model. A configured
model must actually support Twi, accept 16 kHz audio, and be licensed for the
intended use. Its accuracy must be tested before live projection. The model id
comes from ``bibles/listener twi model``; without configuration and dependencies,
startup fails visibly rather than silently switching to a different model.

This module is import-safe: it never imports ``transformers`` at module load time, so
LP Ghana starts and runs with only ``faster-whisper`` installed.
"""
import logging

from . import BaseSTT, SAMPLE_RATE

log = logging.getLogger(__name__)


class TwiASREngine(BaseSTT):
    name = 'twi_asr'

    def __init__(self, model_id=None, device=None, **kwargs):
        self.model_id = (model_id or '').strip()
        self.device = device
        self._pipe = None

    def is_available(self):
        """True only if a model id is set AND transformers is importable."""
        if not self.model_id:
            return False
        try:
            import transformers  # noqa: F401
            return True
        except ImportError:
            return False

    def warm_up(self):
        """Load (and if needed download) the HuggingFace ASR model."""
        if self._pipe is not None:
            return True
        if not self.model_id:
            log.error('Twi ASR: no model id configured (set "bibles/listener twi model").')
            return False
        try:
            from transformers import pipeline
        except ImportError:
            log.error('transformers is not installed. Run: pip install transformers torch')
            return False
        try:
            self._pipe = pipeline(
                'automatic-speech-recognition',
                model=self.model_id,
                device=self.device if self.device is not None else -1)
            log.info('Loaded Twi ASR model "%s"', self.model_id)
            return True
        except Exception as exc:
            log.exception('Failed to load Twi ASR model "%s": %s', self.model_id, exc)
            return False

    def _run(self, audio):
        import numpy as np
        out = self._pipe({'array': np.asarray(audio, dtype='float32'),
                          'sampling_rate': SAMPLE_RATE})
        if isinstance(out, dict):
            return out.get('text', '')
        if isinstance(out, list) and out:
            return out[0].get('text', '')
        return str(out)

    def transcribe(self, audio):
        """
        Transcribe a 16 kHz mono float32 numpy array.

        :param audio: numpy array of samples.
        :return: transcript string.
        """
        if self._pipe is None and not self.warm_up():
            return ''
        try:
            return self._run(audio).strip()
        except Exception as exc:
            log.exception('Twi ASR transcription error: %s', exc)
            return ''

    def transcribe_with_info(self, audio):
        """
        Transcribe and report the detected language.

        This is a Twi/Akan engine, so any successful transcription is Twi -> we report
        ``'ak'`` so the listener routes the verse to the Akan Bible.

        :return: tuple ``(transcript, language_code)``.
        """
        text = self.transcribe(audio)
        # Even on failure we flag 'ak': this engine only ever handles Akan speech,
        # and an empty transcript simply yields no reference to project.
        return (text, 'ak')

    def shutdown(self):
        self._pipe = None
