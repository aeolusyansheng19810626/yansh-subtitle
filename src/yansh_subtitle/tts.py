from __future__ import annotations

import asyncio
import json
import logging
import re
import shutil
import subprocess
from datetime import timedelta
from pathlib import Path

from .errors import BurnError, DependencyMissing
from .srt_utils import SrtEntry, parse

_SPEAKABLE_RE = re.compile(r"[一-鿿㐀-䶿a-zA-Z0-9]")


def _is_speakable(text: str) -> bool:
    return bool(_SPEAKABLE_RE.search(text))

log = logging.getLogger(__name__)

DEFAULT_VOICE = "zh-CN-XiaoxiaoNeural"
MAX_SPEED = 1.5  # cap atempo so it stays intelligible
CONCURRENCY = 8


def _check_ffmpeg():
    if not shutil.which("ffmpeg"):
        raise DependencyMissing(
            "ffmpeg not found. Install: winget install Gyan.FFmpeg, then restart shell."
        )
    if not shutil.which("ffprobe"):
        raise DependencyMissing("ffprobe not found (ships with ffmpeg full build).")


def _import_edge_tts():
    try:
        import edge_tts  # type: ignore

        return edge_tts
    except ImportError as e:
        raise DependencyMissing("edge-tts not installed. Run: pip install edge-tts") from e


