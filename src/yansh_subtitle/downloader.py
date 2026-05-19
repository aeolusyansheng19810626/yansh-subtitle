from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from .errors import DependencyMissing, InputError

_INVALID_FS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def is_url(s: str) -> bool:
    return s.startswith("http://") or s.startswith("https://")


def sanitize_filename(name: str, max_len: int = 100) -> str:
    name = _INVALID_FS.sub("_", name).strip().rstrip(".")
    return (name or "video")[:max_len]


@dataclass
class DownloadResult:
    video_path: Path
    en_srt_path: Optional[Path]
    title: str


def _import_ytdlp():
    try:
        import yt_dlp  # type: ignore

        return yt_dlp
    except ImportError as e:
        raise DependencyMissing(
            "yt-dlp not installed. Run: pip install yt-dlp"
        ) from e


def download(
    url: str,
    workdir: Path,
    lang: str = "en",
    verbose: bool = False,
    audio_only: bool = False,
) -> DownloadResult:
    if not is_url(url):
        raise InputError(f"not a URL: {url}")
    yt_dlp = _import_ytdlp()
    workdir = Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)

    outtmpl = str(workdir / "%(title).100B.%(ext)s")
    if audio_only:
        fmt = "bestaudio[ext=m4a]/bestaudio"
        merge_fmt = None
    else:
        fmt = "bv*[ext=mp4]+ba[ext=m4a]/b[ext=mp4]/b"
        merge_fmt = "mp4"

    opts = {
        "outtmpl": outtmpl,
        "format": fmt,
        "writesubtitles": True,
        "writeautomaticsub": True,
        "subtitleslangs": [lang, f"{lang}.*", f"{lang}-*"],
        "subtitlesformat": "srt/best",
        "postprocessors": [
            {"key": "FFmpegSubtitlesConvertor", "format": "srt"},
        ],
        "quiet": not verbose,
        "no_warnings": not verbose,
        "noprogress": not verbose,
    }
    if merge_fmt:
        opts["merge_output_format"] = merge_fmt

    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=True)
        if info is None:
            raise InputError(f"yt-dlp returned no info for {url}")
        title = info.get("title") or "video"

        media_path: Optional[Path] = None
        for rd in info.get("requested_downloads", []) or []:
            fp = rd.get("filepath")
            if fp and (fp.endswith(".mp4") or fp.endswith(".m4a") or fp.endswith(".webm") or fp.endswith(".mp3")):
                media_path = Path(fp)
                break
        if media_path is None:
            base = sanitize_filename(title)[:100]
            ext = "m4a" if audio_only else "mp4"
            media_path = workdir / f"{base}.{ext}"

    en_srt: Optional[Path] = None
    if media_path is not None:
        stem = media_path.stem
        for cand in workdir.glob(f"{stem}*.srt"):
            n = cand.name.lower()
            if f".{lang}." in n or n.endswith(f".{lang}.srt"):
                en_srt = cand
                break
        if en_srt is None:
            for cand in workdir.glob(f"{stem}*.srt"):
                en_srt = cand
                break

    return DownloadResult(video_path=media_path, en_srt_path=en_srt, title=title)
