from __future__ import annotations

import json
import logging
import shutil
import subprocess
from collections import Counter
from pathlib import Path
from typing import Optional

from .errors import BurnError, DependencyMissing
from .srt_utils import parse

log = logging.getLogger(__name__)

# pitch threshold (Hz): below=male, above=female
GENDER_THRESHOLD = 165.0
F0_MIN = 65.0
F0_MAX = 400.0
ANALYZE_SR = 22050

# global-median rules: tight single-speaker detection avoids per-entry noise
GLOBAL_MALE_CEILING = 160.0
GLOBAL_FEMALE_FLOOR = 195.0

# Edge TTS voice pools (zh-CN). First in each list is the default for that gender.
MALE_VOICES = [
    "zh-CN-YunxiNeural",       # young man (default male)
    "zh-CN-YunjianNeural",     # deeper, sportscaster
    "zh-CN-YunyangNeural",     # news anchor
    "zh-CN-YunfengNeural",     # adult male
]
FEMALE_VOICES = [
    "zh-CN-XiaoxiaoNeural",    # default female
    "zh-CN-XiaoyiNeural",      # gentle
    "zh-CN-XiaomengNeural",    # sweet
]
DEFAULT_VOICE = FEMALE_VOICES[0]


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


def _kmeans_1d(values, k: int, max_iter: int = 100):
    """1D k-means; returns (labels, centers). values: numpy array."""
    import numpy as np

    values = np.asarray(values, dtype=float)
    if len(values) <= k:
        labels = np.arange(len(values))
        return labels, values.copy()

    # init: quantile-based spread for stable convergence
    quantiles = np.linspace(0, 1, k + 2)[1:-1]
    centers = np.array([np.quantile(values, q) for q in quantiles])

    for _ in range(max_iter):
        dists = np.abs(values[:, None] - centers[None, :])
        labels = np.argmin(dists, axis=1)
        new_centers = np.array([
            float(values[labels == i].mean()) if (labels == i).any() else float(centers[i])
            for i in range(k)
        ])
        if np.allclose(new_centers, centers):
            break
        centers = new_centers
    return labels, centers


def _assign_cluster_voices(centers) -> list[str]:
    """For each cluster (in original order), pick a voice based on center F0.
    Lower-F0 clusters get male voices (in increasing F0); higher get female.
    Distinct voice within each gender group."""
    import numpy as np

    centers = np.asarray(centers, dtype=float)
    # split clusters by gender and sort within gender by F0
    male_clusters = [(i, c) for i, c in enumerate(centers) if c < GENDER_THRESHOLD]
    female_clusters = [(i, c) for i, c in enumerate(centers) if c >= GENDER_THRESHOLD]
    male_clusters.sort(key=lambda x: x[1])    # lowest pitch first
    female_clusters.sort(key=lambda x: x[1])  # also low-to-high

    voices = [DEFAULT_VOICE] * len(centers)
    for j, (i, _) in enumerate(male_clusters):
        voices[i] = MALE_VOICES[j % len(MALE_VOICES)]
    for j, (i, _) in enumerate(female_clusters):
        voices[i] = FEMALE_VOICES[j % len(FEMALE_VOICES)]
    return voices


