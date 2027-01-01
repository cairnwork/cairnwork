"""#1957 (Refs #1948): a path whose final segment is exactly ``.gitignore`` is allowed or refused,
with the same code, as that path with an ordinary file name there, and the Issue intake accepts the
clean ones. Other dotted spellings of the segment, and ``.gitignore`` as a directory, stay
refused."""

from __future__ import annotations

import json

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
import pytest
from hypothesis import example, given
from hypothesis import strategies as st

from cairnwork.issue_task import IssueRefused, parse_task_block
from cairnwork.protected_paths import path_refusal

# directory names that are clean and match no protected rule
_CLEAN = st.sampled_from(["a", "docs", "tests", "sub_1", "v2.0", "x-y", "A"])
# directory names that make any path under them refused (dotted, empty, odd or protected)
_DIRTY = st.sampled_from([".git", ".env", "..", ".", "", "a b", ".gitignore", ".github", "tasks"])


def _join(dirs: list[str], name: str) -> str:
    return "".join(f"{part}/" for part in dirs) + name


def _code(path: str) -> str | None:
    refusal = path_refusal(path)
    return None if refusal is None else refusal[0]


def _block(path: str) -> str:
    body = {
        "difficulty": "easy",
        "allowed_files": [path],
        "verification": ["python3 -m pytest -q tests/test_x.py"],
        "capability_ids": ["c"],
    }
    return "```eia-task\n" + json.dumps(body) + "\n```"


@given(st.lists(_CLEAN, max_size=4))
@example([])  # the bare file name
@example(["docs", "sub_1"])  # a final segment under directories
def test_a_final_gitignore_is_an_allowed_file(dirs: list[str]) -> None:
    path = _join(dirs, ".gitignore")
    assert path_refusal(path) is None
    assert parse_task_block(_block(path)).allowed_files == (path,)


@given(st.lists(st.one_of(_CLEAN, _DIRTY), max_size=4))
@example([])
@example([".git"])
@example([".github"])
@example(["a", ".."])
@example([".gitignore"])
def test_the_directories_are_judged_as_for_an_ordinary_file(dirs: list[str]) -> None:
    """Letting the file name through lets no directory through with it."""
    assert _code(_join(dirs, ".gitignore")) == _code(_join(dirs, "x"))


@given(
    st.lists(_CLEAN, max_size=3),
    st.sampled_from(
        [
            ".GITIGNORE",
            ".Gitignore",
            "..gitignore",
            ".gitignore.bak",
            ".gitignore ",
            ".gitignore\n",
            ".gitignore/",
            ".gitignore/x",
            ".gitattributes",
            ".dockerignore",
            ".editorconfig",
            ".env",
        ]
    ),
)
@example([], ".gitignore.bak")
@example(["a"], ".gitignore/x")
def test_only_the_exact_final_segment_is_let_through(dirs: list[str], name: str) -> None:
    path = _join(dirs, name)
    assert path_refusal(path) is not None
    with pytest.raises(IssueRefused):
        parse_task_block(_block(path))
