from __future__ import annotations

import argparse
import logging
import shutil
import sys
import tempfile
import uuid
from pathlib import Path
from typing import Optional

from . import downloader, speaker, srt_utils, transcriber, translator, tts
from .downloader import is_url, sanitize_filename
from .errors import InputError, YanshError

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:
    pass

log = logging.getLogger("yansh_subtitle")


def _parse_args(argv: Optional[list[str]] = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        prog="yansh-subtitle",
        description="Generate Chinese-dubbed MP3 from English videos via Claude + Edge TTS.",
    )
    p.add_argument("input", help="YouTube URL, local video, or local audio file")
    p.add_argument("-o", "--output", type=Path, help="Output mp3 path")
    p.add_argument("--srt", type=Path, help="Use existing English SRT, skip download/transcribe")
    p.add_argument("--whisper", action="store_true", help="Force Whisper transcription")
    p.add_argument("--whisper-model", default="medium.en")
    p.add_argument("--no-merge", action="store_true", help="Skip sentence merging; translate each SRT entry as-is")
    p.add_argument("--merge-max-duration", type=float, default=18.0, help="Max seconds per merged sentence")
    p.add_argument("--merge-max-chars", type=int, default=600, help="Max chars per merged sentence")
    p.add_argument("--no-speaker-detect", action="store_true", help="Skip pitch detection; use --voice for all")
    p.add_argument("--force-gender", choices=["male", "female"], help="Skip detection; force all entries to this gender")
    p.add_argument("--speakers", type=int, default=1, help="Expected number of speakers (>=2 enables F0 clustering with distinct voices per speaker)")
    p.add_argument("--keep-srt", action="store_true", help="Keep the Chinese SRT file alongside the mp3")
    p.add_argument("--keep-temp", action="store_true")
    p.add_argument("--temp-dir", type=Path, help="Override temp directory")
    p.add_argument("--voice", default=tts.DEFAULT_VOICE, help="Default voice (used when speaker detect off or unknown)")
    p.add_argument("--align-to-video", action="store_true", help="Align audio to original video timeline (default: back-to-back, audio-only listening)")
    p.add_argument("--inter-pause", type=float, default=0.3, help="Seconds of silence between sentences (back-to-back mode)")
    p.add_argument("--batch-size", type=int, default=50)
    p.add_argument("--model", default="claude-haiku-4-5", help="Claude model for translation (default: haiku 4.5)")
    p.add_argument("--resume", action="store_true")
    p.add_argument("-v", "--verbose", action="store_true")
    return p.parse_args(argv)


def _setup_logging(verbose: bool) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(level=level, format="%(message)s", stream=sys.stderr)


def _resolve_input(args, workdir: Path) -> tuple[Optional[Path], Optional[Path], str]:
    """Return (media_path_or_None, en_srt_or_None, title_stem)."""
    src = args.input
    if is_url(src):
        log.info("[1/5] downloading audio + captions...")
        result = downloader.download(src, workdir, verbose=args.verbose, audio_only=True)
        return result.video_path, result.en_srt_path, sanitize_filename(result.title)
    p = Path(src)
    if not p.exists():
        raise InputError(f"file not found: {p}")
    return p, None, p.stem


def _ensure_en_srt(args, media: Optional[Path], en_srt: Optional[Path], workdir: Path) -> Path:
    if args.srt:
        srt = Path(args.srt)
        if not srt.exists():
            raise InputError(f"--srt file not found: {srt}")
        return srt
    if args.whisper:
        if media is None:
            raise InputError("--whisper requires a media file or URL")
        log.info("[2/5] transcribing with Whisper (%s)...", args.whisper_model)
        out = workdir / "subtitle_en.srt"
        return transcriber.transcribe(media, out, workdir, args.whisper_model)
    if en_srt is None:
        if is_url(args.input):
            raise InputError(
                "No English captions available from YouTube.\n"
                "Re-run with --whisper to transcribe locally,\n"
                "or supply --srt PATH if you have an SRT."
            )
        raise InputError("Local file requires --srt PATH or --whisper.")
    log.info("[2/5] using captions: %s", en_srt.name)
    return en_srt


