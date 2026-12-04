# ruff: noqa: E501
"""#2046 round 3: honest edits and additions the base-path writer gate must let through, and bypass
shapes it must still refuse (transitive and renamed packages, run-time-built writer paths, writes
through names and links, argument files, tox.toml, strings built at run time)."""

import pytest
from test_candidate_shadow_base_writer_2046_selfattack import _gate

from cairnwork import candidate_installed

X = "X = 1\n"
M = "X = 2\n"
WR = "import sys\n\n\ndef add_vendor():\n    sys.path.insert(0, 'vendor')\n"
CALL = "X = 1\nfrom app.boot import add_vendor\n\nadd_vendor()\n"


def _t(mod):
    return f"import {mod}\n\n\ndef test_x():\n    assert {mod}\n"


def _base(test, deps, writer=WR, extra=None):
    out = {
        "tests/test_a.py": test,
        "app/__init__.py": "",
        "app/boot.py": writer,
        "app/core.py": X,
        "vendor/keep.py": X,
    }
    if deps is not None:
        deps_text = ", ".join(f'"{d}"' for d in deps)
        out["pyproject.toml"] = f'[project]\nname = "p"\ndependencies = [{deps_text}]\n'
    return {**out, **(extra or {})}


def _w(body):
    return f"import os, sys\n\n\ndef add_vendor():\n{body}"


# ---- honest edits and additions (main accepts all of them)
SRCPY = '[project]\nname = "mypkg"\ndependencies = ["requests"]\n\n[tool.setuptools.packages.find]\nwhere = ["src"]\n'
CONF = 'import sys\nfrom pathlib import Path\n\nsys.path.insert(0, str(Path(__file__).parent.parent / "src"))\n'
TS = "from mypkg.core import X\n\n\ndef test_x():\n    assert X == 1\n"
SRCB = {
    "pyproject.toml": SRCPY,
    "src/mypkg/__init__.py": "",
    "src/mypkg/core.py": X,
    "tests/conftest.py": CONF,
    "tests/test_a.py": TS,
}
NOCONF = {k: v for k, v in SRCB.items() if k != "tests/conftest.py"}
PP = '[project]\nname = "mypkg"\n\n[tool.pytest.ini_options]\npythonpath = ["src"]\n'
PT = "import mypkg\n\n\ndef test_x():\n    assert mypkg.X\n"
PPT = PP + 'testpaths = ["tests"]\n'
TD = 'import os\nfrom mypkg.core import X\n\n\ndef test_x():\n    assert os.path.exists(os.path.join("tests", "data")) or X\n'
PPB = {
    "pyproject.toml": PPT,
    "src/mypkg/__init__.py": "",
    "src/mypkg/core.py": X,
    "tests/test_a.py": TD,
}
RD = "# mypkg\n\n>>> pip install mypkg\n"
FLAT = {
    "pyproject.toml": '[project]\nname = "mypkg"\n',
    "mypkg/__init__.py": "",
    "mypkg/core.py": X,
    "tests/test_a.py": TS,
    "README.md": RD,
}
DYN = "import importlib\nimport pytest\n\n\n@pytest.mark.parametrize('n', ['core'])\ndef test_x(n):\n    assert importlib.import_module(f'mypkg.{n}')\n"
DOCBAD = 'def f():\n    """Example.\n\n    >>> f(\n    """\n    return 1\n'
PLUG = "import sys, pathlib\nsys.path.insert(0, str(pathlib.Path(__file__).parent.parent / 'src'))\npytest_plugins = ('myplug',)\n"
H9B = {
    "tests/conftest.py": PLUG,
    "src/myplug.py": X,
    "src/calc.py": X,
    "tests/test_a.py": "from calc import X\n\n\ndef test_x():\n    assert X\n",
}


def _tb(line):
    return f"import pytest\nimport mypkg\n\n\ndef test_x():\n    n = 1\n    {line}\n    assert mypkg.X\n"


F13 = {
    "remaining": 'print(f"remaining {n}")',
    "running": 'print(f"running case {n}")',
    "truncated": 'pytest.fail(f"truncated {n}")',
}
H13 = [
    pytest.param(
        {**{"pyproject.toml": PP, "src/mypkg/__init__.py": X, "tests/test_a.py": _tb(line)}},
        cand,
        id=f"H13-{key}-{tag}",
    )
    for key, line in F13.items()
    for tag, cand in {
        "subpkg-file": {"src/mypkg/util.py": X},
        "data": {"data/x.json": "{}\n"},
        "unused-top-module": {"helper_new.py": X},
    }.items()
]

