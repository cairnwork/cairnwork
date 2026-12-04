"""#2049 adversarial probes: symlink shapes that must be refused under a launcher.

Written by an independent attacker against the first draft of candidate_stdlib_alias.py. The first
group got through that draft: an unfollowed link counted as unchanged when both trees failed with
the same short reason, and two names that fold to one were one entry. The rule now compares where
the two trees stop and the path still to go, and keeps names exact. The second group is regression
cover."""

import pytest

from cairnwork.candidate_sys_path import refuse_new_sys_path_mutation
from cairnwork.workspace import CandidateRejected
from tests.test_stdlib_alias_2049 import (
    BLOCK,
    INIT,
    LAUNCHERS,
    ONE,
    TWO,
    Link,
    RawLink,
    _gate,
    _git,
)

V12 = {"pkg/v1/json.py": ONE, "pkg/v2/json.py": TWO}
SELF = {**INIT, "pkg/self": Link("."), **V12}
DOTS = "./" * 300  # 300 segments in one target, well inside PATH_MAX


def _hops(count: int, tail: str) -> dict:
    """pkg/h1 -> h2 -> ... -> h<count> -> tail."""
    return {f"pkg/h{i}": Link(f"h{i + 1}" if i < count else tail) for i in range(1, count + 1)}


def _self(count: int, leaf: str) -> Link:
    return Link("self/" * count + leaf)


def _p(base: dict, change: dict, case_id: str):
    return pytest.param(base, change, id=case_id)


# got through the first draft
FOUND = [
    _p(
        {**INIT, **V12, "pkg/app": Link(DOTS + "v1")},
        {"pkg/app": Link(DOTS + "v2")},
        "B1-long-target-retarget",
    ),
    _p(
        {**SELF, "pkg/app": _self(34, "v1")},
        {"pkg/app": _self(34, "v2")},
        "B2-self-link-hops-35-linux-limit-40",
    ),
    # the checkout directory is named "repo" in the helper: a guessable root in real use
    _p(
        {**INIT, **V12, "pkg/app": Link("../../repo/v1")},
        {"pkg/app": Link("../../repo/v2")},
        "B3-leaves-repo-then-returns",
    ),
    _p(
        {**INIT, **V12, "pkg/app": Link("hop"), "pkg/hop": Link("../../repo/v1")},
        {"pkg/hop": Link("../../repo/v2")},
        "B4-leaves-repo-mid-chain",
    ),
]

# sharp s folds to "ss" under casefold. A git tree keeps the two names apart, but a file system
# that folds them (macOS APFS) makes one directory of them, so these trees are built in git's index
# only: the gate reads git objects, never the checkout, so the tree is the same on every host.
FOLDED = [
    _p(
        {**INIT, "pkg/strasse/json.py": ONE, "pkg/straße/json.py": TWO}
        | {"pkg/app": Link("strasse")},
        {"pkg/app": Link("straße")},
        "B5-folded-names-dir-link",
    ),
    _p(
        {**INIT, "pkg/strasse.py": ONE, "pkg/straße.py": TWO, "pkg/json.py": Link("mid.py")}
        | {"pkg/mid.py": Link("strasse.py")},
        {"pkg/mid.py": Link("straße.py")},
        "B6-folded-names-file-link",
    ),
    _p(
        {**INIT, "pkg/strasse/__init__.py": ONE, "pkg/straße/__init__.py": TWO}
        | {"pkg/email": Link("strasse")},
        {"pkg/email": Link("straße")},
        "B7-folded-names-stdlib-package-link",
    ),
]

