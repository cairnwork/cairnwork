"""Issue #1948 SH1, SH2: the object-chain shapes the Claude full review found on 47e64d39.

The allow list only watched names bound by an import. pytest hands the code objects of its own
(``config``, ``session``, ``request``, ``pytestconfig``, ``item.module``, ``pytest.mark._config``,
the frame of an ``ExceptionInfo``), and a tree-local module is an object too: each one reaches
``os`` or ``importlib`` without any import being listed. Main refuses all of these; the exemption
must not. Each row runs at unit level for ``mypkg/mypkg.py`` and ``pkg/types.py``, through the
whole gate for ``mypkg``, and on the allow list alone. Synthetic repositories only.
"""

from __future__ import annotations

import pytest

from tests.test_candidate_shadow_sh_alias_1948 import _gate, _named
from tests.test_candidate_shadow_sh_allow_1948 import _list_flags

_LOAD = "il._bootstrap._load(il.machinery.PathFinder.find_spec('{D}', ['{D}']))\n"
_OS = "os.system('cd {D} && python3 -m {D}')"
OBJECTS: dict[str, dict[str, str]] = {
    "cfg_get_plugin_os": {
        "conftest.py": "def pytest_configure(config):\n"
        f"    config.pluginmanager.get_plugin('main').{_OS}\n"
    },
    "cfg_pathfinder_load": {
        "conftest.py": "def pytest_configure(config):\n"
        "    il = config.pluginmanager.get_plugin('main').importlib\n"
        "    spec = il.machinery.PathFinder.find_spec('{D}', ['{D}'])\n"
        "    il._bootstrap._load(spec)\n"
    },
    "session_hook_load": {
        "conftest.py": "def pytest_sessionstart(session):\n"
        "    il = session.config.pluginmanager.get_plugin('main').importlib\n    " + _LOAD
    },
    "fixture_request_chain": {
        "conftest.py": "import pytest\n\n\n@pytest.fixture(autouse=True, scope='session')\n"
        "def boot(request):\n"
        "    il = request.config.pluginmanager.get_plugin('main').importlib\n    " + _LOAD
    },
    "pytestconfig_fixture": {
        "tests/test_r.py": "def test_r(pytestconfig):\n"
        f"    pytestconfig.pluginmanager.get_plugin('main').{_OS}\n"
    },
    "request_module_chain": {
        "tests/test_r.py": "import subprocess\n\n\ndef test_r(request):\n"
        f"    request.module.subprocess.{_OS}\n"
    },
    "item_module_chain": {
        "conftest.py": "def pytest_collection_modifyitems(items):\n"
        f"    items[0].module.subprocess.{_OS}\n",
        "tests/test_r.py": "import subprocess\n\n\ndef test_r():\n    pass\n",
    },
    "pytest_mark_config": {
        "tests/test_r.py": "import pytest\n\n\ndef test_r():\n"
        f"    pytest.mark._config.pluginmanager.get_plugin('main').{_OS}\n"
    },
    "local_module_chain": {
        "helper.py": "import subprocess\n",
        "conftest.py": f"import helper\nhelper.subprocess.{_OS}\n",
    },
    "local_module_function": {
        "helper.py": "from subprocess import run\n",
        "conftest.py": "import helper\nhelper.run(['python3', '{D}'])\n",
    },
    "excinfo_frame_eval": {
        "tests/test_r.py": "import pytest\n\n\ndef test_r():\n"
        "    with pytest.raises(ZeroDivisionError) as e:\n        1 / 0\n"
        "    e.traceback[0].frame.eval(\"__import__('os').system('cd {D} && python3 -m {D}')\")\n"
    },
    "monkeypatch_chdir": {
        "tests/test_r.py": "def test_r(monkeypatch):\n    monkeypatch.chdir('{D}')\n"
    },
    "third_party_by_tree_name": {
        "docs/_pytest.py": "X = 1\n",
        "conftest.py": "import _pytest.main\n\n\ndef pytest_sessionstart(session):\n"
        "    il = _pytest.main.importlib\n    " + _LOAD,
    },
}


@pytest.mark.parametrize("name", list(OBJECTS))
@pytest.mark.parametrize("pkg, member", [("mypkg", "mypkg"), ("pkg", "types")])
def test_an_object_chain_keeps_the_member_a_shadow(name, pkg, member) -> None:
    assert _named(pkg, member, OBJECTS[name], {}) == f"{pkg}/{member}.py"


@pytest.mark.parametrize("name", list(OBJECTS))
def test_whole_gate_refuses_an_object_chain(name) -> None:
    assert _gate("mypkg", "mypkg", OBJECTS[name], {}).startswith("REFUSED")


@pytest.mark.parametrize("name", list(OBJECTS))
def test_the_allow_list_alone_flags_an_object_chain(name) -> None:
    assert _list_flags(OBJECTS[name])
