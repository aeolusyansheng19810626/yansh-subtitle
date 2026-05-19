from datetime import timedelta

from yansh_subtitle.srt_utils import SrtEntry
from yansh_subtitle.translator import _build_user_message, _strip_code_fence


def _e(i, s, e, t):
    return SrtEntry(i, timedelta(seconds=s), timedelta(seconds=e), t)


def test_strip_code_fence_plain():
    assert _strip_code_fence("hello") == "hello"


def test_strip_code_fence_srt_block():
    text = "```srt\n1\n00:00:01,000 --> 00:00:02,000\n你好\n```"
    out = _strip_code_fence(text)
    assert out.startswith("1\n")
    assert "```" not in out


def test_build_user_message_no_prev():
    batch = [_e(1, 1, 2, "Hello")]
    msg = _build_user_message(batch, [])
    assert "(none)" in msg
    assert "Hello" in msg


def test_build_user_message_with_prev():
    prev = [_e(0, 0, 1, "你好")]
    batch = [_e(1, 1, 2, "World")]
    msg = _build_user_message(batch, prev)
    assert "你好" in msg
    assert "World" in msg
