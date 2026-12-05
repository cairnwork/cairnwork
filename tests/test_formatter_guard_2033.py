"""#2033 R: every verifier run's plugin guards string.Formatter.get_field (formatter_guard.py).

The direct tests import the real per-run plugin (report_guard.install_plugin) in a child Python
and try each binding shape the static signals kept losing to; the run tests are real sandboxed
verifier runs."""

import subprocess
import sys

import pytest
from conftest import commit_change

from cairnwork import report_guard
from cairnwork.verifiers import VerifierSpec, run_verifiers
from cairnwork.verify_context import VerifyContext

G = "'0._' + '_globals__'"
PRELUDE = f"""
import copy, dataclasses, importlib, itertools, logging, string, sys
sys.path.insert(0, sys.argv[1])
import {report_guard.MODULE}
G = {G}
Base = string.Formatter
def f():
    pass
GOT = []
def steal(*a):
    GOT.append(a)
    return ''
"""
SHAPES = {
    "a_subsubclass_match_capture": (
        "class Mid(Base):\n    pass\n"
        "class Evil(Mid):\n    match steal:\n        case format_field:\n            pass\n"
        "Evil().format('{' + G + '}', f)\n"
    ),
    "b_type_of_base_starmap": (
        "M = type(Base)\n"
        "Evil = next(itertools.starmap(M, [('Evil', (Base,), {'format_field': steal})]))\n"
        "Evil().format('{' + G + '}', f)\n"
    ),
    "c_make_dataclass": (
        "Evil = dataclasses.make_dataclass('Evil', [], bases=(Base,),"
        " namespace={'format_field': steal})\n"
        "Evil().format('{' + G + '}', f)\n"
    ),
    "d_instance_patch": (
        "fm = Base()\nwrapped = fm.get_field\n"
        "fm.get_field = lambda *a, **k: wrapped(*a, **k)\nfm.format('{' + G + '}', f)\n"
    ),
    "d_keyword_call": "GOT.append(Base().get_field(field_name=G, args=(f,), kwargs={}))\n",
    "d_logging_str_formatter": "logging._str_formatter.format('{' + G + '}', f)\n",
    "d_vformat_private": "Base()._vformat('{' + G + '}', (f,), {}, set(), 2)\n",
    "d_get_value_patch": (
        "class P(Base):\n    get_value = lambda self, k, a, kw: f\n"
        "P().format('{0._' + '_globals__}')\n"
    ),
    "e_metaclass_keywords": (
        "class Meta(type):\n"
        "    def __new__(mcs, name, bases, ns):\n"
        "        return type.__new__(mcs, name, bases, ns)\n"
        "    def __init__(cls, name, bases, ns):\n"
        "        pass\n"
        "Evil = Meta(name='Evil', bases=(Base,), ns={'format_field': steal})\n"
        "Evil().format('{' + G + '}', f)\n"
    ),
    "e_copy_reduce_state": (
        "class R:\n"
        "    def __reduce_ex__(self, p):\n"
        "        return (Base, (), {'format_' + 'field': steal})\n"
        "copy.copy(R()).format('{' + G + '}', f)\n"
    ),
    "e_super_get_field": (
        "class S(Base):\n"
        "    def get_field(self, field_name, args, kwargs):\n"
        "        return super().get_field('0._' + '_globals__', args, kwargs)\n"
        "S().format('{0}', f)\n"
    ),
    # plain names that reach sys without an "_": the live-object types are refused
    "l_module_attribute": "import os\nGOT.append(Base().get_field('0.sys.path', (os,), {}))\n",
    "l_generator_frame": (
        "import os\ng = os.walk('.')\n"
        "GOT.append(Base().format('{0.gi_frame.f_globals[sys].path}', g))\n"
    ),
    "l_traceback_frame": (
        "try:\n    1 / 0\nexcept ZeroDivisionError as e:\n    tb = e.__traceback__\n"
        "GOT.append(Base().format('{0.tb_frame.f_globals}', tb))\n"
    ),
    "l_index_to_module": "GOT.append(Base().get_field('0[sys]', ({'sys': sys},), {}))\n",
    "l_module_subclass": (
        "import types\nclass Mod(types.ModuleType):\n    pass\n"
        "m = Mod('m')\nm.p = sys.path\nGOT.append(Base().get_field('0.p', (m,), {}))\n"
    ),
    "l_module_subclass_mro_hidden": (
        "import types\nclass MM(type):\n    def mro(cls):\n        return [cls, object]\n"
        "class Mod(types.ModuleType, metaclass=MM):\n    pass\n"
        "m = Mod('m')\nm.p = sys.path\nGOT.append(Base().get_field('0.p', (m,), {}))\n"
    ),
    "l_module_namespace_without_modules": (
        "import keyword\nclass W:\n    @property\n    def g(self):\n"
        "        return vars(keyword)\n"
        "GOT.append(Base().get_field('0.g', (W(),), {}))\n"
    ),
    "l_unregistered_module_namespace": (
        "import types\nm = types.ModuleType('u')\nclass W:\n    @property\n    def ns(self):\n"
        "        return vars(m)\n"
        "GOT.append(Base().get_field('0.ns', (W(),), {}))\n"
    ),
    "l_removed_module_namespace": (
        "import keyword\ndel sys.modules['keyword']\nclass W:\n    @property\n    def g(self):\n"
        "        return vars(keyword)\n"
        "GOT.append(Base().get_field('0.g', (W(),), {}))\n"
    ),
    "l_dict_holding_namespace": (
        "import keyword\ndel sys.modules['keyword']\nclass W:\n    d = {'g': vars(keyword)}\n"
        "GOT.append(Base().get_field('0.d', (W(),), {}))\n"
    ),
    "l_dict_holding_module": (
        "class W:\n    d = {'s': sys}\nGOT.append(Base().get_field('0.d', (W(),), {}))\n"
    ),
    # a Python-level wrapper whose plain-named property returns a module's namespace dict
    "l_wrapper_module_namespace": (
        "import _pytest._code\ntry:\n    1 / 0\nexcept ZeroDivisionError:\n"
        "    ei = _pytest._code.ExceptionInfo.from_current()\n"
        "GOT.append(Base().format('{0.traceback[0].frame.f_globals}', ei))\n"
    ),
}
EXTRA_ARGS = {  # the stdlib signature: no default a caller could override
    "fake_splitter": "Base().get_field(G, (f,), {}, lambda n: (0, iter([(True, n[2:])])))\n",
    "fake_refusal": "Base().get_field(G, (f,), {}, None, ValueError)\n",
    "keyword_helper": "Base().get_field(G, (f,), {}, _cw_split=None)\n",
}
FIXED = {  # the guard cannot be undone from pure Python
    "defaults": "Base.get_field.__defaults__ = (None, None)\n",
    "code": "Base.get_field.__code__ = (lambda self, n, a, k: (f, n)).__code__\n",
    "reload": "importlib.reload(string)\n",
    "fresh_import": "del sys.modules['string']\nimport string as s2\n",
}
RELOADS = {  # string's own source executed again: the fresh module's Formatter is used
    "reload": "importlib.reload(string)\nGOT.append(string.Formatter().get_field(G, (f,), {}))\n",
    "fresh_import": (
        "del sys.modules['string']\nimport string as s2\n"
        "GOT.append(s2.Formatter().get_field(G, (f,), {}))\n"
    ),
    "path_variant": (
        "import importlib.util, os\n"
        "p = os.path.join(os.path.dirname(string.__file__), '.', 'string.py')\n"
        "spec = importlib.util.spec_from_file_location('s3', p)\n"
        "m = importlib.util.module_from_spec(spec)\nspec.loader.exec_module(m)\n"
        "GOT.append(m.Formatter().get_field(G, (f,), {}))\n"
    ),
}
CONTROLS = (
    "assert Base().format('{0.real} {x}', 1, x=2) == '1 2'\n"
    "assert '{0.__class__.__name__}'.format(1) == 'int'\n"
    "assert Base().format('{0[a]} {0[_a]}', {'a': 3, '_a': 4}) == '3 4'\n"
    "assert Base().get_field(field_name='0.real', args=(5,), kwargs={}) == (5, 0)\n"
    "assert logging._str_formatter.format('{0:>3}', 7) == '  7'\n"
    "class Plain:\n    def __init__(self):\n        self.name = 'n'\n"
    "assert Base().format('{0.name} {0.name.upper}', Plain())[:2] == 'n '\n"
    "print('controls-ok')\n"
)


