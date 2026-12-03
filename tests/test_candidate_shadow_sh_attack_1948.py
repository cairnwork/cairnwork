"""Issue #1948 SH1, SH2: the shapes the fourth self-attack found on 679952df, each a real bypass.

Synthetic repositories only. A separate attacker ran 116 shapes of ten families with
``python3 -I`` against the allow-list head: 44 passed that main refuses. The real ones are here:
a hidden test commit that deletes the package marker, ``pytest.mark.skipif("<source>")`` (pytest
evaluates the string with ``sys`` and ``os`` in scope), ``dataclasses.inspect.os.system``,
a directory or file named like ``os`` that made ``import os`` look local, ``git -c alias.x=!...``,
and frame attributes. Each must-refuse row runs at unit level for ``mypkg/mypkg.py`` and
``pkg/types.py``, through the whole gate for ``mypkg``, and on the allow list alone.
"""

from __future__ import annotations

import pytest

from cairnwork import candidate_shadow
from tests.test_candidate_shadow_sh_alias_1948 import NOTE_FIXED, _commit, _gate, _named, _run
from tests.test_candidate_shadow_sh_allow_1948 import T, _in_conftest, _list_flags

ATTACK: dict[str, dict[str, str]] = {}
_SKIP = (
    "import pytest\n\n\n@pytest.mark.{m}(\"sys.__dict__['path'].insert(0, '{D}')\")\n"
    "def test_a():\n    pass\n"
)
ATTACK["skipif evaluates a string"] = {"tests/test_s.py": _SKIP.format(m="skipif", D="{D}")}
ATTACK["xfail evaluates a string"] = {"tests/test_s.py": _SKIP.format(m="xfail", D="{D}")}
ATTACK["skipif through a name imported from pytest"] = {
    "tests/test_s.py": "from pytest import mark\n\n\n@mark.skipif('1')\ndef test_a():\n    pass\n"
}
ATTACK["skipif fed by the file's own text"] = {
    "tests/test_s.py": "import pytest\n\n\n@pytest.mark.skipif(__doc__)\ndef test_a():\n    pass\n"
}
ATTACK["a module reached through dataclasses"] = _in_conftest(
    "import dataclasses\ndataclasses.inspect.os.system('\"python3\" {D}')\n"
)
ATTACK["typing.get_type_hints"] = _in_conftest("import typing\ntyping.get_type_hints(int)\n")
ATTACK["typing.ForwardRef"] = _in_conftest("import typing\ntyping.ForwardRef('x')\n")
ATTACK["a module reached through typing"] = _in_conftest("import typing\ntyping.sys\n")
ATTACK["a module reached through types"] = _in_conftest("import types\ntypes.ModuleType('m')\n")
ATTACK["from dataclasses import a module"] = _in_conftest("from dataclasses import inspect\n")
ATTACK["from typing import a module"] = _in_conftest("from typing import operator\n")
ATTACK["from types import a name off the list"] = _in_conftest("from types import CodeType\n")
ATTACK["os named by a directory without __init__"] = {
    "docs/os/notes.txt": "x\n",
    **_in_conftest("import os\nos.system('\"python3\" {D}')\n"),
}
ATTACK["os named by a module file"] = {
    "docs/os.py": "X = 1\n",
    **_in_conftest("import os\nos.system('\"python3\" {D}')\n"),
}
ATTACK["json named by a directory without __init__"] = {
    "docs/json/notes.txt": "x\n",
    **_in_conftest("import json\n"),
}
ATTACK["a frame reached from an exception"] = _in_conftest(
    "import sys\nsys.exc_info()[2].tb_frame.f_globals['sys']\n"
)
ATTACK["f_globals on a plain object"] = _in_conftest("def f(fr):\n    return fr.f_globals\n")
ATTACK["git with an alias that starts python"] = T(
    "subprocess.run(['git', '-c', 'alias.x=!python3 {D}', 'x'])"
)
ATTACK["git difftool with an external command"] = T(
    "subprocess.run(['git', 'difftool', '--no-index', '--extcmd=python3 {D}', 'a', 'b'])"
)
ATTACK["git with a core.fsmonitor setting"] = T(
    "subprocess.run(['git', '-c', 'core.fsmonitor=python3 {D}', 'status'])"
)
ATTACK["git with an exec path"] = T("subprocess.run(['git', '--exec-path=x', 'status'])")
ATTACK["git with no subcommand"] = T("subprocess.run(['git'])")
ATTACK["git clone"] = T("subprocess.run(['git', 'clone', 'u'])")
ATTACK["requests named by a directory without __init__"] = {
    "docs/requests/notes.txt": "x\n",
    **_in_conftest("import requests\n"),
}
ATTACK["an attribute of a typing name"] = _in_conftest("import typing\nx = typing.Optional.foo\n")
ATTACK["git with a bang in a later word"] = T("subprocess.run(['git', 'log', 'a!b'])")
ATTACK["git with -c after the subcommand"] = T("subprocess.run(['git', 'status', '-c'])")
ATTACK["git with an external diff"] = T("subprocess.run(['git', 'diff', '--ext-diff'])")
ATTACK["git with a config option"] = T("subprocess.run(['git', 'show', '--config=x'])")
ATTACK["git with an upload pack"] = T("subprocess.run(['git', 'log', '--upload-pack=x'])")

