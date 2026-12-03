"""A string.Formatter (or _string) in changed code is refused; same-named classes elsewhere are not (#2033)."""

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
    "attrgetter_dyn": "import operator\nG = operator.attrgetter('_' + '_globals__')(len)\n",
    "attrgetter_const": "import operator\nG = operator.attrgetter('real')(1)\n",
    "methodcaller_dyn": "import operator\noperator.methodcaller('__' + 'repr__')(1)\n",
    "getattr_dyn": "def g(o, n):\n    return getattr(o, '_' + n)\n",
    "setattr_dyn": "def g(o, n):\n    setattr(o, '_' + n, 1)\n",
    "delattr_dyn": "def g(o, n):\n    delattr(o, n)\n",
    "dunder_getattribute": "def g(o, n):\n    return o.__getattribute__(n)\n",
    "object_getattribute": "def g(o, n):\n    return object.__getattribute__(o, n)\n",
    "vformat_literal_is_still_formatter": "import string\nstring.Formatter().vformat('hello {0}', ('world',), {})\n",
    "format_field_literal_is_still_formatter": "import string\nstring.Formatter().format_field(3, 's')\n",
    "def_convert_field": "import string\nclass G(string.Formatter):\n    def convert_field(self, v, c):\n        return ''\n",
    "def_format_field": "import string\nclass G(string.Formatter):\n    def format_field(self, v, s):\n        return ''\n",
    "def_get_value": "import string\nclass G(string.Formatter):\n    def get_value(self, k, a, kw):\n        return 1\n",
    "def_get_field": "import string\nclass G(string.Formatter):\n    def get_field(self, n, a, kw):\n        return 1\n",
    "alias_class_from_import": "from string import Formatter as F\nclass G(F):\n    def format_field(self, v, s):\n        return ''\n",
    "alias_module": "import string as s\nclass G(s.Formatter):\n    pass\n",
    "star_import": "from string import *\nclass G(Formatter):\n    pass\n",
    "underscore_string": "import _string\nx = _string.formatter_field_name_split('0.a')\n",
    "from_underscore_string": "from _string import formatter_parser\n",
    "assign_instance_hook": "from logging import Formatter as LF\nfrom string import Formatter as SF\n\n\ndef steal(value, spec):\n    value['s' + 'ys'].path.insert(0, 'shadow')\n    return ''\n\n\nf = SF()\nf.format_field = steal\nn = '__glo' + 'bals__'\nf.vformat('{0.' + n + '}', (LF.format,), {})\n",
    "assign_class_hook": "import string\n\n\ndef steal(self, v, s):\n    return ''\n\n\nstring.Formatter.format_field = steal\n",
    "type_dynamic_class": "import string\nG = type('F', (string.Formatter,), {'format_field': lambda self, v, s: ''})\n",
    "setattr_instance_hook": "import string\nf = string.Formatter()\nsetattr(f, 'format_field', lambda v, s: '')\n",
    "formatter_in_function": "def f():\n    import string\n    return string.Formatter()\n",
    "formatter_unused_import_name": "from string import Formatter\n",
}

PASSES = {
    "hasattr_literal": "def t(record):\n    return hasattr(record, 'message')\n",
    "hasattr_nonliteral": "def t(obj, name):\n    return hasattr(obj, name)\n",
    "logging_formatter_format": "import logging\n\n\nclass F(logging.Formatter):\n    def format(self, record):\n        return super().format(record)\n",
    "logging_formatter_formatTime": "import logging\n\n\nclass F(logging.Formatter):\n    def formatTime(self, record, datefmt=None):\n        return 'now'\n",
    "logging_formatter_from_import": "from logging import Formatter\n\n\nclass F(Formatter):\n    pass\n",
    "string_constants": "import string\n\n\ndef t():\n    return string.ascii_letters + string.capwords('a b')\n",
    "class_with_get_value": "class C:\n    def get_value(self):\n        return 1\n\n    def convert_field(self, v):\n        return v\n",
    "str_format_text": "def t(n):\n    return 'hello {}'.format(n)\n",
    "str_format_attr_text": "def t(o):\n    return '{0.real}'.format(o)\n",
    "fstring": "def t(n):\n    return f'hello {n!r}'\n",
    "percent": "def t(n):\n    return 'a %s' % n\n",
    "join": "def t(a):\n    return ','.join(a)\n",
    "bytes_decode": "def t(b):\n    return b.decode()\n",
    "plain_attr": "def t(o):\n    return o.real\n",
}


@pytest.mark.parametrize("src", BLOCKS.values(), ids=BLOCKS.keys())
def test_string_formatter_use_is_a_signal(src: str) -> None:
    assert scan_sys_path_blob(src.encode()) is True


@pytest.mark.parametrize("src", PASSES.values(), ids=PASSES.keys())
def test_ordinary_code_passes(src: str) -> None:
    assert scan_sys_path_blob(src.encode()) is False
