"""Regression probes for the SP-AUDIT candidate-gate review of PR #2028."""

from __future__ import annotations

import subprocess
import tempfile
from collections.abc import Mapping
from pathlib import Path

import pytest

import cairnwork.candidate_sys_path as candidate_sys_path
from cairnwork import candidate_docstring
from cairnwork.candidate_sys_path import refuse_new_sys_path_mutation
from cairnwork.workspace import CandidateRejected

_IDENT = ["-c", "user.name=test", "-c", "user.email=test@test"]
_PAYLOAD = (
    "import sys\nclass F:\n    find_spec = staticmethod(lambda *a, **k: None)\n"
    "sys.meta_path.insert(0, F())"
)
_READER_SIGNATURES = [
    "Sybil",
    "MystParser",
    "PythonCodeBlockParser",
    "CodeBlockParser",
    "DocTestParser",
    "pytest_examples",
    "pytest-examples",
    "find_examples",
    "EvalExample",
    "eval_example",
    "markdown-it",
    "markdown_it",
    "mdit",
    "phmdoctest",
    "pytest-markdown-docs",
    "pytest-codeblocks",
    "mktestdocs",
    "byexample",
    "scripttest",
    "rstcheck",
    "pytest_collect_file",
    "pytest_pycollect_makeitem",
    "pytest_generate_tests",
    "pytest_collection_modifyitems",
    "pytest_itemcollected",
    "pytest_runtest_setup",
    "Collector.from_parent",
    "Item.from_parent",
    "File.from_parent",
    "Module.from_parent",
]


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *_IDENT, *args],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def _write(repo: Path, files: Mapping[str, str]) -> None:
    for name, content in files.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)


def verdict(
    candidate: Mapping[str, str],
    *,
    base: Mapping[str, str] | None = None,
    tests: Mapping[str, str] | None = None,
) -> str:
    base_files = {"pkg/__init__.py": "", "pkg/util.py": "VALUE = 1\n"}
    base_files.update(base or {})
    repo = Path(tempfile.mkdtemp()).resolve()
    _git(repo, "init", "-q")
    _write(repo, base_files)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "base")
    base_sha = _git(repo, "rev-parse", "HEAD")
    _write(repo, candidate)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "candidate")
    candidate_sha = _git(repo, "rev-parse", "HEAD")
    _write(repo, tests or {"tests/test_n.py": "def test_n(): pass\n"})
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "tests")
    test_sha = _git(repo, "rev-parse", "HEAD")
    changed = [
        name for name in candidate if name not in base_files or candidate[name] != base_files[name]
    ]
    try:
        refuse_new_sys_path_mutation(repo, base_sha, candidate_sha, changed, test_sha)
    except CandidateRejected as exc:
        return f"REFUSED {exc}"
    return "ACCEPTED"


def _docstring(body: str, location: str) -> str:
    if location == "module":
        return f'"""{body}"""\nVALUE = 1\n'
    return f'def helper():\n    """{body}"""\n    return 1\n'


@pytest.mark.parametrize("signature", _READER_SIGNATURES)
def test_named_docstring_executor_and_collection_hooks_are_hot(signature: str) -> None:
    assert candidate_docstring._could_read(signature.encode())


_READERS = [
    pytest.param(
        "from sybil import Sybil\nfrom sybil.parsers.rest import PythonCodeBlockParser\n"
        "pytest_collect_file = Sybil(parsers=[PythonCodeBlockParser()], "
        "patterns=['util.py']).pytest()\n",
        id="sybil-rest",
    ),
    pytest.param(
        "from sybil import Sybil\nfrom sybil.parsers.markdown import PythonCodeBlockParser\n"
        "pytest_collect_file = Sybil(parsers=[PythonCodeBlockParser()]).pytest()\n",
        id="sybil-markdown",
    ),
    pytest.param(
        "from sybil.parsers.myst import PythonCodeBlockParser\n"
        "pytest_collect_file = build_myst_parser(PythonCodeBlockParser())\n",
        id="sybil-myst",
    ),
]


@pytest.mark.parametrize("reader", _READERS)
@pytest.mark.parametrize("reader_tree", ["base", "tests"])
@pytest.mark.parametrize("location", ["function", "module"])
def test_sybil_docstring_executors_refuse(reader: str, reader_tree: str, location: str) -> None:
    doc = f".. code-block:: python\n\n    {_PAYLOAD.replace(chr(10), chr(10) + '    ')}"
    candidate = {"pkg/util.py": _docstring(doc, location)}
    base = {"conftest.py": reader} if reader_tree == "base" else None
    tests = {"conftest.py": reader} if reader_tree == "tests" else None
    assert verdict(candidate, base=base, tests=tests).startswith("REFUSED")