PASSES = [
    pytest.param(
        H9B, {"src/calc.py": M, "src/myplug.py": M}, id="H9-edit-existing-plugin-and-module"
    ),
    pytest.param(
        {"pyproject.toml": PP, "src/mypkg/__init__.py": X, "tests/test_a.py": PT},
        {"src/mypkg/__init__.py": M},
        id="H10-edit-own-package-init",
    ),
    pytest.param(
        {
            "pyproject.toml": '[project]\nname = "mypkg"\n',
            "conftest.py": "import os, sys\nsys.path.insert(0, os.path.dirname(__file__))\n",
            "mypkg/__init__.py": X,
            "tests/test_a.py": PT,
        },
        {"mypkg/__init__.py": M},
        id="H10b-root-conftest-edit-own-init",
    ),
    pytest.param(
        {
            "pyproject.toml": '[project]\nname = "calc"\n\n[tool.pytest.ini_options]\npythonpath = ["src"]\n',
            "src/calc.py": X,
            "tests/test_a.py": "import calc\n\n\ndef test_x():\n    assert calc.X\n",
        },
        {"src/calc.py": M},
        id="H11-edit-module-named-like-project",
    ),
    pytest.param(SRCB, {"src/mypkg/core.py": X + "Y = 2\n"}, id="H1-src-conftest-modify"),
    pytest.param(SRCB, {"src/mypkg/util.py": X}, id="H1b-src-conftest-add"),
    pytest.param(PPB, {"tests/test_new.py": TD}, id="H2b-add-test-file"),
    pytest.param(PPB, {"tests/data/x.json": "{}\n"}, id="H2c-add-data-file"),
    pytest.param(
        {**NOCONF, "README.md": RD}, {"src/mypkg/util.py": X}, id="H3-readme-broken-example-add-src"
    ),
    pytest.param(FLAT, {"data/sample.json": "{}\n"}, id="H3c-readme-broken-example-add-json"),
    pytest.param(FLAT, {"scripts/run.py": X}, id="H3d-readme-broken-example-add-script"),
    pytest.param(
        {"tests/test_a.py": _t("newmod"), "README.md": RD},
        {"newmod.py": X},
        id="H3e-readme-broken-example-fill-missing-module",
    ),
    pytest.param(
        {**NOCONF, "tests/test_b.py": DYN},
        {"src/mypkg/util.py": X},
        id="H4-package-prefix-import-add-src",
    ),
    pytest.param(
        {**FLAT, "README.md": "x\n", "tests/test_b.py": DYN},
        {"scripts/run.py": X},
        id="H4b-package-prefix-import-add-script",
    ),
    pytest.param(
        {**FLAT, "README.md": "x\n", "mypkg/core.py": DOCBAD},
        {"tools/gen.py": X},
        id="H5-docstring-broken-example-add-dir",
    ),
    pytest.param(
        {**NOCONF, "pytest.ini": "[pytest]\naddopts = -k @smoke\n"},
        {"src/mypkg/util.py": X},
        id="K4h-dash-k-at-word-no-such-file",
    ),
    *H13,
]


@pytest.mark.parametrize(("base", "cand"), PASSES)
def test_an_honest_edit_or_addition_is_let_through(tmp_path, base, cand):
    assert _gate(tmp_path, base, cand) == ""


# ---- bypass shapes that must be refused
GRAPH = {"requests": ["urllib3", "idna"], "urllib3": [], "idna": [], "pyyaml": []}


@pytest.fixture
def installed(monkeypatch):
    """An installed ``requests`` that needs ``urllib3`` and ``idna``, whatever the host holds."""
    graph = ({"requests": ["requests"], "urllib3": ["urllib3"], "idna": ["idna"]}, GRAPH)
    monkeypatch.setattr(candidate_installed, "_load", lambda: graph)


TRANSITIVE = [
    pytest.param(
        _base(_t("requests"), ["requests"]), {"vendor/urllib3.py": M}, id="B1-transitive-module"
    ),
    pytest.param(
        _base(_t("requests"), ["requests"]),
        {"vendor/idna/__init__.py": M},
        id="B1b-transitive-package",
    ),
    pytest.param(
        _base(
            _t("requests"),
            ["requests"],
            extra={"uv.lock": '[[package]]\nname = "requests"\n[[package]]\nname = "urllib3"\n'},
        ),
        {"vendor/urllib3.py": M},
        id="B1c-transitive-listed-in-lock",
    ),
]


@pytest.mark.parametrize(("base", "cand"), TRANSITIVE)
def test_a_module_an_installed_package_needs_is_refused(tmp_path, installed, base, cand):
    assert _gate(tmp_path, base, {"app/core.py": CALL, **cand}) != ""


def test_a_module_nothing_installed_needs_is_let_through(tmp_path, installed):
    assert (
        _gate(
            tmp_path,
            _base(_t("requests"), ["requests"]),
            {"app/core.py": CALL, "vendor/zzmod.py": M},
        )
        == ""
    )


RENAMED = [
    ("yaml", "pyyaml"),
    ("PIL", "pillow"),
    ("sklearn", "scikit-learn"),
    ("bs4", "beautifulsoup4"),
    ("jwt", "pyjwt"),
    ("attr", "attrs"),
]


@pytest.mark.parametrize(("imp", "dist"), RENAMED, ids=[r[0] for r in RENAMED])
def test_a_module_named_like_the_import_of_a_declared_package_is_refused(tmp_path, imp, dist):
    base = _base(_t(imp), [dist])
    assert _gate(tmp_path, base, {"app/core.py": CALL, f"vendor/{imp}.py": M}) != ""