def _ffprobe_duration(path: Path) -> float:
    cmd = [
        "ffprobe", "-v", "error",
        "-show_entries", "format=duration",
        "-of", "json",
        str(path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        raise BurnError(f"ffprobe failed for {path}: {proc.stderr.strip()[:200]}")
    data = json.loads(proc.stdout)
    return float(data["format"]["duration"])


async def _synth_one(edge_tts, text: str, voice: str, out_path: Path) -> None:
    text = text.replace("\n", " ").strip()
    comm = edge_tts.Communicate(text, voice=voice)
    await comm.save(str(out_path))


def _write_short_silence(out_path: Path, duration: float = 0.3) -> None:
    cmd = [
        "ffmpeg", "-y", "-loglevel", "error",
        "-f", "lavfi",
        "-i", f"anullsrc=channel_layout=mono:sample_rate=24000",
        "-t", f"{max(duration, 0.1):.3f}",
        "-c:a", "libmp3lame", "-b:a", "64k",
        str(out_path),
    ]
    subprocess.run(cmd, capture_output=True, text=True, check=True)


async def _synth_all(
    entries: list[SrtEntry],
    voices: list[str],
    workdir: Path,
) -> list[Path]:
    edge_tts = _import_edge_tts()
    workdir.mkdir(parents=True, exist_ok=True)
    sem = asyncio.Semaphore(CONCURRENCY)

    # filename embeds short voice id so voice changes invalidate cache
    def _vid(v: str) -> str:
        # zh-CN-XiaoxiaoNeural -> Xiaoxiao
        return v.split("-")[-1].replace("Neural", "")[:10]

    paths: list[Path] = [
        workdir / f"clip_{e.index:05d}_{_vid(v)}.mp3" for e, v in zip(entries, voices)
    ]

    done = [0]
    total = len(entries)

    async def _task(entry: SrtEntry, voice: str, out: Path):
        async with sem:
            if out.exists() and out.stat().st_size > 0:
                done[0] += 1
                return
            text = entry.text.replace("\n", " ").strip()
            if not _is_speakable(text):
                # punctuation/empty-only — skip TTS, write short silence
                _write_short_silence(out)
                done[0] += 1
                return
            try:
                await _synth_one(edge_tts, text, voice, out)
            except Exception as e:
                log.warning("TTS retry for entry %d: %s", entry.index, e)
                if out.exists():
                    out.unlink(missing_ok=True)
                try:
                    await _synth_one(edge_tts, text, voice, out)
                except Exception as e2:
                    log.warning("TTS gave up on entry %d, using silence: %s", entry.index, e2)
                    if out.exists():
                        out.unlink(missing_ok=True)
                    _write_short_silence(out)
            done[0] += 1
            if done[0] % 25 == 0 or done[0] == total:
                log.info("  TTS %d/%d", done[0], total)

    await asyncio.gather(
        *[_task(e, v, p) for e, v, p in zip(entries, voices, paths)],
        return_exceptions=False,
    )
    return paths


def _atempo_chain(speed: float) -> str:
    """ffmpeg atempo only accepts 0.5-2.0; chain for larger ratios."""
    parts = []
    s = speed
    while s > 2.0:
        parts.append("atempo=2.0")
        s /= 2.0
    while s < 0.5:
        parts.append("atempo=0.5")
        s /= 0.5
    parts.append(f"atempo={s:.4f}")
    return ",".join(parts)


def _adjust_clip(src: Path, dst: Path, target_dur: float, raw_dur: float) -> float:
    """Speed up clip if longer than target_dur (max MAX_SPEED). Return new duration."""
    if raw_dur <= target_dur or target_dur <= 0:
        # leave as-is
        if src != dst:
            shutil.copy2(src, dst)
        return raw_dur
    speed = min(raw_dur / target_dur, MAX_SPEED)
    chain = _atempo_chain(speed)
    cmd = [
        "ffmpeg", "-y", "-loglevel", "error",
        "-i", str(src),
        "-filter:a", chain,
        "-vn",
        str(dst),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        raise BurnError(f"atempo failed: {proc.stderr.strip()[:300]}")
    return _ffprobe_duration(dst)


def _make_silence(dst: Path, duration: float, sr: int = 24000) -> None:
    cmd = [
        "ffmpeg", "-y", "-loglevel", "error",
        "-f", "lavfi",
        "-i", f"anullsrc=channel_layout=mono:sample_rate={sr}",
        "-t", f"{max(duration, 0.001):.3f}",
        str(dst),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        raise BurnError(f"silence gen failed: {proc.stderr.strip()[:200]}")


def _concat_audio(parts: list[Path], out: Path, list_file: Path) -> None:
    list_file.write_text(
        "".join(f"file '{p.resolve().as_posix()}'\n" for p in parts),
        encoding="utf-8",
    )
    cmd = [
        "ffmpeg", "-y", "-loglevel", "error",
        "-f", "concat", "-safe", "0",
        "-i", str(list_file),
        "-c:a", "libmp3lame", "-b:a", "128k",
        str(out),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        raise BurnError(f"concat failed: {proc.stderr.strip()[:300]}")


def synthesize_track(
    zh_srt: Path,
    out_mp3: Path,
    workdir: Path,
    voice: str = DEFAULT_VOICE,
    voice_map: dict[int, str] | None = None,
    align_to_video: bool = False,
    inter_pause: float = 0.3,
) -> Path:
    """Read translated SRT, synthesize each entry, assemble into one mp3.

    voice_map: optional {entry_index: voice_name}. Falls back to `voice` for missing entries.

    align_to_video=False (default): clips back-to-back with inter_pause silence between,
        no atempo speedup. Best for audio-only listening; sounds natural.
    align_to_video=True: clips placed at SRT timestamps, atempo speedup if too long.
        Use when the audio needs to play in sync with the original video.
    """
    _check_ffmpeg()
    workdir = Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    clips_dir = workdir / "clips"
    adjusted_dir = workdir / "adjusted"
    silence_dir = workdir / "silence"
    for d in (clips_dir, adjusted_dir, silence_dir):
        d.mkdir(parents=True, exist_ok=True)

    entries = parse(zh_srt)
    if not entries:
        raise BurnError(f"empty SRT: {zh_srt}")

    voices: list[str] = [
        (voice_map.get(e.index, voice) if voice_map else voice) for e in entries
    ]

    from collections import Counter
    distribution = Counter(voices)
    if len(distribution) > 1:
        log.info("synthesizing %d clips (%s, conc=%d)...", len(entries),
                 ", ".join(f"{v.split('-')[-1].replace('Neural','')}×{c}" for v, c in distribution.items()),
                 CONCURRENCY)
    else:
        log.info("synthesizing %d clips with %s (conc=%d)...", len(entries), voices[0], CONCURRENCY)
    raw_paths = asyncio.run(_synth_all(entries, voices, clips_dir))

    timeline: list[Path] = []
    if align_to_video:
        log.info("aligning to original video timeline (max speed %.1fx)...", MAX_SPEED)
        cursor = 0.0
        for entry, raw in zip(entries, raw_paths):
            raw_dur = _ffprobe_duration(raw)
            target_dur = max(entry.end.total_seconds() - entry.start.total_seconds(), 0.1)
            adj = adjusted_dir / raw.name
            new_dur = _adjust_clip(raw, adj, target_dur, raw_dur)

            actual_start = max(entry.start.total_seconds(), cursor)
            gap = actual_start - cursor
            if gap > 0.05:
                sil = silence_dir / f"sil_{entry.index:05d}.mp3"
                _make_silence(sil, gap)
                timeline.append(sil)
                cursor += gap
            timeline.append(adj)
            cursor += new_dur
    else:
        log.info("assembling back-to-back with %.0fms inter-sentence pause...", inter_pause * 1000)
        # one shared silence file for the inter-sentence pause
        pause = silence_dir / f"pause_{int(inter_pause * 1000)}ms.mp3"
        if not pause.exists():
            _make_silence(pause, inter_pause)
        for i, raw in enumerate(raw_paths):
            timeline.append(raw)
            if i < len(raw_paths) - 1:
                timeline.append(pause)

    list_file = workdir / "concat.txt"
    _concat_audio(timeline, out_mp3, list_file)
    final_dur = _ffprobe_duration(out_mp3)
    log.info(
        "audio assembled: %s (%.1fs, %s)",
        out_mp3.name,
        final_dur,
        timedelta(seconds=int(final_dur)),
    )
    return out_mp3
