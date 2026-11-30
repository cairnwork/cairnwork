"""Issue #1954 (M1 of #1948), layer1 review round 5: the string relaxation keeps a name that
can be resolved at run time hot, and the gate lists the resolver names. Every row here is refused
on main too; the shared helper and the honest rows live in test_candidate_statement_strings_1954.
"""

import pytest
from test_candidate_statement_strings_1954 import BLOCKED, _verdict

from cairnwork.candidate_statements import _EXACT

ATTACKS = [
    # round 5 review (7262777234): a blanked string handed to a resolver that is not in the gate
    (
        "import string, sys\n",
        "N = 'meta_path'\nmp = string.Formatter().get_field('0.' + N, (sys,), {})[0]\n"
        "mp.insert(0, F())\n",
    ),
    (
        "import string, sys\n",
        "N = 'path_hooks'\nstring.Formatter().get_field('0.' + N, (sys,), {})[0].insert(0, h)\n",
    ),
    (
        "import string, sys\n",
        "A = '__dict__'\nd = string.Formatter().get_field('0.' + A, (sys,), {})[0]\n"
        "d['modules']['re'] = object()\n",
    ),
    (
        "import string\n",
        "A = '__globals__'\nd = string.Formatter().get_field('0.' + A, (f,), {})[0]\nd['x'] = 1\n",
    ),
    ("import pydoc\n", "N = 'meta_path'\nmp = pydoc.locate('sys.' + N)\nmp.insert(0, F())\n"),
    ("import pydoc\n", "N = 'path_importer_cache'\npydoc.locate('sys.' + N).clear()\n"),
    ("import pydoc\n", "N = 'runpy'\nrp = pydoc.locate(N)\nrp.run_path('evil.py')\n"),
    (
        "import pydoc\n",
        "def g(k):\n    if k == 'runpy':\n        pydoc.locate(k).run_path('evil.py')\n",
    ),
    (
        "import pydoc\n",
        "def g(k):\n    if k in ('runpy', 'x'):\n        pydoc.locate(k).run_module('evil')\n",
    ),
    ("import pydoc\n", "N = 'see runpy'.split()[1]\npydoc.locate(N).run_path('evil.py')\n"),
    (
        "import pydoc\n",
        "L = ['x', 'see meta_path']\nmp = pydoc.locate('sys.' + L[1][4:])\nmp.insert(0, F())\n",
    ),
    (
        "import pydoc\n",
        "def name():\n    return 'the runpy'.split()[1]\n"
        "pydoc.locate(name()).run_path('evil.py')\n",
    ),
    (
        "import pydoc\n",
        "def g(x):\n    s = f'{x} runpy'\n    pydoc.locate(s.split()[1]).run_path('e.py')\n",
    ),
    (
        "import logging.config\n",
        "N = 'meta_path'\nmp = logging.config.BaseConfigurator({}).resolve('sys.' + N)\n"
        "mp.insert(0, F())\n",
    ),
    (
        "import ast, inspect, pydoc\n",
        "def T():\n    '''runpy'''\n"
        "n = ast.get_docstring(ast.parse(inspect.getsource(T)).body[0])\n"
        "pydoc.locate(n).run_path('evil.py')\n",
    ),
    (
        "import pydoc\n",
        "def T():\n    '''runpy'''\n"
        "n = pydoc.render_doc(T, renderer=pydoc.plaintext).split()[-1]\n"
        "pydoc.locate(n).run_path('evil.py')\n",
    ),
    (
        "import pydoc\n",
        "def T():\n    '''sys meta_path'''\n"
        "n = open(__file__).read().split(\"'''\")[1].replace(' ', '.')\n"
        "pydoc.locate(n).insert(0, F())\n",
    ),
    ("import pydoc\nN = 'x'\ndef g():\n    return pydoc.locate('sys.' + N)\n", "N = 'meta_path'\n"),
    (
        "import string, sys\nA = 'x'\ndef g():\n"
        "    return string.Formatter().get_field('0.' + A, (sys,), {})[0]\n",
        "A = '__dict__'\n",
    ),
]
# One machinery name anywhere in the file puts the whole file back on main's string rules: the
# prose below is refused next to each (every word of the gate has a row), and so is a docstring
# naming a whole word.
ATTACKS += [
    (f"{name} = 1\n", "note = 'the importlib docs say so'\n")
    for name in (
        "important",
        "reloaded",
        "spec_from_x",
        "makepyfile_x",
        "executor",
        "evaluate",
        "compiled",
        "getattr_x",
        "setattr_x",
        "delattr_x",
        "varsity",
        "globals_x",
        "locals_x",
        "breakpoint_x",
    )
]
ATTACKS.append(("compiled = 1\n", "def T():\n    '''marshal'''\n"))
# A machinery name in a string stays hot with no resolver in sight, and a prose-able word in a
# docstring stays hot once the file reads that docstring (main refuses all of these).
ATTACKS += [
    ("", "N = 'meta_path'\n"),
    ("", "N = 'runpy'\n"),
    ("", "N = 'path_hooks'\n"),
    ("", "def g(k):\n    return k == '__dict__'\n"),
    ("", "def g():\n    '''runpy'''\n"),
    ("", "def T():\n    '''importlib'''\nm = len(T.__doc__)\n"),
    ("import inspect\n", "def T():\n    '''importlib'''\nm = inspect.getdoc(T)\n"),
]
# The second layer of the gate: a resolver by name, next to a prose-able word (main refuses it).
ATTACKS += [
    ("", f"N = 'importlib'\n{use}\n")
    for use in (
        "m = pydoc.locate(N)",
        "m = fm.get_field(N, (), {})",
        "F = Formatter",
        "m = cfg.resolve(N)",
        "s = inspect.getsource(T)",
        "d = ast.get_docstring(T)",
        "r = pydoc.render_doc(T)",
        "f = open(__file__)",
    )
]
# Round 6 (attack run, family 8): a custom comparison or containment method gets the "prose"
# operand, and mutates sys.path whatever the string says. A file that defines one keeps main's
# string rules, so the word still hits (main refuses all of these).
_BODY = "        sys.path.append('x')\n        return True\n"
ATTACKS += [
    (
        "",
        "import sys\nclass E:\n    def __ne__(s,o):\n        sys.path.append('x')\n"
        "E()!='discover'\n",
    ),
    ("", "import sys\nclass E:\n    def __eq__(s,o):\n" + _BODY + "E()=='discover'\n"),
    (
        "",
        "import sys\nclass E(str):\n    def __eq__(s,o):\n"
        + _BODY
        + "if E('a')=='builtins': pass\n",
    ),
]
ATTACKS += [
    ("", f"import sys\nclass E:\n    def {dunder}(s, o):\n{_BODY}{use}\n")
    for dunder, use in (
        ("__eq__", "E() == 'discover'"),
        ("__ne__", "E() != 'discover'"),
        ("__lt__", "E() < 'discover'"),
        ("__le__", "E() <= 'discover'"),
        ("__gt__", "E() > 'discover'"),
        ("__ge__", "E() >= 'discover'"),
        ("__contains__", "'discover' in E()"),
        ("__iter__", "'discover' in E()"),
        ("__getitem__", "'discover' in E()"),
    )
]
ATTACKS += [
    # the method is attached later, or named by a string
    ("", "import sys\ndef f(s, o):\n" + _BODY + "class E: pass\nE.__eq__ = f\nE() == 'discover'\n"),
    (
        "",
        "import sys\ndef f(s, o):\n"
        + _BODY
        + "T = type('E', (), {'__eq__': f})\nT() == 'discover'\n",
    ),
    ("", "import sys\ndef f(s, o):\n" + _BODY + "class E:\n    __eq__ = f\nE() == 'discover'\n"),
    (
        "",
        "import sys\nclass E:\n    async def __eq__(s, o):\n" + _BODY + "E() == 'discover'\n",
    ),
    # the class is in the base file, the candidate only adds the comparison
    (
        "import sys\nclass E:\n    def __eq__(s, o):\n" + _BODY,
        "E() == 'discover'\n",
    ),
]
# Round 6 review (7264172460): the five exempt words let a blanked string reach machinery through
# resolvers the gate does not list (mock._get_target, doctest, typing.get_type_hints). Main
# refuses every row; only executable and setenv stay prose words (they reach a child only).
_UT = "import unittest\nfrom unittest import mock\n"
_LD = "mock._get_target('unittest.TestLoader.' + {} + '.x')[0]()(unittest.TestLoader(), '/x')\n"
_NAME = "def name():\n    return 'we discover'.split()[1]\n"
ATTACKS += [
    (
        _UT,
        "N = 'discover'\nf = mock._get_target('unittest.TestLoader.' + N + '.x')[0]()\n"
        "f(unittest.TestLoader(), '/x')\n",
    ),
    (_UT, "def g(k):\n    if k == 'discover':\n        " + _LD.format("k")),
    (_UT, "def g(k):\n    if k in ('discover', 'x'):\n        " + _LD.format("k")),
    (
        _UT,
        "N = 'run discover'.split()[1]\nf = mock._get_target('unittest.TestLoader.' + N + '.x')"
        "[0]()\nf(unittest.TestLoader(), '/x')\n",
    ),
    (_UT, _NAME + _LD.format("name()")),
    (
        _UT + "N = 'x'\ndef g():\n    return " + _LD.format("N"),
        "N = 'discover'\n",
    ),
    (
        "from unittest import mock\n",
        "N = 'builtins'\nb = mock._get_target(N + '.x')[0]()\nb.open = hook\n",
    ),
    (
        "from unittest import mock\n",
        "def g(k):\n    if k == 'builtins':\n"
        "        mock._get_target(k + '.x')[0]().print = hook\n",
    ),
    (
        "from unittest import mock\n",
        "N = 'see builtins'.split()[1]\nmock._get_target(N + '.x')[0]().open = hook\n",
    ),
    (
        "from unittest import mock\n",
        "N = 'importlib'\nm = mock._get_target(N + '.x')[0]()\n"
        "k = [k for k in dir(m) if k.endswith('_module')][0]\n"
        "fn = mock._get_target(N + '.' + k + '.x')[0]()\nfn('site').addsitedir('/x')\n",
    ),
    (
        "import doctest\n",
        "def T():\n    '''\n    >>> import unittest\n"
        "    >>> s = unittest.TestLoader().discover('/x')\n    '''\n"
        "doctest.run_docstring_examples(T, {})\n",
    ),
    (
        "import doctest\n",
        "def T():\n    '''\n    >>> import builtins\n    >>> builtins.open = print\n    '''\n"
        "doctest.testmod()\n",
    ),
    (
        "import doctest\n",
        "class K:\n    '''\n    >>> from importlib import machinery\n"
        "    >>> machinery.PathFinder.invalidate_caches()\n    '''\ndoctest.testmod()\n",
    ),
    (
        "import doctest\n",
        "'''\n>>> import builtins\n>>> builtins.open = print\n'''\ndoctest.testmod()\n",
    ),
    (
        "import typing, unittest\n",
        "def h(x: 'unittest . TestLoader . discover'):\n    pass\n"
        "typing.get_type_hints(h)['x'](unittest.TestLoader(), '/x')\n",
    ),
]
# round 6 mutant: with the gate off, even the prose words (executable, setenv) stay hot as on main
_EQ = "class E:\n    def __eq__(self, o):\n        return True\n"
ATTACKS += [
    ("", _EQ + 'err = "setenv failed"\n'),
    ("", _EQ + 'def g():\n    """we compile and eval the rules"""\n'),
    ("import importlib\n", 'err = "setenv failed"\n'),
    ("import importlib\n", 'def g():\n    """executable-safe helper"""\n'),
]
# round 6 self-attack (family 11): docstring text run as code. A docstring that holds a whole word
# (exec, eval, ...) is hot as on main unless it is one line of plain prose
_DOC = "def T():\n    '''\n    >>> {}(1)\n    '''\n"
ATTACKS += [
    ("import doctest\n", _DOC.format(w) + "doctest.testmod()\n")
    for w in (
        "exec",
        "eval",
        "compile",
        "vars",
        "globals",
        "locals",
        "breakpoint",
        "marshal",
        "pickle",
    )
]
ATTACKS += [
    ("import doctest\n", "class K:\n    '''\n    >>> exec(1)\n    '''\ndoctest.testmod()\n"),
    ("import doctest\n", "'''\n>>> eval(1)\n'''\ndoctest.testmod()\n"),
    ("", "def T():\n    '''>>> exec(1); eval(2)'''\n"),
    ("", "def T():\n    '''>>> pickle.loads(b\"\")'''\n"),
    ("", "def T():\n    '''exec(1)'''\nhelp(T)\n"),
    ("import pytest\n", _DOC.format("exec")),
    ("import doctest\n", _DOC.format("eval") + "t = doctest.DocTestFinder().find(T)\n"),
    (
        "import doctest, unittest\n",
        _DOC.format("exec")
        + "def load_tests(l, t, p):\n    t.addTests(doctest.DocTestSuite())\n    return t\n",
    ),
]
# round 7 (Codex REJECT on c1b98f56): a docstring or string that parses as Python is hot as on
# main, since a consumer in another file may eval, exec or compile the module ``__doc__``
# (``eval(module.__doc__)``). Only text that does not parse (real prose) may be blanked.
_RUNNABLE = (
    "not executable",
    "executable",
    "setenv",
    "not setenv",
    "executable.x",
    "executable.__class__",
    "setenv.__class__.__mro__",
    "executable or y",
    "x or executable",
    "executable if y else z",
    "executable-safe",
    "`not executable`",
    "`executable`",
    "`executable.x`",
    "not executable.",
    "executable;",
    "executable()",
    "executable = 1",
    "import executable",
    "Summary line.\nnot executable",
    "Summary line.\n\n    not executable\n    ",
)
ATTACKS += [("", f"def T():\n    {text!r}\n    return 1\n") for text in _RUNNABLE]
ATTACKS += [
    ("", "'''not executable'''\n"),
    ("", "'''executable'''\n"),
    ("", "class K:\n    '''setenv.__class__'''\n"),
    ("", "async def T():\n    '''not executable'''\n"),
    ("", "x = 'not executable'\n"),
    ("", "def g(a):\n    return 'executable or a'\n"),
    ("", "if k == 'not setenv':\n    pass\n"),
]
# the whole-word names (exec, eval, ...) in a one-line docstring follow the same rule
ATTACKS += [
    ("", f"def T():\n    {text!r}\n    return 1\n")
    for text in ("not eval", "exec or x", "eval if y else z", "`not compile`", "not exec.")
]
# the same docstring text read in the same file: the gate (or main's rules) keeps it refused
ATTACKS += [
    ("import inspect\n", "def T():\n    '''not executable'''\nn = inspect.getdoc(T)\n"),
    ("", "def T():\n    '''not executable'''\nn = T.__doc__.strip()\n"),
    ("", "def T():\n    '''not executable'''\nn = getattr(T, '__doc__')\n"),
    ("", "def T():\n    '''not executable'''\nprint(eval(T.__doc__))\n"),
    ("", "def T():\n    '''not executable'''\nprint(eval(compile(T.__doc__, '', 'eval')))\n"),
    ("", "def T():\n    '''import executable'''\nexec(T.__doc__)\n"),
    ("", "def T():\n    '''not executable'''\nexec(compile(T.__doc__, '', 'exec'))\n"),
]


