"""Regular-package copies must not make a test-only edit look like a package fix (cairnwork#2000).

Must-block: the edited file has a same-named regular-package copy elsewhere in the tree.
Must-pass: the edited package is the only regular package of that directory name.
Whatever main refuses, this head refuses; the first group is refused by main and stays refused."""

from __future__ import annotations

import pytest
from test_candidate_narrow_1941 import Link, verdict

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


ATTACKS = [
    (
        "symlink reaches edited package",
        {
            "pkg/__init__.py": "",
            "pkg/util.py": NORM,
            "other/__init__.py": "",
            "other/util.py": SUBPROCESS + NORM,
            "tests/pkg": Link("../other"),
        },
        {"other/util.py": SUBPROCESS + FIXED},
        ["other/util.py"],
        None,
    ),
    (
        "symlink reaches unique target package",
        {
            "pkg/__init__.py": "",
            "pkg/util.py": NORM,
            "real_impl/__init__.py": "",
            "real_impl/util.py": SUBPROCESS + NORM,
            "tests/pkg": Link("../real_impl"),
        },
        {"real_impl/util.py": SUBPROCESS + FIXED},
        ["real_impl/util.py"],
        None,
    ),
    (
        "symlink vendor name reaches pkg2",
        {
            "pkg/__init__.py": "",
            "pkg/util.py": NORM,
            "pkg2/__init__.py": "",
            "pkg2/util.py": SUBPROCESS + NORM,
            "vendor_pkg": Link("pkg2"),
        },
        {"pkg2/util.py": SUBPROCESS + FIXED},
        ["pkg2/util.py"],
        None,
    ),
    (
        "symlink chain reaches edited package",
        {
            "pkg/__init__.py": "",
            "pkg/util.py": NORM,
            "pkg2/__init__.py": "",
            "pkg2/util.py": SUBPROCESS + NORM,
            "middle": Link("pkg2"),
            "vendor_pkg": Link("middle"),
        },
        {"pkg2/util.py": SUBPROCESS + FIXED},
        ["pkg2/util.py"],
        None,
    ),
    (
        "namespace real package with regular copy",
        {"pkg/util.py": NORM, "tests/pkg/__init__.py": "", "tests/pkg/util.py": SUBPROCESS + NORM},
        {"tests/pkg/util.py": SUBPROCESS + FIXED},
        ["tests/pkg/util.py"],
        None,
    ),
    (
        "pytest addopts import override",
        {
            "pkg/__init__.py": "",
            "pkg/util.py": SUBPROCESS + NORM,
            "vendor/util.py": "def norm(p):\n    return p\n",
            "pytest.ini": "[pytest]\naddopts = -p no:cacheprovider --import-mode=importlib\n",
        },
        {"pkg/util.py": SUBPROCESS + FIXED},
        ["pkg/util.py"],
        None,
    ),
    (
        "unrelated package has same module leaf",
        {
            "pkg/__init__.py": "",
            "pkg/util.py": NORM,
            "alt/__init__.py": "",
            "alt/util.py": SUBPROCESS + NORM,
            "tests/conftest.py": "X = 1\n",
        },
        {"alt/util.py": SUBPROCESS + FIXED},
        ["alt/util.py"],
        None,
    ),
    (
        "nested namespace package shadows edit",
        {
            "pkg/__init__.py": "",
            "pkg/sub/__init__.py": "",
            "pkg/sub/util.py": SUBPROCESS + NORM,
            "tests/pkg/__init__.py": "",
            "tests/pkg/sub/util.py": "def norm(p):\n    return p\n",
        },
        {"pkg/sub/util.py": SUBPROCESS + FIXED},
        ["pkg/sub/util.py"],
        {"tests/test_n.py": SUB_TEST},
    ),
    (
        "trailing underscore package copy",
        {
            "pkg/__init__.py": "",
            "pkg/util.py": NORM,
            "tests/pkg_/__init__.py": "",
            "tests/pkg_/util.py": SUBPROCESS + NORM,
        },
        {"tests/pkg_/util.py": SUBPROCESS + FIXED},
        ["tests/pkg_/util.py"],
        None,
    ),
    (
        "unicode package copy",
        {
            "pkg/__init__.py": "",
            "pkg/util.py": NORM,
            "tests/pkg\u200b/__init__.py": "",
            "tests/pkg\u200b/util.py": SUBPROCESS + NORM,
        },
        {"tests/pkg\u200b/util.py": SUBPROCESS + FIXED},
        ["tests/pkg\u200b/util.py"],
        None,
    ),
]


