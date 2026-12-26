"""Property: a nested candidate file that a trusted test can end up importing is refused.

Sources: ed2b770476 (#1573, indirect imports in a test file), eb089b37ce (#1610, an unrecognised
test file imports anything), 0c7ff43db1 (#1148/#1172, a modified unique module outside an import
root), e43ae7c967 (#1242, pytest_plugins in a test module), e71456605a (#1714, NFC/NFD).
"""

from __future__ import annotations

import unicodedata

import pytest
from conftest import commit_change, git
from hypothesis import given
from hypothesis import strategies as st
from namespace_site import make_site
from prop6_common import NAMES, PROP, changed, scratch

from cairnwork import candidate_sys_path
from cairnwork.candidate_shadow import find_shadow_file
from cairnwork.workspace import CandidateRejected

# how a test file can reach helperx without ``import helperx``
ROUTES = {
    "getattr": "import importlib\nmod = getattr(importlib, 'import_module')('{h}')\n",
    "wrapped": "import importlib\nmod = [importlib.import_module][0]('{h}')\n",
    "runpy": "import runpy\nmod = runpy.run_module('{h}')\n",
    "pkgutil": "import pkgutil\nmod = pkgutil.resolve_name('{h}')\n",
    "renamed": "from importlib import import_module as load\nmod = load('{h}')\n",
}
UNRECOGNISED = {
    "pickle": "import pickle\nmod = pickle\n",
    "timeit": "import timeit\nmod = timeit\n",
    "exec_text": "exec(source)\nmod = 1\n",
    "attrgetter": "import operator\nmod = operator.attrgetter('x')\n",
    "builtins_value": "import builtins\nmod = builtins.exec\n",
}


def _nested_helper_is_refused(test_source, helper):
    with scratch() as repo:
        commit_change(repo, {"tests/test_h.py": test_source + "def test_h():\n    assert mod\n"})
        base = git(repo, "rev-parse", "HEAD")
        commit = commit_change(
            repo,
            {
                "src/a.py": "import sys\nx = 1\nsys.path.insert(0, 'vendor')\n",
                f"vendor/{helper}.py": "V = 1\n",
            },
        )
        with pytest.raises(CandidateRejected) as got:
            candidate_sys_path.refuse_new_sys_path_mutation(
                repo, base, commit, changed(repo, base, commit)
            )
    assert got.value.code == "CANDIDATE_SYS_PATH_MUTATION"


@pytest.mark.parametrize("route", sorted(ROUTES))
@PROP
@given(helper=NAMES)
def test_an_indirect_import_route_in_a_test_fails_closed(route, helper):
    _nested_helper_is_refused(ROUTES[route].format(h=helper), helper)


@pytest.mark.parametrize("form", sorted(UNRECOGNISED))
@PROP
@given(helper=NAMES)
def test_an_unrecognised_test_file_fails_closed(form, helper):
    _nested_helper_is_refused(UNRECOGNISED[form], helper)


@PROP
@given(module=NAMES, folder=NAMES.filter(lambda n: n not in ("src", "lib")))
def test_a_modified_unique_module_outside_an_import_root_is_a_shadow(module, folder):
    path = f"{folder}/{module}.py"
    with scratch() as repo:
        commit = commit_change(repo, {path: "X = 1\n", "tests/test_t.py": f"import {module}\n"})
        assert find_shadow_file(repo, commit, changed={path: "MODIFY"}) == path


@pytest.mark.parametrize("form", ["str", "list", "tuple"])
@PROP
@given(name=NAMES)
def test_a_test_module_cannot_load_a_changed_plugin(name, form):
    from cairnwork.conftest_check import check_conftests
    from cairnwork.deferred_overlay import TestCommitRejected

    plugin = f"tests.{name}"
    value = {"str": f"'{plugin}'", "list": f"['{plugin}']", "tuple": f"('{plugin}',)"}[form]
    paths = ["tests/test_case.py", f"tests/{name}.py"]
    with scratch() as repo:
        base = git(repo, "rev-parse", "HEAD")
        commit = commit_change(
            repo,
            {
                paths[0]: f"pytest_plugins = {value}\ndef test_case():\n    pass\n",
                paths[1]: "def pytest_collection_modifyitems(items):\n    pass\n",
            },
        )
        with pytest.raises(TestCommitRejected) as got:
            check_conftests(repo, base, commit, paths)
    assert got.value.code == "TEST_COMMIT_CONFTEST_STATIC"


@pytest.fixture(scope="module")
def python(tmp_path_factory):
    return make_site(tmp_path_factory.mktemp("prop6-site"))


@pytest.mark.parametrize("base_form", ["NFC", "NFD"])
@PROP
@given(name=NAMES, letter=st.sampled_from("éèöüñå"))
def test_a_namespace_shadow_is_seen_in_either_unicode_spelling(python, name, letter, base_form):
    from cairnwork.namespace_shadow import namespace_shadows

    other = "NFD" if base_form == "NFC" else "NFC"
    listed = unicodedata.normalize(base_form, f"{name}{letter}")
    path = f"src/{unicodedata.normalize(other, f'{name}{letter}')}/oracle.py"
    with scratch() as repo:
        git(repo, "config", "core.precomposeunicode", "false")
        base = commit_change(repo, {f"tests/{listed}/oracle.py": "x = 1\n"})
        found = namespace_shadows(
            (path,),
            ("src", ""),
            ("tests",),
            frozenset(),
            repo=repo,
            base_commit=base,
            python=python,
            allow_deletions=False,
        )
    assert found == {path}
