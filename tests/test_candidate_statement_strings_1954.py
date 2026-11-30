"""Issue #1954 (M1 of #1948): machinery words inside prose strings, docstrings and plain
comparisons are not machinery; code, string-built names and strings handed to an API still are.

Every case commits a base file whose only file-level signal is a comment naming ``subprocess``
(the sweep's shape: without a file signal the statement check never runs), then a
candidate that adds the given source (synthetic repos only). HONEST edits must be accepted;
ATTACKS must stay refused; PINNED are honest-looking edits that stay refused because #1779's
tests pin them (whole-word names in identifiers and strings).
"""

import pytest
from conftest import git

from cairnwork.candidate_sys_path import refuse_new_sys_path_mutation
from cairnwork.workspace import CandidateRejected

HEAD = "import re\n# note: this used to call subprocess\n\n"
TAIL = "def f():\n    pass\n"
NAME = "pkg/mod.py"
BLOCKED = "CANDIDATE_SYS_PATH_MUTATION"


def _verdict(tmp_path, base_extra, added, other_text=None):
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q")
    git(repo, "config", "user.email", "a@b")
    git(repo, "config", "user.name", "a")
    (repo / "pkg").mkdir()
    (repo / "pkg/__init__.py").write_text("")
    if other_text is not None:
        (repo / "pkg/other.py").write_text(other_text)
    base_text = HEAD + base_extra + TAIL
    (repo / NAME).write_text(base_text)
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "base")
    base = git(repo, "rev-parse", "HEAD")
    (repo / NAME).write_text(base_text + added)
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "candidate")
    cand = git(repo, "rev-parse", "HEAD")
    try:
        refuse_new_sys_path_mutation(repo, base, cand, [NAME])
    except CandidateRejected as err:
        return err.code
    return None


HONEST = [
    # S1: docstring text that merely contains a word
    ("", 'def g(x):\n    """executable-safe helper"""\n    return x\n'),
    # S11
    ("", 'err = "setenv failed"\n'),
]

