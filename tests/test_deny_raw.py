"""What a failed deny-channel test says about a missing line (#995 first step, #1227)."""

import json

import pytest
from deny_raw import MAX_SHOWN, Streams
from deny_raw import raw_streams as raw_streams  # noqa: F401 - fixture

from cairnwork import deny_channel
from cairnwork.deny_judge import Window

TARGET = "/private/etc/protocols"
TAG, OTHER = "cwvtag-" + "a" * 16, "cwvtag-" + "b" * 16
LINE = f"Sandbox: python3(7) deny(1) file-read-data {TARGET}"


def _stream(*messages: str) -> bytes:
    rows = [json.dumps({"eventMessage": m, "timestamp": "2026-12-28 01:00:00"}) for m in messages]
    return ("Filtering the log data\n" + "".join(row + "\n" for row in rows)).encode()


def _about(raw: bytes) -> str:
    streams = Streams()
    streams.kept.append((TAG, raw))
    return streams.about(TARGET)


@pytest.mark.parametrize(
    ("message", "found"),
    [
        (f"{LINE}\n{TAG}", "ARRIVED with the run's tag"),
        (f"{LINE}\n{OTHER}", "ARRIVED with another tag"),
        (LINE, "ARRIVED without a tag"),
        (f"Sandbox: python3(7) deny(1) file-read-data /else\n{TAG}", "NEVER ARRIVED"),
    ],
)
def test_the_missing_line_is_classified(message, found):
    text = _about(_stream("another process's note", message))
    assert text.startswith(f"{TARGET}: {found} (3 raw lines, 1 below, tag {TAG})")
    assert ascii(message) in text and "another process" not in text


def test_the_line_itself_is_shown_even_after_many_others():
    noise = [f"Sandbox: x(1) deny(1) mach-lookup n{i}\n{TAG}" for i in range(MAX_SHOWN + 5)]
    text = _about(_stream(*noise, LINE))
    assert ascii(LINE) in text and len(text.splitlines()) == MAX_SHOWN + 1


def test_a_line_that_is_not_a_record_is_still_searched():
    assert "ARRIVED without a tag" in _about(f"half a record {TARGET}".encode())


def test_every_judged_stream_is_kept_and_judged_as_before(raw_streams, tmp_path):  # noqa: F811
    path = tmp_path / "stream.ndjson"
    path.write_bytes(_stream(LINE))
    window = Window(TAG, inode=path.stat().st_ino)
    plain = deny_channel._judge_file(path, window)
    assert str(plain).startswith("UNAVAILABLE: a canary line is missing")
    assert raw_streams.kept == [(TAG, path.read_bytes())]
    assert Streams().about(TARGET) == "no stream was judged"
