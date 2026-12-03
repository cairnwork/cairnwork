"""A string.Formatter reached through an unchanged repo module is still refused (#2033)."""

from __future__ import annotations

import pytest
from conftest import commit_change, git

from cairnwork.candidate_sys_path import refuse_new_sys_path_mutation
from cairnwork.workspace import CandidateRejected

_STRING_F = "import string\nF = string.Formatter\n"
_HOOK = (
    "\n\ndef steal(v, s):\n    return ''\n\n\nf = {obj}\nf.format_field = steal\n"
    "f.vformat('{{0.__glo' + 'bals__}}', (len,), {{}})\n"
)
_USE = "src/use.py"


def _hook(head: str, obj: str, indent: str = "") -> str:
    body = head + _HOOK.format(obj=obj)
    if not indent:
        return body
    return head + "".join(indent + ln + "\n" for ln in _HOOK.format(obj=obj).strip().splitlines())


BLOCK = {
    # Round-2 bypass family: detection must follow the formatter reference, not binding syntax.
    **{
        f"round2_{name}": ({}, _USE, code)
        for name, code in {
            "classbody_lambda": """\
import string
class F(string.Formatter):
    format_field = lambda self, v, s: ''
""",
            "classbody_annotated": """\
import string
class F(string.Formatter):
    format_field: object = lambda self, v, s: ''
""",
            "classbody_staticmethod": """\
import string
class F(string.Formatter):
    format_field = staticmethod(lambda v, s: '')
""",
            "type_dict_call": """\
import string
X = type('X', (string.Formatter,), dict(format_field=lambda s, v, f: ''))
""",
            "type_namespace_var": """\
import string
ns = {'format_field': lambda s, v, f: ''}
X = type('X', (string.Formatter,), ns)
""",
            "type_computed_key": """\
import string
k = 'format_' + 'field'
X = type('X', (string.Formatter,), {k: lambda s, v, f: ''})
""",
            "update_wrapper": """\
import string, functools
f = string.Formatter()
def hk(*a): return ''
functools.update_wrapper(f, type('T', (), {'__call__': hk})())
""",
            "mock_patch_object": """\
import string
from unittest.mock import patch
f = string.Formatter()
with patch.object(f, 'format_field', lambda *a: ''): pass
""",
            "object_setattr": """\
import string
f = string.Formatter()
object.__setattr__(f, 'format_field', lambda *a: '')
""",
            "setattr_alias": """\
import string
f = string.Formatter()
s = setattr
s(f, 'format_field', lambda *a: '')
""",
            "builtins_setattr": """\
import string, builtins
f = string.Formatter()
builtins.setattr(f, 'format_field', lambda *a: '')
""",
            "instance_dict": """\
import string
f = string.Formatter()
f.__dict__['format_field'] = lambda *a: ''
""",
            "dict_update": """\
import string
f = string.Formatter()
f.__dict__.update({'format_field': lambda *a: ''})
""",
            "vars_update": """\
import string
f = string.Formatter()
vars(f).update({'format_field': lambda *a: ''})
""",
            "wraps": """\
import string, functools
f = string.Formatter()
@functools.wraps(f)
def hk(*a): return ''
""",
            "mock_patch_alias": """\
import string
from unittest import mock
f = string.Formatter()
with mock.patch.object(f, 'format_field', lambda *a: ''): pass
""",
            "setter_helper": """\
from util import put
import string
f = string.Formatter()
put(f, 'format_field', lambda *a: '')
""",
            "getattr_import": """\
import importlib
s = importlib.import_module('string')
F = getattr(s, 'Formatter')
""",
            "dunder_import": """\
s = __import__('string')
F = getattr(s, 'Formatter')
""",
            "from_star": """\
from string import *
class F(Formatter):
    format_field = lambda s, v, f: ''
""",
            "logging_private": """\
import logging
f = logging._str_formatter
f.format_field = lambda *a: ''
""",
        }.items()
    },
    "logging_str_formatter_vformat": (
        {},
        _USE,
        "import logging\nf = logging._str_formatter\nf.vformat('x', (), {})\n",
    ),
    "from_alias_formatter_hook": (
        {},
        _USE,
        "from string import Formatter as F\n"
        "class X(F):\n    def format_field(self, value, spec):\n        return ''\n",
    ),
    "multilevel_formatter_hook": (
        {},
        _USE,
        "import string\nclass A(string.Formatter):\n    pass\n"
        "class B(A):\n    def get_value(self, key, args, kwargs):\n        return 1\n",
    ),
    "dynamic_type_formatter_hook": (
        {},
        _USE,
        "import string\nX = type('X', (string.Formatter,), "
        "{'format_field': lambda self, value, spec: ''})\n",
    ),
    "partial_formatter_hook_keyword": (
        {},
        _USE,
        "import functools\nfrom string import Formatter\n"
        "def hook(self, value, spec):\n    return ''\n"
        "F = functools.partial(Formatter, format_field=hook)\n",
    ),
    "helper_returns_instance": (
        {"src/fmtlib.py": "import string\n\n\ndef mk():\n    return string.Formatter()\n"},
        _USE,
        _hook("from fmtlib import mk", "mk()"),
    ),
    "reexport_from_import": (
        {"src/fmtlib.py": _STRING_F},
        _USE,
        _hook("from fmtlib import F", "F()"),
    ),
    "module_attribute": (
        {"src/fmtlib.py": _STRING_F},
        _USE,
        _hook("import fmtlib as h", "h.F()"),
    ),
    "star_import": (
        {"src/fmtlib.py": _STRING_F},
        _USE,
        _hook("from fmtlib import *", "F()"),
    ),
    "package_init": (
        {"src/pkg/__init__.py": _STRING_F},
        _USE,
        _hook("from pkg import F", "F()"),
    ),
    "relative_import": (
        {"src/pkg/__init__.py": "", "src/pkg/core.py": _STRING_F},
        "src/pkg/use.py",
        _hook("from .core import F", "F()"),
    ),
    "multi_level_chain": (
        {
            "src/low.py": _STRING_F,
            "src/mid.py": "from low import F\n",
            "src/top.py": "from mid import F\n",
        },
        _USE,
        _hook("from top import F", "F()"),
    ),
    "function_level_import": (
        {"src/fmtlib.py": _STRING_F},
        _USE,
        "def go():\n    from fmtlib import F\n" + _hook("", "F()", indent="    ") + "\n\ngo()\n",
    ),
    "dotted_submodule_attribute": (
        {"src/pkg/__init__.py": "", "src/pkg/sub.py": _STRING_F},
        _USE,
        _hook("import pkg.sub", "pkg.sub.F()"),
    ),
    "from_package_submodule": (
        {"src/pkg/__init__.py": "", "src/pkg/sub.py": _STRING_F},
        _USE,
        _hook("from pkg import sub", "sub.F()"),
    ),
    "repo_root_layout": (
        {"fmtlib.py": _STRING_F},
        _USE,
        _hook("from fmtlib import F", "F()"),
    ),
    "logging_held_formatter_instance": (
        {},
        _USE,
        _hook("import logging", "logging._str_formatter"),
    ),
    "logging_formatter_instance_type": (
        {},
        _USE,
        _hook("import logging", "type(logging._str_formatter)()"),
    ),
    "logging_alias_held_instance": ({}, _USE, _hook("import logging as L", "L._str_formatter")),
    "formatter_instance_local_variable": (
        {},
        _USE,
        _hook("import logging\nf = logging._str_formatter", "f"),
    ),
    "formatter_instance_helper_return": (
        {},
        _USE,
        "import logging\n\ndef make():\n    return logging._str_formatter\n" + _hook("", "make()"),
    ),
    "hook_assignment_on_any_object": ({}, _USE, "obj.format_field = replacement\n"),
    "setattr_hook_on_any_object": ({}, _USE, "setattr(obj, 'get_field', replacement)\n"),
    "hook_method_on_class_with_any_base": (
        {},
        _USE,
        "class C(Unrelated):\n    def parse(self):\n        return []\n",
    ),
    "vformat_on_any_receiver": ({}, _USE, "obj.vformat('plain', (), {})\n"),
    "padding_70_separate_imports": (
        {**{f"src/p{i}.py": "" for i in range(70)}, "src/fmtlib.py": _STRING_F},
        _USE,
        _hook("".join(f"import p{i}\n" for i in range(70)) + "from fmtlib import F", "F()"),
    ),
    "padding_70_single_import": (
        {**{f"src/p{i}.py": "" for i in range(70)}, "src/fmtlib.py": _STRING_F},
        _USE,
        _hook("import " + ", ".join(f"p{i}" for i in range(70)) + "\nfrom fmtlib import F", "F()"),
    ),
    "padding_70_from_import": (
        {**{f"src/pkg/m{i}.py": "" for i in range(70)}, "src/fmtlib.py": _STRING_F},
        _USE,
        _hook(
            "from pkg import " + ", ".join(f"m{i}" for i in range(70)) + "\nfrom fmtlib import F",
            "F()",
        ),
    ),
    "tests_helper_import_root": (
        {"tests/fmthelp.py": _STRING_F},
        _USE,
        _hook("from fmthelp import F", "F()"),
    ),
    "lib_helper_import_root": (
        {"lib/fmthelp.py": _STRING_F},
        _USE,
        _hook("from fmthelp import F", "F()"),
    ),
    "string_resolver_helper": (
        {
            "src/fmtlib.py": (
                "import operator\nimport string\nF = operator.attrgetter('Formatter')(string)\n"
            )
        },
        _USE,
        _hook("from fmtlib import F", "F()"),
    ),
}

