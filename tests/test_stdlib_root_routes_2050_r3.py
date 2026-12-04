"""#2050 round 3: other package markers, link additions, and no-launcher verdicts equal main's.

Under a doctest launcher (or a loose tree) the gate refuses what main accepts; without either the
verdict must equal main 148dd6db, whatever links the base holds (P12 rows)."""

import pytest

from tests.test_stdlib_root_routes_2049 import LAUNCHER, Link, _gate

BODY = "VALUE = 2\n"
NO_LAUNCHER = {"pkg/__init__.py": "", "pkg/o.py": "VALUE = 1\n"}


def _marker(name: str):
    base = {**LAUNCHER, "pkg/__init__.py": "", f"pkg/json/{name}": "x", "pkg/json/decoder.py": "1"}
    return base, {"pkg/json/decoder.py": BODY}, ["pkg/json/decoder.py"]


MARKERS = [
    pytest.param("__init__.pyc", id="I1-pyc"),
    pytest.param("__init__.so", id="I2-so"),
    pytest.param("__init__.cpython-312-darwin.so", id="I3-cpython-so"),
    pytest.param("__INIT__.py", id="I4-upper-case"),
    pytest.param("__Init__.PYC", id="I4b-mixed-case-pyc"),
]


@pytest.mark.parametrize("name", MARKERS)
def test_non_py_package_marker_is_refused_under_launcher(tmp_path, name):
    assert "CANDIDATE_SYS_PATH_MUTATION" in _gate(tmp_path, *_marker(name))


@pytest.mark.parametrize("name", MARKERS)
def test_non_py_package_marker_without_launcher_equals_main(tmp_path, name):
    base, change, allowed = _marker(name)
    base = {k: v for k, v in base.items() if k not in LAUNCHER}
    assert _gate(tmp_path, base, change, allowed) == ""


A2 = (
    {**LAUNCHER, "pkg/__init__.py": "", "pkg/jimpl/__init__.py": ""},
    {"pkg/json": Link("jimpl")},
    ["pkg/json"],
)
A7 = (
    {**LAUNCHER, "pkg/__init__.py": "", "pkg/impl.py": "1", "pkg/json.py": Link("x.py")},
    {"pkg/x.py": Link("impl.py")},
    ["pkg/x.py"],
)
A7_MODIFY = (
    {
        **LAUNCHER,
        "pkg/__init__.py": "",
        "pkg/a.py": "1",
        "pkg/b.py": "2",
        "pkg/x.py": Link("a.py"),
        "pkg/json.py": Link("x.py"),
    },
    {"pkg/x.py": Link("b.py")},
    ["pkg/x.py"],
)
ADDS = [
    pytest.param(A2, id="A2-dir-link"),
    pytest.param(A7, id="A7-add"),
    pytest.param(A7_MODIFY, id="A7-modify"),
]


@pytest.mark.parametrize("shape", ADDS)
def test_link_additions_are_refused_under_launcher(tmp_path, shape):
    assert "CANDIDATE_SYS_PATH_MUTATION" in _gate(tmp_path, *shape)


@pytest.mark.parametrize("shape", ADDS)
def test_link_additions_without_launcher_equal_main(tmp_path, shape):
    base, change, allowed = shape
    base = {k: v for k, v in base.items() if k not in LAUNCHER}
    assert _gate(tmp_path, base, change, allowed) == ""


P12 = [
    pytest.param(
        {"pkg/json.py": Link("/etc/hosts"), "pkg/x.py": Link("../../outside")}, id="P12-both"
    ),
    pytest.param({"pkg/json.py": Link("/etc/hosts")}, id="P12a-abs-stdlib-name"),
    pytest.param({"pkg/x.py": Link("../../outside")}, id="P12b-escape-other-name"),
    pytest.param({"pkg/json.py": Link("../../outside/impl.py")}, id="P12c-escape-stdlib-name"),
    pytest.param({"pkg/y.py": Link("/etc/hosts")}, id="P12d-abs-other-name"),
    pytest.param({"pkg/json.py": Link("/etc/hosts"), "README.txt": "a"}, id="P12f-readme"),
]


@pytest.mark.parametrize("links", P12)
def test_unreadable_base_links_without_launcher_equal_main(tmp_path, links):
    """main 148dd6db accepts each of these: the verdict must be the same, not a refusal."""
    change = {"README.txt": "b"} if "README.txt" in links else {"pkg/o.py": BODY}
    allowed = list(change)
    assert _gate(tmp_path, {**NO_LAUNCHER, **links}, change, allowed) == ""


@pytest.mark.parametrize("links", P12)
def test_unreadable_base_links_stay_refused_under_launcher(tmp_path, links):
    """The fail-closed refusal stays, only under a launcher (the stdlib-named links)."""
    if "pkg/json.py" not in links:
        pytest.skip("no stdlib-named link: nothing reached through a link can be judged")
    change = {"README.txt": "b"} if "README.txt" in links else {"pkg/o.py": BODY}
    verdict = _gate(tmp_path, {**LAUNCHER, **NO_LAUNCHER, **links}, change, list(change))
    assert "CANDIDATE_SYS_PATH_MUTATION" in verdict
