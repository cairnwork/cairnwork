"""#2326/#2338 and #2320 as properties: an import is trusted only while nothing else binds its name.

Whether a file binds the name some other way is known from how the file was put together, not read
back from the source. Run-time writes (``setattr``, ``conftest.py``) are out of scope: xfail in
``tests/test_imported_test_name_938.py``.
"""

from __future__ import annotations

import ast
import importlib.machinery
from pathlib import Path
from unittest import mock

import inv_profiles  # noqa: F401
from hypothesis import example, given, settings
from hypothesis import strategies as st

from cairnwork.candidate_alias import runtime_shadow_added
from cairnwork.deferred_nodes import hidden_tests, local_names

HELPERS = (
    ("unittest", "TestCase"),
    ("django.test", "TestCase"),
    ("pytest", "TestReport"),
    ("_pytest.reports", "TestReport"),
    ("fastapi.testclient", "TestClient"),
    ("starlette.testclient", "TestClient"),
)
BINDINGS = (  # each binds {n} by something other than an exempt import under its own name
    "class {n}:\n    pass",
    "def {n}():\n    pass",
    "async def {n}():\n    pass",
    "{n} = make()",
    "{n} = None",
    "{n}, rest = make()",
    "{n}: type",
    "{n} += make()",
    "del {n}",
    "print(({n} := make()))",
    "for {n} in make():\n    pass",
    "with make() as {n}:\n    pass",
    "try:\n    pass\nexcept Exception as {n}:\n    pass",
    "match make():\n    case {n}:\n        pass",
    "match make():\n    case [*{n}]:\n        pass",
    "match make():\n    case {{**{n}}}:\n        pass",
    "def f():\n    global {n}",
    "from shared_checks import {n}",
    "from .near import {n}",
    "from shared_checks import thing as {n}",
    "import {n}",
    "import {n}.sub",
    "import shared_checks as {n}",
    "from shared_checks import *",
)
WRAPS = (  # where a statement may stand; none of them takes its binding away
    "{s}",
    "if flag:\n{i}",
    "try:\n{i}\nexcept ImportError:\n    pass",
    "for _ in rows:\n{i}",
    "with ctx():\n{i}",
    "def helper():\n{i}",
    "class Box:\n{i}",
)


# enough to draw every binding form; AST only, so cheap
_MANY = settings(max_examples=max((settings.default or settings()).max_examples, 400))


def _wrap(statement: str, wrap: str) -> str:
    return wrap.format(s=statement, i="    " + statement.replace("\n", "\n    "))


def _file(parts: list[str]) -> ast.Module:
    return ast.parse("\n".join(parts) + "\n")


_wraps = st.lists(st.sampled_from(WRAPS), max_size=2)
_others = st.lists(
    st.tuples(st.sampled_from(BINDINGS), st.booleans(), _wraps, st.booleans()), max_size=4
)


def _nest(statement: str, wraps: list[str]) -> str:
    for wrap in wraps:
        statement = _wrap(statement, wrap)
    return statement


@_MANY
@given(helper=st.sampled_from(HELPERS), block=st.sampled_from(WRAPS[:5]), others=_others)
@example(helper=HELPERS[2], block="{s}", others=[(BINDINGS[0], True, [], True)])
@example(helper=HELPERS[4], block="{s}", others=[(BINDINGS[-1], False, [], False)])
def test_an_exempt_import_counts_exactly_when_the_file_binds_its_name_another_way(
    helper: tuple[str, str], block: str, others: list
) -> None:
    module, name = helper
    statement = f"from {module} import {name}"
    before, after, taken = [], [], False
    for form, same, wraps, first in others:
        (before if first else after).append(_nest(form.format(n=name if same else "other"), wraps))
        taken = taken or same or form.endswith("import *")
    tree = _file([*before, _wrap(statement, block), *after])
    wanted = ast.dump(ast.parse(statement).body[0])
    found = hidden_tests(tree, frozenset({"shared_checks"}))
    assert (wanted in found) is taken, ast.unparse(tree)


_segment = st.text(alphabet="abcxyz_", min_size=1, max_size=6)
_suffix = st.sampled_from([*importlib.machinery.all_suffixes(), ".pyc", ".abi3.so"])


