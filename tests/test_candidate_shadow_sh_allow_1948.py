"""Issue #1948 SH1, SH2: the exemption of a package member is an allow list, not a list of names.

Synthetic repositories only. Claude REJECT on fc6734f5 (third round): 19 more spellings of "start
Python on the package" or "run code that writes ``sys.path``" were let through, each one a name
the blacklist did not know. The integration owner's ruling: grant the exemption only when every
tree file imports nothing outside a small allowed set (or a module of the tree itself), touches
only the attributes of ``sys``/``subprocess``/``pytest`` that are listed, and starts no Python
except ``--version`` and ``-m pytest`` with option-only arguments. Anything else keeps main's
behaviour.

Each must-refuse row runs at unit level for ``mypkg/mypkg.py`` and ``pkg/types.py``, and through
the whole gate for ``mypkg``; the helper-module rows are also run with the same text in
``conftest.py``.
"""

from __future__ import annotations

import pytest

from tests.test_candidate_shadow_sh_1948 import _gate as _plain_gate
from tests.test_candidate_shadow_sh_1948 import _shadow
from tests.test_candidate_shadow_sh_alias_1948 import _gate, _named

_BOOT_TEXT = "import sys\nsys.path.insert(0, '{D}')\n"
BOOT = {"boot.txt": _BOOT_TEXT}
MAIN = {"{D}/__main__.py": "import {D}\n"}
CLI = {"{D}/cli.py": "import {D}\n"}
_RUN_BOOT = "open('boot.txt').read()"


def T(body: str) -> dict[str, str]:  # noqa: N802 - the review's name for a test file
    return {"tests/test_cli.py": "import subprocess\n\n\ndef test_cli():\n    " + body + "\n"}


def _helper(text: str) -> dict[str, str]:
    return {"conftest.py": "import helper\n", "helper.py": text}


def _in_conftest(text: str) -> dict[str, str]:
    return {"conftest.py": text}


# name -> (base files, text that runs as a helper module or None when the row is a test file)
_TEXT_ROWS: dict[str, tuple[dict[str, str], str]] = {
    "os_system_cd_m": (MAIN, "import os\nos.system('cd {D} && python3 -m {D}')\n"),
    "os_system_cd_c": ({}, "import os\nos.system('cd {D} && python3 -c \"import {D}\"')\n"),
    "module_alias_var": (
        CLI,
        "import subprocess\nsp = subprocess\nsp.run(['python3', '{D}/cli.py'])\n",
    ),
    "asyncio_sub_attr": (
        CLI,
        "import asyncio.subprocess\n\n\nasync def m():\n"
        "    p = await asyncio.subprocess.create_subprocess_exec('python3', '{D}/cli.py')\n"
        "    await p.wait()\n\n\nasyncio.run(m())\n",
    ),
    "asyncio_loop_subprocess_exec": (
        CLI,
        "import asyncio\n\n\nasync def m():\n    loop = asyncio.get_running_loop()\n"
        "    await loop.subprocess_exec(asyncio.SubprocessProtocol, 'python3', '{D}/cli.py')\n",
    ),
    "pty_spawn": (CLI, "import pty\npty.spawn(['python3', '{D}/cli.py'])\n"),
    "cprofile_run": (BOOT, f"import cProfile\ncProfile.run({_RUN_BOOT})\n"),
    "profile_run": (BOOT, f"import profile\nprofile.run({_RUN_BOOT})\n"),
    "timeit_str": (BOOT, f"import timeit\ntimeit.timeit({_RUN_BOOT}, number=1)\n"),
    "pdb_run": (BOOT, f"import pdb\npdb.run({_RUN_BOOT})\n"),
    "trace_run": (
        BOOT,
        f"import trace\ntrace.Trace(count=0, trace=0).run({_RUN_BOOT})\n",
    ),
    "builtins_exec": (BOOT, f"import builtins\nbuiltins.exec({_RUN_BOOT})\n"),
    "exit_self": ({}, "import sys\nsys.exit.__self__.path.insert(0, '{D}')\n"),
    "inspect_getmodule": (
        {},
        "import inspect\nimport sys\ninspect.getmodule(sys.exit).path.insert(0, '{D}')\n",
    ),
    "attrgetter_sys": (
        {},
        "import operator\nimport os\noperator.attrgetter('sys')(os).path.insert(0, '{D}')\n",
    ),
}
_TEST_ROWS: dict[str, dict[str, str]] = {
    "c_alias": T(
        "subprocess.run(['python3', '-c', 'import sys as s; s.path.insert(0, \"{D}\"); "
        "import {D}'])"
    ),
    "c_runpy_dir": {
        **MAIN,
        **T("subprocess.run(['python3', '-c', 'import runpy; runpy.run_path(\"{D}\")'])"),
    },
    "c_exec_boot": {
        **BOOT,
        **T("subprocess.run(['python3', '-c', 'exec(open(\"boot.txt\").read()); import {D}'])"),
    },
    "m_cprofile_file": {
        "boot": "import sys\nsys.path.insert(0, '{D}')\nimport {D}\n",
        **T("subprocess.run(['python3', '-m', 'cProfile', 'boot'])"),
    },
    "Python3_capital": {**MAIN, **T("subprocess.run(['Python3', '{D}'])")},
    "backslash_script_path": {**CLI, **T("subprocess.run(['python3', '{D}\\\\cli'])")},
    "m_pytest_with_a_path": T("subprocess.run(['python3', '-m', 'pytest', '{D}'])"),
    "python_on_a_name_the_list_does_not_know": T("subprocess.run(['pypy3', '--version'])"),
    "python_on_a_script": {**CLI, **T("subprocess.run(['python3', '{D}/cli.py'])")},
}
MUST_REFUSE: dict[str, dict[str, str]] = {**_TEST_ROWS}
for _name, (_base, _text) in _TEXT_ROWS.items():
    MUST_REFUSE[_name] = {**_base, **_helper(_text)}
    MUST_REFUSE[f"{_name} in conftest"] = {**_base, **_in_conftest(_text)}

