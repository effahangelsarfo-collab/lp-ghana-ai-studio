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
Microphone capture for the live listener. ``sounddevice`` is imported lazily so
the rest of LP Ghana is unaffected when it is not installed.
"""
import logging

import numpy as np

log = logging.getLogger(__name__)


class AudioCapture:
    """Capture mono 16 kHz audio from a microphone and forward chunks to a callback."""

    def __init__(self, device=None, sample_rate=16000, callback=None, channels=1, blocksize=8000):
        self.device = device
        self.sample_rate = sample_rate
        self.callback = callback
        self.channels = channels
        self.blocksize = blocksize
        self._stream = None

    def _sd_callback(self, indata, frames, time_info, status):
        if self.callback is not None:
            audio = indata[:, 0] if indata.ndim > 1 else indata
            self.callback(np.ascontiguousarray(audio, dtype='float32'))

    def start(self):
        try:
            import sounddevice as sd
        except ImportError:
            log.error('sounddevice is not installed. Run: pip install sounddevice')
            return False
        try:
            self._stream = sd.InputStream(
                device=self.device or None, samplerate=self.sample_rate,
                channels=self.channels, blocksize=self.blocksize, callback=self._sd_callback)
            self._stream.start()
            log.info('Audio capture started (device=%s)', self.device)
            return True
        except Exception as exc:
            log.exception('Failed to start audio capture: %s', exc)
            return False

    def stop(self):
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
            self._stream = None