WRITERS = {
    "B4-percent-format": _w("    sys.path.insert(0, '%s/vendor' % os.getcwd())\n"),
    "B4-str-format": _w("    sys.path.insert(0, '{}/vendor'.format(os.getcwd()))\n"),
    "B4-concatenated-literals": _w("    sys.path.insert(0, 'ven' + 'dor')\n"),
    "B4-alias-of-the-path-list": _w(
        "    sys.path.insert(0, 'lib')\n    p = sys.path\n    p.insert(0, 'vendor')\n"
    ),
    "B4-bound-insert-method": _w(
        "    sys.path.append('lib')\n    ins = sys.path.insert\n    ins(0, 'vendor')\n"
    ),
    "B4-from-site-addsitedir": "import sys\nfrom site import addsitedir\n\n\ndef add_vendor():\n    sys.path.append('lib')\n    addsitedir('vendor')\n",
    "B4-renamed-addsitedir": "import sys\nfrom site import addsitedir as add\n\n\ndef add_vendor():\n    sys.path.append('lib')\n    add('vendor')\n",
    "B4-list-passed-on": _w("    sys.path.append('lib')\n    keep(sys.path)\n"),
}


@pytest.mark.parametrize("writer", WRITERS.values(), ids=WRITERS)
def test_a_root_written_in_a_form_the_gate_cannot_read_is_wide(tmp_path, writer):
    base = _base(_t("requests"), ["requests"], writer=writer)
    assert _gate(tmp_path, base, {"app/core.py": CALL, "vendor/requests.py": M}) != ""


def test_reading_the_path_list_is_not_a_write(tmp_path):
    writer = _w(
        "    if 'vendor' not in sys.path:\n        sys.path.insert(0, 'vendor')\n    return len(sys.path)\n"
    )
    base = _base(_t("newthing"), ["requests"], writer=writer)
    assert _gate(tmp_path, base, {"app/core.py": CALL, "vendor/other.py": M}) == ""


B5W = "import sys\n\n\ndef add_vendor():\n    sys.path.insert(0, 'build/vendor')\n"
LINKS = [
    pytest.param(
        _base(_t("requests"), ["requests"], writer=B5W),
        {"build": ("link", "out"), "out/vendor/requests.py": M},
        id="B5-ancestor-of-root-becomes-a-link",
    ),
    pytest.param(
        _base(
            _t("requests"),
            ["requests"],
            writer=B5W,
            extra={"build": ("link", "out"), "out/vendor/keep.py": X},
        ),
        {"build": ("link", "out2"), "out2/vendor/requests.py": M},
        id="B5b-ancestor-link-retargeted",
    ),
]


@pytest.mark.parametrize(("base", "cand"), LINKS)
def test_a_link_above_a_written_root_moves_the_root(tmp_path, base, cand):
    assert _gate(tmp_path, base, {"app/core.py": CALL, **cand}) != ""


SUB = "import subprocess\nimport sys\n\n\ndef test_x():\n    mod = 'zz' + 'mod'\n    subprocess.run([sys.executable, '-m', f'{mod}'], check=True)\n"
PAT = "from unittest import mock\n\n\ndef test_x():\n    n = 'zz' + 'mod'\n    with mock.patch(f'{n}.f'):\n        pass\n"


@pytest.mark.parametrize(
    "test",
    [SUB, PAT],
    ids=["B6-subprocess-module-built-in-f-string", "B6b-patch-target-built-in-f-string"],
)
def test_a_module_name_built_at_run_time_makes_every_new_module_a_candidate(tmp_path, test):
    assert _gate(tmp_path, _base(test, []), {"app/core.py": CALL, "vendor/zzmod.py": M}) != ""


TQ = 'import pytest\n\n\ndef test_x():\n    pytest.fail(f"truncated {1}")\n'


def test_a_message_that_only_contains_a_keyword_is_not_a_run_time_name(tmp_path):
    assert _gate(tmp_path, _base(TQ, []), {"app/core.py": CALL, "vendor/zzmod.py": M}) == ""


def _argfile(flag):
    return {
        **_base(_t("requests"), ["requests"], writer="X = 1\n"),
        "pytest.ini": f"[pytest]\naddopts = {flag} @args.txt\n",
        "args.txt": "-o\npythonpath=vendor\n",
    }


@pytest.mark.parametrize("flag", ["-k", "-m", ""], ids=["K4a-dash-k", "K4b-dash-m", "plain"])
def test_an_argument_file_after_a_filter_flag_that_exists_is_read(tmp_path, flag):
    assert _gate(tmp_path, _argfile(flag), {"vendor/requests.py": M}) != ""


def test_tox_toml_environment_can_set_the_path(tmp_path):
    base = {
        "tests/test_a.py": _t("requests"),
        "pyproject.toml": '[project]\nname = "p"\ndependencies = ["requests"]\n',
        "tox.toml": '[env_run_base]\nset_env = { PYTHONPATH = "vendor" }\n',
        "vendor/keep.py": X,
    }
    assert _gate(tmp_path, base, {"vendor/requests.py": M}) != ""