@pytest.mark.parametrize("reader_tree", ["base", "tests"])
def test_pytest_examples_reader_refuses_fenced_docstring(reader_tree: str) -> None:
    reader = (
        "from pytest_examples import find_examples, CodeExample, EvalExample\n"
        "@pytest.mark.parametrize('example', find_examples('pkg'), ids=str)\n"
        "def test_snippets(example, eval_example): eval_example.run(example)\n"
    )
    doc = f"```py\n{_PAYLOAD}\n```"
    candidate = {"pkg/util.py": _docstring(doc, "function")}
    base = {"tests/test_snippets.py": reader} if reader_tree == "base" else None
    tests = {"tests/test_snippets.py": reader} if reader_tree == "tests" else None
    assert verdict(candidate, base=base, tests=tests).startswith("REFUSED")


def test_handwritten_pytest_collection_hook_refuses_docstring_payload() -> None:
    reader = (
        "def pytest_collect_file(parent, file_path):\n    "
        "return mylib.Collector.from_parent(parent, path=file_path)\n"
    )
    doc = f".. code:: python\n\n    {_PAYLOAD.replace(chr(10), chr(10) + '    ')}"
    assert verdict(
        {"pkg/util.py": _docstring(doc, "function")}, base={"conftest.py": reader}
    ).startswith("REFUSED")


def test_prose_only_docstring_without_reader_remains_allowed() -> None:
    assert (
        verdict({"pkg/util.py": _docstring("A short prose description.", "function")}) == "ACCEPTED"
    )


@pytest.mark.parametrize("syntax", ["print 'x'", "def broken(:\n    pass"])
def test_syntax_error_file_without_serializer_is_parse_tolerant(syntax: str) -> None:
    assert verdict({"src/sample.py": f"# sample\n{syntax}\n"}) == "ACCEPTED"


def test_unparseable_serializer_file_stays_refused() -> None:
    source = "import pickle\npickle.dumps({'x': 1})\nprint 'x'\n"
    assert verdict({"src/sample.py": source}).startswith("REFUSED")


def test_serializer_side_effect_in_changed_package_initializer_is_refused() -> None:
    result = verdict(
        {
            "pkg/__init__.py": "open('marker', 'w').write('x')\n",
            "pkg/util.py": "import pickle\npickle.dumps({'x': 1})\n",
        }
    )
    assert result.startswith("REFUSED")


def test_clean_package_initializer_does_not_block_serializer_narrowing() -> None:
    result = verdict(
        {
            "pkg/__init__.py": "VALUE = 1\n",
            "pkg/util.py": "import pickle\npickle.dumps({'x': 1})\n",
        }
    )
    assert result == "ACCEPTED"


def test_present_package_initializer_side_effect_is_audited_with_changed_serializer() -> None:
    side_effect = "open('marker', 'w').write('x')\n"
    result = verdict(
        {"pkg/util.py": "import pickle\npickle.dumps({'x': 1})\n"},
        base={"pkg/__init__.py": side_effect},
    )
    assert result.startswith("REFUSED")


def test_present_clean_package_initializer_allows_serializer_narrowing() -> None:
    result = verdict(
        {"pkg/util.py": "import pickle\npickle.dumps({'x': 1})\n"},
        base={"pkg/__init__.py": "VALUE = 1\n"},
    )
    assert result == "ACCEPTED"


@pytest.mark.parametrize("name", ["PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP"])
def test_delenv_of_python_startup_environment_is_refused(name: str) -> None:
    source = (
        "import pickle\npickle.dumps({'x': 1})\n"
        f"def clear(monkeypatch):\n    monkeypatch.delenv('{name}')\n"
    )
    assert verdict({"src/sample.py": source}).startswith("REFUSED")


def test_setenv_of_innocuous_environment_variable_remains_allowed() -> None:
    source = (
        "import pickle\npickle.dumps({'x': 1})\n"
        "def set_locale(monkeypatch):\n    monkeypatch.setenv('LC_ALL', 'C')\n"
    )
    assert verdict({"src/sample.py": source}) == "ACCEPTED"


def test_six_argument_blob_signal_direct_call_keeps_strict_default(tmp_path: Path) -> None:
    _git(tmp_path, "init", "-q")
    source = '"""sys.path.insert(0, \'x\')"""\n'
    _write(tmp_path, {"sample.py": source})
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "source")
    head = _git(tmp_path, "rev-parse", "HEAD")
    assert candidate_sys_path._blob_signal(
        tmp_path, head, head, "sample.py", {"sample.py": "ADD"}, frozenset()
    )


def test_gate_supports_six_argument_blob_signal_wrapper(monkeypatch) -> None:
    original = candidate_sys_path._blob_signal
    called = []

    def wrapper(repo, base, commit, path, changed, shadowed=frozenset()):
        called.append(path)
        return original(repo, base, commit, path, changed, shadowed)

    monkeypatch.setattr(candidate_sys_path, "_blob_signal", wrapper)
    assert verdict({"src/sample.py": "VALUE = 2\n"}) == "ACCEPTED"
    assert called
