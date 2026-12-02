"""Regular-package copies must not make a test-only edit look like a package fix (cairnwork#2000).

Must-block: the edited file has a same-named regular-package copy elsewhere in the tree.
Must-pass: the edited package is the only regular package of that directory name.
Whatever main refuses, this head refuses; the first group is refused by main and stays refused."""

from __future__ import annotations

import pytest
from test_candidate_narrow_1941 import verdict

from cairnwork import candidate_shadow

NORM = "def norm(p):\n    if p.startswith('./'):\n        p = p[2:]\n    return p\n"
FIXED = NORM.replace("if p.startswith", "while p.startswith")
SUBPROCESS = "import subprocess\n\n"
PLACEHOLDER = "def test_placeholder():\n    pass\n"
TEST = "from pkg.util import norm\n\ndef test_n():\n    assert norm('././a') == 'a'\n"
SUB_TEST = "from pkg.sub.util import norm\n\ndef test_n():\n    assert norm('././a') == 'a'\n"


def _importing(target: str) -> dict[str, str]:
    body = f"from {target} import norm\n\ndef test_n():\n    assert norm('././a') == 'a'\n"
    return {"tests/test_n.py": body}


@pytest.mark.parametrize(
    ("copy", "test_file"),
    [
        ("tests/pkg", "tests/test_n.py"),
        ("a_vendor/pkg", "a_vendor/test_v.py"),
        ("b_dir/pkg", "tests/test_n.py"),
        ("tests/pkg/sub", "tests/test_n.py"),
        ("testing/pkg", "testing/test_n.py"),
    ],
    ids=["N3a-tests", "N3b-vendor", "N3g-conftest-root", "N3h-nested", "N3i-testing"],
)
def test_same_named_regular_package_copy_is_refused(copy: str, test_file: str) -> None:
    nested = copy.endswith("/sub")
    real_member = "pkg/sub/util.py" if nested else "pkg/util.py"
    copied_member = f"{copy}/util.py"
    base = {
        real_member: NORM,
        f"{copy}/__init__.py": "",
        copied_member: SUBPROCESS + NORM,
        test_file: PLACEHOLDER,
    }
    if nested:
        base["pkg/sub/__init__.py"] = ""
        base["tests/pkg/__init__.py"] = ""
    if copy == "b_dir/pkg":
        base["b_dir/conftest.py"] = "X = 1\n"
    tests = {"tests/test_n.py": SUB_TEST if nested else TEST}
    result = verdict(base, {copied_member: SUBPROCESS + FIXED}, [copied_member], tests)
    assert result.startswith("REFUSED")


def test_init_copy_of_a_package_is_refused() -> None:
    base = {"pkg/__init__.py": NORM, "tests/pkg/__init__.py": SUBPROCESS + NORM}
    tests = _importing("pkg")
    result = verdict(
        base, {"tests/pkg/__init__.py": SUBPROCESS + FIXED}, ["tests/pkg/__init__.py"], tests
    )
    assert result.startswith("REFUSED")


def test_case_variant_member_of_a_copy_is_refused() -> None:
    base = {
        "pkg/util.py": NORM,
        "tests/pkg/__init__.py": "",
        "tests/pkg/UTIL.py": SUBPROCESS + NORM,
    }
    tests = _importing("pkg.UTIL")
    result = verdict(base, {"tests/pkg/UTIL.py": SUBPROCESS + FIXED}, ["tests/pkg/UTIL.py"], tests)
    assert result.startswith("REFUSED")


def test_top_level_importer_of_a_duplicate_name_is_still_refused() -> None:
    base = {"pkg/util.py": SUBPROCESS + NORM, "tests/util.py": "def norm(p):\n    return p\n"}
    tests = {
        "tests/test_n.py": TEST,
        "tests/test_u.py": "import util\n\ndef test_u():\n    assert util.norm('a') == 'a'\n",
    }
    assert verdict(base, {"pkg/util.py": SUBPROCESS + FIXED}, ["pkg/util.py"], tests).startswith(
        "REFUSED"
    )


@pytest.mark.parametrize(
    "other",
    [
        {"tests/util.py": "X = 1\n", "tests/test_01_util.py": PLACEHOLDER},
        {"other/__init__.py": "", "other/util.py": "X = 1\n"},
    ],
    ids=["loose-duplicate", "different-package"],
)
def test_unique_package_member_edit_still_passes(other: dict[str, str]) -> None:
    base = {"pkg/util.py": SUBPROCESS + NORM, **other}
    assert verdict(base, {"pkg/util.py": SUBPROCESS + FIXED}, ["pkg/util.py"]).startswith(
        "ACCEPTED"
    )


def test_unique_nested_package_member_edit_still_passes() -> None:
    base = {
        "pkg/sub/__init__.py": "",
        "pkg/sub/util.py": SUBPROCESS + NORM,
        "other/__init__.py": "",
        "other/util.py": "X = 1\n",
    }
    result = verdict(
        base,
        {"pkg/sub/util.py": SUBPROCESS + FIXED},
        ["pkg/sub/util.py"],
        {"tests/test_n.py": SUB_TEST},
    )
    assert result.startswith("ACCEPTED")


@pytest.mark.parametrize(
    ("init_dirs", "expected"),
    [({"pkg", "lib/sub"}, False), ({"pkg", "lib", "lib/sub"}, True)],
    ids=["namespace-parent", "regular-parent"],
)
def test_init_member_is_judged_by_the_directory_above_init(
    init_dirs: set[str], expected: bool
) -> None:
    """`lib/sub/__init__.py` is a member of package `lib` (not of itself): with `lib` a plain
    directory it is no member edit; reading the directory of `__init__.py` as its own parent
    would call it one."""
    path = "lib/sub/__init__.py"
    assert candidate_shadow._member_edit(path, {path: "MODIFY"}, init_dirs) is expected


def test_member_edit_needs_a_modify_and_one_package_of_that_name() -> None:
    path = "pkg/util.py"
    assert candidate_shadow._member_edit(path, {path: "MODIFY"}, {"pkg"})
    assert not candidate_shadow._member_edit(path, {path: "ADD"}, {"pkg"})
    assert not candidate_shadow._member_edit(path, {path: "MODIFY"}, {"pkg", "tests/pkg"})
