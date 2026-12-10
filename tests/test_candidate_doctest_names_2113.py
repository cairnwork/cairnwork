"""#2113 round 4: ``super()`` dunders, key-built namespace writes and gitlink link ends."""

import ast

import pytest

from cairnwork.candidate_doctest_names import tree_unsafe

UNSAFE = {
    "shadow-super": "def super(*a):\n    return object\n\n\nsuper().__getattr__\n",
    "super-import-alias": "from builtins import object as super\n\nsuper().__init__\n",
    "super-two-arg": "class A:\n    def f(self):\n        return super(A, self).__init__\n",
    "super-getattribute": "class A:\n    def f(self):\n        return super().__getattribute__('x')\n",
    "super-dict": "class A:\n    def f(self):\n        return super().__dict__\n",
    "super-globals": "class A:\n    def f(self):\n        return super().__globals__\n",
    "super-setattr": "class A:\n    def f(self):\n        super().__setattr__('x', 1)\n",
    "globals-store": "globals()['pyt' + 'est_plugins'] = ['x']\n",
    "vars-store": "vars()['a' + 'b'] = 1\n",
    "locals-del": "def f():\n    del locals()['a']\n",
    "globals-get": "f = globals().get('x')\n",
    "vars-setdefault": "vars().setdefault('x', 1)\n",
    "key-pytest": "d = {}\nd['pytest_' + 'plugins'] = 1\n",
    "key-doctest-get": "import os\nos.environ.get('X_DOCTEST')\n",
    "setattr-key": "import sys\nsetattr(sys.modules[__name__], 'pytest_' + 'plugins', [])\n",
}
SAFE = {
    "super-init": "class A:\n    def __init__(self):\n        super().__init__()\n",
    "globals-read": "x = globals()['y'] if 'y' in globals() else 0\n",
    "plain-dict-key": "d = {}\nd['plugins'] = 1\n",
    "docstring-doctest": '"""See the doctest notes."""\n',
}


@pytest.mark.parametrize("src", list(UNSAFE.values()), ids=list(UNSAFE))
def test_unsafe(src):
    assert tree_unsafe(ast.parse(src))


@pytest.mark.parametrize("src", list(SAFE.values()), ids=list(SAFE))
def test_safe(src):
    assert not tree_unsafe(ast.parse(src))
