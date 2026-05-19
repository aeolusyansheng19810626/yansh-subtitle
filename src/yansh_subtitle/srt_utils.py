from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from typing import Iterable

_TS_RE = re.compile(
    r"(\d{1,2}):(\d{2}):(\d{2})[,\.](\d{1,3})\s*-->\s*"
    r"(\d{1,2}):(\d{2}):(\d{2})[,\.](\d{1,3})"
)


@dataclass
class SrtEntry:
    index: int
    start: timedelta
    end: timedelta
    text: str = ""

    def header(self) -> str:
        return f"{self.index}\n{format_timestamp(self.start)} --> {format_timestamp(self.end)}"


def _td_from(h: str, m: str, s: str, ms: str) -> timedelta:
    return timedelta(
        hours=int(h),
        minutes=int(m),
        seconds=int(s),
        milliseconds=int(ms.ljust(3, "0")[:3]),
    )


def format_timestamp(td: timedelta) -> str:
    total_ms = int(round(td.total_seconds() * 1000))
    if total_ms < 0:
        total_ms = 0
    h, rem = divmod(total_ms, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def parse(path: Path | str) -> list[SrtEntry]:
    return parse_text(Path(path).read_text(encoding="utf-8-sig"))


def parse_text(text: str) -> list[SrtEntry]:
    text = text.replace("\r\n", "\n").replace("\r", "\n").strip("﻿\n ")
    if not text:
        return []
    blocks = re.split(r"\n\s*\n", text)
    entries: list[SrtEntry] = []
    for block in blocks:
        block = block.strip("\n ")
        if not block:
            continue
        lines = block.split("\n")
        # Tolerate optional leading index line.
        idx_line, ts_line_idx = None, 0
        if lines and not _TS_RE.search(lines[0]):
            idx_line = lines[0].strip()
            ts_line_idx = 1
        if ts_line_idx >= len(lines):
            continue
        m = _TS_RE.search(lines[ts_line_idx])
        if not m:
            continue
        start = _td_from(m.group(1), m.group(2), m.group(3), m.group(4))
        end = _td_from(m.group(5), m.group(6), m.group(7), m.group(8))
        text_lines = lines[ts_line_idx + 1 :]
        idx = int(idx_line) if idx_line and idx_line.isdigit() else len(entries) + 1
        entries.append(SrtEntry(index=idx, start=start, end=end, text="\n".join(text_lines).strip()))
    return entries


def dump(entries: Iterable[SrtEntry], path: Path | str) -> None:
    Path(path).write_text(dumps(entries), encoding="utf-8-sig")


def dumps(entries: Iterable[SrtEntry]) -> str:
    out = []
    for e in entries:
        out.append(e.header())
        out.append(e.text)
        out.append("")
    return "\n".join(out).rstrip("\n") + "\n"


_SENTENCE_END_RE = re.compile(r'[.!?](["\')\]]?)\s*$')


def merge_into_sentences(
    entries: list[SrtEntry],
    max_duration: float = 18.0,
    max_chars: int = 600,
) -> list[SrtEntry]:
    """Merge consecutive SRT entries into sentence-bounded units.

    Flush on:
      - text ends with sentence terminator (. ! ?, optionally followed by quote/paren)
      - accumulated duration >= max_duration
      - accumulated text length >= max_chars

    Preserves time: merged.start = first.start, merged.end = last.end.
    Renumbers indices from 1.
    """
    merged: list[SrtEntry] = []
    buf_texts: list[str] = []
    buf_start: timedelta | None = None
    buf_end: timedelta | None = None

    def _flush():
        nonlocal buf_texts, buf_start, buf_end
        if not buf_texts or buf_start is None or buf_end is None:
            buf_texts, buf_start, buf_end = [], None, None
            return
        joined = " ".join(t for t in buf_texts if t).strip()
        if joined:
            merged.append(SrtEntry(
                index=len(merged) + 1,
                start=buf_start,
                end=buf_end,
                text=joined,
            ))
        buf_texts, buf_start, buf_end = [], None, None

    for e in entries:
        text = e.text.replace("\n", " ").strip()
        if not text:
            continue
        if buf_start is None:
            buf_start = e.start
        buf_texts.append(text)
        buf_end = e.end

        joined = " ".join(buf_texts)
        cur_dur = (buf_end - buf_start).total_seconds() if buf_start is not None else 0.0
        cur_len = len(joined)

        if _SENTENCE_END_RE.search(joined) or cur_dur >= max_duration or cur_len >= max_chars:
            _flush()

    _flush()
    return merged
