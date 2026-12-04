"""#2049 third independent attack: same-family bypasses of candidate_stdlib_alias.py.

Every case in MUST_LAUNCH is a change after which some standard-library name loads other code (or
no code) than before, so a launcher must refuse it. HONEST_* cases change nothing a host loads and
must pass. Cases the attacker predicted to get through are written as plain assertions."""

import pytest

from tests.test_stdlib_alias_2049 import (
    BLOCK,
    INIT,
    LAUNCHERS,
    ONE,
    TWO,
    Link,
    _gate,
)

PYTHONPATH_A2 = "[pytest]\npythonpath = a2\n"
PYTHONPATH_LIB = "[pytest]\npythonpath = lib\n"
SO = "pkg/lib/__init__.cpython-312-darwin.so"


def _hops(count: int, tail: str) -> dict:
    """pkg/h1 -> h2 -> ... -> h<count> -> tail."""
    return {f"pkg/h{i}": Link(f"h{i + 1}" if i < count else tail) for i in range(1, count + 1)}


def _p(base: dict, change: dict, case_id: str):
    return pytest.param(base, change, id=case_id)


MUST_LAUNCH = [
    # symlink retarget drops a whole sub-directory that held a stdlib-named module
    _p(
        {**INIT, "pkg/app": Link("v1"), "pkg/v1/sub/json.py": ONE, "pkg/v2/other.txt": "x"},
        {"pkg/app": Link("v2")},
        "retarget-drops-subdir-behind-link",
    ),
    # a deleted link that cannot be followed (absolute) lets the sibling json.py win again
    _p(
        {**INIT, "pkg/json": Link("/opt/shadow"), "pkg/json.py": TWO},
        {"pkg/json": None},
        "deleted-unfollowable-link-priority-switch",
    ),
    # the directory holding the linked stdlib name disappears with the link
    _p(
        {**INIT, "pkg/impl.py": ONE, "pkg/lib/json.py": Link("../impl.py")},
        {"pkg/lib/json.py": None},
        "deleted-link-takes-its-directory-along",
    ),
    # exactly 40 links: json.py plus 39 hops still resolve on Linux
    _p(
        {**INIT, "pkg/impl.py": ONE, "pkg/json.py": Link("h1"), **_hops(39, "impl.py")},
        {"pkg/impl.py": TWO},
        "hop-boundary-exactly-40",
    ),
    # macOS folds the NFD spelling of the target onto the NFC directory
    _p(
        {**INIT, "pkg/app": Link("v1"), "pkg/v1/json.py": ONE, "pkg/é/json.py": TWO},
        {"pkg/app": Link("é")},
        "unicode-nfd-target-spelling",
    ),
    # capital dotted I folds to i + combining dot
    _p(
        {**INIT, "pkg/app": Link("v1"), "pkg/v1/json.py": ONE, "pkg/İ/json.py": TWO},
        {"pkg/app": Link("i̇")},
        "turkish-dotted-i-target-spelling",
    ),
    # a member of a real stdlib-named package is a link to code the candidate edits
    _p(
        {**INIT, "pkg/email/__init__.py": "", "pkg/email/mime.py": Link("../impl.py")}
        | {"pkg/impl.py": ONE},
        {"pkg/impl.py": TWO},
        "member-link-in-real-stdlib-package",
    ),
    # a link replaced by a real directory that holds different code
    _p(
        {**INIT, "pkg/app": Link("v1"), "pkg/v1/json.py": ONE},
        {"pkg/app": None, "pkg/app/json.py": TWO},
        "type-change-link-to-real-dir",
    ),
    # a regular module file becomes a link to other code
    _p(
        {**INIT, "pkg/json.py": ONE, "pkg/impl.py": TWO},
        {"pkg/json.py": Link("impl.py")},
        "type-change-file-to-link",
    ),
    # the package marker behind the stdlib-named link is only a compiled form
    _p(
        {**INIT, "pkg/email": Link("lib"), "pkg/lib/__init__.pyc": ONE}
        | {"pkg/lib2/__init__.pyc": TWO},
        {"pkg/email": Link("lib2")},
        "init-pyc-marker-behind-link",
    ),
    _p(
        {**INIT, "pkg/email": Link("lib"), SO: "a", "pkg/lib2/__init__.cpython-312-darwin.so": "b"},
        {"pkg/email": Link("lib2")},
        "init-so-marker-behind-link",
    ),
    # a namespace portion (cannot shadow) becomes a regular package (can)
    _p(
        {**INIT, "pkg/email": Link("ns"), "pkg/ns/mime.py": ONE}
        | {"pkg/reg/__init__.py": "", "pkg/reg/mime.py": ONE},
        {"pkg/email": Link("reg")},
        "namespace-to-regular-package",
    ),
    # a nested stdlib-named sub-package differs behind a non-stdlib link
    _p(
        {**INIT, "pkg/app": Link("v1")}
        | {"pkg/v1/email/__init__.py": "", "pkg/v1/email/mime/__init__.py": ONE}
        | {"pkg/v2/email/__init__.py": "", "pkg/v2/email/mime/__init__.py": TWO},
        {"pkg/app": Link("v2")},
        "nested-stdlib-subpackage-differs",
    ),
    # two links to one directory: only the second is retargeted
    _p(
        {**INIT, "pkg/a1": Link("v1"), "pkg/a2": Link("v1")}
        | {"pkg/v1/json.py": ONE, "pkg/v2/json.py": TWO},
        {"pkg/a2": Link("v2")},
        "two-links-one-retargeted",
    ),
]


