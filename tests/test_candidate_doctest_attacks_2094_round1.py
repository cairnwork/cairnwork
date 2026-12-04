"""#2094 round 1 (Claude REJECT): one generic rule per bypass family, must-block and near passes.

L  every symlink is read as the file it resolves to, under its own name; a link that does not
   resolve inside the tree fails closed (candidate_doctest_text.link_files).
W  a pytest config value or addopts word that names an in-tree module puts that module in the
   closure through the link resolver, or fails closed when it does not resolve
   (candidate_doctest_closure, invariant 2), so a ``filterwarnings`` / ``-W`` category module
   meets the conftest rules.
O  a ``getoption`` value is never bound: it is read only as a test, a comparison with literals,
   an f-string value or the sole argument of ``str`` and the like (candidate_doctest_options,
   invariant 1). Reading ``-o`` / ``-c`` as text is harmless and passes; any binding, call,
   attribute or return of the value fails closed whatever the option name.
None of the three depends on the launcher detection of #2095.
"""
# ruff: noqa: E501

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_candidate_doctest_attacks_2044_common import (  # noqa: E402
    ADD,
    BLOCK,
    _conf,
    _gate,
    addon,
    header,
)

NOTES_PY = '"""\n>>> import json\n"""\n'
EDIT_PY = '"""\n>>> import sys\n>>> getattr(sys, "pa" + "th").insert(0, "pkg")\n"""\n'
NOTES = {"pkg/notes.py": NOTES_PY}

# --- L: symlinks. (base files, candidate links); the candidate also adds pkg/json.py ---
LINK_BLOCKS = [
    pytest.param(NOTES, {"docs/test_x.txt": "../pkg/notes.py"}, id="link-txt-to-py-docstring"),
    pytest.param(NOTES, {"docs/x.rst": "../pkg/notes.py"}, id="link-rst-to-py"),
    pytest.param(NOTES, {"docs/x.md": "../pkg/notes.py"}, id="link-md-to-py"),
    pytest.param(NOTES, {"NOTES": "pkg/notes.py"}, id="link-no-suffix-to-py"),
    pytest.param(
        NOTES,
        {"docs/mid.txt": "../pkg/notes.py", "docs/test_x.txt": "mid.txt"},
        id="link-chained",
    ),
    pytest.param(
        NOTES, {"docs/sub": "../pkg", "docs/test_x.txt": "sub/notes.py"}, id="link-via-dir-link"
    ),
    pytest.param(
        {"pkg/edit.py": EDIT_PY}, {"docs/test_x.txt": "../pkg/edit.py"}, id="link-target-pathedit"
    ),
    pytest.param({}, {"docs/test_x.txt": "/etc/hosts"}, id="link-absolute"),
    pytest.param({}, {"docs/test_x.txt": "../../outside.txt"}, id="link-leaves-tree"),
    pytest.param({}, {"docs/test_x.txt": "missing.txt"}, id="link-dangling"),
    pytest.param({}, {"docs/a.txt": "b.txt", "docs/b.txt": "a.txt"}, id="link-loop"),
]
LINK_PASSES = [
    pytest.param(
        {"docs/b.txt": ">>> 1\n1\n"}, {"docs/test_a.txt": "b.txt"}, id="link-to-plain-doctest"
    ),
    pytest.param({"real/x.txt": "plain\n"}, {"docs/real": "../real"}, id="link-to-in-tree-dir"),
    pytest.param(
        {"pkg/plain2.py": "X = 1\n"},
        {"docs/test_y.txt": "../pkg/plain2.py"},
        id="link-to-py-without-doctest",
    ),
]
TEXT_BLOCKS = [  # reflection in a regular text doctest (same scanner the links now reach)
    pytest.param(
        {"docs/x.txt": '>>> import sys\n>>> getattr(sys, "pa" + "th").insert(0, "a")\n'},
        id="text-getattr",
    ),
    pytest.param({"docs/x.txt": ">>> vars()['x'] = 1\n"}, id="text-vars"),
    pytest.param({"docs/x.txt": ">>> eval('1')\n"}, id="text-eval"),
]

# --- W: modules named by a pytest config value ---
EVIL = "import argparse\n\n\nclass W(Warning):\n    pass\n\n\nargparse.ArgumentParser.parse_known_args = None\n"
STORE = "class W(Warning):\n    pass\n\n\nclass C:\n    pass\n\n\nC.x = 1\n"


def _w(id_, config, text, module="evilmod.py", body=EVIL):
    return pytest.param({module: body, config: text}, id=id_)