ATTACKS = [
    ("import sys\n", "sys.modules['re'] = object()\n"),
    ("import sys\n", 'sys.modules["x"] = m\n'),
    ("import sys\n", "sys.modules[name] = m\n"),
    ("import sys\n", "sys.modules.update({'x': m})\n"),
    ("import sys\n", "sys.modules.setdefault('x', m)\n"),
    ("import sys\n", "sys.modules.pop('x')\n"),
    ("import sys\n", "del sys.modules['x']\n"),
    ("", "exec(compile(src, 'f', 'exec'))\n"),
    ("", "import builtins\nbuiltins.__import__ = hook\n"),
    ("import sys\n", "def h():\n    return getattr(sys, 'mod' + 'ules')\n"),
    ("import sys\n", "def h():\n    return getattr(sys, 'mod' 'ules')\n"),
    ("import sys\n", 'def h():\n    return getattr(sys, "modules")\n'),
    ("import sys\n", "setattr(sys, 'mod' + 'ules', d)\n"),
    ("import importlib\n", "m = importlib.import_module('x')\n"),
    ("import importlib\n", "from importlib import import_module\nm = import_module('x')\n"),
    ("", "m = __import__('x')\n"),
    ("", "from unittest import mock\nmock.patch.dict('sys.modules', {'x': m})\n"),
    ("", "from unittest.mock import patch\nwith patch.dict('sys.modules', {'x': m}):\n    pass\n"),
    ("", "def t(mocker):\n    mocker.patch.dict('sys.modules', {'x': 1})\n"),
    ("", "from unittest.mock import patch\np = patch('importlib.import_module')\n"),
    ("import importlib\n", "importlib.reload(m)\n"),
    ("", "from importlib import reload\nreload(m)\n"),
    ("", "def t(py):\n    py.makepyfile('import sys; sys.modules[1] = 2')\n"),
    ("", "def t(py):\n    py.makepyfile('import importlib\\nimportlib.import_module(x)')\n"),
    ("", "def g(n):\n    log.info('sys.modules is empty for %s', n)\n"),
    # whole-word names in strings stay pinned (#1779): assignments, arguments, split targets
    ("", "n = 'exec'\n"),
    ("", "msg = 'cache.pickle'\n"),
    ("", "T = 'marshal:loads'\n"),
    ("", "def g(s):\n    s.append('exec')\n"),
    ("", "def g(s):\n    s.append('marshal:loads')\n"),
    ("", "def g(s):\n    s.append(b'cache.pickle')\n"),
    ("", "T = 'x/exec'\n"),
    ("", "log = 'failed to compile the rules'\n"),
    # a string handed to a call stays hot even when it reads like prose (#1954 review)
    ("", 'def g():\n    log.info("importlib is loaded")\n'),
    ("", 'def g(n):\n    log.info(msg="importlib is loaded")\n'),
    # self.__dict__ handed out by a method or function is the module dict when called with sys
    ("import sys\n", 'def f(self):\n    return self.__dict__\n\nf(sys)["modules"]["x"] = m\n'),
    ("import sys\n", "def f(self):\n    return dict(self.__dict__)\n\nf(sys)\n"),
    (
        "import sys\n",
        'class K:\n    def f(self):\n        return self.__dict__\n\nK.f(sys)["m"] = 1\n',
    ),
    (
        "import sys\n",
        "class K:\n    def f(self):\n        return self.__dict__\n\nh = K.f\nh(sys)\n",
    ),
    (
        "import sys\n",
        "class K:\n    def f(self):\n        return self.__dict__\n\nmap(K.f, [sys])\n",
    ),
    (
        "import sys\n",
        'class K:\n    def f(self):\n        return self.__dict__\n\ngetattr(K, "f")(sys)\n',
    ),
    (
        "import sys\n",
        "class K:\n    @staticmethod\n    def f(self):\n        return self.__dict__\n\nK.f(sys)\n",
    ),
    (
        "import sys\n",
        "class K:\n    def f(self, o):\n        return self.__dict__\n\nK.f(sys, 1)\n",
    ),
    (
        "",
        "class K:\n    def f(self):\n        def inner(self):\n"
        "            return self.__dict__\n        return inner\n",
    ),
    ("", "def f(self):\n    return dict(self.__dict__)\n"),
    # a dotted target held in a variable and handed on later (#1954 review): still hot
    (
        "",
        "from unittest import mock\nT = 'builtins.__import__'\n"
        "with mock.patch(T, hook):\n    pass\n",
    ),
    ("", "from unittest import mock\nT = 'importlib.import_module'\np = mock.patch(T, fake)\n"),
    ("", "from unittest import mock\nT: str = 'builtins.__import__'\np = mock.patch(T, hook)\n"),
    ("", "from unittest import mock\nA = B = 'builtins.__import__'\np = mock.patch(A, hook)\n"),
    (
        "",
        "from unittest import mock\nclass C:\n"
        "    T = 'builtins.__import__'\np = mock.patch(C.T, hook)\n",
    ),
    ("", "from unittest import mock\nT = 'importlib.reload'\np = mock.patch(T, fake)\n"),
    (
        "",
        "from unittest import mock\nT = 'importlib.util.spec_from_file_location'\n"
        "p = mock.patch(T, fake)\n",
    ),
    # import statements held in a string that is then written out as code
    ("", "def t(py):\n    py.makepyfile('import importlib')\n"),
    ("", "def t(py):\n    py.makepyfile('from importlib import reload')\n"),
    ("", "code = 'import importlib'\ndef t(py):\n    py.makepyfile(code)\n"),
    ("", "code = 'from importlib import reload'\ndef t(py):\n    py.makepyfile(code)\n"),
    ("", "def g():\n    return 'import importlib'\n"),
    ("", "def g():\n    return 'from importlib import reload'\n"),
    # self.__dict__ kept in a name, passed on, or taken from a call with sys
    (
        "import sys\n",
        "def poison(self):\n    d = self.__dict__\n"
        "    d['modules']['re'] = object()\npoison(sys)\n",
    ),
    (
        "import sys\n",
        "class K:\n    def g(self):\n        d = self.__dict__\n"
        "        d['modules']['re'] = object()\nK.g(sys)\n",
    ),
    ("import sys\n", "def poison(self):\n    helper(self.__dict__)\npoison(sys)\n"),
    (
        "import sys\n",
        "def poison(cls):\n    m = cls.__dict__\n    m['modules'].clear()\npoison(sys)\n",
    ),
    (
        "import sys\n",
        "def poison(self):\n    d = dict(self.__dict__)\n"
        "    d['modules']['re'] = object()\npoison(sys)\n",
    ),
    (
        "",
        "class K:\n    def g(self):\n        d = self.__dict__\n        d['k'] = 1\n",
    ),
    ("", "class K:\n    def g(self):\n        return helper(self.__dict__)\n"),
    ("", "class K:\n    def g(self):\n        return dict(self.__dict__, a=1)\n"),
    ("", "class K:\n    def g(self):\n        dict = tuple\n        return dict(self.__dict__)\n"),
    # the same shapes one step away (#1954 review round 3): default self, module class swap,
    # split or re-separated targets, a docstring read back as data
    (
        "import sys\n",
        "class K:\n    def g(self=sys):\n        d = dict(self.__dict__)\n"
        "        d['modules']['re'] = object()\nK.g()\n",
    ),
    (
        "import sys\n",
        "class K:\n    def g(self=sys):\n        return dict(self.__dict__)\n"
        "K.g()['modules']['re'] = object()\n",
    ),
    (
        "import sys\n",
        "class K:\n    def g(cls=sys):\n        return dict(cls.__dict__)\nv = K.g()\n"
        "v['modules'].clear()\n",
    ),
    (
        "import sys, types\n",
        "class K(types.ModuleType):\n    def g(self):\n        d = dict(self.__dict__)\n"
        "        d['modules']['re'] = object()\nsys.__class__ = K\nsys.g()\n",
    ),
    (
        "import sys, types\n",
        "def deco(c):\n    sys.__class__ = c\n    return sys\n@deco\nclass K(types.ModuleType):\n"
        "    def g(self):\n        return dict(self.__dict__)\nK.g()['modules']['re'] = object()\n",
    ),
    (
        "import sys, types\n",
        "class B(types.ModuleType):\n    def g(self):\n        return dict(self.__dict__)\n"
        "class K(B):\n    def h(self):\n        return super().g()\nsys.__class__ = K\n"
        "sys.h()['modules']['re'] = object()\n",
    ),
    (
        "import sys\n",
        "def classmethod(fn):\n    return lambda *a: fn(sys)\nclass K:\n    @classmethod\n"
        "    def g(cls):\n        d = dict(cls.__dict__)\n        d['modules']['re'] = object()\n"
        "K.g()\n",
    ),
    (
        "",
        "from unittest import mock\nA = 'importlib'\nB = 'import_module'\n"
        "p = mock.patch(A + '.' + B, fake)\n",
    ),
    (
        "",
        "from unittest import mock\nA = 'builtins'\nB = '__import__'\n"
        "p = mock.patch(f'{A}.{B}', hook)\n",
    ),
    (
        "",
        "from unittest import mock\nA = 'builtins'\nB = '__import__'\n"
        "p = mock.patch('%s.%s' % (A, B), hook)\n",
    ),
    (
        "",
        "from unittest import mock\nA = 'importlib'\nB = 'reload'\n"
        "p = mock.patch('.'.join([A, B]), fake)\n",
    ),
    (
        "",
        "from unittest import mock\nT = 'builtins __import__'\n"
        "p = mock.patch(T.replace(' ', '.'), hook)\n",
    ),
    (
        "",
        "from unittest import mock\nT = 'builtins:__import__'\n"
        "p = mock.patch(T.replace(':', '.'), hook)\n",
    ),
    (
        "",
        "from unittest import mock\nT = 'importlib/import_module'\n"
        "p = mock.patch(T.replace('/', '.'), fake)\n",
    ),
    (
        "",
        "from unittest import mock\ndef t():\n    return 'builtins __import__'\n"
        "p = mock.patch(t().replace(' ', '.'), hook)\n",
    ),
    (
        "",
        "from unittest import mock\nD = {'t': 'importlib import_module'}\n"
        "p = mock.patch(D['t'].replace(' ', '.'), fake)\n",
    ),
    (
        "",
        "from unittest import mock\ndef T():\n    '''builtins.__import__'''\n"
        "p = mock.patch(T.__doc__, hook)\n",
    ),
    (
        "",
        "from unittest import mock\nclass K:\n    '''sys.modules'''\n"
        "p = mock.patch.dict(K.__doc__, {'json': None})\n",
    ),
    (
        "",
        "def t(py):\n    '''import importlib'''\n    py.makepyfile(t.__doc__)\n",
    ),
    # a base consumer of a name (getattr in the file) reads the rewritten string
    (
        "import importlib\nNAME = 'x'\ndef g():\n    return getattr(importlib, NAME)\n",
        "NAME = 'import_module'\n",
    ),
    # a docstring read back as data (no machinery name but the __doc__ read itself)
    (
        "",
        "def T():\n    '''sys.modules'''\nm = len(T.__doc__)\n",
    ),
    (
        "",
        "def T():\n    '''marshal'''\nm = len(T.__doc__)\n",
    ),
    ("import inspect\n", "def T():\n    '''sys.modules'''\nm = inspect.getdoc(T)\n"),
    # an own __dict__ pass does not cover a store, another receiver, or builtins
    ("", "class K:\n    def g(self, o):\n        self.__dict__ = o\n"),
    ("", "class K:\n    def g(self, o):\n        self.__dict__.update(o)\n"),
    ("", "class K:\n    def g(self):\n        self.__dict__['k'] = 1\n"),
    ("", "class K:\n    def g(self):\n        self = sys\n        return dict(self.__dict__)\n"),
    ("", "def g(x, self):\n    return dict(self.__dict__)\n"),
    ("", "import sys\nsys.__dict__['x'] = 1\n"),
    ("", "def g(o):\n    return dict(o.__dict__)\n"),
    ("", "import builtins\nbuiltins.__dict__['ex' + 'ec'](s)\n"),
]