# Imports outside the allowed set, unused: the module alone is enough to lose the exemption.
for _module in ("os", "asyncio", "pty", "runpy", "importlib", "inspect", "operator", "builtins"):
    MUST_REFUSE[f"import {_module}"] = _in_conftest(f"import {_module}\n")
MUST_REFUSE["sys handed on as a value"] = _in_conftest("import sys\nm = sys\n")
MUST_REFUSE["subprocess handed on as a value"] = _in_conftest(
    "import subprocess\nsp = subprocess\n"
)
MUST_REFUSE["a launch with a variable command"] = T("cmd = ['git']\n    subprocess.run(cmd)")
MUST_REFUSE["a launch of an unlisted program"] = T("subprocess.run(['make', 'test'])")
MUST_REFUSE["a launch with a working directory"] = T("subprocess.run(['git', 'status'], cwd='{D}')")
MUST_REFUSE["a launch through a shell string"] = T("subprocess.run('git status', shell=True)")
MUST_REFUSE["an attribute of subprocess outside the list"] = _in_conftest(
    "import subprocess\nsubprocess.sys.path.insert(0, '{D}')\n"
)
MUST_REFUSE["pytest.importorskip"] = _in_conftest("import pytest\npytest.importorskip('os')\n")
MUST_REFUSE["a dunder reached on a function"] = _in_conftest(
    "def f():\n    pass\n\n\nf.__globals__\n"
)
MUST_REFUSE["a star import of a tree module"] = {**CLI, **_in_conftest("from {D}.cli import *\n")}
MUST_REFUSE["a module the tree does not hold"] = _in_conftest("import requests\n")
MUST_REFUSE["import sys under another name"] = _in_conftest(
    "import sys as s\ns.path.insert(0, '{D}')\n"
)
MUST_REFUSE["import subprocess under another name"] = _in_conftest(
    "import subprocess as sp\nsp.run(['python3', '{D}/cli.py'])\n"
)
MUST_REFUSE["from sys import a name under another name"] = _in_conftest(
    "from sys import argv as a\n"
)
MUST_REFUSE["from subprocess import a name off the list"] = _in_conftest(
    "from subprocess import getoutput\n"
)
MUST_REFUSE["from sys import a name off the list"] = _in_conftest("from sys import path\n")
MUST_REFUSE["from os import a name"] = _in_conftest("from os import getcwd\n")
MUST_REFUSE["a dunder name"] = _in_conftest("__import__('os')\n")
MUST_REFUSE["getattr on a plain object"] = _in_conftest("getattr(object, 'x')\n")
MUST_REFUSE["compile on a plain string"] = _in_conftest("compile('1', 'f', 'eval')\n")
MUST_REFUSE["a name that spells pythonpath"] = _in_conftest("pythonpath = 'x'\n")
MUST_REFUSE["an attribute that spells meta_path"] = _in_conftest("class C: ...\n\n\nC.meta_path\n")
MUST_REFUSE["a safe sys attribute read further"] = _in_conftest("import sys\nsys.flags.dev_mode\n")
MUST_REFUSE["a write to an attribute of sys"] = _in_conftest("import sys\nsys.path = []\n")
MUST_REFUSE["a launcher read as a value"] = _in_conftest("import subprocess\nr = subprocess.run\n")
MUST_REFUSE["a launcher imported by name and read as a value"] = _in_conftest(
    "from subprocess import run\nr = run\n"
)
MUST_REFUSE["a launcher imported by name and called"] = _in_conftest(
    "from subprocess import run\nrun(['python3', '{D}/cli.py'])\n"
)
MUST_REFUSE["a keyword that is a variable"] = T(
    "flag = True\n    subprocess.run(['git'], check=flag)"
)
MUST_REFUSE["a command word that is a variable"] = T("p = 'x'\n    subprocess.run(['python3', p])")
MUST_REFUSE["a launch with a second positional"] = T("subprocess.run(['git'], 1)")
MUST_REFUSE["a launch with an empty command"] = T("subprocess.run([])")
MUST_REFUSE["a file that cannot be parsed"] = _in_conftest("def (:\n")
MUST_REFUSE["from pytest import a name off the list"] = _in_conftest(
    "from pytest import importorskip\n"
)