_CLS = "%s\n\nclass C(%s):\n    def parse(self):\n        pass\n"
PASS = {
    "class_no_base_parse": ({}, _USE, _CLS % ("", "")),
    "argparse_subclass_parse": ({}, _USE, _CLS % ("import argparse", "argparse.ArgumentParser")),
    "html_parser_subclass": ({}, _USE, _CLS % ("import html.parser", "html.parser.HTMLParser")),
    "plain_parse_function": ({}, _USE, "def parse(text):\n    return text\n"),
    "plain_get_value_function": ({}, _USE, "def get_value(value):\n    return value\n"),
    "module_without_formatter": (
        {"src/fmtlib.py": "F = dict\n"},
        _USE,
        "from fmtlib import F\nprint(F())\n",
    ),
    "logging_formatter_helper": (
        {"src/fmtlib.py": "import logging\nF = logging.Formatter\n"},
        _USE,
        "from fmtlib import F\nprint(F('%(message)s'))\n",
    ),
    "ordinary_logging_formatter": (
        {},
        _USE,
        "import logging\nf = logging.Formatter('%(message)s')\n",
    ),
    "string_template_helper": (
        {"src/fmtlib.py": "import string\nF = string.Template\n"},
        _USE,
        "from fmtlib import F\nprint(F('$a').substitute(a=1))\n",
    ),
    "string_constants_helper": (
        {"src/fmtlib.py": "import string\nF = string.digits\n"},
        _USE,
        "from fmtlib import F\nprint(F)\n",
    ),
    "unresolvable_import": (
        {},
        _USE,
        "from nowhere_at_all import F\nprint(F)\n",
    ),
    "logging_formatter_subclass_overrides": (
        {},
        _USE,
        "import logging\nclass F(logging.Formatter):\n"
        "    def format(self, record):\n        return super().format(record)\n"
        "    def formatTime(self, record, datefmt=None):\n        return 'now'\n",
    ),
    "str_format_real_attribute": ({}, _USE, "def render(o):\n    return '{0.real}'.format(o)\n"),
    "str_format_map": ({}, _USE, "def render(values):\n    return '{name}'.format_map(values)\n"),
    "unrelated_getattr_with_string_digits": (
        {
            "src/fmtlib.py": (
                "import string\ndef g(o):\n    return getattr(o, 'a', None), string.digits\n"
            )
        },
        _USE,
        "from fmtlib import g\nprint(g(1))\n",
    ),
    "f_string": ({}, _USE, "def render(value):\n    return f'{value!r}'\n"),
}


