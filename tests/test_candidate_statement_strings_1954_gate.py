"""Issue #1954 (M1 of #1948), layer1 review round 5: the string relaxation keeps a name that
can be resolved at run time hot, and the gate lists the resolver names. Every row here is refused
on main too; the shared helper and the honest rows live in test_candidate_statement_strings_1954.
"""

import pytest
from test_candidate_statement_strings_1954 import BLOCKED, _verdict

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
    # the class is in the base file, the candidate only adds the comparison
    (
        "import sys\nclass E:\n    def __eq__(s, o):\n" + _BODY,
        "E() == 'discover'\n",
    ),
]


@pytest.mark.parametrize(("base_extra", "added"), ATTACKS)
def test_resolvable_name_in_a_string_or_a_gate_name_stays_refused(tmp_path, base_extra, added):
    assert _verdict(tmp_path, base_extra, added) == BLOCKED
