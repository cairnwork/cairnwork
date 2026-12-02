"""#1996: a symlink in the base that aliases an import root to a package directory does not hide
the root. Every case builds a real git tree (symlinks are real) and runs the real gate."""

import os
import signal
import time

import pytest

from cairnwork.candidate_sys_path import refuse_new_sys_path_mutation
from cairnwork.workspace import CandidateRejected
from tests.test_candidate_stdlib_root_1829 import (  # noqa: F401
    BODY,
    ENV,  # noqa: F401
    _git,
)


def _link(repo, name, target):
    path = repo / name
    path.parent.mkdir(parents=True, exist_ok=True)
    os.symlink(target, path)


def _run(tmp_path, base_files, links, cand_files, delete=()):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    for name, content in base_files.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(content)
    for name, target in links.items():
        _link(repo, name, str(repo / target[1:]) if target.startswith("@") else target)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "base", "--allow-empty")
    base = _git(repo, "rev-parse", "HEAD")
    for name, content in cand_files.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(content)
    for name in delete:
        (repo / name).unlink()
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "candidate")
    cand = _git(repo, "rev-parse", "HEAD")
    start = time.monotonic()
    try:
        refuse_new_sys_path_mutation(repo, base, cand, [*cand_files, *delete])
    except CandidateRejected as exc:
        GATE_SECONDS[0] = time.monotonic() - start
        return str(exc)
    GATE_SECONDS[0] = time.monotonic() - start
    return ""


PKG = {"pkg/__init__.py": ""}
GATE_SECONDS = [0.0]  # wall time of the last gate call, set by _run


@pytest.mark.parametrize(
    ("base_files", "links"),
    [
        pytest.param(
            {**PKG, "pytest.ini": "[pytest]\npythonpath = lib\n"},
            {"lib": "pkg"},
            id="pythonpath-alias",
        ),
        pytest.param(PKG, {"src": "pkg"}, id="symlinked-src"),
        pytest.param(
            {**PKG, "pytest.ini": "[pytest]\npythonpath = lib\n"},
            {"lib": "mid", "mid": "pkg"},
            id="chained-alias",
        ),
        pytest.param(
            {**PKG, "pytest.ini": "[pytest]\npythonpath = a/lib\n"},
            {"a/lib": "../pkg"},
            id="relative-target-in-subdir",
        ),
    ],
)
def test_symlink_alias_of_a_root_is_refused(tmp_path, base_files, links):
    assert "CANDIDATE_SYS_PATH_MUTATION" in _run(tmp_path, base_files, links, {"pkg/json.py": BODY})


def test_symlink_that_is_no_root_stays_allowed(tmp_path):
    out = _run(tmp_path, PKG, {"docs_link": "pkg"}, {"pkg/json.py": BODY})
    assert out == ""


def test_root_symlink_to_dir_without_stdlib_name_stays_allowed(tmp_path):
    base = {**PKG, "pytest.ini": "[pytest]\npythonpath = lib\n"}
    assert _run(tmp_path, base, {"lib": "pkg"}, {"pkg/helper.py": BODY}) == ""


def test_real_src_dir_without_stdlib_name_stays_allowed(tmp_path):
    assert _run(tmp_path, {"src/__init__.py": ""}, {}, {"src/helper.py": BODY}) == ""


@pytest.mark.parametrize(
    ("base_files", "links"),
    [
        pytest.param(
            {**PKG, "pytest.ini": "[pytest]\npythonpath = lib\n"},
            {"lib": "@pkg"},
            id="absolute-pythonpath-alias",
        ),
        pytest.param(PKG, {"src": "@pkg"}, id="absolute-src-alias"),
    ],
)
def test_absolute_target_alias_is_refused(tmp_path, base_files, links):
    assert "CANDIDATE_SYS_PATH_MUTATION" in _run(tmp_path, base_files, links, {"pkg/json.py": BODY})


def test_deleted_base_alias_still_counts_as_a_root(tmp_path):
    base = {**PKG, "pytest.ini": "[pytest]\npythonpath = lib\n"}
    out = _run(tmp_path, base, {"lib": "pkg"}, {"pkg/json.py": BODY}, delete=["lib"])
    assert "CANDIDATE_SYS_PATH_MUTATION" in out


def test_absolute_target_docs_link_without_stdlib_name_stays_allowed(tmp_path):
    assert _run(tmp_path, PKG, {"docs_link": "@pkg"}, {"pkg/helper.py": BODY}) == ""


def _timed(tmp_path, *args):
    """Run the gate with a hard alarm so a hang fails the test instead of stalling the suite."""

    def _hang(*_):
        raise TimeoutError("gate did not return")

    old = signal.signal(signal.SIGALRM, _hang)
    signal.alarm(10)
    try:
        out = _run(tmp_path, *args)
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, old)
    assert GATE_SECONDS[0] < 2, "gate took 2 s or more"
    return out


def _pp(value):
    return {**PKG, "pytest.ini": f"[pytest]\npythonpath = {value}\n"}


