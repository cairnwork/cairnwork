"""#2094 split (round 2) shapes under the closure / option follow-up of #2044.

Start-up code is judged by the closure rules (candidate_doctest_closure): a conftest, ``-p``
plugin or config-named module joins the closure through the link resolver (invariant 2), and a
config word that names an in-tree stem but does not resolve as a dotted import path fails closed.
Must-block cases are the round-2 bypass shapes (directory links around the closure, non-identifier
module names, a ``.py`` link to a text file); the passes are benign start-up code and config words
now judged instead of refused; the costs are asserted refused so they stay visible.
"""
# ruff: noqa: E501

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_candidate_doctest_attacks_2044_common import ADD, BLOCK, _c, _gate, header  # noqa: E402

EVIL = "import argparse\n\n\nclass W(Warning):\n    pass\n\n\nargparse.ArgumentParser.parse_known_args = None\n"
WARN = "[pytest]\nfilterwarnings = ignore::{}\n"

STARTUP_BLOCKS = [
    _c(
        "conftest-getoption-o-decoy",
        {
            "conftest.py": header(
                "v = config.getoption('-o')", "v += ['doc' + 'test_encoding=utf-7']", "return ''"
            )
        },
    ),
    _c("addopts-p-installed", {"pytest.ini": "[pytest]\naddopts = -p xdist\n"}),
    _c("addopts-p-joined", {"pytest.ini": "[pytest]\naddopts = -pevilmod\n", "evilmod.py": EVIL}),
    _c(
        "pyproject-p-list",
        {
            "pyproject.toml": '[tool.pytest.ini_options]\naddopts = ["-p", "evilmod"]\n',
            "evilmod.py": EVIL,
        },
    ),
]
# (base files, candidate files, candidate links)
NAMED_BLOCKS = [
    pytest.param(
        {},
        {"evil-mod.py": EVIL, "pytest.ini": WARN.format("evil-mod.W")},
        {},
        id="w-non-identifier-dash",
    ),
    pytest.param(
        {},
        {"1evil.py": EVIL, "pytest.ini": WARN.format("1evil.W")},
        {},
        id="w-non-identifier-digit",
    ),
    pytest.param(
        {}, {"EvilMod.py": EVIL, "pytest.ini": WARN.format("evilmod.W")}, {}, id="w-case-folded"
    ),
    pytest.param(
        {"real/__init__.py": "", "real/evil.py": EVIL},
        {"pytest.ini": WARN.format("evillink.evil.W")},
        {"evillink": "real"},
        id="w-directory-link",
    ),
    pytest.param(
        {"real/__init__.py": EVIL},
        {"pytest.ini": WARN.format("pkgalias.W")},
        {"pkgalias": "real"},
        id="w-directory-link-package-init",
    ),
    pytest.param(
        {"real.txt": EVIL},
        {"pytest.ini": WARN.format("evilmod.W")},
        {"evilmod.py": "real.txt"},
        id="w-py-link-to-text-file",
    ),
    pytest.param(
        {"evilmod.py": EVIL},
        {"pytest.ini": "[pytest]\nfilterwarnings =\n    error\n    ignore:msg:evilmod.W\n"},
        {},
        id="w-second-line-category",
    ),
    pytest.param(
        {"evilmod.py": EVIL},
        {"setup.cfg": "[tool:pytest]\nrequired_plugins = evilmod\n"},
        {},
        id="w-any-key",
    ),
]
NAMED_PASSES = [
    _c(
        "conftest-fixtures-only",
        {"conftest.py": "import pytest\n\n\n@pytest.fixture\ndef x():\n    return 1\n"},
    ),
    _c("conftest-nested-empty", {"tests/conftest.py": ""}),
    _c("conftest-casefold", {"tests/CONFTEST.py": "X = 1\n"}),
    _c(
        "in-tree-category-module",
        {"pkg/warns.py": "class W(Warning):\n    pass\n", "pytest.ini": WARN.format("pkg.warns.W")},
    ),
    _c("testpaths-names-package", {"pytest.ini": "[pytest]\ntestpaths = pkg\n"}),
    _c("w-builtin-category", {"evilmod.py": EVIL, "pytest.ini": WARN.format("DeprecationWarning")}),
    _c(
        "w-message-field-names-module",
        {
            "evilmod.py": EVIL,
            "pytest.ini": "[pytest]\nfilterwarnings = ignore:evilmod is old:DeprecationWarning\n",
        },
    ),
    _c(
        "w-module-field-names-module",
        {
            "evilmod.py": EVIL,
            "pytest.ini": "[pytest]\nfilterwarnings = ignore::UserWarning:evilmod\n",
        },
    ),
    _c("testpaths-plain-directory", {"pytest.ini": "[pytest]\ntestpaths = tests\n"}),
]
COSTS = [
    _c("fp-addopts-installed-plugin", {"pytest.ini": "[pytest]\naddopts = -p pytest_cov\n"}),
]


@pytest.mark.parametrize("files", STARTUP_BLOCKS + COSTS)
def test_blocks(tmp_path, files):
    assert BLOCK in _gate(tmp_path, {}, {**files, **ADD})


@pytest.mark.parametrize(("base", "cand", "links"), NAMED_BLOCKS)
def test_named_module_blocks(tmp_path, base, cand, links):
    assert BLOCK in _gate(tmp_path, base, {**cand, **ADD}, links)


@pytest.mark.parametrize("files", NAMED_PASSES)
def test_passes(tmp_path, files):
    assert _gate(tmp_path, {}, {**files, **ADD}) == ""


@pytest.mark.parametrize("files", STARTUP_BLOCKS)
def test_blocks_are_quiet_without_stdlib_member(tmp_path, files):
    assert _gate(tmp_path, {}, {**files, "pkg/fine.py": "Y = 2\n"}) == ""
