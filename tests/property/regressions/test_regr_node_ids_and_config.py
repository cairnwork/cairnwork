"""Regression tests for fixed bugs in node-id handling, verifier targets, recovery dir names and
pytest-config parsing (task A). Each test names the bug commit it pins; it fails on that commit's
parent and passes on main. Self-contained: imports ``src`` only, no network, no tests/ helpers.
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

# imports of the code under test are made inside each test: the modules and helpers did not all
# exist on a bug commit's parent, and a collection error there would not show the bug

_PROP = settings(max_examples=60, deadline=None)
_NAME = st.from_regex(r"[a-z][a-z0-9_]{0,8}", fullmatch=True)
_PARAM = st.text(alphabet="abc012:-_ /.", min_size=1, max_size=8)


# bug commit 3b883d7a (#1277): a parametrised class or function in a node id hid the target when
# the parameter text held "::" or the class itself was parametrised
@_PROP
@given(mod=_NAME, cls=_NAME, fn=_NAME, cp=_PARAM, fp=_PARAM)
def test_not_run_sees_parametrised_class_and_function(mod, cls, fn, cp, fp) -> None:
    from cairnwork.deferred_tests import not_run

    node = f"tests/{mod}.py::{cls}[{cp}]::{fn}[{fp}]"
    run = SimpleNamespace(outcomes={node: "passed"})
    target = f"tests/{mod}.py::{cls}::{fn}"
    assert not_run([run], {target}) == []


@_PROP
@given(mod=_NAME, fn=_NAME, d=_NAME)
def test_not_run_sees_bracketed_directory_target(mod, fn, d) -> None:
    from cairnwork.deferred_tests import not_run

    target = f"tests[{d}]/{mod}.py::{fn}"
    run = SimpleNamespace(outcomes={target: "passed"})
    assert not_run([run], {target}) == []


# bug commit b6527053 (#714): a target naming one parametrised case did not name its test, so a
# test file whose only tests were covered case by case was reported as not targeted
@_PROP
@given(mod=_NAME, fn=_NAME, case=st.text(alphabet="abc012-_ /.", min_size=1, max_size=10))
def test_target_naming_one_case_names_its_test(mod, fn, case) -> None:
    from cairnwork.deferred_tests import untargeted

    path = f"tests/{mod}.py"
    assert untargeted((path,), (f"{path}::{fn}",), (f"{path}::{fn}[{case}]",)) == ()


@_PROP
@given(mod=_NAME, fn=_NAME, other=_NAME)
def test_one_case_does_not_name_a_different_test(mod, fn, other) -> None:
    from cairnwork.deferred_tests import untargeted

    if other == fn:
        return
    path = f"tests/{mod}.py"
    nodes = (f"{path}::{fn}", f"{path}::{other}")
    assert untargeted((path,), nodes, (f"{path}::{fn}[1]",)) == (path,)


# bug commit 4d02ee39 (#314): recovery did not tie a blackbox clone dir (<attempt>-v-vbb) to its
# attempt, so it was left behind
@_PROP
@given(hexid=st.text(alphabet="0123456789abcdef", min_size=16, max_size=16))
def test_attempt_dirs_ties_blackbox_clone_dir(hexid: str) -> None:
    from cairnwork.proc_cwd import attempt_dirs

    attempt = "a" + hexid
    with tempfile.TemporaryDirectory() as raw:
        root = Path(os.path.realpath(raw))
        names = [attempt, f"{attempt}-v-v0", f"{attempt}-v-vbb", f"{attempt}-b-vbb.x"]
        for name in names:
            (root / name).mkdir()
        (root / f"a{'f' * 16}-v-vbb").mkdir()  # another attempt's clone: never tied
        found = {p.name for p in attempt_dirs([root], attempt)}
    assert found == set(names)


# bug commit 8aafe60b (#947): a pyproject/pytest table of the wrong type was read as "no config",
# so a base with an unreadable pytest table was judged as if it had none
@pytest.mark.parametrize(
    "toml",
    [
        "tool = 1\n",
        "[tool]\npytest = 3\n",
        '[tool.pytest]\nini_options = "x"\n',
        "[tool.pytest]\nini_options = [1]\n",
    ],
)
def test_pyproject_pytest_table_of_wrong_type_is_refused(toml: str) -> None:
    from cairnwork.pytest_config_files import PytestConfigError, _section

    with pytest.raises(PytestConfigError):
        _section(toml, "tool.pytest.ini_options", "toml", "pyproject.toml")


@_PROP
@given(value=st.one_of(st.integers(), st.text(alphabet="abc", max_size=5), st.booleans()))
def test_pytest_toml_scalar_pytest_key_is_refused(value) -> None:
    from cairnwork.pytest_config_files import PytestConfigError, _section

    text = f"pytest = {json.dumps(value)}\n"
    with pytest.raises(PytestConfigError):
        _section(text, "pytest", "toml", "pytest.toml")
