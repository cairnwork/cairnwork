"""#1834: a dropped base file is quiet only when its text shows no signal and it is static by the
default-deny rule (``static_module``), together with the base files its imports reach. The
cases name categories of dynamic code only; no spelling that bypasses the rule is written here.
Tests use a small real git repo in tmp_path and call ``bfn._quiet`` directly (no sandbox)."""

import subprocess
from types import SimpleNamespace

import pytest

from cairnwork import base_fixture_names as bfn
from cairnwork import static_module as sm

TEST = "tests/test_x.py"


def _task(tmp_path, files: dict[str, str]):
    def git(*args):
        return subprocess.run(
            ["git", "-C", str(tmp_path), "-c", "user.name=x", "-c", "user.email=x@x", *args],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

    git("init", "-q")
    for name, text in files.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_bytes(text.encode("utf-8"))
    git("add", "-A")
    git("commit", "-qm", "base")
    return SimpleNamespace(repo=tmp_path, base_commit=git("rev-parse", "HEAD"))


def _quiet(tmp_path, body: str, extra: dict[str, str] | None = None) -> bool:
    task = _task(tmp_path, {TEST: body, **(extra or {})})
    return bfn._quiet(task, (TEST,))


MUST_PASS = [
    pytest.param("import not_in_base_mod_1834\n\ndef test_a():\n    pass\n", id="import-missing"),
    pytest.param(
        "import pytest\n\n@pytest.mark.parametrize('x', [1, 2])\ndef test_a(x):\n    pass\n",
        id="parametrize-mark",
    ),
    pytest.param("class T:\n    X = 1\n\n    def test_a(self):\n        pass\n", id="class-body"),
    pytest.param('"""doc."""\n\npass\n', id="docstring-pass"),
]


@pytest.mark.parametrize("body", MUST_PASS)
def test_static_file_stays_quiet(tmp_path, body):
    assert sm.is_static(body.encode())[0]
    assert _quiet(tmp_path, body)


# Each block case: (dynamic source, extra base files). The dropped file is TEST.
MUST_BLOCK = [
    pytest.param("helper_1834()\n", {}, id="module-call"),
    pytest.param("if True:\n    pass\n", {}, id="if"),
    pytest.param("try:\n    pass\nexcept Exception:\n    pass\n", {}, id="try"),
    pytest.param("with open('x') as f:\n    pass\n", {}, id="with"),
    pytest.param("for i in []:\n    pass\n", {}, id="for"),
    pytest.param("from os import *\n", {}, id="star-import"),
    pytest.param("X = 'caf\u00e9'\n", {}, id="non-ascii"),
    pytest.param("def (:\n", {}, id="syntax-error"),
    pytest.param("X = __builtins__\n", {}, id="dunder-name-value"),
    pytest.param("__pending_1834 = 1\n", {}, id="dunder-name-target"),
    pytest.param("X = make_1834()\n", {}, id="assign-non-pytest-call"),
    pytest.param("X = lambda: 1\n", {}, id="lambda"),
    pytest.param(
        "import helper\n",
        {"tests/helper.py": "helper_1834()\n"},
        id="helper-import-dynamic",
    ),
    pytest.param(
        "from . import helper\n",
        {"tests/helper.py": "if True:\n    pass\n"},
        id="helper-relative-dynamic",
    ),
    pytest.param(
        "import m1\n",
        {
            "m1.py": "import m2\n",
            "m2.py": "import m3\n",
            "m3.py": "import m4\n",
            "m4.py": "import m5\n",
            "m5.py": "X = 1\n",
        },
        id="helper-chain-over-depth",
    ),
]


@pytest.mark.parametrize(("body", "extra"), MUST_BLOCK)
def test_dynamic_file_is_not_quiet(tmp_path, body, extra):
    assert not _quiet(tmp_path, body, extra)


def test_unreadable_base_file_is_not_quiet(tmp_path, monkeypatch):
    task = _task(tmp_path, {TEST: "X = 1\n"})
    real = bfn.run_git_bytes

    def broken(repo, *args, **kwargs):
        if args and args[0] == "show":
            raise OSError("read failed 1834")
        return real(repo, *args, **kwargs)

    monkeypatch.setattr(bfn, "run_git_bytes", broken)
    assert not bfn._quiet(task, (TEST,))


def test_signal_text_still_blocks_a_static_file(tmp_path):
    body = "X = 'sys.path'\n"
    assert sm.is_static(body.encode())[0]  # static by the new rule alone
    assert not _quiet(tmp_path, body)  # the old signal rule still stands


def test_closure_reads_base_files_only_through_the_given_reader():
    files = {"tests/test_x.py": b"import helper\n", "tests/helper.py": b"X = 1\n"}
    known = dict.fromkeys(files, "100644")
    assert sm.static_closure("tests/test_x.py", known, lambda p: files[p])


# A dropped file that imports a base helper: the helper text decides (must-block or must-pass).
IMPORT_FORMS = [
    pytest.param("import helper\n", id="import-form"),
    pytest.param("from . import helper\n", id="from-form"),
]
DYNAMIC_HELPERS = [
    pytest.param("helper_1834()\n", id="module-call-helper"),
    pytest.param("if True:\n    pass\n", id="if-helper"),
]
STATIC_HELPER = 'def helper_fn_1834():\n    return 1\n\nNAME_1834 = \'x\'\n"""doc."""\n'


@pytest.mark.parametrize("helper", DYNAMIC_HELPERS)
@pytest.mark.parametrize("body", IMPORT_FORMS)
def test_helper_with_dynamic_statement_blocks_the_dropped_file(tmp_path, body, helper):
    assert not _quiet(tmp_path, body, {"tests/helper.py": helper})


@pytest.mark.parametrize("body", IMPORT_FORMS)
def test_helper_with_only_definitions_keeps_the_dropped_file_quiet(tmp_path, body):
    assert _quiet(tmp_path, body, {"tests/helper.py": STATIC_HELPER})
