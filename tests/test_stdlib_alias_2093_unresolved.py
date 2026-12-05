"""#2093 Codex REJECT: a link at a possible import root that no host semantics resolves to one
entry (case twins, a target outside the tree, text that is not a path) never passes.

The class: when the walk cannot say what a link reaches, it cannot prove the candidate's code is
not loaded in place of a standard-library module, so it refuses where a direct add would (its
directory may be a root), with no launcher needed. The same link inside a regular package is
judged like a resolved one and stays accepted. Accepted false refusal: while such a link sits
at a possible root, every candidate is refused (a tree no host reads one way). Trees are built in
git's index (case twins)."""

import pytest

from tests.test_stdlib_alias_2049 import BLOCK, INIT, ONE, TWO, Link
from tests.test_stdlib_alias_2049_probe import _index_gate

TWINS = {"impl.py": ONE, "Impl.py": ONE}
PYTHONPATH_LIB = {"pytest.ini": "[pytest]\npythonpath = lib\n", "lib/__init__.py": ""}


def _p(base: dict, change: dict, case_id: str):
    return pytest.param(base, change, id=case_id)


BLOCKED = [
    _p({"json.py": Link("impl.py"), **TWINS}, {"impl.py": TWO}, "U1-codex-root-file-link"),
    _p({"json.py": Link("impl.py"), **TWINS}, {"Impl.py": TWO}, "U2-other-twin-changed"),
    _p(
        {"json": Link("real"), "real/__init__.py": ONE, "Real/__init__.py": ONE},
        {"real/__init__.py": TWO},
        "U3-root-package-link",
    ),
    _p(
        {"src/__init__.py": "", "src/json.py": Link("../impl.py"), **TWINS},
        {"impl.py": TWO},
        "U4-src",
    ),
    _p(
        {**PYTHONPATH_LIB, "lib/json.py": Link("impl.py"), "lib/impl.py": ONE, "lib/Impl.py": ONE},
        {"lib/impl.py": TWO},
        "U5-pythonpath-directory",
    ),
    _p(
        {"tools/json.py": Link("impl.py"), "tools/impl.py": ONE, "tools/Impl.py": ONE},
        {"tools/impl.py": TWO},
        "U6-directory-without-init",
    ),
    _p(
        {"json.py": Link("a.py"), "a.py": Link("impl.py"), **TWINS},
        {"impl.py": TWO},
        "U7-chain",
    ),
    _p(
        {"json.py": Link("x.py"), "x.py": ONE, **TWINS}, {"json.py": Link("impl.py")}, "U8-retarget"
    ),
    _p({**TWINS}, {"json.py": Link("impl.py")}, "U9-added-link"),
    _p({"x.py": ONE}, {"json.py": Link("/opt/elsewhere/json.py")}, "U10-added-outside-link"),
    # accepted false refusal: the link names no one entry, so no change near it can be cleared
    _p({"json.py": Link("impl.py"), **TWINS}, {"other.py": ONE}, "U11-unrelated-change"),
]

HONEST = [
    _p(
        {**INIT, "pkg/json.py": Link("impl.py"), "pkg/impl.py": ONE, "pkg/Impl.py": ONE},
        {"pkg/impl.py": TWO},
        "H1-inside-a-regular-package",
    ),
]


@pytest.mark.parametrize(("base", "change"), BLOCKED)
def test_unresolved_link_at_a_possible_root_is_refused_without_launcher(tmp_path, base, change):
    assert BLOCK in _index_gate(tmp_path, base, change, list(change))


@pytest.mark.parametrize(("base", "change"), HONEST)
def test_unresolved_link_where_no_root_reaches_stays_accepted(tmp_path, base, change):
    assert _index_gate(tmp_path, base, change, list(change)) == ""


def test_unreadable_link_targets_refuse_without_launcher(tmp_path, monkeypatch):
    """A tree whose links cannot be read is one UNREADABLE report: it refuses, even in a package."""
    import cairnwork.candidate_stdlib_alias as alias

    def broken(*_args, **_kwargs):
        raise OSError("cannot read")

    monkeypatch.setattr(alias, "_read_targets", broken)
    base = {**INIT, "pkg/json.py": Link("impl.py"), "pkg/impl.py": ONE}
    assert BLOCK in _index_gate(tmp_path, base, {"pkg/impl.py": TWO}, ["pkg/impl.py"])