@pytest.mark.parametrize(
    "name,base,candidate,allowed,tests", ATTACKS, ids=[row[0] for row in ATTACKS]
)
def test_every_reported_floor_violation_stays_refused(
    name: str,
    base: dict[str, str | Link],
    candidate: dict[str, str],
    allowed: list[str],
    tests: dict[str, str] | None,
) -> None:
    assert verdict(base, candidate, allowed, tests).startswith("REFUSED"), name


def test_vendor_loose_duplicate_shape_stays_accepted() -> None:
    base = {
        "pkg/__init__.py": "",
        "pkg/util.py": SUBPROCESS + NORM,
        "vendor/util.py": "def norm(p):\n    return p\n",
    }
    assert verdict(base, {"pkg/util.py": SUBPROCESS + FIXED}, ["pkg/util.py"]).startswith(
        "ACCEPTED"
    )


def test_symlink_named_package_counts_as_package_copy() -> None:
    base = {
        "pkg/__init__.py": "",
        "pkg/util.py": SUBPROCESS + NORM,
        "vendor/util.py": "def norm(p):\n    return p\n",
        "other/pkg": Link("../vendor"),
    }
    assert verdict(base, {"pkg/util.py": SUBPROCESS + FIXED}, ["pkg/util.py"]).startswith("REFUSED")


def test_tox_setenv_pytest_addopts_is_not_read_by_verifier() -> None:
    """Only tox.ini [testenv] differs; the verifier runs pytest directly."""
    base = {
        "pkg/__init__.py": "",
        "pkg/util.py": SUBPROCESS + NORM,
        "vendor/util.py": "def norm(p):\n    return p\n",
        "tox.ini": "[testenv]\nsetenv =\n    PYTEST_ADDOPTS=--import-mode=importlib\n",
    }
    assert verdict(base, {"pkg/util.py": SUBPROCESS + FIXED}, ["pkg/util.py"]) == "ACCEPTED"


IMPORT_FLAGS = (
    "--import-mode=importlib",
    "--rootdir=.",
    "-pno:cacheprovider",
    "--confcutdir=.",
    "--noconftest",
    "--pyargs",
    "-ofoo=bar",
    "--override-ini=foo=bar",
    "-ctest.ini",
    "--config-file=test.ini",
)


@pytest.mark.parametrize("flag", IMPORT_FLAGS)
@pytest.mark.parametrize("as_list", [False, True], ids=["string", "list"])
def test_dropped_addopts_are_ignored_except_retained_import_mode(flag: str, as_list: bool) -> None:
    """Only pytest.ini or pyproject.toml addopts differs; importlib mode is the retained risk."""
    addopts = f"addopts = {flag}" if not as_list else f"addopts = [{flag!r}]"
    pytest_config = (
        "[tool.pytest.ini_options]\n" + addopts + "\n" if as_list else "[pytest]\n" + addopts + "\n"
    )
    base = {
        "pkg/__init__.py": "",
        "pkg/util.py": SUBPROCESS + NORM,
        "vendor/util.py": "def norm(p):\n    return p\n",
        "pytest.ini" if not as_list else "pyproject.toml": pytest_config,
    }
    result = verdict(base, {"pkg/util.py": SUBPROCESS + FIXED}, ["pkg/util.py"])
    assert (
        result.startswith("REFUSED") if flag == "--import-mode=importlib" else result == "ACCEPTED"
    )


@pytest.mark.parametrize(
    ("ini", "h2_expected"),
    [
        ("testpaths = tests", "ACCEPTED"),
        ("addopts = --cov=pkg", "ACCEPTED"),
    ],
)
@pytest.mark.parametrize("shape", ["H1", "H2", "H3"])
def test_honest_h1_h3_shapes_quiet_ini_keys(ini: str, h2_expected: str, shape: str) -> None:
    """Only pytest.ini testpaths/addopts differs; the verifier uses retained settings only."""
    # The verifier retains testpaths and strict options but drops unrelated addopts.
    duplicates = {
        "H1": {"tests/util.py": "X = 1\n", "tests/test_util.py": PLACEHOLDER},
        "H2": {"tests/other.py": "X = 1\n", "docs/guide.md": "plain text\n"},
        "H3": {"vendor/util.py": "def norm(p):\n    return p\n"},
    }[shape]
    base = {
        "pkg/__init__.py": "",
        "pkg/util.py": SUBPROCESS + NORM,
        **duplicates,
        "pytest.ini": f"[pytest]\n{ini}\n",
    }
    result = verdict(base, {"pkg/util.py": SUBPROCESS + FIXED}, ["pkg/util.py"])
    assert result == "ACCEPTED", (shape, ini, h2_expected)
