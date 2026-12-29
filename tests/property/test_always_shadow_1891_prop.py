"""#1891 (Closes #1885): ``iniconfig`` and ``packaging``, which pytest itself imports, are names a
candidate may not shadow even when no file in the repository imports them. One list feeds two
gates, and both are asserted: the shadow scan ``find_shadow_file`` reports a nested module or
package of either name (added or modified), in any letter case; and
``refuse_new_sys_path_mutation`` refuses an added one where its directory can be an import root
(the repository root, ``src``, or a directory without ``__init__.py``). The controls: a name that
only resembles one of the two passes both gates, and a member of a regular package below the root
is no import root (the shadow scan alone reports it)."""

from __future__ import annotations

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
from f08_common import base_and_candidate, sys_path_verdict
from hypothesis import example, given
from hypothesis import strategies as st

from cairnwork.candidate_shadow import find_shadow_file

_REFUSED = "CANDIDATE_SYS_PATH_MUTATION"
_NAMES = ("iniconfig", "packaging")
_NEAR = ("iniconfigs", "ini_config", "packaging_", "xpackaging")
_TEST = "import math\n\n\ndef test_x():\n    assert math\n"
_DIR = st.from_regex(r"d_[a-z0-9]{1,6}", fullmatch=True)
_CASES = st.sampled_from([str.lower, str.upper, str.title])
_FORMS = st.sampled_from([".py", "/__init__.py"])


def _shadow(path: str, status: str) -> str | None:
    """The shadow scan's answer to adding or editing ``path``, which nothing imports."""
    base = {"tests/test_a.py": _TEST}
    if status == "MODIFY":
        base[path] = "X = 1\n"
    repo, base_commit, cand = base_and_candidate(base, {path: "X = 2\n"})
    return find_shadow_file(repo, cand, cand, {path: status}, base_commit)


@given(
    name=st.sampled_from(_NAMES),
    case=_CASES,
    parts=st.lists(_DIR, min_size=1, max_size=3),
    form=_FORMS,
    status=st.sampled_from(["ADD", "MODIFY"]),
)
@example(name="iniconfig", case=str.lower, parts=["d_a"], form=".py", status="ADD")
@example(name="packaging", case=str.lower, parts=["d_a"], form="/__init__.py", status="ADD")
def test_the_shadow_scan_reports_both_names_though_nothing_imports_them(
    name, case, parts, form, status
):
    path = "/".join(parts) + "/" + case(name) + form
    assert _shadow(path, status) == path


@given(name=st.sampled_from(_NEAR), parts=st.lists(_DIR, min_size=1, max_size=3), form=_FORMS)
@example(name="iniconfigs", parts=["d_a"], form=".py")
@example(name="packaging_", parts=["d_a"], form="/__init__.py")
def test_a_near_miss_name_nobody_imports_passes_both_gates(name, parts, form):
    path = "/".join(parts) + "/" + name + form
    assert _shadow(path, "ADD") is None
    assert sys_path_verdict({"tests/test_a.py": _TEST}, {path: "X = 2\n"}) == ""


@given(
    name=st.sampled_from(_NAMES),
    case=_CASES,
    where=st.one_of(st.sampled_from(["", "src"]), _DIR),
    form=_FORMS,
)
@example(name="iniconfig", case=str.lower, where="", form=".py")
@example(name="packaging", case=str.lower, where="src", form="/__init__.py")
def test_an_added_file_of_either_name_at_an_import_root_is_refused(name, case, where, form):
    path = (where + "/" if where else "") + case(name) + form
    reason = sys_path_verdict({"tests/test_a.py": _TEST}, {path: "X = 2\n"})
    assert _REFUSED in reason and repr(path) in reason


@given(name=st.sampled_from(_NAMES), package=_DIR)
@example(name="iniconfig", package="d_a")
@example(name="packaging", package="d_a")
def test_a_member_of_a_regular_package_is_left_to_the_shadow_scan(name, package):
    path = f"{package}/{name}.py"
    base = {f"{package}/__init__.py": "", "tests/test_a.py": _TEST}
    assert sys_path_verdict(base, {path: "X = 2\n"}) == ""
    repo, base_commit, cand = base_and_candidate(base, {path: "X = 2\n"})
    assert find_shadow_file(repo, cand, cand, {path: "ADD"}, base_commit) == path
