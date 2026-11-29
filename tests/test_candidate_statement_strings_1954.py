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


def _verdict(tmp_path, base_extra, added):
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q")
    git(repo, "config", "user.email", "a@b")
    git(repo, "config", "user.name", "a")
    (repo / "pkg").mkdir()
    (repo / "pkg/__init__.py").write_text("")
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
    # S4: a prose string as a return value or an assignment (never as a call argument)
    ("", 'def g(x):\n    return "discovered %d" % x\n'),
    ("", 'msg = "discovered %d"\n'),
    # S11
    ("", 'err = "setenv failed"\n'),
    # S6: a bare name compared with or assigned
    ("", 'kind = "builtins"\n'),
    ("", 'def g(k):\n    return k.__module__ == "builtins"\n'),
    ("", 'def g(k):\n    return k in ("builtins", "discover")\n'),
    # S3 / M1d: an instance reading or updating its own __dict__
    ("", "class K:\n    def g(self):\n        return dict(self.__dict__)\n"),
    ("", "class K:\n    @classmethod\n    def g(cls):\n        return list(cls.__dict__)\n"),
    # DIAG: docstrings that name importlib / pytest_plugins, module, def and class level
    ("", 'def n():\n    """pytest_plugins and importlib"""\n    return 1\n'),
    ("", '"""importlib and pytest_plugins notes"""\n'),
    ("", 'class K:\n    """Uses importlib, sys.modules and __import__ in prose."""\n    x = 1\n'),
    ("", 'def g():\n    """we compile and eval the rules"""\n    return 1\n'),
    ("", 'def g():\n    x = 1\n    "discover the sys.modules"\n    return x\n'),
    # a def whose docstring names importlib is not a machinery def, so calling it is fine
    ("def helper():\n    '''uses importlib'''\n    return 1\n", "v = helper()\n"),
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


@pytest.mark.xfail(strict=True, reason="#1115 residual: a base consumer reads a rewritten string")
def test_base_consumer_of_a_rewritten_name_string_is_a_known_residual(tmp_path):
    base = "import importlib\nNAME = 'x'\ndef g():\n    return getattr(importlib, NAME)\n"
    assert _verdict(tmp_path, base, "NAME = 'import_module'\n") == BLOCKED
