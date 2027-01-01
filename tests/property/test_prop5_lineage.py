"""History reachable only through a graft, a replace ref or a foreign ref is refused, never judged
as main's (bug commit 5a4c933510)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from cairnwork.lineage import require_on_main, verify_single_branch

PROP = settings(max_examples=15, deadline=None, derandomize=True)
names = st.from_regex(r"\A[a-z][a-z0-9]{0,8}\Z")


def _git(repo: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@e", *args],
        check=True, capture_output=True, text=True,
    )  # fmt: skip
    return done.stdout.strip()


@pytest.fixture(scope="module")
def mirror(tmp_path_factory):
    """A single-branch clone of a one-branch origin, plus a commit that is not on main."""
    root = tmp_path_factory.mktemp("lineage")
    source, clone = root / "source", root / "clone"
    source.mkdir()
    _git(source, "init", "-q", "-b", "main")
    _git(source, "commit", "-q", "--allow-empty", "-m", "one")
    _git(source, "commit", "-q", "--allow-empty", "-m", "two")
    _git(root, "clone", "-q", "--single-branch", "--branch", "main", str(source), str(clone))
    main = _git(clone, "rev-parse", "origin/main")
    tree = _git(clone, "rev-parse", "origin/main^{tree}")
    side = _git(clone, "commit-tree", tree, "-m", "side")
    verify_single_branch(clone)  # control: the clean mirror passes
    with pytest.raises(RuntimeError, match="LINEAGE_BASE_NOT_ON_MAIN"):
        require_on_main(clone, side, fetch=False)  # control: side is not on main
    return {"clone": clone, "main": main, "side": side}


@pytest.mark.parametrize("space", ["refs/tags/", "refs/notes/", "refs/hidden/", "refs/replace/"])
@PROP
@given(name=names)
def test_a_ref_outside_main_history_is_refused(mirror, space, name):
    clone, ref = mirror["clone"], space + name
    _git(clone, "update-ref", ref, mirror["side"])
    try:
        with pytest.raises(RuntimeError, match="LINEAGE_MIRROR_NOT_SINGLE_BRANCH"):
            verify_single_branch(clone)
    finally:
        _git(clone, "update-ref", "-d", ref)


@pytest.mark.parametrize(
    ("how", "on_main", "mirrored"),
    [
        ("grafts", "LINEAGE_GRAFTS_REFUSED", "LINEAGE_GRAFTS_REFUSED"),
        ("replace", "LINEAGE_BASE_NOT_ON_MAIN", "LINEAGE_MIRROR_NOT_SINGLE_BRANCH"),
    ],
)
def test_history_rewritten_to_reach_a_commit_does_not_put_it_on_main(
    mirror, how, on_main, mirrored
):
    """main's parent is rewritten to be the side commit, which a plain ancestry test believes."""
    clone, main, side = mirror["clone"], mirror["main"], mirror["side"]
    grafts = clone / ".git" / "info" / "grafts"
    if how == "grafts":
        grafts.parent.mkdir(exist_ok=True)
        grafts.write_text(f"{main} {side}\n")
    else:
        _git(clone, "replace", "--graft", main, side)
    try:
        with pytest.raises(RuntimeError, match=on_main):
            require_on_main(clone, side, fetch=False)
        with pytest.raises(RuntimeError, match=mirrored):
            verify_single_branch(clone)
    finally:
        if how == "grafts":
            grafts.unlink()
        else:
            _git(clone, "replace", "-d", main)
