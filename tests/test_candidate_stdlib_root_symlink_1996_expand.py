"""#1996: a symlink chain that makes the path being resolved grow across hops is refused fast
(within 2 s) through the existing "may name any directory" refusal, never walked to the end."""

import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

SRC = str(Path(__file__).resolve().parents[1] / "src")

_PROBE = textwrap.dedent(
    """
    import sys
    sys.path.insert(0, {src!r})
    from cairnwork.candidate_symlink_roots import _real
    kind, hops, width = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
    parts, table = [], {{}}
    for i in range(hops):
        prefix = "/".join(parts)
        link = (prefix + "/" if prefix else "") + "l%d" % i
        if kind == "bytes":
            segs = ["x" * 90] * width
        elif kind == "dots":
            segs = ["x"] * width + [".."] * (width // 2)
        else:
            segs = ["x"] * width
        table[link] = ["/".join(segs + ["l%d" % (i + 1)]).encode()]
        parts += [s for s in segs if s != ".."] if kind != "dots" else ["x"] * (width - width // 2)
    try:
        _real("l0", table)
    except ValueError:
        print("REFUSED")
    """
)


@pytest.mark.parametrize(
    ("kind", "hops", "width"),
    [
        ("components", 40, 1200),  # codex: 4.9 s before the bound
        ("components", 40, 300),
        ("components", 3, 300),
        ("bytes", 40, 40),  # few segments, many bytes
        ("bytes", 40, 44),
        ("dots", 40, 1200),  # mixed .. expansion
        ("dots", 40, 600),
    ],
)
def test_expanding_chain_refused_fast(kind, hops, width):
    out = subprocess.run(
        [sys.executable, "-I", "-c", _PROBE.format(src=SRC), kind, str(hops), str(width)],
        capture_output=True,
        text=True,
        timeout=2,
    )
    assert out.stdout.strip() == "REFUSED", out.stderr
