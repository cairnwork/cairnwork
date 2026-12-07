"""F02 (public entries): a decision taken on a path must follow what the path resolves to.

Rules checked here, each through a function that exists in the parent revisions it replays:
- ``collect_reason.record`` never writes through a symlink planted at its record file (34e8e35dee);
- ``proc_cwd.scope(..., resolve=True)`` judges a directory by its realpath, not its spelling
  (3e3097bd82);
- ``VerifierAccount.grant_read`` opens a link's own mode and never the target's (c4b1c3932e).
- ``refuse_new_sys_path_mutation`` sees an import root reached through symlinks (c354d7bc2c).
- ``p2p._base_tests`` treats a tracked symlink under a test root as doubt (786bfc31f6).
Companion of ``test_f02_symlink_alias.py`` (import-root aliases, grant_read module).
"""

import json
import os
import stat
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from hypothesis import assume, given, settings
from hypothesis import strategies as st

PROP_SETTINGS = settings(
    max_examples=int(os.environ.get("PROP_MAX_EXAMPLES", "25")), deadline=None
)
_NAME = st.text(alphabet="abcdefghijklmnopqrstuvwxyz", min_size=1, max_size=10)


def _need(module: str, attr: str) -> Any:
    """Return ``module.attr``; only a target absent from this revision may be skipped.

    Strict by default; PROP_PARENT_MODE=1 (replaying an old parent) turns "absent" into a skip."""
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


@PROP_SETTINGS
@given(
    st.integers(min_value=0, max_value=999_999),
    st.sampled_from(["collect-timeout", "x y"]),
)
def test_collect_record_never_writes_through_a_planted_symlink(files, why):
    """A link where the record file goes must leave its target untouched; a normal run appends."""
    record = _need("cairnwork.collect_reason", "record")
    name = _need("cairnwork.collect_reason", "RECORD_NAME")
    with tempfile.TemporaryDirectory(prefix="f02-rec-") as temp:
        base = Path(temp)
        (base / "runs").mkdir()
        outside = base / "outside.txt"
        outside.write_text("keep\n", encoding="utf-8")
        (base / name).symlink_to(outside)
        ctx = SimpleNamespace(run_root=base / "runs")
        word = record(ctx, why, files)
        assert outside.read_text(encoding="utf-8") == "keep\n"
        assert word.startswith("collect-")
        (base / name).unlink()
        record(ctx, why, files)
        row = json.loads((base / name).read_text(encoding="utf-8").splitlines()[0])
        assert row["word"] == word and 0 <= row["files"] <= 999_999


@PROP_SETTINGS
@given(_NAME, _NAME)
def test_scope_resolve_judges_the_realpath_not_the_spelling(alias, leaf):
    """A directory spelled outside the root that resolves inside it is in scope (resolve=True),
    and a link inside the root that resolves outside it is not."""
    scope = _need("cairnwork.proc_cwd", "scope")
    with tempfile.TemporaryDirectory(prefix="f02-scope-") as temp:
        base = Path(os.path.realpath(temp))
        root, other = base / "root", base / "other"
        (root / leaf).mkdir(parents=True)
        other.mkdir()
        (other / alias).symlink_to(root / leaf)  # spelled outside, lives inside
        (root / ("out-" + alias)).symlink_to(other)  # spelled inside, lives outside
        got = scope([str(other / alias)], [str(root)], resolve=True)
        assert got == (str(root / leaf),)
        with pytest.raises(ValueError):
            scope([str(root / ("out-" + alias))], [str(root)], resolve=True)


@PROP_SETTINGS
@given(_NAME, st.integers(min_value=0, max_value=0o777))
def test_grant_read_widens_the_link_itself_never_its_target(alias, mode):
    """Where a link's own mode can be set (macOS), grant_read opens the link and spares the target."""
    if sys.platform != "darwin":
        pytest.skip("link modes are only set and checked on macOS")
    account = _need("cairnwork.verifier_account", "VerifierAccount")
    with tempfile.TemporaryDirectory(prefix="f02-grant-") as temp:
        base = Path(temp)
        tree, target = base / "tree", base / "external"
        tree.mkdir(mode=0o700)
        target.write_text("x", encoding="utf-8")
        target.chmod(mode)
        link = tree / alias
        link.symlink_to(target)
        os.chmod(link, 0o700, follow_symlinks=False)
        before = stat.S_IMODE(target.stat().st_mode)
        account.grant_read(tree)
        assert stat.S_IMODE(target.stat().st_mode) == before
        assert os.lstat(link).st_mode & 0o044 == 0o044


_ROOT: dict[str, Any] = {}
_STDLIB = ["json", "colorsys", "string", "random", "glob", "types"]