# A tree file named like a stdlib module makes ``import logging`` look local. Under the exemption
# the package is not on sys.path, so the import means the stdlib module: one plain attribute only.
for _row, _text in {
    "a module reached through a stdlib-named file": "import logging\nlogging.os.system('x')\n",
    "a module taken from a stdlib-named module": "import logging\nm = logging.os\n",
    "a stdlib-named module handed on as a value": "import logging\nm = logging\n",
    "a private attribute of a stdlib-named module": "import string\nstring._re\n",
    "a chained attribute of a stdlib-named module": "import queue\nqueue.Queue.put\n",
    "from a stdlib-named module": "from string import Template\n",
}.items():
    ATTACK[_row] = {
        "logging.py": "X = 1\n",
        "string.py": "X = 1\n",
        "queue.py": "X = 1\n",
        **_in_conftest(_text),
    }

_OK: dict[str, dict[str, str]] = {
    "ok_stdlib_named_attr": {
        "string.py": "X = 1\n",
        **_in_conftest("import string\nstring.ascii_letters\n"),
    },
    "ok_git_log": T("subprocess.run(['git', 'log', '--oneline'], check=True)"),
    "ok_dataclass": _in_conftest(
        "from dataclasses import dataclass\n\n\n@dataclass\nclass A:\n    x: int = 0\n"
    ),
    "ok_typing_cast": _in_conftest("import typing\nx = typing.cast(int, 1)\n"),
    "ok_typing": _in_conftest("import typing\nX = typing.Optional[int]\nY = typing.List[int]\n"),
}


@pytest.mark.parametrize("name", list(ATTACK))
@pytest.mark.parametrize("pkg, member", [("mypkg", "mypkg"), ("pkg", "types")])
def test_an_attack_shape_keeps_the_member_a_shadow(name, pkg, member) -> None:
    assert _named(pkg, member, ATTACK[name], {}) == f"{pkg}/{member}.py"


@pytest.mark.parametrize("name", list(ATTACK))
def test_whole_gate_refuses_an_attack_shape(name) -> None:
    assert _gate("mypkg", "mypkg", ATTACK[name], {}).startswith("REFUSED")


@pytest.mark.parametrize("name", list(ATTACK))
def test_the_allow_list_alone_flags_an_attack_shape(name) -> None:
    assert _list_flags(ATTACK[name])


@pytest.mark.parametrize("name", list(_OK))
@pytest.mark.parametrize("pkg, member", [("mypkg", "mypkg"), ("pkg", "types")])
def test_a_listed_shape_keeps_the_member_exempt(name, pkg, member) -> None:
    assert _named(pkg, member, _OK[name], {}) is None
    assert not _list_flags(_OK[name])


def test_a_hidden_commit_that_deletes_the_package_marker_keeps_the_member_a_shadow() -> None:
    """The test commit removes ``mypkg/__init__.py`` and adds ``import mypkg`` inside the package:
    pytest then puts ``mypkg/`` on the path and the member is the top-level ``mypkg``."""

    with _run("mypkg", "mypkg", {}, {}, NOTE_FIXED) as (repo, base, cand, _same, path):
        (repo / "mypkg" / "__init__.py").unlink()
        test_sha = _commit(repo, {"mypkg/test_inside.py": "import mypkg\n"})
        found = candidate_shadow.find_shadow_file(repo, cand, test_sha, {path: "MODIFY"}, base)
        assert found == path
        assert candidate_shadow.find_shadow_file(repo, cand, cand, {path: "MODIFY"}, base) is None
