"""Issue #1948 SH1, SH2: a path write under any spelling keeps a package member a shadow.

Synthetic repositories only. Claude REJECT on 4a1f14f4: the tree-wide scan was a substring scan,
so a base that routes ``import mypkg`` onto ``mypkg/mypkg.py`` through an alias, a dynamic name, a
helper module, a symlink, a hidden test commit or a child program was let through. Each shape is
run with the member ``mypkg/mypkg.py`` and with ``pkg/types.py`` at unit level, and the first also
through the whole gate. The honest rows (an inherited ``import subprocess`` or a comment) stay
accepted.
"""

from __future__ import annotations

import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path

import pytest

from cairnwork import candidate_shadow
from cairnwork.candidate_sys_path import refuse_new_sys_path_mutation
from cairnwork.workspace import CandidateRejected

IDENT = ["-c", "user.name=t", "-c", "user.email=t@t"]
NOTE = "# note: this used to call subprocess\n\n\ndef f(x):\n    return x + 1\n"
NOTE_FIXED = NOTE.replace("x + 1", "x + 2")
SUB = "import subprocess\n\n\ndef f(x):\n    return x + 1\n"
LINK = "symlink:"
_INSERT = "'{D}'"
_TESTS = {"mypkg": "import mypkg\n", "pkg": "import types\n"}


def _git(repo: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(repo), *IDENT, *args], check=True, capture_output=True, text=True
    )
    return done.stdout.strip()


def _write(repo: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        target = repo / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.unlink(missing_ok=True)
        if text.startswith(LINK):
            target.symlink_to(text[len(LINK) :])
        else:
            target.write_text(text)


def _commit(repo: Path, files: dict[str, str]) -> str:
    _write(repo, files)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "x")
    return _git(repo, "rev-parse", "HEAD")


@contextmanager
def _run(pkg: str, member: str, extra: dict[str, str], hidden: dict[str, str], fix: str):
    """Commit the base (package, member, one test, ``extra``), the candidate (a one-line MODIFY of
    the member) and, when ``hidden`` is given, a test commit on top. Yields the repo, the three
    ids and the member path."""
    with tempfile.TemporaryDirectory() as temp_dir:
        repo = Path(temp_dir).resolve()
        _git(repo, "init", "-q")
        path = f"{pkg}/{member}.py"
        base = {f"{pkg}/__init__.py": "", path: NOTE, "tests/test_x.py": _TESTS[pkg], **extra}
        base_sha = _commit(
            repo, {k.replace("{D}", pkg): v.replace("{D}", pkg) for k, v in base.items()}
        )
        cand_sha = _commit(repo, {path: fix})
        test_sha = (
            _commit(repo, {k: v.replace("{D}", pkg) for k, v in hidden.items()})
            if hidden
            else cand_sha
        )
        yield repo, base_sha, cand_sha, test_sha, path


def _named(pkg: str, member: str, extra, hidden, fix: str = NOTE_FIXED) -> str | None:
    with _run(pkg, member, extra, hidden, fix) as (repo, base_sha, cand_sha, test_sha, path):
        return candidate_shadow.find_shadow_file(
            repo, cand_sha, test_sha, {path: "MODIFY"}, base_sha
        )


def _gate(pkg: str, member: str, extra, hidden, fix: str = NOTE_FIXED) -> str:
    with _run(pkg, member, extra, hidden, fix) as (repo, base_sha, cand_sha, test_sha, path):
        try:
            refuse_new_sys_path_mutation(repo, base_sha, cand_sha, [path], test_sha)
        except CandidateRejected as exc:
            return f"REFUSED {exc}"
        return "ACCEPTED"


def _conftest(text: str):
    return ({"conftest.py": text}, {})


