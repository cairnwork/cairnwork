"""Keeps the raw deny stream of a test's runs, so that a missing denial can be classified when the
test fails (#995 first step, #1227): the recorder judges the stream file and then deletes it."""

import json
from pathlib import Path

import pytest

from cairnwork import deny_channel
from cairnwork.deny_judge import TAG_PREFIX

MAX_KEPT = 4 << 20  # bytes of one stream; the shape this is for has a few dozen lines
MAX_SHOWN = 60


class Streams:
    """The streams judged so far in this process, each with its run's tag."""

    def __init__(self) -> None:
        self.kept: list[tuple[str, bytes]] = []

    def keep(self, path: Path, tag: str) -> None:
        with path.open("rb") as handle:
            self.kept.append((tag, handle.read(MAX_KEPT)))

    def about(self, target: str) -> str:
        """For each stream: whether a line about ``target`` arrived and with whose tag, then the raw
        lines that name the target or carry a tag."""
        return "\n".join(_one(tag, raw, target) for tag, raw in self.kept) or "no stream was judged"


def _one(tag: str, raw: bytes, target: str) -> str:
    rows = [row.decode("utf-8", errors="replace") for row in raw.split(b"\n") if row]
    lines = [_message(row) for row in rows]
    named = [line for line in lines if target in line]
    if not named:
        found = "NEVER ARRIVED"
    elif any(line.endswith("\n" + tag) for line in named):
        found = "ARRIVED with the run's tag"
    elif any(TAG_PREFIX in line for line in named):
        found = "ARRIVED with another tag"
    else:
        found = "ARRIVED without a tag"
    shown = [line for line in lines if target in line or TAG_PREFIX in line]
    cut = ", truncated" if len(raw) >= MAX_KEPT else ""  # then "never" is only "not in this part"
    head = (
        f"a line naming {target} {found}"
        f" ({len(lines)} raw lines{cut}, {len(shown)} about it or tagged, tag {tag})"
    )
    # the lines about the target first: the cap must not cut them; ascii(): one line each, inert
    shown.sort(key=lambda line: target not in line)
    return "\n".join([head, *(ascii(line[:400]) for line in shown[:MAX_SHOWN])])


def _message(line: str) -> str:
    """The record's message, or the line itself when it is not a record."""
    try:
        message = json.loads(line)["eventMessage"]
    except (ValueError, KeyError, TypeError, RecursionError):
        return line
    return message if isinstance(message, str) else line


@pytest.fixture
def raw_streams(monkeypatch) -> Streams:
    streams, judge_file = Streams(), deny_channel._judge_file

    def keeping(path, window):
        streams.keep(path, window.tag)
        return judge_file(path, window)

    monkeypatch.setattr(deny_channel, "_judge_file", keeping)
    return streams
