from pathlib import Path
from unittest.mock import patch

from yansh_subtitle.burner import _build_filter, _escape_for_subtitles_filter


def _resolve(p):
    return Path(p)


@patch.object(Path, "resolve", autospec=True, side_effect=_resolve)
def test_escape_basic_drive(_mock):
    assert _escape_for_subtitles_filter(Path("C:/work/sub.srt")) == r"C\:/work/sub.srt"


@patch.object(Path, "resolve", autospec=True, side_effect=_resolve)
def test_escape_backslashes(_mock):
    assert _escape_for_subtitles_filter(Path(r"C:\work\sub.srt")) == r"C\:/work/sub.srt"


@patch.object(Path, "resolve", autospec=True, side_effect=_resolve)
def test_escape_with_spaces_and_quote(_mock):
    out = _escape_for_subtitles_filter(Path(r"C:\my videos\it's.srt"))
    assert out == r"C\:/my videos/it\'s.srt"


@patch.object(Path, "resolve", autospec=True, side_effect=_resolve)
def test_filter_string_shape(_mock):
    f = _build_filter(Path(r"C:\sub.srt"), "Microsoft YaHei", 22)
    assert f.startswith("subtitles='C\\:/sub.srt'")
    assert ":charenc=UTF-8" in f
    assert "FontName=Microsoft YaHei" in f
    assert "FontSize=22" in f