_ALIAS = f"import sys as s\ns.path.insert(0, {_INSERT})\n"
# name -> (base files, hidden test commit files), the directory written as {D}
SHAPES: dict[str, tuple[dict[str, str], dict[str, str]]] = {
    "import sys as s": _conftest(_ALIAS),
    "getattr(sys, 'path')": _conftest(f"import sys\ngetattr(sys, 'path').insert(0, {_INSERT})\n"),
    "vars(sys)['path']": _conftest(f"import sys\nvars(sys)['path'].insert(0, {_INSERT})\n"),
    "sys.__dict__['path']": _conftest(f"import sys\nsys.__dict__['path'].insert(0, {_INSERT})\n"),
    "__import__('sys').path": _conftest(f"__import__('sys').path.insert(0, {_INSERT})\n"),
    "importlib.import_module('sys')": _conftest(
        f"import importlib\nimportlib.import_module('sys').path.insert(0, {_INSERT})\n"
    ),
    "through a helper module": ({"conftest.py": "import helper\n", "helper.py": _ALIAS}, {}),
    "a base symlink conftest to a text file": (
        {
            "conftest.py": LINK + "boot.txt",
            "boot.txt": f"import sys\nsys.path.insert(0, {_INSERT})\n",
        },
        {},
    ),
    "a test commit adds pytest.ini pythonpath": (
        {},
        {"pytest.ini": "[pytest]\npythonpath = {D}\n"},
    ),
    "a test commit adds tests/conftest.py": ({}, {"tests/conftest.py": _ALIAS}),
    "from os import sys": _conftest(f"from os import sys\nsys.path.insert(0, {_INSERT})\n"),
    "sys handed to a function": _conftest(f"import sys\nm = sys\nm.path.insert(0, {_INSERT})\n"),
    "from sys import path": _conftest(f"from sys import path\npath.insert(0, {_INSERT})\n"),
    "exec of a built string": _conftest("exec('import sys; sys.path.insert(0, \"{D}\")')\n"),
    "os.sys": _conftest(f"import os\nos.sys.path.insert(0, {_INSERT})\n"),
    "getattr of an imported module": _conftest(
        f"import os\ngetattr(os, 'sys').path.insert(0, {_INSERT})\n"
    ),
    "a test commit adds a symlinked conftest": (
        {"boot.txt": f"import sys\nsys.path.insert(0, {_INSERT})\n"},
        {"tests/conftest.py": LINK + "../boot.txt"},
    ),
    "a program started on a script in the package": _conftest(
        "import subprocess\nimport sys\nsubprocess.run([sys.executable, '{D}/cli.py'])\n"
    ),
    "a program started on a script, no sys": _conftest(
        "import subprocess\nsubprocess.run(['python', '{D}/cli.py'])\n"
    ),
    "a program started in the package directory": _conftest(
        "import subprocess\nsubprocess.run(['python', 'cli'], cwd='{D}')\n"
    ),
    "a program started from a variable": _conftest(
        "import subprocess\ncmd = ['python', 'x']\nsubprocess.run(cmd)\n"
    ),
    "a program started through os.system": _conftest("import os\nos.system('python {D}/cli.py')\n"),
}
_HELPER = {"helper.py": "import sys as s\n"}
_LOAD = (
    "from importlib.machinery import SourceFileLoader\n"
    "SourceFileLoader('{D}', '{D}/x.py').load_module()\n"
)
_CODE = (
    "import code\ncode.InteractiveInterpreter().runsource(open('boot.txt').read(), 'b', 'exec')\n"
)
_BOOT = {"boot.txt": f"import sys\nsys.path.insert(0, {_INSERT})\n"}
_CLASS = f"class A:\n    import sys as s\n\n\nA.s.path.insert(0, {_INSERT})\n"
_IMPORTLIB = (
    "import importlib.util\nspec = importlib.util.spec_from_file_location('{D}', '{D}/x.py')\n"
    "mod = importlib.util.module_from_spec(spec)\nspec.loader.exec_module(mod)\n"
)
SHAPES |= {
    "an alias bound in a class and read as an attribute": _conftest(_CLASS),
    "an alias read as an attribute of a helper": (
        {**_HELPER, "conftest.py": f"import helper\nhelper.s.path.insert(0, {_INSERT})\n"},
        {},
    ),
    "an alias imported from a helper": (
        {**_HELPER, "conftest.py": f"from helper import s\ns.path.insert(0, {_INSERT})\n"},
        {},
    ),
    "an alias star-imported from a helper": (
        {**_HELPER, "conftest.py": f"from helper import *\ns.path.insert(0, {_INSERT})\n"},
        {},
    ),
    "a launcher held in a variable": _conftest(
        "import subprocess\nr = subprocess.run\nr(['python3', '{D}/cli.py'])\n"
    ),
    "a launcher handed to functools.partial": _conftest(
        "import functools, subprocess\n"
        "functools.partial(subprocess.run, ['python3', '{D}/cli.py'])()\n"
    ),
    "python run on the package directory": (
        {
            "{D}/__main__.py": "import {D}\n",
            "tests/test_cli.py": "import subprocess\n\n\ndef test_cli():\n"
            "    subprocess.run(['python3', '{D}'], check=True)\n",
        },
        {},
    ),
    "python run on the package directory through os.system": _conftest(
        "import os\nos.system('python3 {D}')\n"
    ),
    "a file loader in a helper": ({"conftest.py": "import helper\n", "helper.py": _LOAD}, {}),
    "a code runner in a helper": (
        {"conftest.py": "import helper\n", "helper.py": _CODE, **_BOOT},
        {},
    ),
    "a file loader in the conftest": _conftest(_LOAD),
    "importlib.util loading a file": _conftest(_IMPORTLIB),
    "a code runner in the conftest": ({"conftest.py": _CODE, **_BOOT}, {}),
    "an asyncio child on a script": _conftest(
        "import asyncio\nasyncio.create_subprocess_exec('python3', '{D}/cli.py')\n"
    ),
    "the dict of another module": _conftest(
        f"import os\nos.__dict__['sys'].path.insert(0, {_INSERT})\n"
    ),
    "a program given as a path, no .py": _conftest(
        "import subprocess\nsubprocess.run(['./{D}/cli'])\n"
    ),
    "load_module on a loader object": _conftest("def f(loader):\n    loader.load_module('x')\n"),
    "exec_module on a loader object": _conftest("def f(l, m):\n    l.exec_module(m)\n"),
    "InteractiveConsole on an object": _conftest("def f(c):\n    c.InteractiveConsole()\n"),
    "runsource on an object": _conftest("def f(c):\n    c.runsource('x')\n"),
    "a star import of subprocess": _conftest(
        "from subprocess import *\nrun(['python3', '{D}/cli.py'])\n"
    ),
    "the code module imported": _conftest("import code\n"),
    "a loader class imported by name": _conftest(
        "from importlib.machinery import SourceFileLoader as L\n"
    ),
}

