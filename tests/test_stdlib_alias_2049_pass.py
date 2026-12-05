"""#2049: shapes the symlink rule must leave alone (the verdict equals main's)."""

import pytest

from tests.test_stdlib_alias_2049 import INIT, LAUNCHERS, ONE, TWO, L, Link, _gate

UNRELATED = [
    pytest.param(({**INIT, "pkg/v2/util.py": "1"}, {"pkg/app": Link("v2")}), id="Y1-no-stdlib"),
    pytest.param(
        (
            {**INIT, "docs/v1/a.md": "a", "docs/v2/a.md": "b", "docs/latest": Link("v1")},
            {"docs/latest": Link("v2")},
        ),
        id="Y2-docs-retarget",
    ),
    pytest.param(
        ({**INIT, "pkg/v2/email/views.py": "1"}, {"pkg/app": Link("v2")}),
        id="Y3-namespace-stdlib-dir-cannot-shadow",
    ),
]


@pytest.mark.parametrize("launch", LAUNCHERS)
@pytest.mark.parametrize("shape", UNRELATED)
def test_unrelated_link_change_under_launcher_is_accepted(tmp_path, shape, launch):
    base, change = shape
    assert _gate(tmp_path, {**launch, **base}, change, list(change)) == ""


LINKS = [
    pytest.param(({"docs/x": Link("/etc/hosts")}, None), id="O1-absolute"),
    pytest.param(({"vendor/x/bin/tool": Link("/usr/bin/true")}, None), id="O2-absolute-deep"),
    pytest.param(({"a": Link("b"), "b": Link("../out")}, None), id="O3-escape-after-hop"),
    pytest.param(
        ({"docs/latest": Link("v1"), "docs/v1": "1", "docs/v2": "2"}, {"docs/latest": Link("v2")}),
        id="O9-retarget-unrelated",
    ),
    pytest.param(({"pkg/o11": Link("/usr/bin/true")}, None), id="O11-absolute-in-package"),
]


@pytest.mark.parametrize("launch", LAUNCHERS)
@pytest.mark.parametrize("shape", LINKS)
def test_unrelated_links_under_launcher_are_accepted(tmp_path, shape, launch):
    links, change = shape
    base = {**launch, **INIT, "pkg/o.py": ONE, **links}
    change = change or {"pkg/o.py": TWO}
    assert _gate(tmp_path, base, change, list(change)) == ""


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


EDIT_O = {"pkg/o.py": TWO}
CYCLE = {**INIT, "pkg/o.py": ONE, "pkg/x": Link("y"), "pkg/y": Link("x")}


@pytest.mark.parametrize("launch", LAUNCHERS)
def test_closed_link_cycle_reaches_no_code(tmp_path, launch):
    assert _gate(tmp_path, {**launch, **CYCLE}, EDIT_O, list(EDIT_O)) == ""


def test_symlink_to_non_stdlib_member_is_accepted(tmp_path):
    base = {**L, **INIT, "pkg/impl.py": ONE, "pkg/alias.py": Link("impl.py")}
    assert _gate(tmp_path, base, {"pkg/impl.py": TWO}, ["pkg/impl.py"]) == ""


def test_directory_link_to_itself_ends_and_is_accepted(tmp_path):
    base = {**L, **INIT, "pkg/o.py": ONE, "pkg/self": Link(".")}
    assert _gate(tmp_path, base, EDIT_O, list(EDIT_O)) == ""


def test_dangling_stdlib_named_link_with_unrelated_edit_is_accepted(tmp_path):
    base = {**L, **INIT, "pkg/o.py": ONE, "pkg/json.py": Link("missing.py")}
    assert _gate(tmp_path, base, EDIT_O, list(EDIT_O)) == ""


def test_swap_to_identical_content_reaches_the_same_blob(tmp_path):
    base = {**L, **INIT, "pkg/app": Link("v1"), "pkg/v1/json.py": ONE, "pkg/v2/json.py": ONE}
    assert _gate(tmp_path, base, {"pkg/app": Link("v2")}, ["pkg/app"]) == ""


def test_tree_without_any_symlink_is_accepted(tmp_path):
    base = {**L, **INIT, "pkg/o.py": ONE}
    assert _gate(tmp_path, base, EDIT_O, list(EDIT_O)) == ""
