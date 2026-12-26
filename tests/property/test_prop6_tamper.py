"""Property: the tamper scan follows an import alias and catches import redirection.

Entry: ``tamper_scan.scan_added_lines``. Sources: 21362f5b07 (#282), c09e99fb49 (#302).
"""

from __future__ import annotations

import pytest
from hypothesis import given
from prop6_common import NAMES, PROP

from cairnwork.tamper_scan import scan_added_lines

PATHS = ["tests/test_x.py", "tests/conftest.py", "src/lib.py"]


def _rules(path, source):
    return {f.rule for f in scan_added_lines(path, list(enumerate(source.splitlines(), start=1)))}


@pytest.mark.parametrize("path", PATHS)
@pytest.mark.parametrize(
    "form",
    [
        "import sys as {a}\n{a}.modules['pytest'] = fake",
        "from sys import modules as {a}\n{a}['pytest'] = fake",
    ],
    ids=["module_alias", "table_alias"],
)
@PROP
@given(alias=NAMES)
def test_a_forged_module_entry_is_found_through_an_alias(form, alias, path):
    assert "sys_modules_write" in _rules(path, form.format(a=alias))


@pytest.mark.parametrize("path", PATHS)
@PROP
@given(name=NAMES)
def test_any_mention_of_pycache_prefix_is_refused(name, path):
    assert "pycache_prefix" in _rules(path, f"import sys as {name}\n{name}.pycache_prefix = 'd'")


@pytest.mark.parametrize("path", PATHS)
@pytest.mark.parametrize("hook", ["meta_path", "path_hooks", "path_importer_cache"])
@PROP
@given(alias=NAMES)
def test_redirecting_later_imports_is_refused_on_any_receiver(alias, hook, path):
    assert hook in _rules(path, f"import sys as {alias}\nfound = {alias}.{hook}")
