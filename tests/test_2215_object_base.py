"""#2215 (#1282): the builtin ``object`` as a base names no earlier class of the file."""

from __future__ import annotations

import ast

import pytest

from cairnwork.deferred_nodes import test_functions as derive

_A = "class TestA:\n    def test_a(self):\n        pass\n"
_B = "class TestB({base}):\n    def test_b(self):\n        pass\n"


def _ids(source: str) -> set[str]:
    return set(derive(ast.parse(source))[0])


@pytest.mark.parametrize(
    ("prefix", "base"),
    [
        ("", "object"),
        ("from helpers import Mixin\n", "Mixin"),
        ("import x\n", "object"),
        ('"""An object."""\n', "object"),
    ],
)
def test_a_known_external_base_pulls_in_no_earlier_class(prefix: str, base: str) -> None:
    assert _ids(prefix + _A + _B.format(base=base)) == {"TestA::test_a", "TestB::test_b"}


@pytest.mark.parametrize(
    "prefix",
    [
        "object = make()\n",
        "object: type = make()\n",
        "if FLAG:\n    from helpers import object\n",
        "from helpers import *\n",
        "globals()['object'] = TestA\n",
        "globals().update(object=TestA)\n",
        "import builtins\nbuiltins.object = TestA\n",
        "from builtins import __dict__ as d\nd['object'] = TestA\n",
        "import sys\nsetattr(sys.modules[__name__], 'object', TestA)\n",
        "exec('object = TestA')\n",
        "f.__globals__['object'] = TestA\n",
        "getattr(f, '__globals__')['object'] = TestA\n",
        "import sys\nsys._getframe().f_globals.update(object=TestA)\n",
        "import inspect\ninspect.currentframe().f_globals['object'] = TestA\n",
        "import inspect\ninspect.currentframe().f_locals['obj' + 'ect'] = TestA\n",
        "import importlib\nimportlib.import_module(__name__).object = TestA\n",
        "import t\nt.object = TestA\n",
        "import t\nt.put(__name__, 'object', TestA)\n",
        "import t\nt.put(object=TestA)\n",
        "import t\nt.run(b'object = TestA')\n",
        "import t\ndel t.object\n",
        "for object in BASES:\n    pass\n",
        "with ctx() as object:\n    pass\n",
        "try:\n    pass\nexcept Exception as object:\n    pass\n",
        "def object():\n    pass\n",
        "def f():\n    global object\n    object = make()\n",
        "if (object := make()):\n    pass\n",
        "match make():\n    case object:\n        pass\n",
    ],
)
def test_a_rebound_object_keeps_the_conservative_reading(prefix: str) -> None:
    assert "TestB::test_a" in _ids(prefix + _A + _B.format(base="object"))


@pytest.mark.parametrize(
    "name",
    "globals locals vars exec eval setattr builtins __builtins__ __import__ __dict__ modules"
    " __globals__ f_globals f_locals import_module".split(),
)
@pytest.mark.parametrize(
    "use", ["{}\n", "f.{}\n", "getattr(f, '{}')\n", "from t import {} as g\n", "import {}.x as g\n"]
)
def test_each_way_to_write_a_namespace_is_enough_by_itself(name: str, use: str) -> None:
    # nothing here says "object", so only the name itself can keep the conservative reading
    prefix = "import t as f\n" + use.format(name)
    assert "TestB::test_a" in _ids(prefix + _A + _B.format(base="object"))


@pytest.mark.parametrize(
    "prefix", ["from helpers import object\n", "from helpers import Base as object\n"]
)
def test_an_imported_object_takes_no_init_flag_from_an_earlier_class(prefix: str) -> None:
    # as any imported base: no methods (#1833) and, since #2330, no ``__init__`` flag
    source = prefix + "class TestA:\n    def __init__(self):\n        pass\n"
    source += _B.format(base="object")
    assert derive(ast.parse(source))[1] == frozenset({"TestA"})


def test_object_bound_to_an_earlier_class_is_still_inherited() -> None:
    assert "TestB::test_a" in _ids(_A + "object = TestA\n" + _B.format(base="object"))


@pytest.mark.parametrize("base", ["Unknown", "make_base", "Exception"])
def test_other_unresolved_names_stay_conservative(base: str) -> None:
    assert "TestB::test_a" in _ids(_A + _B.format(base=base))


def test_object_beside_a_real_parent_still_inherits_the_parent() -> None:
    assert "TestB::test_a" in _ids(_A + _B.format(base="TestA, object"))


def test_object_does_not_take_an_earlier_class_init_flag() -> None:
    source = "class TestA:\n    def __init__(self):\n        pass\n" + _B.format(base="object")
    assert derive(ast.parse(source))[1] == frozenset({"TestA"})


@pytest.mark.parametrize(
    ("prefix", "base"), [("", "object"), ("from helpers import Mixin\n", "Mixin")]
)
def test_a_nested_class_with_a_known_external_base_gets_no_phantom(prefix: str, base: str) -> None:
    source = (
        prefix
        + _A
        + "class TestOuter:\n"
        + f"    class TestIn({base}):\n        def test_b(self):\n            pass\n"
    )
    assert _ids(source) == {"TestA::test_a", "TestOuter::TestIn::test_b"}


def test_a_nested_class_with_a_rebound_mixin_stays_conservative() -> None:
    source = (
        "from helpers import Mixin\n"
        + _A
        + "class TestOuter:\n    Mixin = TestA\n"
        + "    class TestIn(Mixin):\n        def test_b(self):\n            pass\n"
    )
    assert "TestOuter::TestIn::test_a" in _ids(source)
