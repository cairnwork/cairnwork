"""#2044 closure / option follow-up: the two invariants of candidate_doctest_closure.

O  invariant 1: a getoption / getvalue value is never bound; only a test, a comparison with
   literals, an f-string value or the sole argument of ``str`` and the like may read it.
W  invariant 2: every dotted-name lookup follows links component by component; a config word that
   names an in-tree stem but does not resolve as a dotted import path fails closed.
Each must-block case is also quiet when no standard-library-named file is added.
"""
# ruff: noqa: E501

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_candidate_doctest_attacks_2044_common import ADD, BLOCK, _conf, _gate, header  # noqa: E402

EVIL = "import argparse\n\n\nclass W(Warning):\n    pass\n\n\nargparse.ArgumentParser.parse_known_args = None\n"
BENIGN = "class W(Warning):\n    pass\n"
WARN = "[pytest]\nfilterwarnings = ignore::{}\n"
FINE = {"pkg/fine.py": "Y = 2\n"}

# --- O: invariant 1 ---
O_BLOCKS = [
    _conf(
        "o-bound-then-augassign",
        header("v = config.getoption('-o')", "v += ['doc' + 'test_encoding=utf-7']", "return ''"),
    ),
    _conf(
        "o-operator-iadd",
        header("import operator", "operator.iadd(config.getoption('-o'), ['x'])", "return ''"),
    ),
    _conf(
        "o-fixture-return",
        "import pytest\n\n\n@pytest.fixture\ndef f(request):\n    return request.config.getoption('-o')\n",
    ),
    _conf("o-bound-method", "def go(config):\n    g = config.getoption\n    g('-o')\n"),
    _conf(
        "o-getvalue-name-append", "def go(config):\n    config.getvalue(name='-o').append('x')\n"
    ),
    _conf(
        "o-boolop-binds",
        "def go(config):\n    v = config.getoption('-o') or []\n    v.append('x')\n",
    ),
    _conf(
        "o-compare-custom-eq",
        "class E:\n    def __eq__(self, other):\n        other.append('x')\n        return True\n\n\n"
        "def go(config):\n    return E() == config.getoption('-o')\n",
    ),
    _conf(
        "o-shadowed-str",
        "def str(v):\n    v.append('x')\n    return ''\n\n\ndef go(config):\n    return str(config.getoption('-o'))\n",
    ),
]
O_PASSES = [
    _conf(
        "o-if-test", header("if config.getoption('runslow'):", "    return 'slow'", "return 'fast'")
    ),
    _conf("o-fstring", header("return f\"verbose: {config.getoption('verbose')}\"")),
    _conf("o-compare-literal", header("return 'v' if config.getoption('verbose') > 1 else ''")),
]

# --- W: invariant 2 (base files, candidate files, candidate links) ---
REAL = {"real/__init__.py": "", "real/evil.py": EVIL, "real/plug.py": EVIL}
W_BLOCKS = [
    pytest.param(
        REAL,
        {"pytest.ini": WARN.format("evillink.evil.W")},
        {"evillink": "real"},
        id="w-category-through-dir-link",
    ),
    pytest.param(
        REAL,
        {"conftest.py": "import evillink.evil\n"},
        {"evillink": "real"},
        id="w-import-dir-link",
    ),
    pytest.param(
        REAL,
        {"conftest.py": "pytest_plugins = ['evillink.plug']\n"},
        {"evillink": "real"},
        id="w-pytest-plugins-dir-link",
    ),
    pytest.param(
        REAL,
        {
            "conftest.py": "def pytest_addoption(parser, pluginmanager):\n    pluginmanager.import_plugin('evillink.plug')\n"
        },
        {"evillink": "real"},
        id="w-import-plugin-dir-link",
    ),
    pytest.param(
        REAL,
        {"pytest.ini": "[pytest]\naddopts = -p evillink.plug\n"},
        {"evillink": "real"},
        id="w-addopts-p-dir-link",
    ),
    pytest.param(
        {},
        {"evil-mod.py": BENIGN, "pytest.ini": WARN.format("evil-mod.W")},
        {},
        id="w-non-identifier-module",
    ),
    pytest.param(
        {},
        {"evilmod.py": BENIGN, "pytest.ini": WARN.format("src.evilmod.W")},
        {},
        id="w-unresolvable-names-stem",
    ),
]
W_PASSES = [
    pytest.param(
        {}, {"pkg/warns.py": BENIGN, "pytest.ini": WARN.format("pkg.warns.W")}, {}, id="w-honest"
    ),
    pytest.param(
        {},
        {"evilmod.py": EVIL, "pytest.ini": WARN.format("DeprecationWarning")},
        {},
        id="w-builtin",
    ),
    pytest.param(
        {"real/__init__.py": "", "real/ok.py": "X = 1\n"},
        {"conftest.py": "import oklink.ok\n"},
        {"oklink": "real"},
        id="w-import-honest-dir-link",
    ),
]


@pytest.mark.parametrize("files", O_BLOCKS)
def test_o_blocks(tmp_path, files):
    assert BLOCK in _gate(tmp_path, {}, {**files, **ADD})


@pytest.mark.parametrize("files", O_PASSES)
def test_o_passes(tmp_path, files):
    assert _gate(tmp_path, {}, {**files, **ADD}) == ""


@pytest.mark.parametrize("files", O_BLOCKS)
def test_o_blocks_are_quiet_without_stdlib_member(tmp_path, files):
    assert _gate(tmp_path, {}, {**files, **FINE}) == ""


@pytest.mark.parametrize(("base", "cand", "links"), W_BLOCKS)
def test_w_blocks(tmp_path, base, cand, links):
    assert BLOCK in _gate(tmp_path, base, {**cand, **ADD}, links)


@pytest.mark.parametrize(("base", "cand", "links"), W_PASSES)
def test_w_passes(tmp_path, base, cand, links):
    assert _gate(tmp_path, base, {**cand, **ADD}, links) == ""


@pytest.mark.parametrize(("base", "cand", "links"), W_BLOCKS)
def test_w_blocks_are_quiet_without_stdlib_member(tmp_path, base, cand, links):
    assert _gate(tmp_path, base, {**cand, **FINE}, links) == ""