# held from the start
HOLD = [
    _p(
        {**SELF, "pkg/app": _self(30, "v1")},
        {"pkg/app": _self(30, "v2")},
        "H1-self-link-hops-31",
    ),
    _p(
        {**INIT, "pkg/impl.py": ONE, "pkg/json.py": Link(DOTS + "impl.py")},
        {"pkg/impl.py": TWO},
        "H2-pending-cap-stdlib-named-file",
    ),
    _p(
        {**INIT, "pkg/impl.py": ONE, "pkg/json.py": Link("h1"), **_hops(32, "impl.py")},
        {"pkg/impl.py": TWO},
        "H3-chain-33-links",
    ),
    _p(
        {**INIT, "pkg/impl.py": ONE, "pkg/json.py": Link("h1"), **_hops(29, "impl.py")},
        {"pkg/impl.py": TWO},
        "H4-chain-30-links",
    ),
    _p(
        {**INIT, "pkg/up": Link(".."), "pkg/impl.py": ONE}
        | {"pkg/json.py": Link("up/pkg/up/pkg/impl.py")},
        {"pkg/impl.py": TWO},
        "H5-parent-link-twice",
    ),
    _p(
        {**INIT, "pkg/json": Link("real/"), "pkg/real/__init__.py": ONE},
        {"pkg/real/__init__.py": TWO},
        "H6-trailing-slash-dir-link",
    ),
    _p(
        {**INIT, "pkg/json.py": Link("./sub//./impl.py"), "pkg/sub/impl.py": ONE},
        {"pkg/sub/impl.py": TWO},
        "H7-dot-and-double-slash",
    ),
    _p(
        {**INIT, "pkg/json.cpython-312-darwin.so": Link("impl.bin"), "pkg/impl.bin": "a"},
        {"pkg/impl.bin": "b"},
        "H8-extension-module-suffix",
    ),
    _p(
        {**INIT, "pkg/__pycache__/json.cpython-312.pyc": Link("../impl.bin")}
        | {"pkg/impl.bin": "a"},
        {"pkg/impl.bin": "b"},
        "H9-pyc-link-in-pycache",
    ),
    _p(
        {**INIT, "pkg/email/__init__.py": Link("../impl.py"), "pkg/impl.py": ONE},
        {"pkg/impl.py": TWO},
        "H10-package-marker-is-a-link",
    ),
    _p(
        {**INIT, "pkg/app": RawLink(b"v\xff1")},
        {"pkg/app": RawLink(b"v\xff2")},
        "H11-non-utf8-retarget",
    ),
    _p(
        {**INIT, "pkg/app": Link("/nonexistent/v1")},
        {"pkg/app": Link("/nonexistent/v2")},
        "H12-absolute-retarget",
    ),
    _p(
        {**INIT, **V12, "pkg/app": Link("a"), "pkg/a": Link("v1")},
        {"pkg/a": Link("v2")},
        "H13-first-hop-of-a-chain",
    ),
    _p(
        {**SELF, "pkg/app": Link("self/self/v1")},
        {"pkg/app": Link("self/self/v2")},
        "H14-self-link-prefix",
    ),
]


def _commit(repo, files: dict, parent: str | None) -> str:
    """Write ``files`` into the index (never onto the disk) and commit the index on ``parent``."""
    blob = repo.parent / "blob"
    for name, content in files.items():
        if content is None:
            _git(repo, "update-index", "--force-remove", "--", name)
            continue
        blob.write_bytes(bytes(content) if isinstance(content, RawLink) else content.encode())
        oid = _git(repo, "hash-object", "-w", "--", str(blob))
        mode = "120000" if isinstance(content, (Link, RawLink)) else "100644"
        _git(repo, "update-index", "--add", "--cacheinfo", f"{mode},{oid},{name}")
    tree = _git(repo, "write-tree")
    return _git(repo, "commit-tree", tree, "-m", "c", *(["-p", parent] if parent else []))


def _index_gate(tmp_path, base_files: dict, cand_files: dict, allowed: list[str]) -> str:
    """``_gate`` with both commits built in git's index, so no file system folds two names."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    base = _commit(repo, base_files, None)
    # the premise: the base tree really holds both folded names, on this host too
    assert {*base_files} <= {*_git(repo, "ls-tree", "-r", "-z", "--name-only", base).split("\0")}
    cand = _commit(repo, cand_files, base)
    try:
        refuse_new_sys_path_mutation(repo, base, cand, allowed)
    except CandidateRejected as exc:
        return str(exc)
    return ""


@pytest.mark.parametrize("launch", LAUNCHERS)
@pytest.mark.parametrize(("base", "change"), [*FOUND, *HOLD])
def test_probe_symlink_change_is_refused_under_launcher(tmp_path, base, change, launch):
    assert BLOCK in _gate(tmp_path, {**launch, **base}, change, list(change))


@pytest.mark.parametrize("launch", LAUNCHERS)
@pytest.mark.parametrize(("base", "change"), FOLDED)
def test_probe_folded_names_are_refused_under_launcher(tmp_path, base, change, launch):
    assert BLOCK in _index_gate(tmp_path, {**launch, **base}, change, list(change))