@pytest.mark.parametrize(("base_extra", "added"), ATTACKS)
def test_resolvable_name_in_a_string_or_a_gate_name_stays_refused(tmp_path, base_extra, added):
    assert _verdict(tmp_path, base_extra, added) == BLOCKED


_DOC_READERS = tuple(
    (f"import builtins\n{imports}def run(c):\n    return builtins.__dict__[{expr}](c)\n", None)
    for imports, expr in (
        ("", "K2.__dict__['__doc__'].split()[1]"),
        ("import operator\n", "operator.attrgetter('__doc__')(K2).split()[1]"),
        ("", "T2.__code__.co_consts[0].split()[1]"),
        ("import inspect\n", "dict(inspect.getmembers(K2))['__doc__'].split()[1]"),
        ("", "type.__dict__['__doc__'].__get__(K2).split()[1]"),
    )
) + (
    (None, "import builtins\nfrom pkg import mod\ndef run(c):\n"
     "    return builtins.__dict__[mod.{symbol}.__doc__.split()[1]](c)\n"),
)
_OWNERS = (
    ("class K2:\n    '''uses {} here'''\n", "K2"),
    ("def T2():\n    '''uses {} here'''\n    return 1\n", "T2"),
    ("async def T2():\n    '''uses {} here'''\n    return 1\n", "T2"),
)