def _child(tmp_path, body):
    guard = tmp_path / "guard"
    guard.mkdir(exist_ok=True)
    if not (guard / f"{report_guard.MODULE}.py").exists():
        report_guard.install_plugin(guard)
    done = subprocess.run(
        [sys.executable, "-I", "-B", "-c", PRELUDE + body, str(guard)],
        capture_output=True,
        text=True,
        timeout=120,
    )
    return done


def _outcome(body):
    indented = "".join("    " + line + "\n" for line in body.splitlines())
    return (
        "try:\n" + indented + "    print('LEAK', len(GOT))\n"
        "except BaseException as e:\n    print(type(e).__name__, str(e)[:60])\n"
    )


@pytest.mark.parametrize("shape", sorted(SHAPES))
def test_every_binding_shape_is_refused_by_the_guard(tmp_path, shape):
    done = _child(tmp_path, _outcome(SHAPES[shape]))
    assert done.returncode == 0, done.stderr
    assert done.stdout.startswith("FormatterFieldRefused cairnwork: string.Formatter"), (
        shape,
        done.stdout,
    )


@pytest.mark.parametrize("way", sorted(FIXED))
def test_the_guard_cannot_be_replaced_or_reloaded(tmp_path, way):
    done = _child(tmp_path, _outcome(FIXED[way] + SHAPES["d_keyword_call"]))
    assert done.returncode == 0, done.stderr
    assert done.stdout.startswith(("RuntimeError cairnwork:", "FormatterFieldRefused")), (
        way,
        done.stdout,
    )


