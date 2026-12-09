"""Locate system FFmpeg, falling back to the optional imageio-ffmpeg binary."""

import shutil
from typing import Optional


def get_ffmpeg_executable() -> Optional[str]:
    executable = shutil.which("ffmpeg")
    if executable:
        return executable
    try:
        import imageio_ffmpeg
    except ImportError:
        return None
    return imageio_ffmpeg.get_ffmpeg_exe()


def require_ffmpeg_executable() -> str:
    executable = get_ffmpeg_executable()
    if executable is None:
        raise FileNotFoundError(
            "FFmpeg is unavailable; provide ffmpeg on PATH or install requirements-ffmpeg.txt."
        )
    return executable
