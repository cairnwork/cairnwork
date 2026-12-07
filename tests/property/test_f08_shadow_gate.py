"""F08 (public entry): the candidate shadow gate ``candidate_shadow.find_shadow_file``.

General rule: a candidate that adds a module named like something the hidden tests import (or like
a standard-library / protected name) is refused, whatever the spelling (NFC, NFD, case) of the name
or of the import form; a module nobody imports is not refused. Only the public entry present in
every parent revision is used, so the file can replay old parents (no private ``_keys`` helper).
Also ``candidate_sys_path.refuse_new_sys_path_mutation`` (stdlib-named files at import roots).
Sources: eeaaf1a006 (#1714/#1955), eb089b37ce (#1577/#1610), 0c7ff43db1 (#1148/#1172),
0e5efff354 (#1116/#1131), fc2945f1df (#1973/#2019), a883c989c7 (SH1+SH2).
"""

import inspect
import keyword
import os
import subprocess
import tempfile
import unicodedata
from pathlib import Path
from typing import Any

import pytest
from hypothesis import assume, given, settings
from hypothesis import strategies as st

PROP_SETTINGS = settings(
    max_examples=int(os.environ.get("PROP_MAX_EXAMPLES", "25")), deadline=None
)
_ROOT: dict[str, Any] = {}
_LETTERS = "abcdefghijklmnopqrstuvwxyzéèêëïöüçñåÉ"
_STDLIB = ["json", "re", "typing", "string", "types", "abc", "enum"]
_IMPORT_FORMS = ["import {n}\n", "from {n} import x\n", "import {n} as chosen\n"]
_DYNAMIC = [
    'import importlib\nimportlib.import_module("{n}")\n',
    '__import__("{n}")\n',
]


def _need(module: str, attr: str) -> Any:
    """Return ``module.attr``; only a target absent from this revision may be skipped.

    Strict by default: an absent target fails. PROP_PARENT_MODE=1 (the gate replaying an old
    parent commit) is the only case that turns "absent" into a skip.
    """
    try:
        loaded = __import__(module, fromlist=["*"])
    except ModuleNotFoundError as exc:
        if not exc.name or not (
            module == exc.name or module.startswith(exc.name + ".")
        ):
            raise
    else:
        if hasattr(loaded, attr):
            return getattr(loaded, attr)
    if os.environ.get("PROP_PARENT_MODE") == "1":
        pytest.skip(f"{module}.{attr} not present in this revision")
    pytest.fail(f"{module}.{attr} not present in this revision")


def _git(
    repo: Path, *args: str, stdin: bytes | None = None, index: str | None = None
) -> str:
    env = {**os.environ, **({"GIT_INDEX_FILE": index} if index else {})}
    cmd = ["git", "-c", "core.precomposeunicode=false", *args]
    done = subprocess.run(
        cmd, cwd=repo, input=stdin, capture_output=True, check=True, env=env
    )
    return done.stdout.decode().strip()


def _repo() -> Path:
    """One scratch repository for the whole module; examples only add unreferenced commits."""
    if "repo" not in _ROOT:
        tmp = tempfile.TemporaryDirectory(prefix="f08-gate-")
        _ROOT["tmp"] = tmp
        repo = Path(tmp.name)
        _git(repo, "init", "-q")
        empty = _git(repo, "hash-object", "-w", "-t", "tree", "--stdin", stdin=b"")
        _ROOT["empty"] = _git(
            repo,
            "-c",
            "user.name=p",
            "-c",
            "user.email=p@x.invalid",
            "commit-tree",
            empty,
            "-m",
            "0",
        )
        _ROOT["repo"] = repo
    return _ROOT["repo"]


def _commit(repo: Path, parent: str, files: dict[str, str | None]) -> str:
    """A commit on ``parent`` with ``files`` written (a ``None`` body deletes the path)."""
    index = str(repo / ".git" / "f08-index")
    _git(repo, "read-tree", parent, index=index)
    lines = ""
    for path, body in files.items():
        if body is None:
            lines += f"0 {'0' * 40}\t{path}\n"
            continue
        oid = _git(repo, "hash-object", "-w", "--stdin", stdin=body.encode())
        lines += f"100644 {oid}\t{path}\n"
    _git(
        repo, "update-index", "--add", "--index-info", stdin=lines.encode(), index=index
    )
    tree = _git(repo, "write-tree", index=index)
    ident = ("-c", "user.name=p", "-c", "user.email=p@x.invalid")
    return _git(repo, *ident, "commit-tree", tree, "-p", parent, "-m", "c")


