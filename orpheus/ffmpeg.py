"""Locate the FFmpeg executable used for audio playback.

Priority: $FFMPEG_PATH -> bundled ./bin/ffmpeg -> ffmpeg on $PATH.
The bundled binary is a static Linux build, so no system FFmpeg is needed.
"""

from __future__ import annotations

import os
import shutil
import stat
from pathlib import Path

from .config import FFMPEG_PATH

BUNDLED_FFMPEG = Path(__file__).resolve().parent.parent / "bin" / "ffmpeg"


def find_ffmpeg() -> str:
    if FFMPEG_PATH:
        return FFMPEG_PATH
    if BUNDLED_FFMPEG.is_file():
        # Git/zip uploads sometimes drop the executable bit; restore it.
        if not os.access(BUNDLED_FFMPEG, os.X_OK):
            try:
                BUNDLED_FFMPEG.chmod(
                    BUNDLED_FFMPEG.stat().st_mode
                    | stat.S_IXUSR
                    | stat.S_IXGRP
                    | stat.S_IXOTH
                )
            except OSError:
                pass
        return str(BUNDLED_FFMPEG)
    return shutil.which("ffmpeg") or "ffmpeg"


FFMPEG_EXECUTABLE = find_ffmpeg()
FFMPEG_BEFORE = "-reconnect 1 -reconnect_streamed 1 -reconnect_delay_max 5"
FFMPEG_OPTIONS = "-vn"