@pytest.mark.parametrize(
    ("base_files", "links"),
    [
        pytest.param(PKG, {"src": "src/x"}, id="src-into-own-subtree"),
        pytest.param(_pp("a"), {"a": "b/c", "b": "a"}, id="cycle-through-parent"),
        pytest.param(_pp("lib"), {"lib": "lib/x"}, id="root-into-own-subtree"),
    ],
)
def test_self_subtree_link_terminates_and_is_refused(tmp_path, base_files, links):
    out = _timed(tmp_path, base_files, links, {"pkg/json.py": BODY})
    assert "CANDIDATE_SYS_PATH_MUTATION" in out


def test_alias_under_a_symlinked_parent_is_refused(tmp_path):
    base = {**_pp("lib/sub"), "pkg/sub/__init__.py": ""}
    out = _timed(tmp_path, base, {"lib": "pkg"}, {"pkg/sub/json.py": BODY})
    assert "CANDIDATE_SYS_PATH_MUTATION" in out


def test_dotdot_through_a_link_is_refused(tmp_path):
    base = {**_pp("lib"), "deep/dir/__init__.py": "", "deep/pkg/__init__.py": ""}
    links = {"x": "deep/dir", "lib": "x/../pkg"}
    out = _timed(tmp_path, base, links, {"deep/pkg/json.py": BODY})
    assert "CANDIDATE_SYS_PATH_MUTATION" in out


def test_dotdot_through_a_plain_dir_still_resolves(tmp_path):
    base = {**_pp("lib"), "deep/dir/__init__.py": ""}
    out = _timed(tmp_path, base, {"lib": "deep/dir/../../pkg"}, {"pkg/json.py": BODY})
    assert "CANDIDATE_SYS_PATH_MUTATION" in out


_DIRS = {"deep/dir/k.txt": "", "deep/pkg/__init__.py": "", "deep/pkg2/__init__.py": ""}


@pytest.mark.parametrize(
    ("base_files", "links", "cand"),
    [
        pytest.param(_pp("lib"), {"lib": "../repo/pkg"}, "pkg/json.py", id="leave-and-return"),
        pytest.param(
            {**_pp("lib"), "deep/k.txt": "", "other/__init__.py": "", "other/inner/k.txt": ""},
            {"x": "deep", "deep/y": "../other/inner", "lib": "x/y/.."},
            "other/json.py",
            id="dotdot-after-link-reached-through-link",
        ),
        pytest.param(
            {**_pp("x/../pkg"), **_DIRS}, {"x": "deep/dir"}, "deep/pkg/json.py", id="pp-dotdot"
        ),
        pytest.param(
            {**_pp("lib/../pkg2"), **_DIRS},
            {"lib": "deep/dir"},
            "deep/pkg2/json.py",
            id="pp-link-then-dotdot-sibling",
        ),
    ],
)
def test_per_segment_resolution_is_refused(tmp_path, base_files, links, cand):
    assert "CANDIDATE_SYS_PATH_MUTATION" in _timed(tmp_path, base_files, links, {cand: BODY})


@pytest.mark.parametrize(
    ("links", "cand", "delete"),
    [
        pytest.param({"docs_link": "@pkg"}, {"pkg/json.py": BODY}, (), id="abs-unrelated-add"),
        pytest.param({"docs_link": "/usr/share"}, {}, ("pkg/__init__.py",), id="abs-unrelated-del"),
        pytest.param(
            {"x": "deep/dir", "docs": "x/../pkg"}, {"pkg/json.py": BODY}, (), id="dotdot-unrelated"
        ),
        pytest.param({"docs": b"\xff".decode("latin-1")}, {"pkg/json.py": BODY}, (), id="bad-text"),
    ],
)
def test_unrelated_link_never_refuses(tmp_path, links, cand, delete):
    base = {**PKG, "pkg/helper.py": "", "deep/dir/k.txt": "", "deep/pkg/k.txt": ""}
    out = _run(tmp_path, base, links, cand, delete=delete)
    assert out == ""


@pytest.mark.parametrize(
    ("base_files", "links", "cand"),
    [
        pytest.param(PKG, {"docs": "pkg"}, "pkg/json.py", id="non-root-link"),
        pytest.param(_pp("a"), {"a": "b", "b": "a"}, "pkg/json.py", id="plain-2-cycle"),
        pytest.param(_pp("lib"), {"lib": "pkg"}, "pkg/helper.py", id="root-link-no-stdlib-name"),
        pytest.param(
            _pp("lib"),
            {**{f"l{i}": f"l{i + 1}" for i in range(60)}, "l60": "other", "lib": "l0"},
            "pkg/json.py",
            id="60-link-chain",
        ),
    ],
)
def test_benign_link_shapes_stay_allowed_and_fast(tmp_path, base_files, links, cand):
    base = {**base_files, "other/__init__.py": ""}
    assert _timed(tmp_path, base, links, {cand: BODY}) == ""
