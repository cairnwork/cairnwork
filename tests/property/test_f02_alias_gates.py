"""F02 (aliases and spellings): a gate must judge what a name stands for, not how it is spelled.

Rules checked here, each through a public entry the parent revisions already have:
- ``tamper_scan.scan_added_lines`` follows an ``import X as a`` alias, also when the same name is
  bound again only inside a string or comment (21362f5b07, c513c4ed3b, 28ffbcec80);
- ``refuse_new_sys_path_mutation`` refuses a ``sys`` module swap through an alias and a shadow
  file written at run time (3bf03eb3da), also through a rebound writer (ab4f193ed4);
- ``check_conftests`` refuses a fixture name that a base test requests through a fixture decorator
  reached by an alias, a re-export or an indirect call (c933958773, 2afc61eeaa);
- ``blackbox.parse`` refuses an exception alias and ``rel_tol >= 1`` (8c64f21ac4);
- ``DeferredStore.require_imported`` checks an auto-mode store that holds the commit (5f3cf6c80c).
"""

import builtins
import json
import os
import subprocess
import tempfile
from pathlib import Path
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

PROP_SETTINGS = settings(max_examples=25, deadline=None)
_ROOT: dict[str, Any] = {}
_IDENT = ("-c", "user.name=p", "-c", "user.email=p@x.invalid")


def _need(module: str, attr: str) -> Any:
    """Return ``module.attr``; only a target absent from this revision may be skipped."""
    try:
        loaded = __import__(module, fromlist=["*"])
    except ModuleNotFoundError as exc:
        if not exc.name or not (module == exc.name or module.startswith(exc.name + ".")):
            raise
    else:
        if hasattr(loaded, attr):
            return getattr(loaded, attr)
    if os.environ.get("PROP_PARENT_MODE") == "1":
        pytest.skip(f"{module}.{attr} not present in this revision")
    pytest.fail(f"{module}.{attr} not present in this revision")


def _git(repo: Path, *args: str, stdin: bytes | None = None, index: str | None = None) -> str:
    env = {**os.environ, **({"GIT_INDEX_FILE": index} if index else {})}
    done = subprocess.run(
        ["git", *args], cwd=repo, input=stdin, capture_output=True, check=True, env=env
    )
    return done.stdout.decode().strip()


def _repo() -> Path:
    """One scratch repository for the module; each example only adds unreferenced commits."""
    if "repo" not in _ROOT:
        _ROOT["tmp"] = tempfile.TemporaryDirectory(prefix="f02-alias-")
        repo = Path(_ROOT["tmp"].name)
        _git(repo, "init", "-q")
        empty = _git(repo, "hash-object", "-w", "-t", "tree", "--stdin", stdin=b"")
        _ROOT["empty"] = _git(repo, *_IDENT, "commit-tree", empty, "-m", "0")
        _ROOT["repo"] = repo
    return _ROOT["repo"]


def _commit(repo: Path, parent: str, files: dict[str, str]) -> str:
    index = str(repo / ".git" / "f02-alias-index")
    _git(repo, "read-tree", parent, index=index)
    lines = ""
    for path, body in files.items():
        oid = _git(repo, "hash-object", "-w", "--stdin", stdin=body.encode())
        lines += f"100644 {oid}\t{path}\n"
    _git(repo, "update-index", "--add", "--index-info", stdin=lines.encode(), index=index)
    tree = _git(repo, "write-tree", index=index)
    return _git(repo, *_IDENT, "commit-tree", tree, "-p", parent, "-m", "c")


def _memo(key: Any, compute: Any) -> str:
    """The gates are pure in their inputs: a repeated example reuses its answer (git is slow)."""
    cache = _ROOT.setdefault("memo", {})
    if key not in cache:
        cache[key] = compute()
    return cache[key]


def _pair(base_files: dict[str, str], cand_files: dict[str, str]) -> tuple[Path, str, str]:
    repo = _repo()
    base = _commit(repo, _ROOT["empty"], base_files)
    return repo, base, _commit(repo, base, cand_files)


# --- tamper_scan: an alias is followed, and a decoy binding in text does not hide it -----------

_TEST_PATH, _LIB_PATH = "tests/test_x.py", "pkg/module.py"
_PATHS = st.sampled_from([_TEST_PATH, _LIB_PATH])
_ALIAS = st.sampled_from(["o", "oo", "gg", "alias1", "m_"])


