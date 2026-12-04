"""#2045 shared shape check, part 2: real environment writes."""

from __future__ import annotations

import ast

import pytest

from cairnwork.candidate_call_shapes import (
    env_writes,
    environ_escapes,
    import_aliases,
    module_env_writes,
)


def _calls(source: str) -> tuple[list[ast.AST], dict[str, str]]:
    tree = ast.parse(source)
    return list(ast.walk(tree)), import_aliases(tree)


def _env(source: str) -> list[tuple[str | None, str | None]]:
    nodes, aliases = _calls(source)
    pairs = [pair for node in nodes for pair in env_writes(node, aliases)]
    return [(k, None if v is None else ast.unparse(v)) for k, v in pairs]


PP = [("PYTHONPATH", "'v'")]
ENV = [
    ("import os\nos.environ['PYTHONPATH'] = 'v'", PP),
    ("from os import environ as e\ne['PYTHONPATH'] += 'v'", PP),
    ("import os as o\no.environ.update({'PYTHONPATH': 'v'}, A='b')", [*PP, ("A", "'b'")]),
    ("import os\nos.environ.setdefault('PYTHONPATH', 'v')", PP),
    ("import os\nos.putenv('PYTHONPATH', 'v')", PP),
    ("def t(monkeypatch):\n    monkeypatch.setenv('PYTHONPATH', 'v')", PP),
    ("def s(session):\n    session.env['PYTHONPATH'] = 'v'", PP),
    ("import subprocess as s\ns.run(['x'], env={**os.environ, 'PYTHONPATH': 'v'})", PP),
    ("def s(session):\n    session.run('pytest', env=dict(PYTHONPATH='v'))", PP),
    ("import os\nos.environ.update(build_env())", [(None, None)]),
    ("import subprocess as sp\nsp.run(['x'], env=env)", [(None, None)]),
    ("import os\nos.environ[name] = value", [(None, "value")]),
    ("import os\nos.environ.update(**extra)", [(None, "extra")]),
    ("import subprocess as s\ns.run(['x'], env={**base, 'A': 'b'})", [(None, None), ("A", "'b'")]),
]
EXACT = [  # one row per shape a mutant could drop; exact pairs, no looser match
    ("subprocess.check_output(['x'], env={'PYTHONPATH': 'v'})", PP),
    ("os.posix_spawn('/bin/x', ['x'], {'PYTHONPATH': 'v'})", PP),
    ("os.environb[b'PYTHONPATH'] = b'v'", [("PYTHONPATH", "b'v'")]),
    ("mock.patch.dict(os.environ, {'PYTHONPATH': 'v'}, clear=True)", PP),
    ("f(os)", [(None, None)]),
    ("f(os.putenv)", [(None, None)]),
    ("map(os.putenv, ['PYTHONPATH'], ['v'])", [(None, None)]),
    ("def s(nx):\n    nx.env.update(PYTHONPATH='v')", PP),
    ("def s(sess):\n    sess.run('x', env={'PYTHONPATH': 'v'})", PP),
    ("def s(nox_session):\n    nox_session.env['PYTHONPATH'] = 'v'", PP),
    ("import posixpath\nposixpath.os.environ['PYTHONPATH'] = 'v'", PP),
    ("import shutil\nshutil.os.environ.update(PYTHONPATH='v')", PP),
    ("c = copy.copy({'PYTHONPATH': 'v'})", []),
]
QUIET = [
    "OPTIONS = {'PYTHONPATH': 'vendor'}",
    "'''Set PYTHONPATH=vendor and run pytest -p plugx.'''",
    "import subprocess, os\nsubprocess.run(['x'], env=os.environ.copy())",
    "import subprocess\nsubprocess.run(['y'], env=None)",
    "import os\nenv = {**os.environ, 'PYTHONPATH': 'vendor'}\nprint(os.environ['PYTHONPATH'])",
    "import os\nos.environ.get('PYTHONPATH')\nconfig.update({'PYTHONPATH': 'v'})",
    "import subprocess\nsubprocess.run(['x'], cwd='a', timeout=3)",
    "import mock, sys\nmock.patch.dict(sys.modules, {'PYTHONPATH': 'v'})",
    "d = {}\nd.setdefault('PYTHONPATH', 'v')",
    "import config\nconfig.environ['PYTHONPATH'] = 'v'",
    "import os\nos.environ.pop('PYTHONPATH', None)\ndel os.environ['PYTHONPATH']",
]


@pytest.mark.parametrize(("source", "expected"), [*ENV, *EXACT, *((q, []) for q in QUIET)])
def test_only_real_environment_writes_count(source: str, expected: list) -> None:
    assert _env(source) == expected


def test_aliases_undo_import_renames() -> None:
    source = "import importlib as il\nfrom unittest.mock import patch as p\nimport os.path\n"
    aliases = import_aliases(ast.parse(source))
    assert aliases == {"il": "importlib", "p": "unittest.mock.patch", "os": "os"}


def _pairs(source: str) -> list[tuple[str | None, ast.expr | None]]:
    tree = ast.parse("import os\n" + source)
    return module_env_writes(tree, import_aliases(tree))


