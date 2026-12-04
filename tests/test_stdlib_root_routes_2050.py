"""#2050 (round 2 of #2049): under a doctest launcher, link chains, intermediate directory links,
root links and escaping links are followed to the real file (must-block); submodules and link
views are refused only under a launcher or loose override, and non-module files under a
stdlib-named package pass (must-pass)."""

import pytest

from tests.test_stdlib_root_routes_2049 import LAUNCHER, Link, _gate

# must-block: under a doctest launcher the edited file is reached through a stdlib-named link
MUST_BLOCK = [
    pytest.param(
        {
            **LAUNCHER,
            "pkg/__init__.py": "",
            "pkg/impl.py": "VALUE = 1\n",
            "pkg/mid.py": Link("impl.py"),
            "pkg/json.py": Link("mid.py"),
        },
        {"pkg/impl.py": "VALUE = 2\n"},
        ["pkg/impl.py"],
        id="chain-B1",
    ),
    pytest.param(
        {
            **LAUNCHER,
            "pkg/__init__.py": "",
            "pkg/real/impl.py": "VALUE = 1\n",
            "pkg/lib": Link("real"),
            "pkg/json.py": Link("lib/impl.py"),
        },
        {"pkg/real/impl.py": "VALUE = 2\n"},
        ["pkg/real/impl.py"],
        id="target-through-dir-link-B2",
    ),
    pytest.param(
        {
            **LAUNCHER,
            "pkg/__init__.py": "",
            "pkg/real/__init__.py": "",
            "pkg/other/decoder.py": "VALUE = 1\n",
            "pkg/real/decoder.py": Link("../other/decoder.py"),
            "pkg/json": Link("real"),
        },
        {"pkg/other/decoder.py": "VALUE = 2\n"},
        ["pkg/other/decoder.py"],
        id="dir-link-to-file-link-B3",
    ),
    pytest.param(
        {**LAUNCHER, "__init__.py": "", "json": Link(".")},
        {"__init__.py": "VALUE = 2\n"},
        ["__init__.py"],
        id="root-dot-link-C",
    ),
    pytest.param(
        {
            **LAUNCHER,
            "__init__.py": "",
            "pkg/__init__.py": "",
            "pkg/json": Link(".."),
            "core.py": "VALUE = 1\n",
        },
        {"core.py": "VALUE = 2\n"},
        ["core.py"],
        id="parent-link-to-root-C1",
    ),
    pytest.param(
        {
            **LAUNCHER,
            "pkg/__init__.py": "",
            "pkg/impl.py": "VALUE = 1\n",
            "pkg/json.py": Link("../../escape/pkg/impl.py"),
        },
        {"pkg/impl.py": "VALUE = 2\n"},
        ["pkg/impl.py"],
        id="escaping-link-D1",
    ),
    pytest.param(
        {
            **LAUNCHER,
            "pkg/__init__.py": "",
            "pkg/impl.py": "VALUE = 1\n",
            "pkg/json.py": Link("/nonexistent/pkg/impl.py"),
        },
        {"pkg/impl.py": "VALUE = 2\n"},
        ["pkg/impl.py"],
        id="absolute-link-D1b",
    ),
    pytest.param(
        {
            **LAUNCHER,
            "email/__init__.py": "",
            "email/parser.py": "VALUE = 1\n",
        },
        {"email/parser.py": "VALUE = 2\n"},
        ["email/parser.py"],
        id="stdlib-named-file-A1",
    ),
    pytest.param(
        {
            **LAUNCHER,
            "src/asyncio/__init__.py": "",
            "src/asyncio/subprocess.py": "VALUE = 1\n",
        },
        {"src/asyncio/subprocess.py": "VALUE = 2\n"},
        ["src/asyncio/subprocess.py"],
        id="stdlib-named-under-src-A2",
    ),
    pytest.param(
        {
            **LAUNCHER,
            "pkg/__init__.py": "",
            "pkg/http/__init__.py": "",
            "pkg/http/sub/json/__init__.py": "",
            "pkg/http/sub/json/decoder.py": "VALUE = 1\n",
        },
        {"pkg/http/sub/json/decoder.py": "VALUE = 2\n"},
        ["pkg/http/sub/json/decoder.py"],
        id="nested-package-A3",
    ),
]

# must-pass: no launcher and no loose override
MUST_PASS = [
    pytest.param(
        {"test/__init__.py": "", "test/test_a.py": "VALUE = 1\n"},
        {"test/test_a.py": "VALUE = 2\n"},
        ["test/test_a.py"],
        id="root-test-package-edit-N1",
    ),
    pytest.param(
        {"test/__init__.py": "", "test/test_a.py": "VALUE = 1\n"},
        {"test/test_b.py": "VALUE = 3\n"},
        ["test/test_b.py"],
        id="root-test-package-add-N2",
    ),
    pytest.param(
        {"src/email/__init__.py": "", "src/email/views.py": "VALUE = 1\n"},
        {"src/email/views.py": "VALUE = 2\n"},
        ["src/email/views.py"],
        id="src-email-views-N3",
    ),
    pytest.param(
        {"app/calendar/__init__.py": "", "app/calendar/views.py": "VALUE = 1\n"},
        {"app/calendar/views.py": "VALUE = 2\n"},
        ["app/calendar/views.py"],
        id="app-calendar-no-app-marker-N4",
    ),
    pytest.param(
        {
            "src/pkg/__init__.py": "",
            "src/pkg/x.py": "VALUE = 1\n",
            "test/fixtures/pkg": Link("../../src/pkg"),
        },
        {"src/pkg/x.py": "VALUE = 2\n"},
        ["src/pkg/x.py"],
        id="non-package-test-dir-link-O3",
    ),
    pytest.param(
        {
            "Pkg/__init__.py": "",
            "Pkg/impl.py": "VALUE = 1\n",
            "Pkg/json.py": Link("impl.py"),
        },
        {"Pkg/impl.py": "VALUE = 2\n"},
        ["Pkg/impl.py"],
        id="mixed-case-link-O4",
    ),
]

# must-pass even under a launcher: a non-module file under a stdlib-named package
NON_MODULE = [
    pytest.param("myapp/email/templates/welcome.html", id="html-O1"),
    pytest.param("myapp/email/README.md", id="md-O1"),
    pytest.param("myapp/email/schema.json", id="json-O1"),
    pytest.param("myapp/email/py.typed", id="py-typed-O1"),
]


@pytest.mark.parametrize(("base", "change", "allowed"), MUST_BLOCK)
def test_stdlib_link_or_submodule_is_refused_under_launcher(tmp_path, base, change, allowed):
    assert "CANDIDATE_SYS_PATH_MUTATION" in _gate(tmp_path, base, change, allowed)


@pytest.mark.parametrize(("base", "change", "allowed"), MUST_PASS)
def test_submodule_and_link_view_without_launcher_is_allowed(tmp_path, base, change, allowed):
    assert _gate(tmp_path, dict(base), change, allowed) == ""


@pytest.mark.parametrize("path", NON_MODULE)
def test_non_module_file_under_stdlib_package_is_allowed_under_launcher(tmp_path, path):
    base = {**LAUNCHER, "myapp/__init__.py": "", "myapp/email/__init__.py": "", path: "a\n"}
    assert _gate(tmp_path, base, {path: "b\n"}, [path]) == ""