def _gate(
    base_files: dict[str, str], cand_files: dict[str, str], status: str
) -> str | None:
    find = _need("cairnwork.candidate_shadow", "find_shadow_file")
    repo = _repo()
    base = _commit(repo, _ROOT["empty"], base_files)
    cand = _commit(repo, base, cand_files)
    return find(repo, cand, None, dict.fromkeys(cand_files, status), base)


def _spell(word: str, how: str) -> str:
    return {
        "nfc": unicodedata.normalize("NFC", word),
        "nfd": unicodedata.normalize("NFD", word),
        "upper": word.upper(),
        "lower": word.lower(),
    }[how]


_WORDS = st.text(alphabet=_LETTERS, min_size=1, max_size=6)
_HOW = st.sampled_from(["nfc", "nfd", "upper", "lower"])


def _fold(name: str) -> str:
    return unicodedata.normalize("NFC", name).casefold()


def _legal(*names: str) -> None:
    # a legal module identifier whose NFKC fold keeps the name (ast folds identifiers)
    for name in names:
        assume(name.isidentifier() and not keyword.iskeyword(name))
        assume(unicodedata.normalize("NFKC", name) == name)


@PROP_SETTINGS
@given(_WORDS, _HOW, _HOW, st.sampled_from(_IMPORT_FORMS + _DYNAMIC))
def test_added_module_shadowing_a_tested_import_is_refused_in_any_spelling(
    word, module_how, import_how, form
):
    """Adding ``deep/<name>.py`` is refused when a test imports an equivalent spelling of it."""
    module, imported = _spell(word, module_how), _spell(word, import_how)
    if "{n}" in form and form.startswith(("import ", "from ")):
        _legal(imported)
    assume(_fold(module) == _fold(imported) and module.casefold() not in _STDLIB)
    tests = {"tests/test_t.py": form.format(n=imported)}
    if "{n}" in form and form.startswith(("import ", "from ")):
        tests[f"{imported}.py"] = (
            ""  # a trusted base module keeps the import "recognised"
        )
    path = f"deep/{module}.py"
    assert _gate(tests, {path: "VALUE = 1\n"}, "ADD") == path


@PROP_SETTINGS
@given(st.sampled_from(_STDLIB), st.sampled_from(["nfc", "upper", "lower", "title"]))
def test_added_stdlib_named_module_is_refused_even_when_nothing_imports_it(name, how):
    """A standard-library name (any case) added under a subdirectory is refused outright."""
    spelled = name.title() if how == "title" else _spell(name, how)
    path = f"deep/{spelled}.py"
    assert (
        _gate({"tests/test_t.py": "import os\n"}, {path: "VALUE = 1\n"}, "ADD") == path
    )


@PROP_SETTINGS
@given(_WORDS, _WORDS, st.sampled_from(_IMPORT_FORMS))
def test_added_module_nobody_imports_is_not_refused(word, other, form):
    """A new module that no test imports (and is no stdlib name) is not a shadow.

    Static imports only: a dynamic import_module/__import__ call is conservatively treated as
    importing anything, so every added nested module would be refused."""
    module, imported = "zq" + word, "yw" + other
    _legal(module, imported)
    assume(module.casefold() != imported.casefold())
    # a trusted base module of that name keeps the import "recognised" (else any name shadows)
    tests = {"tests/test_t.py": form.format(n=imported), f"{imported}.py": ""}
    assert _gate(tests, {f"deep/{module}.py": "VALUE = 1\n"}, "ADD") is None


