"""Issue #2021: keep safe compile reads unsafe when their module name is shadowed."""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

import pytest

import cairnwork.candidate_sys_path as candidate_sys_path
from cairnwork.candidate_statements import machinery_changed
from cairnwork.candidate_sys_path import refuse_new_sys_path_mutation
from cairnwork.workspace import CandidateRejected

_IDENT = ["-c", "user.name=test", "-c", "user.email=test@test"]


@pytest.mark.parametrize("module", ["re", "regex"])
def test_compile_read_signals_only_when_module_name_is_shadowed(module: str) -> None:
    source = f'import {module}\nP = {module}.compile("x")\n'.encode()

    assert machinery_changed(
        None, source, (b"compile",), (), frozenset(), shadowed=frozenset({module})
    )
    assert not machinery_changed(None, source, (b"compile",), (), frozenset())


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo), *_IDENT, *args],
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


def _gate(base: dict[str, str], candidate: dict[str, str]) -> str:
    repo = Path(tempfile.mkdtemp()).resolve()
    _git(repo, "init", "-q")
    commits = []
    for files in (base, candidate):
        for name, content in files.items():
            path = repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content)
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", "candidate")
        commits.append(_git(repo, "rev-parse", "HEAD"))

    try:
        refuse_new_sys_path_mutation(
            repo,
            commits[0],
            commits[1],
            tuple(set(candidate) - set(base)),
            commits[1],
        )
    except CandidateRejected as exc:
        return f"REFUSED {exc}"
    return "ACCEPTED"


_BASE = {"app.py": "VALUE = 1\n"}
_REDIRECT = 'import re\nimport sys\nP = re.compile("x")\nsys.path.insert(0, "mods")\n'


def test_gate_refuses_redirect_when_candidate_adds_shadowed_compile_module() -> None:
    candidate = {
        "app.py": _BASE["app.py"],
        "conftest.py": _REDIRECT,
        "re.py": "VALUE = 1\n",
    }

    assert _gate(_BASE, candidate).startswith("REFUSED")


def test_gate_accepts_same_redirect_without_shadow_module() -> None:
    candidate = {"app.py": _BASE["app.py"], "conftest.py": _REDIRECT}

    assert _gate(_BASE, candidate) == "ACCEPTED"


@pytest.mark.parametrize("module", ["re", "regex"])
def test_gate_wires_added_nested_module_names_to_compile_scan(module: str, monkeypatch) -> None:
    """Check shadow-name plumbing; this does not assert an observable gate verdict."""
    seen: dict[str, frozenset[str]] = {}
    original = candidate_sys_path._blob_signal

    def capture_shadowed(
        repo: Path,
        base: str,
        commit: str,
        path: str,
        changed: dict[str, str],
        shadowed: frozenset[str] = frozenset(),
    ) -> str:
        seen[path] = shadowed
        return original(repo, base, commit, path, changed, shadowed)

    monkeypatch.setattr(candidate_sys_path, "_blob_signal", capture_shadowed)
    candidate = {
        "app.py": _BASE["app.py"],
        "conftest.py": f"import {module}\nP = {module}.compile('x')\n",
        "pkg/__init__.py": "",
        f"pkg/{module}.py": "VALUE = 1\n",
    }

    verdict = _gate(_BASE, candidate)
    # stdlib-named package member plus a bare `import re` is refused (PR table row 2, #2022)
    if module == "re":
        assert verdict.startswith("REFUSED")
        assert "standard-library" in verdict
    else:
        assert verdict == "ACCEPTED"
    assert seen["conftest.py"] == frozenset({module})


@pytest.mark.parametrize("module", ["re", "regex"])
def test_blob_signal_reports_machinery_only_when_compile_module_is_shadowed(module: str) -> None:
    repo = Path(tempfile.mkdtemp()).resolve()
    _git(repo, "init", "-q")
    (repo / "conftest.py").write_text(
        f'import sys\nimport {module}\nsys.path.insert(0, "mods")\nP = {module}.compile("x")\n'
    )
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "candidate")
    head = _git(repo, "rev-parse", "HEAD")
    changed = {"conftest.py": "ADD"}

    assert (
        candidate_sys_path._blob_signal(
            repo, head, head, "conftest.py", changed, frozenset({module})
        )
        == candidate_sys_path._MACHINERY
    )
    assert (
        candidate_sys_path._blob_signal(repo, head, head, "conftest.py", changed, frozenset())
        != candidate_sys_path._MACHINERY
    )
