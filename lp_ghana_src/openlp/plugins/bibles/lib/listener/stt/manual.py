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
Manual STT engine: no microphone or model. Transcripts are supplied by the UI
(a "simulate speech" box) so the detection + projection pipeline can be
exercised without audio hardware.
"""
from . import BaseSTT


class ManualEngine(BaseSTT):
    name = 'manual'

    def transcribe(self, audio):
        # Manual mode does not transcribe audio; text is pushed directly.
        return ''
