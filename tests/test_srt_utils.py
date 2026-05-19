from datetime import timedelta

from yansh_subtitle.srt_utils import SrtEntry, dumps, format_timestamp, parse_text


SAMPLE = """1
00:00:01,500 --> 00:00:04,200
Hello, welcome.

2
00:00:04,800 --> 00:00:08,100
Today we'll cover
Claude's architecture.
"""


def test_parse_basic():
    entries = parse_text(SAMPLE)
    assert len(entries) == 2
    assert entries[0].index == 1
    assert entries[0].start == timedelta(seconds=1, milliseconds=500)
    assert entries[1].text == "Today we'll cover\nClaude's architecture."


def test_format_timestamp():
    assert format_timestamp(timedelta(seconds=1, milliseconds=500)) == "00:00:01,500"
    assert format_timestamp(timedelta(hours=1, minutes=2, seconds=3, milliseconds=45)) == "01:02:03,045"


def test_round_trip():
    entries = parse_text(SAMPLE)
    text = dumps(entries)
    again = parse_text(text)
    assert len(again) == len(entries)
    for a, b in zip(entries, again):
        assert a.index == b.index
        assert a.start == b.start
        assert a.end == b.end
        assert a.text == b.text


def test_parse_handles_bom_and_crlf():
    raw = "﻿1\r\n00:00:01,000 --> 00:00:02,000\r\nHi\r\n\r\n"
    entries = parse_text(raw)
    assert len(entries) == 1 and entries[0].text == "Hi"


def test_parse_dot_separator():
    raw = "1\n00:00:01.000 --> 00:00:02.000\nHi\n"
    entries = parse_text(raw)
    assert len(entries) == 1


def test_parse_missing_index():
    raw = "00:00:01,000 --> 00:00:02,000\nHi\n"
    entries = parse_text(raw)
    assert len(entries) == 1 and entries[0].index == 1


def test_dump_with_multiline():
    entries = [
        SrtEntry(1, timedelta(seconds=1), timedelta(seconds=2), "你好\n世界"),
    ]
    text = dumps(entries)
    assert "你好\n世界" in text
    assert text.endswith("\n")