def _git(
    repo: Path, *args: str, stdin: bytes | None = None, index: str | None = None
) -> str:
    env = {**os.environ, **({"GIT_INDEX_FILE": index} if index else {})}
    done = subprocess.run(
        ["git", *args], cwd=repo, input=stdin, capture_output=True, check=True, env=env
    )
    return done.stdout.decode().strip()


def _repo() -> Path:
    """One scratch repository for the module; each example only adds unreferenced commits."""
    if "repo" not in _ROOT:
        _ROOT["tmp"] = tempfile.TemporaryDirectory(prefix="f02-links-")
        repo = Path(_ROOT["tmp"].name)
        _git(repo, "init", "-q")
        empty = _git(repo, "hash-object", "-w", "-t", "tree", "--stdin", stdin=b"")
        ident = ("-c", "user.name=p", "-c", "user.email=p@x.invalid")
        _ROOT["empty"] = _git(repo, *ident, "commit-tree", empty, "-m", "0")
        _ROOT["repo"] = repo
    return _ROOT["repo"]


def _commit(
    repo: Path, parent: str, files: dict[str, str], links: dict[str, str]
) -> str:
    index = str(repo / ".git" / "f02-index")
    _git(repo, "read-tree", parent, index=index)
    lines = ""
    for mode, group in (("100644", files), ("120000", links)):
        for path, body in group.items():
            oid = _git(repo, "hash-object", "-w", "--stdin", stdin=body.encode())
            lines += f"{mode} {oid}\t{path}\n"
    _git(
        repo, "update-index", "--add", "--index-info", stdin=lines.encode(), index=index
    )
    tree = _git(repo, "write-tree", index=index)
    ident = ("-c", "user.name=p", "-c", "user.email=p@x.invalid")
    return _git(repo, *ident, "commit-tree", tree, "-p", parent, "-m", "c")


def _sys_gate(base_files: dict, links: dict, cand_files: dict) -> str:
    refuse = _need("cairnwork.candidate_sys_path", "refuse_new_sys_path_mutation")
    rejected = _need("cairnwork.workspace", "CandidateRejected")
    repo = _repo()
    base = _commit(repo, _ROOT["empty"], base_files, links)
    cand = _commit(repo, base, cand_files, {})
    try:
        refuse(repo, base, cand, list(cand_files))
    except rejected as exc:
        return str(exc)
    return ""


_BASE = {
    "tests/test_a.py": "import math\n\n\ndef test_x():\n    assert math\n",
    "pkg/__init__.py": "",
}


@PROP_SETTINGS
@given(st.sampled_from(_STDLIB), st.lists(_NAME, min_size=1, max_size=3, unique=True))
def test_stdlib_named_file_under_a_symlinked_import_root_is_refused(name, hops):
    """``pythonpath`` names a link (a chain of links) to ``pkg``: the real directory is the root."""
    assume(not {"pkg", "tests"} & set(hops))
    links, target = {}, "pkg"
    for hop in hops:  # hops[0] -> pkg, hops[1] -> hops[0], ...
        links[hop] = target
        target = hop
    base = {**_BASE, "pytest.ini": f"[pytest]\npythonpath = {target}\n"}
    assert "CANDIDATE_SYS_PATH_MUTATION" in _sys_gate(
        base, links, {f"pkg/{name}.py": "X = 1\n"}
    )


@PROP_SETTINGS
@given(st.sampled_from(_STDLIB), _NAME)
def test_stdlib_named_file_beside_an_unrelated_symlink_is_not_refused(name, link):
    """A link that no root setting names does not make its target a root."""
    assume(link not in {"pkg", "tests"})
    assert _sys_gate(_BASE, {link: "pkg"}, {f"pkg/{name}.py": "X = 1\n"}) == ""


@PROP_SETTINGS
@given(_NAME, st.sampled_from(["test_a.py", "sub"]), st.booleans())
def test_tracked_symlink_under_a_test_root_is_doubt_unless_deleted(
    link, target, deleted
):
    """A tracked link under the test root (to a file or a directory) makes the base untargetable;
    the same link listed as deleted by the candidate does not."""
    base_tests = _need("cairnwork.p2p", "_base_tests")
    uncomparable = _need("cairnwork.p2p", "BaseUncomparable")
    assume(link not in {"test_a", "sub", "tests"})
    repo = _repo()
    files = {"tests/test_a.py": "def test_a():\n    pass\n", "tests/sub/test_b.py": ""}
    base = _commit(repo, _ROOT["empty"], files, {f"tests/{link}": target})
    task = SimpleNamespace(
        repo=repo, base_commit=base, test_roots=("tests",), test_commit=""
    )
    if deleted:
        base_tests(task, frozenset({f"tests/{link}"}))
        return
    with pytest.raises(uncomparable):
        base_tests(task, frozenset())