def _run(args: argparse.Namespace) -> Path:
    if args.temp_dir:
        workdir = Path(args.temp_dir)
        workdir.mkdir(parents=True, exist_ok=True)
        owns_workdir = False
    else:
        workdir = Path(tempfile.gettempdir()) / "yansh-subtitle" / uuid.uuid4().hex[:8]
        workdir.mkdir(parents=True, exist_ok=True)
        owns_workdir = True

    try:
        media, en_srt_auto, stem = _resolve_input(args, workdir)
        en_srt = _ensure_en_srt(args, media, en_srt_auto, workdir)

        if not args.no_merge:
            raw_entries = srt_utils.parse(en_srt)
            merged = srt_utils.merge_into_sentences(
                raw_entries,
                max_duration=args.merge_max_duration,
                max_chars=args.merge_max_chars,
            )
            en_srt_merged = workdir / "subtitle_en_merged.srt"
            srt_utils.dump(merged, en_srt_merged)
            log.info("merged %d entries -> %d sentences", len(raw_entries), len(merged))
            en_srt = en_srt_merged

        zh_srt_temp = workdir / "subtitle_zh.srt"
        log.info("[3/5] translating with %s...", args.model)
        translator.translate_file(
            en_srt,
            zh_srt_temp,
            model=args.model,
            batch_size=args.batch_size,
            workdir=workdir,
            resume=args.resume,
            verbose=args.verbose,
        )

        out_dir = (args.output.parent if args.output else Path.cwd())
        out_dir.mkdir(parents=True, exist_ok=True)
        zh_srt_final: Optional[Path] = None
        if args.keep_srt:
            zh_srt_final = out_dir / f"{stem}_zh.srt"
            shutil.copy2(zh_srt_temp, zh_srt_final)

        voice_map: dict[int, str] | None = None
        if args.force_gender:
            log.info("[4/5] force-gender=%s (no pitch analysis)", args.force_gender)
            voice_map = speaker.detect_voices_from_audio(
                media or Path("."),
                zh_srt_temp,
                workdir / "speakers",
                cache_file=workdir / f"voices_{args.force_gender}.json",
                force_gender=args.force_gender,
            )
        elif media is not None and not args.no_speaker_detect:
            log.info(
                "[4/5] detecting speakers from audio (k=%d, pitch + clustering)...",
                args.speakers,
            )
            voice_map = speaker.detect_voices_from_audio(
                media,
                zh_srt_temp,
                workdir / "speakers",
                num_speakers=args.speakers,
                default_voice=args.voice,
                cache_file=workdir / f"voices_k{args.speakers}.json",
            )
        else:
            log.info("[4/5] skipping speaker detection (using --voice=%s)", args.voice)

        out_mp3 = args.output or (out_dir / f"{stem}_zh.mp3")
        log.info("[5/5] synthesizing Chinese audio (Edge TTS)...")
        tts.synthesize_track(
            zh_srt_temp,
            out_mp3,
            workdir / "tts",
            voice=args.voice,
            voice_map=voice_map,
            align_to_video=args.align_to_video,
            inter_pause=args.inter_pause,
        )

        if zh_srt_final:
            log.info("done.\n  mp3: %s\n  srt: %s", out_mp3, zh_srt_final)
        else:
            log.info("done.\n  mp3: %s", out_mp3)
        return out_mp3
    finally:
        if owns_workdir and not args.keep_temp:
            shutil.rmtree(workdir, ignore_errors=True)
        elif args.keep_temp:
            log.info("temp kept at: %s", workdir)


def main(argv: Optional[list[str]] = None) -> int:
    args = _parse_args(argv)
    _setup_logging(args.verbose)
    try:
        _run(args)
        return 0
    except YanshError as e:
        log.error("error: %s", e)
        return e.exit_code
    except KeyboardInterrupt:
        log.error("interrupted")
        return 130


if __name__ == "__main__":
    sys.exit(main())
