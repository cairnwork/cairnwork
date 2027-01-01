"""#1977 (Refs #1948): for the stdlib-name gate, what a comment says is no import-path signal,
so a comment in an untouched file does not refuse an honest edit or add of a package member; the
same words in a string, on a ``#!`` first line or under a non-UTF-8 declaration still refuse, and so
do test-loader shapes the word scan did not see."""

from __future__ import annotations

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
from f08_common import sys_path_verdict
from hypothesis import example, given
from hypothesis import strategies as st

_REFUSED = "CANDIDATE_SYS_PATH_MUTATION"
_SIGNALS = [
    "uses subprocess",
    "sys.path.insert(0, 'pkg')",
    "PYTHONPATH=pkg",
    "sys.modules['json'] = x",
    "os.system('python3 x.py')",
]
_PLACES = {
    "own line": "# {}\nX = 1\n",
    "trailing": "X = 1  # {}\n",
    "indented": "def f():\n    # {}\n    return 1\n",
    "second line": "X = 1\n#! {}\n",
}
# unseen by the word scan before #1977; each is refused now
_SHAPES = [
    "def f(g):\n    g(top_level_dir='pkg')\n",
    "def f(loader):\n    loader.discover('pkg')\n",
    "ARGV = ['prog', 'discover']\n",
    "from unittest import TestProgram\nTestProgram()\n",
    "from math import *\n",
]
_MEMBERS = st.sampled_from(["types", "parser", "json"])
_ADD = st.booleans()


def _verdict(tool: str, name: str, add: bool) -> str:
    """The gate's answer to adding or editing ``pkg/<name>.py`` beside an untouched tool file."""
    path = f"pkg/{name}.py"
    base = {
        "pkg/__init__.py": "",
        "tools/run.py": tool,
        "tests/test_a.py": "import math\n\n\ndef test_x():\n    assert math\n",
    }
    if not add:
        base[path] = "X = 1\n"
    return sys_path_verdict(base, {path: "X = 2\n"})


@given(st.sampled_from(_SIGNALS), st.sampled_from(sorted(_PLACES)), _MEMBERS, _ADD)
@example("uses subprocess", "own line", "types", False)  # ST1
@example("uses subprocess", "own line", "types", True)  # ST3
def test_a_signal_word_in_a_comment_does_not_refuse_a_package_member(
    signal: str, place: str, name: str, add: bool
) -> None:
    """The comment is ignored wherever it sits, for an edit and for an add."""
    assert _verdict(_PLACES[place].format(signal), name, add) == ""


@given(st.sampled_from(_SIGNALS), _MEMBERS, _ADD)
@example("PYTHONPATH=pkg", "types", True)
def test_the_same_words_still_refuse_where_they_are_not_comment_text(
    signal: str, name: str, add: bool
) -> None:
    """Positive control: in a string, on a ``#!`` first line, or in a comment of a file that
    declares another encoding, the word still refuses."""
    for tool in (
        f"S = {signal!r}\n",
        f"#!/usr/bin/env -S {signal}\nX = 1\n",
        f"# coding: latin-1\n# {signal}\nX = 1\n",
    ):
        assert _REFUSED in _verdict(tool, name, add), tool


@given(st.sampled_from(_SHAPES), _MEMBERS, _ADD)
@example(_SHAPES[0], "types", False)
@example(_SHAPES[-1], "parser", True)
def test_a_test_loader_shape_or_an_unlisted_star_import_refuses(
    shape: str, name: str, add: bool
) -> None:
    """The other half of the change only adds refusals: ``top_level_dir``, ``discover``,
    ``TestProgram`` and ``import *`` from a module with no readable ``__all__``."""
    assert _REFUSED in _verdict(shape, name, add)