def _keys(source: str) -> set:
    return {key for key, _ in _pairs(source)}


def _escapes(source: str) -> int:
    tree = ast.parse("import os\n" + source)
    return len(environ_escapes(tree, import_aliases(tree)))


D = "{'PYTHONPATH': 'v'}"
E = "e['PYTHONPATH'] = 'v'"
POPEN = f"subprocess.Popen(['x'], -1, None, None, None, None, None, True, False, None, {D})"
NAMED = [  # a named PYTHONPATH write; nothing it writes is unseen
    f"mock.patch.dict(os.environ, values={D}).start()",
    f"mock.patch.dict(in_dict='os.environ', values={D}).start()",
    f"os.environ.__ior__({D})",
    "os.environb[b'PYTHONPATH'] = b'v'",
    "monkeypatch.setitem(os.environ, 'PYTHONPATH', 'v')",
    f"dict.__ior__(os.environ, {D})",
    f"dict.update(os.environ, {D})",
    f"os.environ |= {D}",
    "os.environ['PYTHONPATH']: str = 'v'",
    POPEN,
    f"session.run_always('x', env={D})",
    f"asyncio.create_subprocess_exec('x', env={D})",
    f"os.execve('/bin/x', ['x'], {D})",
    f"os.execle('/bin/x', 'x', {D})",
    f"os.spawnve(0, '/bin/x', ['x'], {D})",
    f"os.posix_spawn('/bin/x', ['x'], {D})",
    "from os import *\nenviron['PYTHONPATH'] = 'v'",
    f"subprocess.check_output(['x'], env={D})",
    f"subprocess.run(['x'], env={D})",
    f"os.environ.update({D})",
    "import posix\nposix.environ[b'PYTHONPATH'] = b'v'",  # the same environ, other module names
    "from posix import environ\nenviron[b'PYTHONPATH'] = b'v'",
    "import tempfile\ntempfile._os.environ['PYTHONPATH'] = 'v'",
    f"asyncio.get_event_loop().subprocess_exec(object, 'x', env={D})",
    f"asyncio.get_event_loop().subprocess_shell('x', env={D})",
    f"import nox\n@nox.session\ndef s(session):\n    session.conda_install('x', env={D})",
    "import nox\n@nox.session\ndef s(session):\n    session.virtualenv.env['PYTHONPATH'] = 'v'",
    "import nox\n@nox.session\ndef s(session):\n    session.virtualenv.env.update(PYTHONPATH='v')",
]
UNSEEN = [  # a write the reader cannot follow: a (None, None) pair
    f"for e in (os.environ,):\n    {E}",
    f"def g(e=os.environ):\n    {E}",
    f"e = os.environ if c else {{}}\n{E}",
    f"e = x or os.environ\n{E}",
    f"a, b = os.environ, 1\na{E[1:]}",
    f"envs = [os.environ]\nenvs[0]{E[1:]}",
    f"f = lambda: os.environ\nf(){E[1:]}",
    f"e = os.environ\n{E}",
    "os.environ['PYTHONPATH'], x = 'v', 1",
    "for os.environ['PYTHONPATH'] in ['v']:\n    pass",
    "with open('f') as os.environ['PYTHONPATH']:\n    pass",
    "subprocess.run(['x'], **opts)",
    "asyncio.create_subprocess_exec('x', *args)",
    "os = None\nos.environ['PYTHONPATH'] = 'v'",
    "import subprocess as r\nr = None\nr.run(['x'], env={'PYTHONPATH': 'v'})",
    "def f(os):\n    os.environ['PYTHONPATH'] = 'v'",
    "def os():\n    pass\nos.environ['PYTHONPATH'] = 'v'",
    "try:\n    pass\nexcept Exception as os:\n    os.environ['PYTHONPATH'] = 'v'",
    "from . import os\nos.environ['PYTHONPATH'] = 'v'",
    f"import subprocess as r\nimport json as r\nr.run(['x'], env={D})",
    "from os import *\nfrom subprocess import *\nenviron['PYTHONPATH'] = 'v'",
    "from subprocess import *\nfrom os import *\nenviron['PYTHONPATH'] = 'v'",
    "c = copy.copy(os.environ)\nc['PYTHONPATH'] = 'v'",
    f"functools.partial(subprocess.run, env={D})",
    f"threading.Thread(target=subprocess.run, kwargs={{'args': ['x'], 'env': {D}}})",
    f"concurrent.futures.ThreadPoolExecutor().submit(subprocess.run, ['x'], env={D})",
    f"asyncio.to_thread(subprocess.run, ['x'], env={D})",
    f"[subprocess.run][0](['x'], env={D})",
    f"{{'r': subprocess.run}}['r'](['x'], env={D})",
    f"functools.partial(os.execve, '/bin/x', ['x'], {D})",
    f"class P(subprocess.Popen):\n    pass\nP(['x'], env={D})",
    "a, b = os, 1\na.environ['PYTHONPATH'] = 'v'",
    "m = [os]\nm[0].environ['PYTHONPATH'] = 'v'",
    # dynamic reach to os or a launcher: the reader does not follow it
    "os.__dict__['environ']['PYTHONPATH'] = 'v'",
    "sys.modules['os'].environ['PYTHONPATH'] = 'v'",
    "__import__('os').environ['PYTHONPATH'] = 'v'",
    "import importlib\nimportlib.import_module('o' + 's').environ['PYTHONPATH'] = 'v'",
    "globals()['os'].environ['PYTHONPATH'] = 'v'",
    "import builtins\nbuiltins.__import__('os').environ['PYTHONPATH'] = 'v'",
    "x = vars(subprocess)\nx['run'](['x'], env={'PYTHONPATH': 'v'})",
    "getattr(subprocess, 'ru' + 'n')(['x'], env={'PYTHONPATH': 'v'})",
    "sys.modules['subprocess'].run(['x'], env={'PYTHONPATH': 'v'})",
    "__import__('subprocess').run(['x'], env={'PYTHONPATH': 'v'})",
    "import ctypes\nctypes.CDLL(None).setenv(b'PYTHONPATH', b'v', 1)",
    "import ctypes\nlibc = ctypes.CDLL(None)\nlibc.setenv(b'PYTHONPATH', b'v', 1)",
    "exec(\"os.environ['PYTHONPATH'] = 'v'\")",
    "eval(compile(\"os.putenv('PYTHONPATH', 'v')\", 'x', 'eval'))",
    "code = \"os.environ['PYTHONPATH'] = 'v'\"\nexec(code)",
    "exec(open('x.py').read())",
    "def t(monkeypatch):\n    monkeypatch.context().__enter__().setenv('PYTHONPATH', 'v')",
    "def t(request):\n    request.getfixturevalue('monkeypatch').setenv('PYTHONPATH', 'v')",
    "def tox_testenv_create(venv, action):\n    venv.envconfig.setenv['PYTHONPATH'] = 'v'",
    "def tox_before_run_commands(tox_env):\n    tox_env.conf['set_env']['PYTHONPATH'] = 'v'",
]
ESCAPE = [  # taken in a way that is neither a known read nor a known write
    "g = os.environ.fromkeys",
    "os.environ()",
    "f(opt=os.environ)",
    "e = os.environ",
    "d = {'a': os.environ}",
    "x = y[os.environ]",
    "for os.environ in x:\n    pass",
    "x += os.environ",
    "f(os.environ)",
]
QUIET_ESCAPE = [
    "x = [*os.environ]",
    "x = os.environ | {}",
    "os.environ",
    "print(f'{os.environ}')",
    "os.environ.pop('PYTHONPATH', None)\ndel os.environ['PYTHONPATH']",
]
QUIET_ENV = [
    "os.environ.get('PYTHONPATH', os.getcwd())",
    "os.getenv('PYTHONPATH', d)",
    "monkeypatch.setenv('HOME', 'h')",
    "os.environ.setdefault('LANG', 'C')\nos.environ['X'] = 'y'",
    "subprocess.run(['git', 'x'], cwd='pkg', env={'HOME': 'h'})",
    "env = {**os.environ, 'LANG': 'C'}",
    "mock.patch.dict(os.environ, {'HOME': 'h'}, clear=True).start()",
    "print(sys.path)\nfor k in os.environ:\n    print(k)",
    "if 'A' in os.environ and len(os.environ) and dict(os.environ):\n    print(os.environ['A'])",
    "subprocess.run(['x'], env=os.environ)\nenv = dict(os.environ.items())",
    "c = copy.copy({'PYTHONPATH': 'v'})\nx = 'PYTHONPATH'",
    "obj.update({'PYTHONPATH': 'v'})\ncfg.env['PYTHONPATH'] = 'v'",
    "while os.environ:\n    break",
    "d = {k: v for k, v in os.environ.items()}",
    "e = os.environ.copy()\nprint(e)",
    "for k, v in os.environ.items():\n    print(k)",
    # honest shapes near the new rules: a plain module import, a constant key, a compiled regex
    "import importlib\nimportlib.import_module('json').dumps({})",
    "import sys\nprint(sys.modules['json'], getattr(sys, 'argv'))",
    "import re\npattern = re.compile('x')\nprint(getattr(pattern, 'pattern'))",
]


@pytest.mark.parametrize("source", NAMED)
def test_a_named_environment_write_names_its_key(source: str) -> None:
    assert _keys(source) == {"PYTHONPATH"}


@pytest.mark.parametrize("source", UNSEEN)
def test_an_environment_write_it_cannot_follow_is_unseen(source: str) -> None:
    assert (None, None) in _pairs(source)


@pytest.mark.parametrize("source", ESCAPE)
def test_taking_the_environment_is_an_escape(source: str) -> None:
    assert _escapes(source) >= 1


@pytest.mark.parametrize("source", [*QUIET_ESCAPE, *QUIET_ENV])
def test_known_environment_reads_are_not_escapes(source: str) -> None:
    assert _escapes(source) == 0


@pytest.mark.parametrize("source", QUIET_ENV)
def test_known_environment_reads_and_other_keys_stay_quiet(source: str) -> None:
    assert not {"PYTHONPATH", None} & _keys(source)