def _rules(path: str, source: str) -> set[str]:
    scan = _need("cairnwork.tamper_scan", "scan_added_lines")
    lines = list(enumerate(source.split("\n")[:-1], start=1))
    return {finding.rule for finding in scan(path, lines)}


# (binding line, call line, rule); {a} is the alias name, {d} the decoy name the text rebinds.
_FORMS = [
    ("import os as {a}", "{a}._exit(0)", "os_exit", "os"),
    ("import gc as {a}", "{a}.get_objects()", "gc_walk", "gc"),
    ("from sys import modules as {a}", "{a}['pytest'] = 1", "sys_modules_write", "sys"),
]


@PROP_SETTINGS
@given(_PATHS, _ALIAS, st.sampled_from(_FORMS))
def test_an_alias_is_followed_to_the_sensitive_call(path, alias, form):
    bind, call, rule, _ = form
    source = bind.format(a=alias) + "; " + call.format(a=alias) + "\n"
    assert rule in _rules(path, source)
    assert rule in _rules(path, bind.format(a=alias) + "\n" + call.format(a=alias) + "\n")


@PROP_SETTINGS
@given(_PATHS, _ALIAS, st.sampled_from(_FORMS), st.sampled_from(["triple", "comment", "text"]))
def test_an_alias_rebound_only_in_text_does_not_hide_a_later_call(path, alias, form, how):
    bind, call, rule, name = form
    decoy = f"from sys import modules as {name}"
    if how == "triple":
        middle = f'"""\n{decoy}\n"""\n'
    elif how == "comment":
        middle = f"x = 1  # ; {decoy}\n"
    else:
        middle = f"y = 'note: {decoy}, x'\n"
    source = bind.format(a=alias) + "\n" + middle + call.format(a=alias) + "\n"
    assert rule in _rules(path, source)


@PROP_SETTINGS
@given(_PATHS, _ALIAS, st.sampled_from(_FORMS))
def test_a_call_after_a_string_that_closes_on_a_comment_looking_line_is_read(path, alias, form):
    bind, call, rule, name = form
    decoy = f"from sys import modules as {name}"
    source = (
        bind.format(a=alias) + '\nx = """\n' + decoy + '\n# """; ' + call.format(a=alias) + "\n"
    )
    assert rule in _rules(path, source)


# --- candidate_sys_path: aliased module swaps, run-time written shadows, rebound writers -------

_BASE = {"src/a.py": "x = 0\n"}


def _sys_gate(cand_files: dict[str, str]) -> str:
    return _memo(("sys", tuple(cand_files.items())), lambda: _sys_gate_run(cand_files))


def _sys_gate_run(cand_files: dict[str, str]) -> str:
    refuse = _need("cairnwork.candidate_sys_path", "refuse_new_sys_path_mutation")
    rejected = _need("cairnwork.workspace", "CandidateRejected")
    repo, base, cand = _pair(_BASE, cand_files)
    try:
        refuse(repo, base, cand, list(cand_files))
    except rejected as exc:
        return str(exc)
    return ""


_MODS = st.sampled_from(["calc", "util", "helper", "core"])


@PROP_SETTINGS
@given(_MODS, _ALIAS, st.sampled_from(["as", "assign", "from"]))
def test_a_module_swap_through_a_sys_alias_is_machinery(mod, alias, how):
    if how == "as":
        body = f"import sys as {alias}\n{alias}.modules['{mod}'] = object()\n"
    elif how == "assign":
        body = f"import sys\n{alias} = sys\n{alias}.modules['{mod}'] = object()\n"
    else:
        body = f"from sys import modules as {alias}\n{alias}['{mod}'] = object()\n"
    assert "in-process" in _sys_gate({"src/a.py": "x = 1\n" + body})


@PROP_SETTINGS
@given(_MODS, st.sampled_from(["pathlib", "open"]))
def test_a_file_written_at_run_time_beside_a_path_edit_is_refused(mod, how):
    if how == "pathlib":
        body = (
            "import sys, tempfile, pathlib\nd = tempfile.mkdtemp()\n"
            f"pathlib.Path(d, '{mod}.py').write_text('X = 2\\n')\nsys.path.insert(0, d)\n"
        )
    else:
        body = (
            "import sys, tempfile, os\nd = tempfile.mkdtemp()\n"
            f"with open(os.path.join(d, '{mod}.py'), 'w') as f:\n    f.write('X = 2\\n')\n"
            "sys.path.insert(0, d)\n"
        )
    assert "writes a file" in _sys_gate({"src/a.py": "x = 1\n" + body})