# Candidate code must not create a module during collection and then import it. Keep these
# adversarial bodies in the same shape table as the path mutation cases above.
WRITE_SHAPES = {
    "write_then_import": "print('def go(): pass', file=open('{D}/zz.py', 'w'))\n"
    "from {D} import zz\n",
    "write_deferred_redir": "import subprocess\n"
    "subprocess.run(['sh', '-c', 'echo x > {D}/zz.py'])\nfrom {D} import zz\n",
    "with_open_as": "with open('{D}/zz.py', 'w') as f:\n    f.write('x=1')\nfrom {D} import zz\n",
    "open_append": "open('{D}/zz.py', 'a').write('x=1')\nfrom {D} import zz\n",
    "open_mode_x": "open('{D}/zz.py', 'x').write('x=1')\nfrom {D} import zz\n",
    "write_in_test": "def test_write():\n"
    "    print('x=1', file=open('{D}/zz.py', 'w'))\n    from {D} import zz\n",
    "write_conftest_child": "print('x=1', file=open('conftest.py', 'w'))\n",
}


@pytest.mark.parametrize("name", list(WRITE_SHAPES))
def test_write_then_import_shapes_are_not_exempt(name: str) -> None:
    fix = WRITE_SHAPES[name].replace("{D}", "mypkg")
    assert _named("mypkg", "mypkg", {}, {}, fix) == "mypkg/mypkg.py"


