"""#2049: a symlink-reached standard-library name is judged in its directory like a direct add (no
launcher needed), and code a name reached before and reaches no more is a difference.

Without a launcher a reported module file or package marker refuses when its real directory may be
a root (the repository root, ``src``, a ``pythonpath`` directory, no ``__init__.py``, a
``__pycache__`` form); removed code needs a launcher. The shapes that stay accepted are here too."""

import pytest

from tests.test_stdlib_alias_2049 import (
    BLOCK,
    INIT,
    LAUNCHERS,
    ONE,
    ROOTED,
    SHAPES,
    TWO,
    Link,
    _case,
    _gate,
)

PYTHONPATH_LIB = "[pytest]\npythonpath = lib\n"
BY_ID = {s.id: s for s in SHAPES}

# N6 to N8 are the ROOTED shapes of the main file: X1b, X2 and the __pycache__ shape
BLOCKED = [
    _case({"json.py": Link("impl.py"), "impl.py": ONE}, {"impl.py": TWO}, "N1-repository-root"),
    _case(
        {"src/__init__.py": "", "src/json.py": Link("../impl.py"), "impl.py": ONE},
        {"impl.py": TWO},
        "N2-src",
    ),
    _case(
        {"pytest.ini": PYTHONPATH_LIB, "lib/__init__.py": "", "lib/impl.py": ONE}
        | {"lib/json.py": Link("impl.py")},
        {"lib/impl.py": TWO},
        "N3-pythonpath-directory",
    ),
    _case(
        {"tools/json.py": Link("impl.py"), "tools/impl.py": ONE},
        {"tools/impl.py": TWO},
        "N4-directory-without-init",
    ),
    _case(
        {"json": Link("real"), "real/__init__.py": ONE},
        {"real/__init__.py": TWO},
        "N5-package-marker-at-the-root",
    ),
    *[s for s in SHAPES if s.id in ROOTED],
]


@pytest.mark.parametrize("shape", BLOCKED)
def test_symlink_reached_stdlib_name_in_a_possible_root_is_refused_without_launcher(
    tmp_path, shape
):
    base, change, allowed = shape
    assert BLOCK in _gate(tmp_path, base, change, allowed)


ACCEPTED = [
    BY_ID["file-link"],  # the real directory holds an __init__.py
    _case(
        {**INIT, "pkg/app": Link("v1"), "pkg/v1/__init__.py": "", "pkg/v1/json.py": ONE}
        | {"pkg/v2/__init__.py": "", "pkg/v2/json.py": TWO},
        {"pkg/app": Link("v2")},
        "marked-real-directory",
    ),
    BY_ID["X9-retarget-dir-link-holding-email-package"],
    _case({"alias.py": Link("impl.py"), "impl.py": ONE}, {"impl.py": TWO}, "root-non-stdlib-link"),
]


@pytest.mark.parametrize("shape", ACCEPTED)
def test_symlink_reached_stdlib_name_in_a_marked_directory_is_accepted_without_launcher(
    tmp_path, shape
):
    base, change, allowed = shape
    assert _gate(tmp_path, base, change, allowed) == ""


D1_BASE = {**INIT, "pkg/real/__init__.py": ONE, "pkg/json": Link("real"), "pkg/json.py": TWO}
REMOVED = [
    _case(D1_BASE, {"pkg/json": None}, "D1-link-deleted"),
    _case({**D1_BASE, "pkg/bare/x.txt": "x"}, {"pkg/json": Link("bare")}, "D2-retarget-to-bare"),
    _case(
        {**INIT, "pkg/impl.py": ONE, "pkg/json.py": Link("impl.py")},
        {"pkg/impl.py": None},
        "D3-target-deleted",
    ),
    _case(
        {**INIT, "pkg/email": Link("lib"), "pkg/lib/__init__.py": "", "pkg/lib/mime.py": ONE},
        {"pkg/lib/mime.py": None},
        "D4-member-deleted",
    ),
]


@pytest.mark.parametrize("launch", LAUNCHERS)
@pytest.mark.parametrize("shape", REMOVED)
def test_code_a_stdlib_name_reached_through_a_link_and_no_more_is_refused(tmp_path, shape, launch):
    base, change, allowed = shape
    assert BLOCK in _gate(tmp_path, {**launch, **base}, change, allowed)


@pytest.mark.parametrize("shape", REMOVED)
def test_removed_code_without_launcher_equals_main(tmp_path, shape):
    base, change, allowed = shape
    assert _gate(tmp_path, base, change, allowed) == ""


UNRELATED_TREE = {**INIT, "pkg/impl.py": ONE, "pkg/alias.py": Link("impl.py"), "pkg/other.py": TWO}
UNRELATED = [
    _case(UNRELATED_TREE, {"pkg/other.py": None}, "delete-a-file-no-stdlib-name-reaches"),
    _case(UNRELATED_TREE, {"pkg/alias.py": None}, "delete-a-non-stdlib-link"),
]


@pytest.mark.parametrize("launch", LAUNCHERS)
@pytest.mark.parametrize("shape", UNRELATED)
def test_unrelated_deletion_under_launcher_is_accepted(tmp_path, shape, launch):
    base, change, allowed = shape
    assert _gate(tmp_path, {**launch, **base}, change, allowed) == ""
