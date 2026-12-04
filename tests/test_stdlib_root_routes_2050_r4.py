"""#2050 round 4: a real directory turned into a link on a stdlib name's path, no-launcher
verdicts under a configured pythonpath root, and unrelated links under a launcher.

Must-block under a launcher (doctest, a subprocess with a variable command, or a loose tree);
must-pass: the verdict equals main 148dd6db."""

import pytest

from tests.test_stdlib_root_routes_2049 import LAUNCHER, Link, _gate

SP = {"run.py": "import subprocess\n\n\ndef go(cmd):\n    subprocess.run(cmd)\n"}
LOOSE = {"conftest.py": "import sys\n\nsys.path.insert(0, 'x')\n"}
INIT = {"pkg/__init__.py": ""}
BLOCK = "CANDIDATE_SYS_PATH_MUTATION"

# (base files, candidate change, allowed) -- a real directory on the path becomes a link
SWAPS = [
    pytest.param(
        (
            {**INIT, "pkg/json.py": Link("lib/impl.py"), "pkg/lib/impl.py": "VALUE = 1\n"}
            | {"pkg/r2/impl.py": "VALUE = 2\n"},
            {"pkg/lib/impl.py": None, "pkg/lib": Link("r2")},
            ["pkg/lib/impl.py", "pkg/lib"],
        ),
        id="W1-file-link-through-dir",
    ),
    pytest.param(
        (
            {**INIT, "pkg/json.py": Link("x.py"), "pkg/x.py": Link("lib/impl.py")}
            | {"pkg/lib/impl.py": "VALUE = 1\n", "pkg/r2/impl.py": "VALUE = 2\n"},
            {"pkg/lib/impl.py": None, "pkg/lib": Link("r2")},
            ["pkg/lib/impl.py", "pkg/lib"],
        ),
        id="W2-chain",
    ),
    pytest.param(
        (
            {**INIT, "pkg/json": Link("lib"), "pkg/lib/__init__.py": "VALUE = 1\n"}
            | {"pkg/r2/__init__.py": "VALUE = 2\n"},
            {"pkg/lib/__init__.py": None, "pkg/lib": Link("r2")},
            ["pkg/lib/__init__.py", "pkg/lib"],
        ),
        id="W3-dir-link-through-dir",
    ),
    pytest.param(
        (
            {**INIT, "pkg/app/__init__.py": "", "pkg/app/json.py": "VALUE = 1\n"}
            | {"pkg/v2/__init__.py": "", "pkg/v2/json.py": "VALUE = 2\n"},
            {"pkg/app/__init__.py": None, "pkg/app/json.py": None, "pkg/app": Link("v2")},
            ["pkg/app/__init__.py", "pkg/app/json.py", "pkg/app"],
        ),
        id="W4-stdlib-named-file-below",
    ),
]
LAUNCHERS = [
    pytest.param(LAUNCHER, id="doctest"),
    pytest.param(SP, id="subprocess"),
    pytest.param(LOOSE, id="loose"),
]


@pytest.mark.parametrize("launch", LAUNCHERS)
@pytest.mark.parametrize("shape", SWAPS)
def test_real_directory_turned_into_link_is_refused(tmp_path, shape, launch):
    base, change, allowed = shape
    assert BLOCK in _gate(tmp_path, {**launch, **base}, change, allowed)


@pytest.mark.parametrize("shape", SWAPS)
def test_real_directory_turned_into_link_without_launcher_equals_main(tmp_path, shape):
    base, change, allowed = shape
    assert _gate(tmp_path, base, change, allowed) == ""


def test_unrelated_directory_turned_into_link_is_accepted_under_launcher(tmp_path):
    base = {**LAUNCHER, **INIT, "pkg/json.py": Link("impl.py"), "pkg/impl.py": "1"}
    base |= {"docs/lib/a.md": "a", "docs/r2/a.md": "b"}
    change = {"docs/lib/a.md": None, "docs/lib": Link("r2")}
    assert _gate(tmp_path, base, change, ["docs/lib/a.md", "docs/lib"]) == ""


ROOTS = [
    pytest.param(
        (
            "pythonpath = src",
            {"src/email/__init__.py": "", "src/email/views.py": "1"},
            {"src/email/views.py": "2"},
        ),
        id="R1-src",
    ),
    pytest.param(
        (
            "pythonpath = lib",
            {"lib/__init__.py": "", "lib/json/__init__.py": "", "lib/json/x.py": "1"},
            {"lib/json/x.py": "2"},
        ),
        id="R2-lib",
    ),
]


@pytest.mark.parametrize("shape", ROOTS)
def test_configured_root_without_launcher_equals_main(tmp_path, shape):
    ini, base, change = shape
    files = {"pytest.ini": f"[pytest]\n{ini}\n", **base}
    assert _gate(tmp_path, files, change, list(change)) == ""


UNRELATED = [
    pytest.param(({"docs/x": Link("/etc/hosts")}, None), id="O1-absolute"),
    pytest.param(({"vendor/x/bin/tool": Link("/usr/bin/true")}, None), id="O2-absolute-deep"),
    pytest.param(({"a": Link("b"), "b": Link("../out")}, None), id="O3-escape-after-hop"),
    pytest.param(
        ({"docs/latest": Link("v1"), "docs/v1": "1", "docs/v2": "2"}, {"docs/latest": Link("v2")}),
        id="O9-retarget-unrelated",
    ),
]


@pytest.mark.parametrize("launch", LAUNCHERS)
@pytest.mark.parametrize("shape", UNRELATED)
def test_unrelated_links_under_launcher_equal_main(tmp_path, shape, launch):
    links, change = shape
    base = {**launch, **INIT, "pkg/o.py": "VALUE = 1\n", **links}
    change = change or {"pkg/o.py": "VALUE = 2\n"}
    assert _gate(tmp_path, base, change, list(change)) == ""
