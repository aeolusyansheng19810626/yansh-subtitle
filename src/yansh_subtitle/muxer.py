from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Optional

from .errors import BurnError, DependencyMissing


def _check_ffmpeg():
    if not shutil.which("ffmpeg"):
        raise DependencyMissing(
            "ffmpeg not found. Install: winget install Gyan.FFmpeg, then restart shell."
        )


def _escape_for_subtitles_filter(p: Path) -> str:
    """Windows ffmpeg subtitles filter needs forward slashes + escaped drive colon."""
    s = str(Path(p).resolve()).replace("\\", "/")
    s = s.replace(":", r"\:", 1)
    s = s.replace("'", r"\'")
    return s


def replace_audio(
    video_in: Path,
    audio_in: Path,
    video_out: Path,
    srt: Optional[Path] = None,
    font: str = "Microsoft YaHei",
    font_size: int = 22,
    crf: int = 20,
    preset: str = "medium",
) -> Path:
    """Replace original audio with given audio. If srt given, also burn subtitles
    (re-encodes video). Otherwise video stream is copied (fast)."""
    _check_ffmpeg()
    video_in, audio_in, video_out = Path(video_in), Path(audio_in), Path(video_out)
    if not video_in.exists():
        raise BurnError(f"video not found: {video_in}")
    if not audio_in.exists():
        raise BurnError(f"audio not found: {audio_in}")
    if srt is not None and not Path(srt).exists():
        raise BurnError(f"srt not found: {srt}")
    if str(video_in).startswith("\\\\"):
        raise BurnError("UNC paths not supported by ffmpeg subtitles filter; copy to local drive.")
    video_out.parent.mkdir(parents=True, exist_ok=True)

    cmd = [
        "ffmpeg", "-y", "-loglevel", "error",
        "-i", str(video_in),
        "-i", str(audio_in),
        "-map", "0:v:0", "-map", "1:a:0",
    ]
    if srt is not None:
        filter_arg = (
            f"subtitles='{_escape_for_subtitles_filter(Path(srt))}'"
            f":charenc=UTF-8"
            f":force_style='FontName={font},FontSize={font_size},"
            f"PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,"
            f"BorderStyle=1,Outline=2,Shadow=0,MarginV=30'"
        )
        cmd += [
            "-vf", filter_arg,
            "-c:v", "libx264", "-crf", str(crf), "-preset", preset,
        ]
    else:
        cmd += ["-c:v", "copy"]

    cmd += [
        "-c:a", "aac", "-b:a", "128k",
        "-shortest",
        str(video_out),
    ]

    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        tail = (proc.stderr or "").splitlines()[-15:]
        raise BurnError("ffmpeg mux failed:\n" + "\n".join(tail))
    return video_out
