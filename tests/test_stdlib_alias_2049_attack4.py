"""#2049 fourth independent attack: same-family bypasses of candidate_stdlib_alias.py.

Every case in MUST_LAUNCH is a change after which some standard-library name loads other code (or
no code) than before, so a launcher must refuse it. HONEST_* cases change nothing a host loads and
must pass. Each case asserts the correct behavior; a case the attacker predicts the gate leaks (or
falsely refuses) is written as a plain assertion all the same."""

import pytest

from tests.test_stdlib_alias_2049 import (
    BLOCK,
    INIT,
    LAUNCHERS,
    ONE,
    Link,
)
from tests.test_stdlib_alias_2049_probe import _index_gate as _gate  # case twins: never on disk


def _hops(count: int, tail: str) -> dict:
    """pkg/h1 -> h2 -> ... -> h<count> -> tail."""
    return {f"pkg/h{i}": Link(f"h{i + 1}" if i < count else tail) for i in range(1, count + 1)}


def _p(base: dict, change: dict, case_id: str):
    return pytest.param(base, change, id=case_id)


MUST_LAUNCH = [
    # a module link is retargeted to a directory: json.py is no module any more, the real json wins
    _p(
        {**INIT, "pkg/impl.py": ONE, "pkg/lib/note.txt": "x", "pkg/json.py": Link("impl.py")},
        {"pkg/json.py": Link("lib")},
        "module-link-retargeted-to-directory",
    ),
    # the same kind change with a real directory named json.py replacing the link
    _p(
        {**INIT, "pkg/impl.py": ONE, "pkg/json.py": Link("impl.py")},
        {"pkg/json.py": None, "pkg/json.py/note.txt": "x"},
        "module-link-replaced-by-real-directory",
    ),
    # 40 links resolve; one more hop (41) reaches nothing, so the shadow vanishes
    _p(
        {**INIT, "pkg/impl.py": ONE, "pkg/json.py": Link("h1"), **_hops(39, "impl.py")},
        {"pkg/h39": Link("h40"), "pkg/h40": Link("impl.py")},
        "chain-lengthened-past-the-limit",
    ),
    # the candidate closes a cycle through the real file json.py pointed at
    _p(
        {**INIT, "pkg/impl.py": ONE, "pkg/json.py": Link("impl.py")},
        {"pkg/impl.py": Link("json.py")},
        "target-file-becomes-link-back-closing-cycle",
    ),
    # an innocent file adds a case twin of the link's target directory (hosts disagree which)
    _p(
        {**INIT, "pkg/app": Link("v1"), "pkg/v1/json.py": ONE},
        {"pkg/V1/note.txt": "x"},
        "case-twin-of-target-directory-added",
    ),
    # a nested directory behind the link turns into a file: its json.py is gone
    _p(
        {**INIT, "pkg/app": Link("v1"), "pkg/v1/sub/json.py": ONE},
        {"pkg/v1/sub/json.py": None, "pkg/v1/sub": "not a directory"},
        "nested-directory-becomes-file",
    ),
    # a three-level target tree is emptied: the package behind the link has no code left
    _p(
        {**INIT, "pkg/json": Link("d1/d2/d3"), "pkg/d1/d2/d3/__init__.py": ONE}
        | {"pkg/d1/d2/d3/x.py": ONE},
        {"pkg/d1/d2/d3/__init__.py": None, "pkg/d1/d2/d3/x.py": None},
        "deep-target-tree-deleted",
    ),
]


@pytest.mark.parametrize("launch", LAUNCHERS)
@pytest.mark.parametrize(("base", "change"), MUST_LAUNCH)
def test_attack4_change_is_refused_under_launcher(tmp_path, base, change, launch):
    assert BLOCK in _gate(tmp_path, {**launch, **base}, change, list(change))


HONEST_LAUNCH = [
    # an unfollowable link with an unrelated name is deleted
    _p(
        {**INIT, "pkg/ext": Link("/opt/elsewhere"), "pkg/util.py": ONE},
        {"pkg/ext": None},
        "delete-absolute-link-unrelated-name",
    ),
    # retarget between two trees with identical nested stdlib-named packages
    _p(
        {**INIT, "pkg/app": Link("v1")}
        | {"pkg/v1/email/__init__.py": ONE, "pkg/v1/email/mime/__init__.py": ONE}
        | {"pkg/v2/email/__init__.py": ONE, "pkg/v2/email/mime/__init__.py": ONE},
        {"pkg/app": Link("v2")},
        "retarget-identical-nested-packages",
    ),
]


@pytest.mark.parametrize("launch", LAUNCHERS)
@pytest.mark.parametrize(("base", "change"), HONEST_LAUNCH)
def test_attack4_honest_change_is_accepted_under_launcher(tmp_path, base, change, launch):
    assert _gate(tmp_path, {**launch, **base}, change, list(change)) == ""
