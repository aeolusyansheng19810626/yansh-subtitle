from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from .errors import BurnError, DependencyMissing


def check_ffmpeg() -> str:
    p = shutil.which("ffmpeg")
    if not p:
        raise DependencyMissing(
            "ffmpeg not found in PATH. Install with: winget install Gyan.FFmpeg, then restart shell."
        )
    return p


def _escape_for_subtitles_filter(p: Path) -> str:
    """ffmpeg subtitles filter on Windows needs forward slashes and escaped drive colon.
    C:\\Users\\X\\foo.srt  -> C\\:/Users/X/foo.srt
    """
    s = str(Path(p).resolve()).replace("\\", "/")
    s = s.replace(":", r"\:", 1)
    s = s.replace("'", r"\'")
    return s


def _build_filter(srt: Path, font: str, size: int) -> str:
    return (
        f"subtitles='{_escape_for_subtitles_filter(srt)}'"
        f":charenc=UTF-8"
        f":force_style='FontName={font},FontSize={size},"
        f"PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,"
        f"BorderStyle=1,Outline=2,Shadow=0,MarginV=30'"
    )


def burn(
    video_in: Path,
    srt: Path,
    video_out: Path,
    font: str = "Microsoft YaHei",
    font_size: int = 22,
    crf: int = 20,
    preset: str = "medium",
) -> Path:
    check_ffmpeg()
    video_in = Path(video_in)
    srt = Path(srt)
    video_out = Path(video_out)

    if str(video_in).startswith("\\\\") or str(srt).startswith("\\\\"):
        raise BurnError("UNC paths not supported by ffmpeg subtitles filter; copy to local drive.")
    if not video_in.exists():
        raise BurnError(f"video not found: {video_in}")
    if not srt.exists():
        raise BurnError(f"srt not found: {srt}")
    video_out.parent.mkdir(parents=True, exist_ok=True)

    cmd = [
        "ffmpeg", "-y",
        "-i", str(video_in),
        "-vf", _build_filter(srt, font, font_size),
        "-c:v", "libx264", "-crf", str(crf), "-preset", preset,
        "-c:a", "copy",
        str(video_out),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        tail = (proc.stderr or "").splitlines()[-25:]
        raise BurnError(
            "ffmpeg burn failed:\n"
            + "\n".join(tail)
            + "\nHint: try --font 'SimHei' or 'Microsoft YaHei' if font is missing."
        )
    return video_out
