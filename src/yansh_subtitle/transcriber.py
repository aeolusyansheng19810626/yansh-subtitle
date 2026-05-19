from __future__ import annotations

import logging
import shutil
import subprocess
from datetime import timedelta
from pathlib import Path

from . import srt_utils
from .errors import DependencyMissing, WhisperNotInstalled
from .srt_utils import SrtEntry

log = logging.getLogger(__name__)


def _check_ffmpeg() -> None:
    if not shutil.which("ffmpeg"):
        raise DependencyMissing(
            "ffmpeg not found. Install: winget install Gyan.FFmpeg, then restart shell."
        )


def _extract_audio(video: Path, wav: Path) -> Path:
    _check_ffmpeg()
    wav.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg", "-y",
        "-i", str(video),
        "-ar", "16000", "-ac", "1",
        "-vn", "-c:a", "pcm_s16le",
        str(wav),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        tail = (proc.stderr or "").splitlines()[-15:]
        raise DependencyMissing("ffmpeg audio extraction failed:\n" + "\n".join(tail))
    return wav


def transcribe(
    video_path: Path,
    out_srt: Path,
    workdir: Path,
    model_name: str = "medium.en",
) -> Path:
    try:
        import whisper  # type: ignore
    except ImportError as e:
        raise WhisperNotInstalled(
            'Whisper not installed. Run: pip install "yansh-subtitle[whisper]"'
        ) from e

    workdir = Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    wav = workdir / "audio.wav"
    _extract_audio(Path(video_path), wav)

    log.info("loading Whisper model %s (first run downloads ~1.5GB)...", model_name)
    model = whisper.load_model(model_name)
    log.info("transcribing on CPU (this can take 10-15min for 1hr video)...")
    result = model.transcribe(str(wav), language="en", verbose=False)

    entries: list[SrtEntry] = []
    for i, seg in enumerate(result.get("segments", []), start=1):
        entries.append(
            SrtEntry(
                index=i,
                start=timedelta(seconds=float(seg["start"])),
                end=timedelta(seconds=float(seg["end"])),
                text=str(seg["text"]).strip(),
            )
        )

    srt_utils.dump(entries, out_srt)
    return out_srt
