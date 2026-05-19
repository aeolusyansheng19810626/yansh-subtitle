from __future__ import annotations

import json
import logging
import shutil
import subprocess
from pathlib import Path
from typing import Optional

from .errors import BurnError, DependencyMissing
from .srt_utils import parse

log = logging.getLogger(__name__)

# pitch threshold (Hz): below=male, above=female
F0_THRESHOLD = 165.0
F0_MIN = 65.0
F0_MAX = 400.0
ANALYZE_SR = 22050  # downsample for speed; pitch detection doesn't need full bandwidth

# global-median rules: tight single-speaker detection avoids per-entry pitch-spike noise
GLOBAL_MALE_CEILING = 160.0    # if global median F0 < this, treat all as male
GLOBAL_FEMALE_FLOOR = 195.0    # if global median F0 > this, treat all as female


def _check_ffmpeg():
    if not shutil.which("ffmpeg"):
        raise DependencyMissing(
            "ffmpeg not found. Install: winget install Gyan.FFmpeg, then restart shell."
        )


def _import_librosa():
    try:
        import librosa  # type: ignore
        import numpy as np  # type: ignore

        return librosa, np
    except ImportError as e:
        raise DependencyMissing("librosa not installed. Run: pip install librosa") from e


def _extract_audio_wav(media_in: Path, wav_out: Path, sr: int = ANALYZE_SR) -> Path:
    """Extract / decode media to mono PCM wav for librosa to load."""
    _check_ffmpeg()
    wav_out.parent.mkdir(parents=True, exist_ok=True)
    if wav_out.exists() and wav_out.stat().st_size > 0:
        return wav_out
    cmd = [
        "ffmpeg", "-y", "-loglevel", "error",
        "-i", str(media_in),
        "-vn",
        "-ar", str(sr), "-ac", "1",
        "-c:a", "pcm_s16le",
        str(wav_out),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        raise BurnError("ffmpeg audio extract failed:\n" + (proc.stderr or "")[:400])
    return wav_out


def detect_speakers_from_audio(
    media_path: Path,
    zh_srt: Path,
    workdir: Path,
    cache_file: Optional[Path] = None,
    threshold: float = F0_THRESHOLD,
    force_gender: Optional[str] = None,
) -> dict[int, str]:
    """Per-entry F0 (pitch) classification.
    If force_gender is 'male'/'female', all entries get that voice (no F0 needed).
    Otherwise: compute global median; if it falls clearly into one gender's range,
    classify all as that gender (avoids pitch-spike noise on single-speaker videos).
    """
    librosa, np = _import_librosa()

    workdir = Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)

    entries = parse(zh_srt)
    if not entries:
        raise BurnError(f"empty SRT: {zh_srt}")

    if force_gender in {"male", "female"}:
        log.info("force-gender=%s: assigning all entries", force_gender)
        speakers = {e.index: force_gender for e in entries}
        if cache_file:
            Path(cache_file).write_text(
                json.dumps({str(k): v for k, v in speakers.items()}, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        return speakers

    if cache_file and Path(cache_file).exists():
        cached = json.loads(Path(cache_file).read_text(encoding="utf-8"))
        if len(cached) == len(entries):
            log.info("speaker map cache hit (%d entries)", len(cached))
            return {int(k): v for k, v in cached.items()}

    wav = _extract_audio_wav(Path(media_path), workdir / "analyze.wav")
    log.info("loading audio for pitch analysis...")
    y, sr = librosa.load(str(wav), sr=ANALYZE_SR, mono=True)
    log.info("running pyin on %.1fs audio (this is the F0 step)...", len(y) / sr)
    f0, voiced_flag, _ = librosa.pyin(y, fmin=F0_MIN, fmax=F0_MAX, sr=sr)
    times = librosa.times_like(f0, sr=sr)

    # global stats: median F0 across all voiced frames in the whole audio
    if voiced_flag is None:
        all_voiced = f0[~np.isnan(f0)]
    else:
        all_voiced = f0[voiced_flag & ~np.isnan(f0)]
    global_median = float(np.median(all_voiced)) if len(all_voiced) > 0 else 0.0
    global_p25 = float(np.percentile(all_voiced, 25)) if len(all_voiced) > 0 else 0.0
    global_p75 = float(np.percentile(all_voiced, 75)) if len(all_voiced) > 0 else 0.0
    log.info(
        "global F0: median=%.1fHz p25=%.1f p75=%.1f", global_median, global_p25, global_p75,
    )

    forced: Optional[str] = None
    if global_median and global_median < GLOBAL_MALE_CEILING:
        forced = "male"
    elif global_median and global_median > GLOBAL_FEMALE_FLOOR:
        forced = "female"
    if forced:
        log.info(
            "global median in single-%s range (<%.0f or >%.0f) -> all entries %s",
            forced, GLOBAL_MALE_CEILING, GLOBAL_FEMALE_FLOOR, forced,
        )

    speakers: dict[int, str] = {}
    for e in entries:
        s = e.start.total_seconds()
        t = e.end.total_seconds()
        mask = (times >= s) & (times < t)
        chunk_f0 = f0[mask]
        chunk_v = voiced_flag[mask] if voiced_flag is not None else np.ones_like(chunk_f0, dtype=bool)
        valid = chunk_f0[chunk_v & ~np.isnan(chunk_f0)]
        if len(valid) < 3:
            speakers[e.index] = "unknown"
            continue
        if forced:
            speakers[e.index] = forced
        else:
            median = float(np.median(valid))
            speakers[e.index] = "male" if median < threshold else "female"

    if cache_file:
        Path(cache_file).write_text(
            json.dumps({str(k): v for k, v in speakers.items()}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    counts = {"male": 0, "female": 0, "unknown": 0}
    for v in speakers.values():
        counts[v] += 1
    log.info(
        "speakers: male=%d female=%d unknown=%d", counts["male"], counts["female"], counts["unknown"]
    )
    return speakers