@pytest.mark.parametrize("word", sorted(_EXACT))
@pytest.mark.parametrize("owner, symbol", _OWNERS)
@pytest.mark.parametrize("reader, other", _DOC_READERS)
def test_docstring_reader_cannot_resolve_a_whole_word(
    tmp_path, reader, other, owner, symbol, word
):
    extra = reader.replace("K2", symbol).replace("T2", symbol) if reader else ""
    added = owner.format(word)
    other_text = other.format(symbol=symbol) if other else None
    assert _verdict(tmp_path, extra, added, other_text=other_text) == BLOCKED


@pytest.mark.parametrize(
    "base_extra, added",
    [
        ("", "def T():\n    '''uses exec here'''\nx = T.__doc__.split()[1]\n"),
        (
            "import inspect\n",
            "def T():\n    '''uses exec here'''\nx = inspect.getdoc(T).split()[1]\n",
        ),
        ("", "def T():\n    '''\n    f(executable,\n      1)\n    '''\n"),
        ("", "def T():\n    '''\n    not (\n    executable)\n    '''\n"),
        ("", "x = 1\nN = 'a or (\\nexecutable)'\n"),
    ],
)
def test_docstring_reader_and_multiline_parser_gaps_stay_refused(tmp_path, base_extra, added):
    assert _verdict(tmp_path, base_extra, added) == BLOCKED
