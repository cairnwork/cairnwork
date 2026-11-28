"""#1834 review round 1: import-time code reachable through allowed-looking syntax must block."""

import pytest

from cairnwork.static_module import is_static, static_closure

BLOCK = [
    "import d\n@d.wrap\ndef f(): pass\n",
    "import d\n@d\ndef f(): pass\n",
    "import d\nclass A(d.Base): pass\n",
    "import d\nclass A(metaclass=d.Meta): pass\n",
    "import d\nclass A(d): pass\n",
    "import d\ndef f(x=d.value): pass\n",
    "import d\ndef f(x=d[0]): pass\n",
    "import d\ndef f(x: d.T): pass\n",
    "import d\ndef f() -> d[int]: pass\n",
    "import d\nX = d.value\n",
    "import d\nX = d[1]\n",
    "import d\nX = d + 1\n",
    "import d\nX = d == 1\n",
    "import d\nX = d and 1\n",
    "import d\nX = {d}\n",
    "import d\nX = {d: 1}\n",
    "X = 1\nX += 1\n",
    "import pytest\n@pytest.foo.mark\ndef f(): pass\n",
    "import pytest\nX = pytest.mark.a.b(1)\n",
    "import pytest, d\nX = pytest.mark.parametrize('a', [d.v])\n",
    "import pytest, d\nX = pytest.param(d + 1)\n",
    "import pytest\nX = pytest.mark\n.__class__\n",
]

PASS = [
    "X = 1\nY = (1, 'a', [2, {3: 4}])\n",
    "X = -1\nY = 1 + 2\nZ = 1 < 2\n",
    "import os\nimport pytest\n\n\ndef test_a(tmp_path):\n    assert tmp_path\n",
    "import pytest\n\n\n@pytest.mark.parametrize('a', [1, 2])\ndef test_a(a): pass\n",
    "import pytest\n\n\n@pytest.mark.slow\ndef test_a(): pass\n",
    "import pytest\n\n\n@pytest.fixture\ndef f(): pass\n",
    "import pytest\n\n\n@pytest.fixture(scope='module')\ndef f(): pass\n",
    "import pytest\n\nP = [pytest.param(1, marks=pytest.mark.slow)]\n",
    "from pathlib import Path\n\n\ndef test_h(p: Path, q: int = 3) -> None: pass\n",
    "class A:\n    X = 1\n\n    def test_a(self): pass\n",
    "class A(object):\n    pass\n",
]


@pytest.mark.parametrize("src", BLOCK)
def test_dynamic_shapes_are_blocked(src):
    assert is_static(src.encode())[0] is False


@pytest.mark.parametrize("src", PASS)
def test_inert_shapes_pass(src):
    assert is_static(src.encode())[0] is True


def _closure(start, files):
    return static_closure(start, frozenset(files), lambda p: files[p])


def test_relative_import_checks_every_package_init_up_the_chain():
    files = {
        "a/__init__.py": b"import sys\nsys.path.insert(0, 'x')\n",
        "a/b/__init__.py": b"X = 1\n",
        "a/b/t.py": b"from . import u\n",
        "a/b/u.py": b"Y = 1\n",
    }
    assert _closure("a/b/t.py", files) is False


def test_relative_import_with_static_init_chain_passes():
    files = {
        "a/__init__.py": b"X = 1\n",
        "a/b/__init__.py": b"X = 1\n",
        "a/b/t.py": b"from . import u\n",
        "a/b/u.py": b"Y = 1\n",
    }
    assert _closure("a/b/t.py", files) is True
