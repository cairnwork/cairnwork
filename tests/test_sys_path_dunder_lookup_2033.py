"""Run-time attribute lookup by a non-literal name is refused like the literal dunder form (#2033)."""

# ruff: noqa: E501  (rows are one-line synthetic sources)

from __future__ import annotations

import pytest

from cairnwork.sys_path_scan import scan_sys_path_blob

_TAIL = "S = G['s' + 'ys']\nS.path.insert(0, 'shadow')\n"
BLOCKS = {
    "get_field_repro1": "import string\nG = string.Formatter().get_field('0._' + '_globals__', (len,), {})[0]\n"
    + _TAIL,
    "get_field_function_level": "def f(g):\n    import string\n    return string.Formatter().get_field('0._' + '_globals__', (g,), {})[0]\n",
    "get_field_crossfile": "from calc import arity\nimport string\nG = string.Formatter().get_field('0._' + '_globals__', (arity,), {})[0]\n"
    + _TAIL,
    "get_field_from_import": "from string import Formatter\nG = Formatter().get_field('0.__globals__', (len,), {})[0]\n",
    "get_field_fstring": "import string\nn = f'_{\"_\"}globals__'\nG = string.Formatter().get_field('0.' + n, (len,), {})[0]\n",
    "get_field_join": "import string\nG = string.Formatter().get_field('.'.join(['0', '__globals__']), (len,), {})[0]\n",
    "get_field_percent": "import string\nG = string.Formatter().get_field('0.%s' % '__globals__', (len,), {})[0]\n",
    "get_field_format": "import string\nG = string.Formatter().get_field('0.{}'.format('__globals__'), (len,), {})[0]\n",
    "get_field_bytes": "import string\nG = string.Formatter().get_field('0.' + b'__globals__'.decode(), (len,), {})[0]\n",
    "get_field_chr": "import string\nn = ''.join(chr(c) for c in (95, 95, 103))\nG = string.Formatter().get_field('0.' + n, (len,), {})[0]\n",
    "get_field_subclass": "import string\nclass F(string.Formatter):\n    def go(self, n, o):\n        return super().get_field(n, (o,), {})\n",
    "vformat": "import string\nstring.Formatter().vformat('{0.__globals__}', (len,), {})\n",
    "format_field": "import string\nstring.Formatter().format_field(len, 'x')\n",
    "attrgetter_dyn": "import operator\nG = operator.attrgetter('_' + '_globals__')(len)\n",
    "attrgetter_const": "import operator\nG = operator.attrgetter('real')(1)\n",
    "methodcaller_dyn": "import operator\noperator.methodcaller('__' + 'repr__')(1)\n",
    "getattr_dyn": "def g(o, n):\n    return getattr(o, '_' + n)\n",
    "setattr_dyn": "def g(o, n):\n    setattr(o, '_' + n, 1)\n",
    "delattr_dyn": "def g(o, n):\n    delattr(o, n)\n",
    "hasattr_dyn": "def g(o, n):\n    return hasattr(o, '_' + n)\n",
    "dunder_getattribute": "def g(o, n):\n    return o.__getattribute__(n)\n",
    "object_getattribute": "def g(o, n):\n    return object.__getattribute__(o, n)\n",
}

PASSES = {
    "str_format_text": "def t(n):\n    return 'hello {}'.format(n)\n",
    "str_format_attr_text": "def t(o):\n    return '{0.real}'.format(o)\n",
    "fstring": "def t(n):\n    return f'hello {n!r}'\n",
    "percent": "def t(n):\n    return 'a %s' % n\n",
    "join": "def t(a):\n    return ','.join(a)\n",
    "bytes_decode": "def t(b):\n    return b.decode()\n",
    "plain_attr": "def t(o):\n    return o.real\n",
}


@pytest.mark.parametrize("src", BLOCKS.values(), ids=BLOCKS.keys())
def test_runtime_name_lookup_is_a_signal(src: str) -> None:
    assert scan_sys_path_blob(src.encode()) is True


@pytest.mark.parametrize("src", PASSES.values(), ids=PASSES.keys())
def test_ordinary_text_formatting_passes(src: str) -> None:
    assert scan_sys_path_blob(src.encode()) is False