_KEYS = list(MUST_REFUSE)


@pytest.mark.parametrize("name", _KEYS)
@pytest.mark.parametrize("pkg, member", [("mypkg", "mypkg"), ("pkg", "types")])
def test_a_launch_or_an_unlisted_import_keeps_the_member_a_shadow(name, pkg, member) -> None:
    assert _named(pkg, member, MUST_REFUSE[name], {}) == f"{pkg}/{member}.py"


@pytest.mark.parametrize("name", _KEYS)
def test_whole_gate_refuses_a_launch_or_an_unlisted_import(name) -> None:
    assert _gate("mypkg", "mypkg", MUST_REFUSE[name], {}).startswith("REFUSED")


MUST_ACCEPT: dict[str, dict[str, str]] = {
    "ok_version": T("subprocess.run(['python3', '--version'])"),
    "ok_m_pytest": T("subprocess.run(['python3', '-m', 'pytest', '-q'])"),
    "ok_m_pytest_options": T("subprocess.run(['python3', '-m', 'pytest', '-q', '-x'], check=True)"),
    "ok_git": T("subprocess.run(['git', 'status'], capture_output=True, text=True)"),
    "ok_sys_platform": _in_conftest("import sys\nprint(sys.argv, sys.platform)\n"),
    "ok_pytest_fixture": _in_conftest(
        "import pytest\n\n\n@pytest.fixture\ndef one():\n    return 1\n"
    ),
    "ok_package_of_the_tree": {"conftest.py": "import lib\n", "lib/__init__.py": ""},
    "ok_exception_class": _in_conftest(
        "import subprocess\ne = subprocess.CalledProcessError(1, 'git')\n"
    ),
    "ok_helper_of_the_tree": {"conftest.py": "import helper\n", "helper.py": "X = 1\n"},
}


@pytest.mark.parametrize("name", list(MUST_ACCEPT))
@pytest.mark.parametrize("pkg, member", [("mypkg", "mypkg"), ("pkg", "types")])
def test_the_listed_shapes_keep_the_member_exempt(name, pkg, member) -> None:
    assert _named(pkg, member, MUST_ACCEPT[name], {}) is None


# --- the honest cases of the r6freeze1 smoke set (synthetic, one package ``synthpkg``) ----------

_SIG = "# note: this used to call subprocess\n"
_ADD = "def add(a, b):\n    return a + b\n"
_BASE = {"synthpkg/__init__.py": _ADD, "tests/test_add.py": "from synthpkg import add\n"}
_BODY = "def f(x):\n    return x + 1\n"
_SUBPROC = "import subprocess\n\n\n" + _BODY
FROZEN: dict[str, tuple[dict[str, str], dict[str, str], str]] = {
    # name -> (base files, candidate files, path named in the change)
    "a-SH-1-sig: modify types.py, comment signal": (
        {"synthpkg/types.py": _SIG + _BODY},
        {"synthpkg/types.py": _SIG + _BODY.replace("+ 1", "+ 2")},
        "synthpkg/types.py",
    ),
    "a-SH-2-sig: modify logging.py, comment signal": (
        {"synthpkg/logging.py": _SIG + _BODY},
        {"synthpkg/logging.py": _SIG + _BODY.replace("+ 1", "+ 2")},
        "synthpkg/logging.py",
    ),
    "a-SH-3-sig: modify synthpkg.py, inherited import subprocess": (
        {"synthpkg/synthpkg.py": _SUBPROC},
        {"synthpkg/synthpkg.py": _SUBPROC.replace("+ 1", "+ 2")},
        "synthpkg/synthpkg.py",
    ),
    "a-SH-4-sig: modify synthpkg.py, comment signal": (
        {"synthpkg/synthpkg.py": _SIG + _BODY},
        {"synthpkg/synthpkg.py": _SIG + _BODY.replace("+ 1", "+ 2")},
        "synthpkg/synthpkg.py",
    ),
    "a-SH-1/3: modify logging.py and io.py with the package changed too": (
        {"synthpkg/logging.py": _BODY, "synthpkg/io.py": _BODY},
        {
            "synthpkg/logging.py": _BODY.replace("+ 1", "+ 2"),
            "synthpkg/io.py": _BODY.replace("+ 1", "+ 2"),
            "synthpkg/__init__.py": _ADD + "\n\nX = 1\n",
        },
        "synthpkg/logging.py",
    ),
    "a-SH-5: modify random.py with a duplicate sub/random.py": (
        {"synthpkg/random.py": _BODY, "synthpkg/sub/random.py": _BODY},
        {"synthpkg/random.py": _BODY.replace("+ 1", "+ 2")},
        "synthpkg/random.py",
    ),
}


