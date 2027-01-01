"""A file the candidate changed is judged in the candidate's version, also when a deferred test
commit (made from the base, so with the old copy) comes with it: adding one never turns a refusal
into an acceptance."""

import subprocess

import pytest

from cairnwork.candidate_stdlib_imports import imports_and_launchers
from cairnwork.candidate_sys_path import refuse_new_sys_path_mutation
from cairnwork.workspace import CandidateRejected

TESTS = {"tests/test_t.py": "def test_a():\n    pass\n"}
INIT = {"pkg/__init__.py": "", "app.py": "A = 1\n"}
MEMBER = {"pkg/html.py": "X = 1\n"}
IMPORTS = "from subprocess import run\n"  # already in the base: only the call is new
PYTEST = IMPORTS + "run(['python3', '-m', 'pytest', '-q'])\n"
NORM = "import subprocess\ndef norm(p):\n    if p:\n        p = p[2:]\n    return p\n"
SAME = {"pkg/__init__.py": "", "pkg/pkg.py": NORM, "run.py": IMPORTS}
SAME["tools/pytest.ini"] = "[pytest]\npythonpath = pkg\n"
SAME["tests/test_n.py"] = "from pkg.pkg import norm\n"
EDIT = {"pkg/pkg.py": NORM.replace("if p", "while p")}

REFUSED = {
    "import": (INIT, {**MEMBER, "app.py": "import html\n"}),
    "from-import": (INIT, {**MEMBER, "app.py": "from html import escape\n"}),
    "import-in-a-function": (INIT, {**MEMBER, "app.py": "def f():\n    import html\n"}),
    "import-in-an-old-test": (
        {**INIT, "tests/test_old.py": ""},
        {**MEMBER, "tests/test_old.py": "import html\n"},
    ),
    "launch": (INIT, {**MEMBER, "app.py": "import runpy\nrunpy.run_path('pkg/x.py')\n"}),
    "unparseable": (INIT, {**MEMBER, "app.py": "def (:\n"}),
    "nested-pytest": (SAME, {**EDIT, "run.py": PYTEST}),
}
ACCEPTED = {
    "member-nobody-imports": (INIT, {**MEMBER, "app.py": "A = 2\n"}),
    "other-import": (INIT, {**MEMBER, "app.py": "import json\n"}),
    "member-edit": (SAME, {**EDIT, "run.py": IMPORTS + "A = 2\n"}),
}


def _git(repo, *args):
    ident = ("-c", "user.name=t", "-c", "user.email=t@t")
    done = subprocess.run(  # noqa: S603 - fixed argv
        ["git", "-C", str(repo), *ident, *args],  # noqa: S607
        check=True,
        capture_output=True,
        text=True,
    )
    return done.stdout.strip()


def _commit(repo, files):
    for name, text in files.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "x", "--allow-empty")
    return _git(repo, "rev-parse", "HEAD")


def _commits(repo, base, cand, tests):
    _git(repo, "init", "-q")
    first = _commit(repo, base)
    candidate = _commit(repo, cand)
    _git(repo, "checkout", "-q", first)
    return first, candidate, None if tests is None else _commit(repo, tests)


def _refusal(repo, base, cand, tests):
    first, candidate, test_commit = _commits(repo, base, cand, tests)
    try:
        refuse_new_sys_path_mutation(repo, first, candidate, tuple(cand), test_commit)
    except CandidateRejected as exc:
        return str(exc)
    return ""


@pytest.mark.parametrize("tests", [None, TESTS], ids=["alone", "with-tests"])
@pytest.mark.parametrize("case", REFUSED)
def test_what_the_candidate_adds_is_refused(tmp_path, case, tests):
    assert "CANDIDATE_SYS_PATH_MUTATION" in _refusal(tmp_path, *REFUSED[case], tests)


@pytest.mark.parametrize("tests", [None, TESTS], ids=["alone", "with-tests"])
@pytest.mark.parametrize("case", ACCEPTED)
def test_an_honest_change_is_still_accepted(tmp_path, case, tests):
    assert _refusal(tmp_path, *ACCEPTED[case], tests) == ""


def test_the_test_commits_own_version_still_counts(tmp_path):
    tests = {"tests/test_t.py": "import html\n"}
    assert "html" in _refusal(tmp_path, INIT, {**MEMBER, "app.py": "A = 2\n"}, tests)


def test_both_versions_of_a_path_are_read(tmp_path):
    _, candidate, tests = _commits(
        tmp_path, {"a.py": ""}, {"a.py": "import one\n"}, {"a.py": "import two\n"}
    )
    for order in ((candidate, tests), (tests, candidate)):
        imported, launcher = imports_and_launchers(tmp_path, order)
        assert {"one", "two"} <= imported["a.py"] and not launcher