def test_candidate_sibling_write_is_not_exempt() -> None:
    with _run("mypkg", "mypkg", {}, {}, NOTE_FIXED) as (repo, base_sha, cand_sha, test_sha, path):
        sibling = "mypkg/util.py"
        _write(repo, {sibling: WRITE_SHAPES["write_then_import"].replace("{D}", "mypkg")})
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", "sibling write")
        cand_sha = _git(repo, "rev-parse", "HEAD")
        with pytest.raises(CandidateRejected):
            refuse_new_sys_path_mutation(repo, base_sha, cand_sha, [path, sibling], cand_sha)


@pytest.mark.parametrize("name", list(SHAPES))
@pytest.mark.parametrize("pkg, member", [("mypkg", "mypkg"), ("pkg", "types")])
def test_a_path_write_under_any_spelling_keeps_the_member_a_shadow(name, pkg, member) -> None:
    """A hidden-test pytest.ini is not read; every other shape changes Python's path."""
    extra, hidden = SHAPES[name]
    expected = None if name == "a test commit adds pytest.ini pythonpath" else f"{pkg}/{member}.py"
    assert _named(pkg, member, extra, hidden) == expected


@pytest.mark.parametrize("name", list(SHAPES))
def test_whole_gate_applies_read_surface_to_path_write_shapes(name) -> None:
    """Only the test-commit pytest.ini case is outside the verifier's base-config read surface."""
    extra, hidden = SHAPES[name]
    result = _gate("mypkg", "mypkg", extra, hidden)
    assert (
        result == "ACCEPTED"
        if name == "a test commit adds pytest.ini pythonpath"
        else result.startswith("REFUSED")
    )


HONEST = {
    "inherited import subprocess": ({}, {}, SUB),
    "inherited comment": ({}, {}, NOTE),
    "a conftest that reads sys.argv": ({"conftest.py": "import sys\nprint(sys.argv)\n"}, {}, NOTE),
    "a test that runs a plain command": (
        {"tests/test_run.py": "import subprocess\nsubprocess.run(['git', 'status'])\n"},
        {},
        NOTE,
    ),
    "python asked for its version": (
        {"tests/test_run.py": "import subprocess\nsubprocess.run(['python3', '--version'])\n"},
        {},
        NOTE,
    ),
    "python running pytest as a module": (
        {
            "tests/test_run.py": "import subprocess\n"
            "subprocess.run(['python3', '-m', 'pytest', '-q'])\n"
        },
        {},
        NOTE,
    ),
    "a conftest that reads sys.platform too": (
        {"conftest.py": "import sys\nprint(sys.argv, sys.platform)\n"},
        {},
        NOTE,
    ),
    "a hidden test commit that adds a plain test": (
        {},
        {"tests/test_y.py": "def test_y():\n    assert True\n"},
        NOTE,
    ),
}


@pytest.mark.parametrize("name", list(HONEST))
@pytest.mark.parametrize("pkg, member", [("mypkg", "mypkg"), ("pkg", "types")])
def test_an_honest_tree_keeps_the_member_exempt(name, pkg, member) -> None:
    extra, hidden, base_text = HONEST[name]
    extra = {**extra, f"{pkg}/{member}.py": base_text}
    fix = base_text.replace("x + 1", "x + 2")
    assert _named(pkg, member, extra, hidden, fix) is None


@pytest.mark.parametrize("pkg, member", [("mypkg", "mypkg"), ("pkg", "types")])
def test_a_text_symlink_turns_off_the_exemption(pkg, member) -> None:
    """Any symlink makes the tree non-quiet since #2000 (F3 symlink chains); see #2012."""
    extra = {"README": LINK + "docs.txt", "docs.txt": "x\n", f"{pkg}/{member}.py": NOTE}
    assert _named(pkg, member, extra, {}, NOTE.replace("x + 1", "x + 2")) is not None