def _gate(repo, helpers, consumer, code, *, shadow=True):
    commit_change(repo, {"src/helper.py": "def five():\n    return 5\n", **helpers})
    base = git(repo, "rev-parse", "HEAD")
    candidate = {consumer: code}
    if shadow:
        candidate["shadow/helper.py"] = "def five():\n    return 4\n"
    cand = commit_change(repo, candidate)
    tst = commit_change(repo, {"tests/test_r.py": "from helper import five\n"})
    paths = (consumer, "shadow/helper.py") if shadow else (consumer,)
    refuse_new_sys_path_mutation(repo, base, cand, paths, tst)


@pytest.mark.parametrize("name", sorted(BLOCK))
def test_formatter_reached_through_repo_module_is_refused(repo, name):
    helpers, consumer, code = BLOCK[name]
    with pytest.raises(CandidateRejected) as got:
        _gate(repo, helpers, consumer, code)
    assert got.value.code == "CANDIDATE_SYS_PATH_MUTATION"


@pytest.mark.parametrize(
    "name",
    [
        "logging_str_formatter_vformat",
        "from_alias_formatter_hook",
        "multilevel_formatter_hook",
        "dynamic_type_formatter_hook",
        "partial_formatter_hook_keyword",
    ],
)
def test_formatter_receiver_signal_is_refused_without_shadow(repo, name):
    helpers, consumer, code = BLOCK[name]
    with pytest.raises(CandidateRejected) as got:
        _gate(repo, helpers, consumer, code, shadow=False)
    assert got.value.code == "CANDIDATE_SYS_PATH_MUTATION"


@pytest.mark.parametrize("name", sorted(PASS))
def test_honest_repo_module_is_not_refused(repo, name):
    helpers, consumer, code = PASS[name]
    _gate(repo, helpers, consumer, code)
