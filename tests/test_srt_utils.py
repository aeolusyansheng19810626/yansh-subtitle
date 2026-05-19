from datetime import timedelta

from yansh_subtitle.srt_utils import SrtEntry, dumps, format_timestamp, merge_into_sentences, parse_text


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


def _e(i, s, e, text):
    return SrtEntry(i, timedelta(seconds=s), timedelta(seconds=e), text)


def test_merge_basic_period():
    entries = [
        _e(1, 0, 3, "a bunch of people at Anthropic write"),
        _e(2, 1, 5, "code, and so we made this"),
        _e(3, 3, 8, "internal tool called Claude Code."),
        _e(4, 6, 11, "What industry will get disrupted?"),
    ]
    out = merge_into_sentences(entries)
    assert len(out) == 2
    assert out[0].start == timedelta(seconds=0)
    assert out[0].end == timedelta(seconds=8)
    assert out[0].text.endswith("Claude Code.")
    assert "bunch of people" in out[0].text
    assert out[1].text == "What industry will get disrupted?"


def test_merge_no_terminator_force_flush_by_duration():
    # 30 seconds of fragments without a single period
    entries = [_e(i, i * 2, (i + 1) * 2 + 1, f"fragment {i}") for i in range(15)]
    out = merge_into_sentences(entries, max_duration=10.0, max_chars=10000)
    assert len(out) >= 2  # forced flushes


def test_merge_force_flush_by_length():
    long_text = "x" * 200
    entries = [_e(i, i, i + 1, long_text) for i in range(5)]
    out = merge_into_sentences(entries, max_duration=10000, max_chars=300)
    assert len(out) >= 2


def test_merge_handles_question_mark():
    entries = [
        _e(1, 0, 2, "Is this AI"),
        _e(2, 1, 3, "really useful?"),
        _e(3, 2, 4, "Yes."),
    ]
    out = merge_into_sentences(entries)
    assert len(out) == 2
    assert out[0].text == "Is this AI really useful?"
    assert out[1].text == "Yes."


def test_merge_indices_renumbered():
    entries = [
        _e(7, 0, 1, "Hello."),
        _e(8, 1, 2, "World."),
    ]
    out = merge_into_sentences(entries)
    assert [e.index for e in out] == [1, 2]


def test_merge_skips_empty_entries():
    entries = [
        _e(1, 0, 1, "Hello."),
        _e(2, 1, 2, ""),
        _e(3, 2, 3, "World."),
    ]
    out = merge_into_sentences(entries)
    assert len(out) == 2