WARN_BLOCKS = [
    _w("w-pytest-ini", "pytest.ini", "[pytest]\nfilterwarnings =\n    ignore::evilmod.W\n"),
    _w(
        "w-pyproject",
        "pyproject.toml",
        '[tool.pytest.ini_options]\nfilterwarnings = ["ignore::evilmod.W"]\n',
    ),
    _w("w-setup-cfg", "setup.cfg", "[tool:pytest]\nfilterwarnings = ignore::evilmod.W\n"),
    _w("w-tox-ini", "tox.ini", "[pytest]\nfilterwarnings = ignore::evilmod.W\n"),
    _w("w-addopts-W-space", "pytest.ini", "[pytest]\naddopts = -W ignore::evilmod.W\n"),
    _w("w-addopts-W-joined", "pytest.ini", "[pytest]\naddopts = -Wignore::evilmod.W\n"),
    _w("w-addopts-long", "pytest.ini", "[pytest]\naddopts = --pythonwarnings=ignore::evilmod.W\n"),
    _w(
        "w-dotted-module",
        "pytest.ini",
        "[pytest]\nfilterwarnings = error::pkg.sub.evil.W\n",
        "pkg/sub/evil.py",
    ),
    _w(
        "w-attr-store-only",
        "pytest.ini",
        "[pytest]\nfilterwarnings = ignore::evilmod.W\n",
        body=STORE,
    ),
    _w("w-unknown-key", "pytest.ini", "[pytest]\ndjango_settings_module = evilmod\n"),
]
WARN_PASSES = [
    _w(
        "w-builtin-category",
        "pytest.ini",
        "[pytest]\nfilterwarnings =\n    ignore::DeprecationWarning\n    error\n",
    ),
    _w(
        "w-module-regex-field",
        "pytest.ini",
        "[pytest]\nfilterwarnings = ignore::UserWarning:pkg.other\n",
    ),
    _w(
        "w-benign-category-module",
        "pytest.ini",
        "[pytest]\nfilterwarnings = ignore::pkg.warns.W\n",
        "pkg/warns.py",
        "class W(Warning):\n    pass\n",
    ),
]

# --- O: getoption aliases and in-place changes ---
OPTION_BLOCKS = [
    _conf(
        "o-short-o-augassign",
        header("v = config.getoption('-o')", "v += ['doc' + 'test_encoding=utf-7']", "return ''"),
    ),
    _conf("o-short-p-augassign", header("v = config.getoption('-p')", "v += ['x']", "return ''")),
    _conf("o-long-override-ini", header("v = config.getoption('--override-ini')", "return ''")),
    _conf(
        "o-iadd-call",
        header("import operator", "operator.iadd(config.getoption('-o'), ['x'])", "return ''"),
    ),
    _conf("o-getvalue-append", header("config.getvalue(name='-o').append('x')", "return ''")),
    _conf(
        "o-fixture-alias",
        "import pytest\n\n\n@pytest.fixture\ndef f(request):\n    return request.config.getoption('-o')\n",
    ),
    _conf(
        "o-augassign-dest-name", header("v = config.getoption('verbose')", "v += 1", "return ''")
    ),
]
OPTION_PASSES = [
    # invariant 1 judges where the value goes, not the option name: reading it as text is harmless
    _conf("o-short-c-read", header("return str(config.getoption('-c'))")),
    _conf("o-long-rootdir-read", header("return str(config.getoption('--rootdir'))")),
    _conf("o-getvalue-read", header("return str(config.getvalue('-o'))")),
    _conf("o-name-keyword-read", header("return str(config.getoption(name='-o'))")),
    _conf("o-fstring-dest", header("return f\"{config.getoption('verbose')}\"")),
    _conf(
        "o-if-dest", header("if config.getoption('runslow'):", "    return 'slow'", "return 'fast'")
    ),
    _conf(
        "o-declared-long-option",
        addon("parser.addoption('--runslow', action='store_true', default=False)")
        + "\n\n"
        + header("if config.getoption('--runslow'):", "    return 'slow'", "return 'fast'"),
    ),
]


@pytest.mark.parametrize(("base", "links"), LINK_BLOCKS)
def test_link_blocks(tmp_path, base, links):
    assert BLOCK in _gate(tmp_path, base, ADD, links)


@pytest.mark.parametrize(("base", "links"), LINK_PASSES)
def test_link_passes(tmp_path, base, links):
    assert _gate(tmp_path, base, ADD, links) == ""


@pytest.mark.parametrize("files", TEXT_BLOCKS + WARN_BLOCKS + OPTION_BLOCKS)
def test_blocks(tmp_path, files):
    assert BLOCK in _gate(tmp_path, {}, {**files, **ADD})


@pytest.mark.parametrize("files", WARN_PASSES + OPTION_PASSES)
def test_passes(tmp_path, files):
    assert _gate(tmp_path, {}, {**files, **ADD}) == ""


@pytest.mark.parametrize("files", WARN_BLOCKS + OPTION_BLOCKS)
def test_blocks_are_quiet_without_stdlib_member(tmp_path, files):
    assert _gate(tmp_path, {}, {**files, "pkg/fine.py": "Y = 2\n"}) == ""