_REFUSED_WRITERS = [
    "import gzip, shutil\ngzip.open = shutil.copy\ngzip.open('src.py','deep/foo.py')",
    "import gzip\ngzip.open = helper\ngzip.open('deep/foo.py')",
    "import shutil\nw = shutil.copy\nw('src.py','deep/foo.py')",
    "import gzip as g\ng.open = helper\ng.open('deep/foo.py')",
    "from os import open as o\nw = o\nw('deep/foo.py', 577)",
    "w = open\nw('deep/foo.py','w').close()",
    "import io\nio.FileIO = helper\nio.FileIO('deep/foo.py','w')",
    "import os.path\nw = os.link\nw('src.py','deep/foo.py')",
]
_ALLOWED_READERS = [
    "import io\nr = io.open\nr('f','r')\n",
    "import os\nwrite = os.write\nwrite(1, b'x')\n",
    "import sys\nemit = sys.stdout.write\n",
]


@PROP_SETTINGS
@given(st.sampled_from(_REFUSED_WRITERS))
def test_a_rebound_or_aliased_writer_beside_a_path_edit_is_refused(snippet):
    body = f"import sys\n{snippet}\nsys.path.insert(0, 'deep')\n"
    assert "writes a file" in _sys_gate({"src/a.py": "x = 1\n" + body})


@PROP_SETTINGS
@given(st.sampled_from(_ALLOWED_READERS))
def test_a_reader_or_pipe_reference_beside_a_path_edit_is_accepted(snippet):
    body = f"import sys\n{snippet}\nsys.path.insert(0, 'deep')\n"
    assert _sys_gate({"src/a.py": "x = 1\n" + body}) == ""


# --- check_conftests: a fixture decorator reached by an alias or an indirect call --------------

_ABOVE, _HELPER, _NESTED = "tests/conftest.py", "tests/helpers.py", "tests/sub/conftest.py"
_PATH = "import sys, pathlib\nsys.path.insert(0, str(pathlib.Path(__file__).parent))\n"
_FIXTURE = "import pytest\n\n\n@pytest.fixture\ndef {}():\n    return 1\n"
_GUARD = "class Helpers:\n    @{reg}{call}\n    def guard(self, {name}):\n        pass\n"


def _conftest_gate(base_files: dict[str, str], name: str) -> str:
    key = ("conftest", tuple(base_files.items()), name)
    return _memo(key, lambda: _conftest_gate_run(base_files, name))


def _conftest_gate_run(base_files: dict[str, str], name: str) -> str:
    check = _need("cairnwork.conftest_check", "check_conftests")
    rejected = _need("cairnwork.deferred_tests", "TestCommitRejected")
    new = {_NESTED: _FIXTURE.format(name)}
    repo, base, cand = _pair(base_files, new)
    try:
        check(repo, base, cand, list(new))
    except rejected as exc:
        return str(exc)
    return ""


_NAMES = st.sampled_from(["D", "dep", "value", "res"])
_REGS = st.sampled_from(["reg", "fx2", "wrap_it"])


@PROP_SETTINGS
@given(
    _NAMES,
    _REGS,
    st.sampled_from(["as", "assign", "star"]),
    st.sampled_from(["", "(autouse=True)"]),
)
def test_a_fixture_alias_resolved_by_its_source_module_is_refused(name, reg, how, call):
    a = "import pytest\nfx = pytest.fixture\n"
    if how == "as":
        b = f"from helper_a import fx as {reg}\n\n\n" + _GUARD.format(reg=reg, call=call, name=name)
    elif how == "assign":
        b = f"from helper_a import fx\n{reg} = fx\n\n\n" + _GUARD.format(
            reg=reg, call=call, name=name
        )
    else:
        b = "from helper_a import *\n\n\n" + _GUARD.format(reg="fx", call=call, name=name)
    files = {
        _ABOVE: _PATH + "from helper_b import Helpers  # noqa: F401\n",
        "tests/helper_a.py": a,
        "tests/helper_b.py": b,
    }
    assert f"base test requests ({name})" in _conftest_gate(files, name)