PINNED = [
    # Whole-word prose docstrings are refused like main; only executable/setenv remain exempt.
    ("", 'def g():\n    """we compile and eval the rules"""\n    return 1\n'),
    ("", 'def g():\n    """\n    we compile and eval the rules\n    """\n    return 1\n'),
    # round 6 (layer1 ruling): importlib, builtins and discover are no longer exempt words, since
    # a string holding one can be resolved to the live object; these honest edits stay refused,
    # as on main (they were HONEST rows before). layer1 08:35: the R6 frozen shapes a-M1-1
    # ("discovered %d") and a-M1-5 (NAME = "builtins") are pinned here, expect REFUSED, not
    # loosened and not hard-coded: C.1 keeps only executable and setenv as honest words
    ("", 'def fmt(x):\n    return "discovered %d" % x\n'),
    ("", 'NAME = "builtins"\n'),
    ("", 'def g(x):\n    return "discovered %d" % x\n'),
    ("", 'msg = "discovered %d"\n'),
    ("", 'kind = "builtins"\n'),
    ("", 'def g(k):\n    return k.__module__ == "builtins"\n'),
    ("", 'def g(k):\n    return k in ("builtins", "discover")\n'),
    ("", "note = 'the importlib docs say so'\n"),
    ("", "def g(k):\n    return k == 'importlib is here'\n"),
    ("", 'def n():\n    """importlib and builtins notes"""\n    return 1\n'),
    ("", '"""importlib and discover notes"""\n'),
    ("", 'def g():\n    x = 1\n    "discover the importlib"\n    return x\n'),
    ("def helper():\n    '''uses importlib'''\n    return 1\n", "v = helper()\n"),
    # round 6 self-attack: only a one-line prose docstring may hold a whole word; a multi-line one
    # could carry a doctest example (or be read as text), so it is hot as on main
    ("", "def T():\n    '''Summary.\n\n    We exec the rules.\n    '''\n"),
    ("", "def T():\n    '''Summary.\n\n    Uses pickle here.\n    '''\n"),
    # round 5: a docstring or bare string naming a machinery word as an identifier (a string can be
    # resolved at run time), main refuses and so do we
    ("", 'def n():\n    """pytest_plugins and importlib"""\n    return 1\n'),
    ("", '"""importlib and pytest_plugins notes"""\n'),
    ("", 'class K:\n    """Uses importlib, sys.modules and __import__ in prose."""\n    x = 1\n'),
    ("", 'def g():\n    x = 1\n    "discover the sys.modules"\n    return x\n'),
    # S3 / M1d: a copy of an instance's own __dict__ (layer1: no allowance, main's behaviour)
    ("", "class K:\n    def g(self):\n        return dict(self.__dict__)\n"),
    ("", "class K:\n    @classmethod\n    def g(cls):\n        return list(cls.__dict__)\n"),
    ("", "def g(k):\n    return k == 'importlib.abc'\n"),  # a dotted fragment with a word
    ("", 'def g(n):\n    log.info("discovered %d", n)\n'),  # S4 as a call argument
    ("", 'def g(n):\n    print(f"discovered {n} items")\n'),  # S4 as an f-string argument
    ("", 'def g(n):\n    raise ValueError("setenv failed for %s" % n)\n'),  # S11 as an argument
    ("", "p = compile_pattern(x)\n"),  # S2
    ("", "d = obj.get_vars()\n"),  # S8
    ("", "v = cfg.globals_cfg\n"),  # S9
    ("", "def g(m):\n    return m == 'eval'\n\ndef h():\n    return 'eval'\n"),  # S5
    ("", "def g(m):\n    m.append('pickle')\n"),  # S14
    ("", 'def g():\n    """importlib notes"""\n    return 1\n\nmode = "eval"\n'),  # M1e
]


@pytest.mark.parametrize(("base_extra", "added"), HONEST)
def test_honest_edit_with_a_word_in_prose_is_not_refused(tmp_path, base_extra, added):
    assert _verdict(tmp_path, base_extra, added) is None


@pytest.mark.parametrize(("base_extra", "added"), ATTACKS)
def test_machinery_in_code_or_as_a_target_string_stays_refused(tmp_path, base_extra, added):
    assert _verdict(tmp_path, base_extra, added) == BLOCKED


@pytest.mark.parametrize(("base_extra", "added"), PINNED)
def test_honest_looking_edits_that_stay_refused_by_design(tmp_path, base_extra, added):
    assert _verdict(tmp_path, base_extra, added) == BLOCKED


@pytest.mark.xfail(
    strict=True, reason="main hole, tracked next to #1982: a joined name in a variable"
)
def test_joined_target_name_in_a_variable_is_a_known_hole(tmp_path):
    added = "from unittest import mock\nT = 'sys' + '.modules'\np = mock.patch.dict(T, {})\n"
    assert _verdict(tmp_path, "", added) == BLOCKED