@pytest.mark.parametrize("launch", LAUNCHERS)
@pytest.mark.parametrize(("base", "change"), MUST_LAUNCH)
def test_attack3_change_is_refused_under_launcher(tmp_path, base, change, launch):
    assert BLOCK in _gate(tmp_path, {**launch, **base}, change, list(change))


HONEST_LAUNCH = [
    # a stdlib-named directory with no package marker cannot shadow the real package
    _p(
        {**INIT, "pkg/json": Link("bare"), "pkg/bare/x.py": ONE},
        {"pkg/bare/x.py": TWO},
        "namespace-stdlib-dir-link-edit",
    ),
    # 41 links: no host resolves the chain, so nothing is reached
    _p(
        {**INIT, "pkg/impl.py": ONE, "pkg/json.py": Link("h1"), **_hops(40, "impl.py")},
        {"pkg/impl.py": TWO},
        "hop-41-resolves-nowhere",
    ),
    # a trailing slash on a file target is ENOTDIR on every host
    _p(
        {**INIT, "pkg/impl.py": ONE, "pkg/json.py": Link("impl.py/")},
        {"pkg/impl.py": TWO},
        "trailing-slash-on-file-target",
    ),
    # names that only contain a stdlib name
    _p(
        {**INIT, "pkg/impl.py": ONE, "pkg/my_json.py": Link("impl.py")}
        | {"pkg/jsonx.py": Link("impl.py"), "pkg/json_utils.py": Link("impl.py")},
        {"pkg/impl.py": TWO},
        "name-only-contains-stdlib-word",
    ),
    # both directories hold the same stdlib-named module; only an unrelated file differs
    _p(
        {**INIT, "pkg/app": Link("v1"), "pkg/v1/json.py": ONE, "pkg/v1/util.py": ONE}
        | {"pkg/v2/json.py": ONE, "pkg/v2/util.py": TWO},
        {"pkg/app": Link("v2")},
        "retarget-same-stdlib-blob-other-file-differs",
    ),
    # a deleted link no stdlib name reaches
    _p(
        {**INIT, "pkg/impl.py": ONE, "pkg/lib/alias.py": Link("../impl.py")},
        {"pkg/lib/alias.py": None},
        "delete-non-stdlib-link-and-its-directory",
    ),
]


@pytest.mark.parametrize("launch", LAUNCHERS)
@pytest.mark.parametrize(("base", "change"), HONEST_LAUNCH)
def test_attack3_honest_change_is_accepted_under_launcher(tmp_path, base, change, launch):
    assert _gate(tmp_path, {**launch, **base}, change, list(change)) == ""


MUST_NO_LAUNCHER = [
    # SRC spelled in other case is still the src root on a case-insensitive host
    _p(
        {"Src/__init__.py": "", "Src/json.py": Link("../impl.py"), "impl.py": ONE},
        {"impl.py": TWO},
        "src-other-case",
    ),
    # pythonpath names the second of two links to the real directory
    _p(
        {"pytest.ini": PYTHONPATH_A2, "real/__init__.py": "", "real/impl.py": ONE}
        | {"real/json.py": Link("impl.py"), "a1": Link("real"), "a2": Link("real")},
        {"real/impl.py": TWO},
        "pythonpath-second-of-two-links",
    ),
    # a stdlib-named package marker reached through a link, in a directory with no marker
    _p(
        {"tools/email": Link("../lib"), "lib/__init__.py": ONE},
        {"lib/__init__.py": TWO},
        "package-link-in-markerless-directory",
    ),
]


@pytest.mark.parametrize(("base", "change"), MUST_NO_LAUNCHER)
def test_attack3_possible_root_is_refused_without_launcher(tmp_path, base, change):
    assert BLOCK in _gate(tmp_path, base, change, list(change))


HONEST_NO_LAUNCHER = [
    _p(
        {"pytest.ini": PYTHONPATH_LIB, "lib/__init__.py": "", **INIT}
        | {"pkg/json.py": Link("impl.py"), "pkg/impl.py": ONE},
        {"pkg/impl.py": TWO},
        "marked-directory-not-a-configured-root",
    ),
    _p(
        {**INIT, "pkg/email": Link("lib"), "pkg/lib/__init__.py": ONE},
        {"pkg/lib/__init__.py": TWO},
        "package-link-in-marked-directory",
    ),
]


@pytest.mark.parametrize(("base", "change"), HONEST_NO_LAUNCHER)
def test_attack3_marked_directory_is_accepted_without_launcher(tmp_path, base, change):
    assert _gate(tmp_path, base, change, list(change)) == ""