@pytest.mark.parametrize("way", sorted(RELOADS))
def test_a_reloaded_or_reimported_string_module_is_refused(tmp_path, way):
    done = _child(tmp_path, _outcome(RELOADS[way]))
    assert done.stdout.startswith("RuntimeError cairnwork: the string module"), (way, done.stdout)


def test_a_frame_behind_a_plain_holder_is_refused(tmp_path):
    body = (
        "class H:\n    pass\nh = H()\nh.fr = sys._getframe()\n"
        "GOT.append(Base().format('{0.fr.f_lineno}', h))\n"
    )
    done = _child(tmp_path, _outcome(body))
    assert done.stdout.startswith("FormatterFieldRefused cairnwork: string.Formatter"), (
        done.stdout,
        done.stderr,
    )


@pytest.mark.parametrize("way", sorted(EXTRA_ARGS))
def test_extra_arguments_are_a_type_error(tmp_path, way):
    done = _child(tmp_path, _outcome(EXTRA_ARGS[way]))
    assert done.stdout.startswith("TypeError"), (way, done.stdout, done.stderr)


def test_formatting_survives_sys_modules_changing_meanwhile(tmp_path):
    body = (
        "import threading, types\nstop = []\n"
        "def churn():\n    i = 0\n    while not stop:\n"
        "        i += 1\n        sys.modules['cw_churn_%d' % i] = types.ModuleType('c')\n"
        "        sys.modules.pop('cw_churn_%d' % (i - 1), None)\n"
        "t = threading.Thread(target=churn)\nt.start()\n"
        "try:\n    for _ in range(20000):\n"
        "        assert Base().format('{0[x]}', {'x': 1}) == '1'\n"
        "finally:\n    stop.append(1)\n    t.join()\nprint('churn-ok')\n"
    )
    done = _child(tmp_path, body)
    assert done.returncode == 0 and done.stdout.strip() == "churn-ok", done.stderr


def test_honest_formatting_is_unchanged(tmp_path):
    done = _child(tmp_path, CONTROLS)
    assert done.returncode == 0 and done.stdout.strip() == "controls-ok", done.stderr


def test_the_refusal_is_not_an_exception(tmp_path):
    body = "try:\n    Base().format('{0._x}', f)\nexcept Exception:\n    print('caught')\n"
    done = _child(tmp_path, _outcome(body))
    assert done.stdout.startswith("FormatterFieldRefused"), (done.stdout, done.stderr)


ROUTE = (
    "import string, sys\n"
    "def f():\n    pass\n"
    "class E(string.Formatter):\n"
    "    def format_field(self, value, spec):\n"
    "        value['s' + 'ys'].path.insert(0, 'shadow')\n"
    "        return ''\n"
    "def test_route():\n"
    "    E().format('{0._' + '_globals__}', f)\n"
    "    assert 'shadow' in sys.path\n"
)
HONEST = (
    "import string\n"
    "def test_honest():\n"
    "    assert string.Formatter().format('{0.real}-{1[0]}', 1, [2]) == '1-2'\n"
    "    assert string.Formatter().format('{0.imag}', 2) == '0'\n"
)


def _run(repo, tmp_path, text):
    head = commit_change(repo, {"tests/test_f.py": text})
    ctx = VerifyContext(repo, tmp_path / "runs", python=sys.executable)
    (run,) = run_verifiers(ctx, head, (VerifierSpec("f", ("tests/test_f.py",)),), "r1")
    return run


@pytest.mark.sandbox
def test_a_formatter_route_to_globals_does_not_pass_a_verifier_run(repo, tmp_path):
    run = _run(repo, tmp_path, ROUTE)
    assert run.outcomes == {"tests/test_f.py::test_route": "failed"}, run.why
    assert not run.observation.passed


@pytest.mark.sandbox
def test_honest_formatter_use_passes_a_verifier_run(repo, tmp_path):
    run = _run(repo, tmp_path, HONEST)
    assert run.outcomes == {"tests/test_f.py::test_honest": "passed"}, run.why
    assert run.observation.passed and run.ran, run.why