_ROOT_NAMES = ["colorsys", "cmath", "random", "string", "glob", "types"]
_TEST_SRC = "import {n}\n\n\ndef test_x():\n    assert {n}\n"
_ROOT_LAYOUTS = {
    "ini": {"pytest.ini": "[pytest]\npythonpath = pkgdir\n"},
    "toml": {"pyproject.toml": "[tool.pytest.ini_options]\npythonpath = ['pkgdir']\n"},
    "conftest": {"conftest.py": "import sys\nsys.path.insert(0, 'pkgdir')\n"},
    "bare": {},
}


def _sys_gate(base_files: dict[str, str], cand_files: dict[str, str], **kw: Any) -> str:
    """The gate's refusal text for adding ``cand_files`` on top of ``base_files`` ('' if none)."""
    refuse = _need("cairnwork.candidate_sys_path", "refuse_new_sys_path_mutation")
    rejected = _need("cairnwork.workspace", "CandidateRejected")
    repo = _repo()
    base = _commit(repo, _ROOT["empty"], base_files)
    cand = _commit(repo, base, cand_files)
    params = inspect.signature(refuse).parameters
    if any(k not in params for k in kw):
        if os.environ.get("PROP_PARENT_MODE") == "1":
            pytest.skip("gate keyword not present in this revision")
        pytest.fail("gate keyword not present in this revision")
    try:
        refuse(repo, base, cand, list(cand_files), **kw)
    except rejected as exc:
        return str(exc)
    return ""


@PROP_SETTINGS
@given(
    st.sampled_from(_ROOT_NAMES),
    st.sampled_from(sorted(_ROOT_LAYOUTS)),
    st.sampled_from(["lower", "upper", "package", "compiled"]),
)
def test_added_stdlib_named_file_at_an_import_root_is_refused(name, layout, form):
    """A new file named like a standard-library module, in a directory that can be an import
    root, is refused whatever the file form (module, other case, package, compiled)."""
    added = {
        "lower": f"pkgdir/{name}.py",
        "upper": f"pkgdir/{name.upper()}.py",
        "package": f"pkgdir/{name}/__init__.py",
        "compiled": f"pkgdir/{name}.cpython-314-darwin.so",
    }[form]
    base = {"tests/test_a.py": _TEST_SRC.format(n="math"), "pkgdir/m.py": "X = 1\n"}
    reason = _sys_gate({**base, **_ROOT_LAYOUTS[layout]}, {added: "X = 1\n"})
    assert "CANDIDATE_SYS_PATH_MUTATION" in reason


@PROP_SETTINGS
@given(st.sampled_from(_ROOT_NAMES))
def test_added_stdlib_named_member_of_a_real_package_is_not_refused(name):
    """The same name inside a package whose parent (not the directory) is the root passes."""
    base = {
        "pytest.ini": "[pytest]\npythonpath = src\n",
        "tests/test_a.py": _TEST_SRC.format(n="math"),
        "src/pkg/__init__.py": "",
    }
    assert _sys_gate(base, {f"src/pkg/{name}.py": "X = 1\n"}) == ""


@PROP_SETTINGS
@given(st.sampled_from(_ROOT_NAMES))
def test_added_stdlib_named_file_under_a_declared_import_path_is_refused(name):
    """A trusted ``--import-path`` root counts as an import root even with no other signal."""
    base = {"tests/test_a.py": _TEST_SRC.format(n="math"), "libdir/__init__.py": ""}
    reason = _sys_gate(base, {f"libdir/{name}.py": "X = 1\n"}, import_paths=["libdir"])
    assert "CANDIDATE_SYS_PATH_MUTATION" in reason


@PROP_SETTINGS
@given(st.sampled_from(_ROOT_NAMES))
def test_deleting_a_package_marker_beside_a_stdlib_named_file_is_refused(name):
    """Dropping ``__init__.py`` turns its directory into an import root: the stdlib-named module
    already there could then replace the real one, so the deletion is refused."""
    base = {
        "tests/test_a.py": _TEST_SRC.format(n="math"),
        "pkgdir/__init__.py": "",
        f"pkgdir/{name}.py": "X = 1\n",
    }
    reason = _sys_gate(base, {"pkgdir/__init__.py": None})
    assert "CANDIDATE_SYS_PATH_MUTATION" in reason