@given(
    helper=st.sampled_from(HELPERS),
    dirs=st.lists(_segment, max_size=3),
    suffix=st.one_of(_suffix, st.sampled_from(["", "/data.txt"])),
    noise=st.lists(_segment.map(lambda s: f"{s}.txt"), max_size=3),
)
@example(helper=HELPERS[4], dirs=[], suffix=".cpython-312-darwin.so", noise=[])
@example(helper=HELPERS[4], dirs=["vendor"], suffix="", noise=[])
def test_a_tree_that_can_supply_the_module_takes_its_exemption(
    helper: tuple[str, str], dirs: list[str], suffix: str, noise: list[str]
) -> None:
    """Module file, extension, sourceless ``.pyc``, directory or suffix-less link, at any depth."""
    module, name = helper
    top = module.split(".")[0]
    statement = f"from {module} import {name}"
    listing = "\0".join([*noise, "/".join([*dirs, top + suffix])]).encode()
    with mock.patch("cairnwork.deferred_nodes.run_git_bytes", return_value=listing):
        local = local_names(Path("."), "HEAD")
    wanted = ast.dump(ast.parse(statement).body[0])
    assert wanted in hidden_tests(_file([statement]), local)
    assert wanted not in hidden_tests(_file([statement]), frozenset())


REAL_OS = ("import os", "import os.path")
NOT_OS = (  # each leaves ``os`` possibly something other than the module
    "import helpers as os",
    "import os.path as os",
    "from helpers import os",
    "os = something",
    "del os",
    "def f(os):\n    pass",
    "def os():\n    pass",
    "for os in items:\n    pass",
    "def g():\n    global os",
    "match x:\n    case {**os}:\n        pass",
)
OS_READS = ("os.getcwd()", "home = os.getenv('HOME')", "os.fdopen(3)")
OS_WRITES = ("os.rename('a', 'b')", "os.replace('a', 'b')", "os.open('f', 0)", "os.fdopen(3, 'w')")
_imports = st.lists(
    st.tuples(st.sampled_from(REAL_OS), st.sampled_from(WRAPS[:5])), min_size=1, max_size=3
)


def _flagged(imports: list[tuple[str, str]], middle: list[str], call: str) -> bool:
    lines = ["import sys", *(_wrap(s, w) for s, w in imports), *middle, call]
    source = "\n".join([*lines, "sys.path.insert(0, 'lib')", ""])
    return runtime_shadow_added(None, source.encode())


@given(imports=_imports, call=st.sampled_from(OS_READS))
@example(imports=[("import os", "{s}"), ("import os.path", "{s}")], call=OS_READS[0])
@example(imports=[("import os", "if flag:\n{i}")] * 2, call=OS_READS[0])
def test_a_read_through_os_is_allowed_only_with_a_module_body_import(
    imports: list[tuple[str, str]], call: str
) -> None:
    direct = any(wrap == "{s}" for _, wrap in imports)
    assert _flagged(imports, [], call) is not direct


@_MANY
@given(
    imports=_imports,
    other=st.sampled_from(NOT_OS),
    wraps=_wraps,
    call=st.sampled_from(OS_READS),
)
@example(imports=[("import os", "{s}")] * 2, other=NOT_OS[0], wraps=[], call=OS_READS[0])
def test_any_other_binding_of_os_keeps_its_reads_refused(
    imports: list[tuple[str, str]], other: str, wraps: list[str], call: str
) -> None:
    assert _flagged(imports, [_nest(other, wraps)], call) is True


@given(imports=_imports, wraps=_wraps, call=st.sampled_from(OS_READS))
def test_a_copy_module_taking_the_name_after_a_body_import_keeps_reads_refused(
    imports: list[tuple[str, str]], wraps: list[str], call: str
) -> None:
    other = _nest("import shutil as os", wraps)
    assert _flagged([("import os", "{s}"), *imports], [other], call) is True


@given(imports=_imports, call=st.sampled_from(OS_WRITES))
def test_a_write_through_a_reimported_os_is_refused(
    imports: list[tuple[str, str]], call: str
) -> None:
    assert _flagged(imports, [], call) is True
