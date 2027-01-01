"""Property form of #2253: the candidate gate reads every version of a changed file.

A deferred test commit is made from the base, so it holds the OLD copy of each file the candidate
changed. That copy must add to what is read, never stand in for the candidate's version:

* the import reader returns, per path, the union over the versions in all the given commits
  (whichever commit carries the offending one, across edits, deletes, renames and re-adds);
* adding a test commit never turns a refusal of the gate into an acceptance.
"""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

import inv_profiles  # noqa: F401 - loads the hypothesis profile
from hypothesis import example, given
from hypothesis import strategies as st

from cairnwork.candidate_path_write import writes_import_path
from cairnwork.candidate_stdlib_imports import imports_and_launchers
from cairnwork.candidate_sys_path import refuse_new_sys_path_mutation
from cairnwork.test_commit_paths import _keys
from cairnwork.workspace import CandidateRejected

BROKEN = "def (:\n"
RUNPY = "import runpy\nrunpy.run_path('pkg/x.py')\n"
# source -> (top-level names it imports, whether it launches a program)
SOURCES = {
    "A = 1\n": ((), False),
    "import html\n": (("html",), False),
    "import json.decoder\n": (("json",), False),
    "def f():\n    from csv import reader\n": (("csv",), False),
    "from . import sibling\n": ((), False),
    RUNPY: (("runpy",), True),
    "import sys\nsys.path.insert(0, 'pkg')\n": (("sys",), False),
    BROKEN: ((), False),
}
PATHS = ("app.py", "pkg/mod.py", "Upper.PY", "notes.txt")


def _git(repo, *args):
    ident = ("-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false")
    done = subprocess.run(  # noqa: S603 - fixed argv
        ["git", "-C", str(repo), *ident, *args],  # noqa: S607
        check=True,
        capture_output=True,
        text=True,
    )
    return done.stdout.strip()


def _commit(repo, files):
    """Commit ``files``; a value of None deletes the path."""
    for name, text in files.items():
        path = repo / name
        if text is None:
            path.unlink(missing_ok=True)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "x", "--allow-empty")
    return _git(repo, "rev-parse", "HEAD")


# each commit is a whole tree: a path that comes and goes is a delete and re-add, or a rename
trees = st.dictionaries(st.sampled_from(PATHS), st.sampled_from(list(SOURCES)), max_size=3)
# unparseable versions make the answer "everything", so keep them to a share of the histories
clean = st.dictionaries(
    st.sampled_from(PATHS), st.sampled_from([s for s in SOURCES if s != BROKEN]), max_size=3
)
histories = st.lists(clean, min_size=1, max_size=4) | st.lists(trees, min_size=1, max_size=3)


@given(histories)
@example([{"app.py": "import html\n"}, {"app.py": "A = 1\n"}])
def test_every_version_of_every_path_is_read(history):
    with tempfile.TemporaryDirectory() as tmp:
        repo = Path(tmp)
        _git(repo, "init", "-q")
        commits = []
        for tree in history:
            commits.append(_commit(repo, {**dict.fromkeys(PATHS), **tree}))
        imported, launcher = imports_and_launchers(repo, commits)

    versions = [
        (index, path, text)
        for index, tree in enumerate(history)
        for path, text in tree.items()
        if path.casefold().endswith(".py")
    ]
    if any(text == BROKEN for _, _, text in versions):
        assert (imported, launcher) == ({"*": {"*"}}, True)
        return
    wanted: dict[str, set[str]] = {}
    first: dict[tuple[str, str], int] = {}
    for index, path, text in versions:
        names = SOURCES[text][0]
        wanted.setdefault(path, set()).update(k for name in names for k in _keys(name))
        first.setdefault((path, text), index)
    assert imported == wanted
    # a version only a later (test) commit holds is also judged for writing the import path
    assert launcher == any(
        SOURCES[text][1] or (index > 0 and writes_import_path(text.encode()))
        for (_, text), index in first.items()
    )


TESTS = {"tests/test_t.py": "def test_a():\n    pass\n"}
IMPORTS = "from subprocess import run\n"
NORM = "import subprocess\ndef norm(p):\n    if p:\n        p = p[2:]\n    return p\n"
BASE = {
    "app.py": "A = 1\n",
    "run.py": IMPORTS,
    "pkg/__init__.py": "",
    "pkg/pkg.py": NORM,
    "tools/pytest.ini": "[pytest]\npythonpath = pkg\n",
    "tests/test_n.py": "from pkg.pkg import norm\n",
}
EDITS = {
    "app.py": (
        "A = 2\n",
        "import json\n",
        "import html\n",
        "from html import escape\n",
        RUNPY,
        BROKEN,
        None,
    ),
    "run.py": (IMPORTS + "A = 2\n", IMPORTS + "run(['python3', '-m', 'pytest', '-q'])\n", None),
    "pkg/html.py": ("X = 1\n",),
    "pkg/pkg.py": (NORM.replace("if p", "while p"), None),
    "moved.py": ("A = 1\n", "import html\n"),  # with a deleted app.py: a rename
}
candidates = st.fixed_dictionaries(
    {}, optional={path: st.sampled_from(texts) for path, texts in EDITS.items()}
)
test_files = st.sampled_from(
    [TESTS, {"tests/test_t.py": "import html\n"}, {**TESTS, "tests/conftest.py": ""}]
)


def _refused(repo, base, candidate, changed, test_commit):
    try:
        refuse_new_sys_path_mutation(repo, base, candidate, changed, test_commit)
    except CandidateRejected:
        return True
    return False


@given(candidates, test_files)
@example({"pkg/html.py": "X = 1\n", "app.py": "import html\n"}, TESTS)
@example(
    {
        "pkg/pkg.py": NORM.replace("if p", "while p"),
        "run.py": IMPORTS + "run(['python3', '-m', 'pytest', '-q'])\n",
    },
    TESTS,
)
def test_a_test_commit_never_turns_a_refusal_into_an_acceptance(change, tests):
    with tempfile.TemporaryDirectory() as tmp:
        repo = Path(tmp)
        _git(repo, "init", "-q")
        base = _commit(repo, BASE)
        candidate = _commit(repo, change)
        _git(repo, "checkout", "-q", base)
        test_commit = _commit(repo, tests)
        changed = tuple(change)
        if _refused(repo, base, candidate, changed, None):
            assert _refused(repo, base, candidate, changed, test_commit)