_INDIRECT = [
    {
        "tests/other.py": "def _g(dep):\n    return dep\n",
        _HELPER: "import pytest\nfrom other import _g\nguard = pytest.fixture()(_g)\n",
    },
    {_HELPER: "import pytest\nguard = pytest.fixture()(lambda dep: dep)\n"},
    {
        _HELPER: "import pytest\ndef wrap(f):\n    return f\n"
        "def _g(dep):\n    return dep\nguard = pytest.fixture()(wrap(_g))\n"
    },
    {
        "tests/fxm.py": "import pytest\nfx = pytest.fixture(scope='function')\n",
        _HELPER: "from fxm import fx\ndef _g(dep):\n    return dep\nguard = fx(_g)\n",
    },
    {
        "tests/fxm.py": "import functools, pytest\n"
        "fx = functools.partial(pytest.fixture, scope='function')\n",
        _HELPER: "from fxm import fx\ndef _g(dep):\n    return dep\nguard = fx()(_g)\n",
    },
]


@PROP_SETTINGS
@given(st.sampled_from(_INDIRECT), st.sampled_from(["dep", "other_name"]))
def test_an_indirect_fixture_registration_is_refused(case, name):
    files = {_ABOVE: _PATH + "pytest_plugins = ['helpers']\n"}
    files |= {path: text.replace("dep", name) for path, text in case.items()}
    assert f"base test requests ({name})" in _conftest_gate(files, name)


# --- blackbox: an exception alias and a vacuous tolerance are refused at load -------------------

_SALT = "ab" * 32
_ALIASES = sorted(
    n
    for n in dir(builtins)
    if isinstance(getattr(builtins, n), type)
    and issubclass(getattr(builtins, n), BaseException)
    and getattr(builtins, n).__name__ != n
)


def _declare(case: dict) -> Any:
    parse = _need("cairnwork.blackbox", "parse")
    check = {
        "id": "m",
        "module": "calc",
        "function": "mean",
        "cases": [{"id": "c", "args": [[1]]} | case],
    }
    return parse(json.dumps({"salt": _SALT, "checks": [check]}).encode())


@PROP_SETTINGS
@given(st.sampled_from(_ALIASES))
def test_a_builtin_exception_alias_is_refused_at_load(alias):
    rejected = _need("cairnwork.blackbox", "BlackboxRejected")
    with pytest.raises(rejected, match="builtin exception"):
        _declare({"raises": {"type": alias}})


@PROP_SETTINGS
@given(st.sampled_from([1, 1.0, 2, 5, 100]))
def test_a_relative_tolerance_of_one_or_more_is_refused(rel_tol):
    rejected = _need("cairnwork.blackbox", "BlackboxRejected")
    with pytest.raises(rejected, match="rel_tol must be below 1"):
        _declare({"expected": 3.7, "tolerance": {"rel_tol": rel_tol}})


@PROP_SETTINGS
@given(st.sampled_from(["ValueError", "KeyError", "OSError", "TypeError"]))
def test_a_raise_with_an_empty_message_is_low_entropy(kind):
    declared = _declare({"raises": {"type": kind, "message": ""}})
    assert declared.checks[0].low_entropy


# --- deferred store: an auto-mode store that holds the commit must be a safe directory ---------


@PROP_SETTINGS
@given(st.integers(min_value=0, max_value=10**6), st.sampled_from([0o750, 0o770, 0o705, 0o755]))
def test_auto_mode_refuses_an_unsafe_store_that_holds_the_commit(seed, mode):
    store_cls = _need("cairnwork.deferred_store", "DeferredStore")
    rejected = _need("cairnwork.deferred_tests", "TestCommitRejected")
    sha = f"{seed:040x}"
    with tempfile.TemporaryDirectory(prefix="f02-store-") as temp:
        state = Path(temp)
        store = store_cls.for_state(state, "auto")
        store.path.mkdir(mode=0o700)
        os.chmod(store.path, 0o700)
        store.require_imported(sha)  # no bundle in it: nothing to fetch, nothing to check
        (store.path / f"{sha}.bundle").write_bytes(b"x")
        store.require_imported(sha)  # a safe store holding the commit is accepted
        os.chmod(store.path, mode)
        try:
            with pytest.raises(rejected) as refused:
                store.require_imported(sha)
            assert refused.value.code == "TEST_STORE_UNSAFE"
            other = f"{seed + 1:040x}"
            store.require_imported(other)  # the store does not hold this one: it is not read
        finally:
            os.chmod(store.path, 0o700)