def detect_voices_from_audio(
    media_path: Path,
    zh_srt: Path,
    workdir: Path,
    num_speakers: int = 1,
    default_voice: str = DEFAULT_VOICE,
    cache_file: Optional[Path] = None,
    force_gender: Optional[str] = None,
) -> dict[int, str]:
    """Return {entry_index: voice_name}.

    num_speakers=1: gender detection via global F0 + per-entry threshold; one voice per gender.
    num_speakers>=2: F0 k-means clustering; distinct voice per cluster.
    force_gender: skip detection, all entries use that gender's default voice.
    """
    librosa, np = _import_librosa()

    workdir = Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)

    entries = parse(zh_srt)
    if not entries:
        raise BurnError(f"empty SRT: {zh_srt}")

    if force_gender in {"male", "female"}:
        log.info("force-gender=%s: assigning all entries", force_gender)
        v = MALE_VOICES[0] if force_gender == "male" else FEMALE_VOICES[0]
        voice_map = {e.index: v for e in entries}
        if cache_file:
            Path(cache_file).write_text(
                json.dumps({str(k): v for k, v in voice_map.items()}, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        return voice_map

    if cache_file and Path(cache_file).exists():
        cached = json.loads(Path(cache_file).read_text(encoding="utf-8"))
        if len(cached) == len(entries):
            log.info("voice map cache hit (%d entries)", len(cached))
            return {int(k): v for k, v in cached.items()}

    wav = _extract_audio_wav(Path(media_path), workdir / "analyze.wav")
    log.info("loading audio for pitch analysis...")
    y, sr = librosa.load(str(wav), sr=ANALYZE_SR, mono=True)
    log.info("running pyin on %.1fs audio (this is the F0 step)...", len(y) / sr)
    f0, voiced_flag, _ = librosa.pyin(y, fmin=F0_MIN, fmax=F0_MAX, sr=sr)
    times = librosa.times_like(f0, sr=sr)

    # per-entry median F0
    per_entry_f0: dict[int, Optional[float]] = {}
    for e in entries:
        s = e.start.total_seconds()
        t = e.end.total_seconds()
        mask = (times >= s) & (times < t)
        chunk_f0 = f0[mask]
        chunk_v = voiced_flag[mask] if voiced_flag is not None else np.ones_like(chunk_f0, dtype=bool)
        valid = chunk_f0[chunk_v & ~np.isnan(chunk_f0)]
        per_entry_f0[e.index] = float(np.median(valid)) if len(valid) >= 3 else None

    # global stats
    all_voiced = (
        f0[voiced_flag & ~np.isnan(f0)] if voiced_flag is not None else f0[~np.isnan(f0)]
    )
    global_median = float(np.median(all_voiced)) if len(all_voiced) > 0 else 0.0
    log.info("global F0 median=%.1fHz (%d voiced frames)", global_median, len(all_voiced))

    voice_map: dict[int, str] = {}

    valid_indices = [i for i, f in per_entry_f0.items() if f is not None]
    valid_f0s = [per_entry_f0[i] for i in valid_indices]

    if num_speakers >= 2 and len(valid_f0s) >= num_speakers * 2:
        labels, centers = _kmeans_1d(valid_f0s, num_speakers)
        voices_per_cluster = _assign_cluster_voices(centers)
        log.info(
            "%d clusters: %s",
            num_speakers,
            ", ".join(
                f"{voices_per_cluster[i].split('-')[-1].replace('Neural','')}@{centers[i]:.0f}Hz×{int(np.sum(labels == i))}"
                for i in range(num_speakers)
            ),
        )
        for i, e_idx in enumerate(valid_indices):
            voice_map[e_idx] = voices_per_cluster[int(labels[i])]
    else:
        # single-speaker logic
        forced: Optional[str] = None
        if global_median and global_median < GLOBAL_MALE_CEILING:
            forced = "male"
        elif global_median and global_median > GLOBAL_FEMALE_FLOOR:
            forced = "female"
        if forced:
            log.info(
                "global median in single-%s range (<%.0f or >%.0f)",
                forced, GLOBAL_MALE_CEILING, GLOBAL_FEMALE_FLOOR,
            )
            v = MALE_VOICES[0] if forced == "male" else FEMALE_VOICES[0]
            for e_idx in valid_indices:
                voice_map[e_idx] = v
        else:
            for e_idx, f in per_entry_f0.items():
                if f is None:
                    continue
                v = MALE_VOICES[0] if f < GENDER_THRESHOLD else FEMALE_VOICES[0]
                voice_map[e_idx] = v

    # entries with no voiced frames: use most common assigned voice
    if voice_map:
        most_common = Counter(voice_map.values()).most_common(1)[0][0]
    else:
        most_common = default_voice
    for e in entries:
        voice_map.setdefault(e.index, most_common)

    if cache_file:
        Path(cache_file).write_text(
            json.dumps({str(k): v for k, v in voice_map.items()}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    distribution = Counter(voice_map.values())
    log.info("voice distribution: %s", dict(distribution))
    return voice_map