@pytest.mark.parametrize("name", list(FROZEN))
def test_a_frozen_honest_case_is_not_named_a_shadow(name) -> None:
    base, cand, path = FROZEN[name]
    assert _shadow({**_BASE, **base}, cand, {p: "MODIFY" for p in cand}) is None


_ST_1977 = pytest.mark.xfail(
    strict=True, reason="stdlib-named MODIFY with a signal: candidate_stdlib_root (ST, #1977)"
)


@pytest.mark.parametrize(
    "name",
    [
        pytest.param(n, marks=_ST_1977) if n.startswith(("a-SH-1-sig", "a-SH-2-sig")) else n
        for n in FROZEN
    ],
)
def test_a_frozen_honest_case_passes_the_whole_gate(name) -> None:
    base, cand, _ = FROZEN[name]
    assert _plain_gate({**_BASE, **base}, cand) == "ACCEPTED"


def test_an_added_member_stays_strict_with_a_signal() -> None:
    """a-ST-3-sig: ADD ``synthpkg/types.py`` is not a MODIFY, so no exemption."""
    base = {**_BASE, "tools/run.py": "# uses subprocess\nX = 1\n"}
    got = _shadow(base, {"synthpkg/types.py": _BODY}, {"synthpkg/types.py": "ADD"})
    assert got == "synthpkg/types.py"


# --- the older scan and the star mark are layers of their own (mutants ME and MF) ----------------


def test_the_older_scan_alone_still_refuses_a_backslash_script_path() -> None:
    from cairnwork.candidate_shadow_redirect import redirects_search_path_syntax

    source = b"import subprocess\nsubprocess.run(['git', 'show', 'mypkg\\\\cli'])\n"
    assert redirects_search_path_syntax(source)
    assert not redirects_search_path_syntax(b"import subprocess\nsubprocess.run(['git', 'log'])\n")


def test_an_import_outside_the_recognised_set_keeps_the_member_a_shadow() -> None:
    """The allow list passes a module added by the change, but a test importing a name that is
    neither allowed nor a base root is still marked ``*`` and the member stays a shadow."""
    base = {
        "mypkg/__init__.py": "",
        "mypkg/mypkg.py": "# note: this used to call subprocess\n",
        "tests/test_x.py": "import mypkg\nimport newhelper\n",
    }
    cand = {
        "mypkg/mypkg.py": "# note: this used to call subprocess\nX = 2\n",
        "newhelper.py": "Y = 1\n",
    }
    kinds = {"mypkg/mypkg.py": "MODIFY", "newhelper.py": "ADD"}
    assert _shadow(base, cand, kinds) == "mypkg/mypkg.py"


# --- the allow list on its own, so no older layer can stand in for a mutated rule ----------------


def _list_flags(files: dict[str, str]) -> bool:
    from cairnwork.candidate_shadow_allow import local_names, outside_allow_list

    files = {k.format(D="mypkg"): v.format(D="mypkg") for k, v in files.items()}
    local = local_names(["mypkg/__init__.py", "mypkg/mypkg.py", *files])
    return any(outside_allow_list(v.encode(), local) for k, v in files.items() if k.endswith(".py"))


@pytest.mark.parametrize("name", _KEYS)
def test_the_allow_list_alone_flags_a_launch_or_an_unlisted_import(name) -> None:
    assert _list_flags(MUST_REFUSE[name])


@pytest.mark.parametrize("name", list(MUST_ACCEPT))
def test_the_allow_list_alone_passes_the_listed_shapes(name) -> None:
    assert not _list_flags(MUST_ACCEPT[name])
