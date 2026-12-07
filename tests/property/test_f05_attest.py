"""F05 attest/binding/conftest/gitcmd/intake — public-entry property tests (PRIORITY group).

Companion of test_f05_more.py (same ``_need`` rule: only PROP_PARENT_MODE=1 skips an absent target).
Each property names the commit it guards; the parent of that commit must be red on it.

Commit -> property (parent red, main green):
  e17b5753a2  binds_in_scope sees a walrus in a def's parameter/return annotation
  26b2f4356b  roots_problem refuses an out-of-scope added test path (pytest.ini & co)
  f70dd83203  protection.reserved refuses every p2p-<mode> verifier id
  e8695341d6  task_from_payload refuses an empty verifier list before binding
  dfa67a5bb6  run_git log never runs gpg for a commit with a gpgsig header
  4b0dc7e99b  conftest_names.bound sees names bound by for/with/unpack/match forms
  399d99821b  a file binding sys.path by from-import refuses any non-docstring addition
INEXPRESSIBLE (reason in each docstring): 9e84b3fe1f, 896cf51112, aa18d880e1, d08590c463,
92b1f75402, fb53dcf005, 47c092760c, ba08354174 (see f05-results2.tsv for the one-line reasons).
"""

from __future__ import annotations

import ast
import importlib
import keyword
import os
import stat
import subprocess
import tempfile
from pathlib import Path
from typing import Any

import pytest
from hypothesis import Phase, given, settings
from hypothesis import strategies as st

FAST = settings(
    max_examples=int(os.environ.get("PROP_MAX_EXAMPLES", "25")),
    deadline=None,
    phases=(Phase.explicit, Phase.generate),
)
SLOW = settings(max_examples=8, deadline=None, phases=(Phase.explicit, Phase.generate))

IDENT = st.from_regex(r"[a-z][a-z_]{0,9}", fullmatch=True).filter(
    lambda s: not keyword.iskeyword(s)
)


def _need(module: str, attr: str | None = None) -> Any:
    """Import ``module`` (or its ``attr``); only a target absent from this revision may be skipped."""
    absent = f"{module}{'.' + attr if attr else ''} not present in this revision"
    try:
        loaded = importlib.import_module(module)
    except ModuleNotFoundError as exc:
        if not exc.name or not (
            module == exc.name or module.startswith(exc.name + ".")
        ):
            raise
    else:
        if attr is None:
            return loaded
        if hasattr(loaded, attr):
            return getattr(loaded, attr)
    if os.environ.get("PROP_PARENT_MODE") == "1":
        pytest.skip(absent)
    pytest.fail(absent + " (set PROP_PARENT_MODE=1 only to replay an old parent)")


def _git(repo: Path, *args: str, stdin: bytes | None = None) -> str:
    out = subprocess.run(
        ["git", "-C", str(repo), *args], input=stdin, capture_output=True, check=True
    )
    return out.stdout.decode().strip()


# --- e17b5753a2: a walrus in another def's header binds in the enclosing scope -----------------


@FAST
@given(name=IDENT, where=st.sampled_from(["param", "return"]))
def test_walrus_in_def_annotation_binds_enclosing_scope(name: str, where: str) -> None:
    """Python evaluates annotations in the enclosing scope, so ``name := ...`` there binds it.
    The parent's binds_in_scope never walked annotations (it returned False)."""
    binds = _need("cairnwork.p2p_bindings", "binds_in_scope")
    if where == "param":
        src = f"def helper(x: ({name} := int)) -> None:\n    pass\n"
    else:
        src = f"def helper() -> ({name} := int):\n    pass\n"
    node = ast.parse(src).body[0]
    assert binds(node, name) is True, (
        f"{name} is bound by a walrus in a {where} annotation"
    )


# --- 26b2f4356b: an out-of-scope test path is refused by the receipt roots check ------------

OUT_OF_SCOPE_NAMES = (
    "pytest.ini",
    "tox.ini",
    "setup.cfg",
    "pyproject.toml",
    "setup.py",
    "sitecustomize.py",
    "usercustomize.py",
    "extra.pth",
)


@FAST
@given(
    name=st.sampled_from(OUT_OF_SCOPE_NAMES),
    sub=st.sampled_from(["tests/", "tests/unit/"]),
)
def test_added_out_of_scope_test_path_is_refused(name: str, sub: str) -> None:
    """A config file that is not a test file, added as a test path, must be refused as
    TEST_SOURCE_MISMATCH (#1079 item 5). The parent accepted it (roots_problem returned None)."""
    roots = _need("cairnwork_attest.receipt_scope", "roots_problem")
    binding = {"test_paths": [sub + name], "deleted_test_paths": []}
    result = roots(None, binding, False, Path("/nonexistent-repo"))
    assert result is not None, f"{sub + name} is out of scope and must be refused"
    assert result.code == "TEST_SOURCE_MISMATCH", result


# --- f70dd83203: a task may not take a p2p-<mode> verifier id -------------------------------


@FAST
@given(mode=st.sampled_from(["whole-suite", "module-dir"]))
def test_p2p_mode_verifier_ids_are_reserved(mode: str) -> None:
    """The id p2p.py gives its added verifier (p2p-<applied mode>) is reserved for every mode
    except off, so check_task refuses it before binding (#644). The parent did not reserve it."""
    reserved = _need("cairnwork.protection", "reserved")
    modes = _need("cairnwork.p2p_selection", "MODES")
    assert mode in modes  # the oracle's mode set is the documented one
    assert reserved(f"p2p-{mode}") is True


# --- e8695341d6: an empty verifier list is refused at intake --------------------------------


def _tiny_repo(root: Path) -> Path:
    repo = root / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "t@example.invalid")
    _git(repo, "config", "user.name", "t")
    (repo / "src").mkdir()
    (repo / "src" / "a.py").write_text("x = 1\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "base")
    return repo


@SLOW
@given(
    title=st.text(
        alphabet=st.characters(min_codepoint=97, max_codepoint=122),
        min_size=1,
        max_size=12,
    )
)
def test_task_without_verifiers_is_refused_before_binding(title: str) -> None:
    """A payload whose verifier list is empty must raise IntakeRefused (BAD_REQUEST), not
    become a task that Core later refuses after the worker ran (#639)."""
    task_from_payload = _need("cairnwork.intake_request", "task_from_payload")
    refused = _need("cairnwork.intake_request", "IntakeRefused")
    with tempfile.TemporaryDirectory() as tmp:
        repo = _tiny_repo(Path(tmp))
        base = _git(repo, "rev-parse", "HEAD")
        payload = {
            "idempotency_key": "k-" + title,
            "card_hash": "card-" + title,
            "title": title,
            "instructions": "fix it",
            "repo": str(repo),
            "base_commit": base,
            "allowed_files": ["src/a.py"],
            "verifiers": [],
        }
        with pytest.raises(refused, match="BAD_REQUEST.*at least one verifier"):
            task_from_payload(payload)


# --- dfa67a5bb6: log/show never run gpg (signature output would enter %B) ------------------


@SLOW
@given(
    message=st.text(
        alphabet=st.characters(min_codepoint=97, max_codepoint=122),
        min_size=1,
        max_size=10,
    )
)
def test_git_log_never_runs_gpg_for_signed_commit(message: str) -> None:
    """With log.showSignature=true and a gpgsig header, a log that reads %B must not run
    gpg.program (#1126). The marker file is created only if gpg was run."""
    run_git = _need("cairnwork.gitcmd", "run_git")
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        repo = root / "repo"
        repo.mkdir()
        _git(repo, "init", "-q")
        marker = root / "gpg-ran"
        gpg = root / "fake-gpg"
        gpg.write_text(f"#!/bin/sh\ntouch '{marker}'\nexit 1\n")
        gpg.chmod(gpg.stat().st_mode | stat.S_IXUSR)
        _git(repo, "config", "log.showSignature", "true")
        _git(repo, "config", "gpg.program", str(gpg))
        empty_tree = _git(repo, "hash-object", "-t", "tree", "-w", "--stdin", stdin=b"")
        body = (
            f"tree {empty_tree}\n"
            "author a <a@example.invalid> 0 +0000\n"
            "committer a <a@example.invalid> 0 +0000\n"
            "gpgsig -----BEGIN PGP SIGNATURE-----\n x\n -----END PGP SIGNATURE-----\n"
            f"\n{message}\n"
        ).encode()
        oid = _git(repo, "hash-object", "-t", "commit", "-w", "--stdin", stdin=body)
        _git(repo, "update-ref", "HEAD", oid)
        run_git(repo, "log", "-1", "--format=%B")
        assert not marker.exists(), "git log ran gpg.program for a signed commit"


# --- 4b0dc7e99b: conftest_names.bound follows for/with/unpack/match binding forms ------------


@FAST
@given(name=IDENT, form=st.sampled_from(["for", "with", "unpack", "match"]))
def test_bound_names_follow_loop_with_unpack_and_match(name: str, form: str) -> None:
    """A name a conftest binds by a for-target, a with-target, an unpacking target or a match
    capture is bound (#1010). The parent's bound() missed these forms."""
    bound = _need("cairnwork.conftest_names", "bound")
    src = {
        "for": f"for {name} in []:\n    pass\n",
        "with": f"with open('x') as {name}:\n    pass\n",
        "unpack": f"a, {name} = 1, 2\n",
        "match": f"match 1:\n    case {name}:\n        pass\n",
    }[form]
    assert name in bound(ast.parse(src)), f"{form}-bound {name} missed"


# --- 399d99821b: a sys.path-binding file refuses any non-docstring addition ------------------


@FAST
@given(var=IDENT, value=st.integers(0, 99))
def test_sys_path_binding_file_refuses_added_statement(var: str, value: int) -> None:
    """A file with ``from sys import path`` that also writes a file is judged as a whole: an
    added plain assignment is refused (#1577). The parent accepted it (returned False)."""
    shadow_added = _need("cairnwork.candidate_alias", "runtime_shadow_added")
    old = b"from sys import path\nopen('out.txt', 'w').write('a')\n"
    new = old + f"{var} = {value}\n".encode()
    assert shadow_added(old, new) is True, f"added {var} = {value} must be refused"


# --- ba08354174: a deleted test path follows the producer's scope rule (receiver refuses it) ---

DELETED_NOT_TEST = ("conftest.py", *OUT_OF_SCOPE_NAMES)


@FAST
@given(
    name=st.sampled_from(DELETED_NOT_TEST),
    sub=st.sampled_from(["tests/", "tests/unit/"]),
)
def test_deleted_out_of_scope_test_path_is_refused(name: str, sub: str) -> None:
    """A signed receipt that deletes a file the producer never treats as a test (a conftest or a
    pytest config) must be refused as TEST_SOURCE_MISMATCH (#926). The parent let it through."""
    roots = _need("cairnwork_attest.receipt_scope", "roots_problem")
    binding = {"test_paths": [], "deleted_test_paths": [sub + name]}
    policy = {"test_roots": ["tests"]}
    result = roots(policy, binding, False, Path("/nonexistent-repo"))
    assert result is not None and result.code == "TEST_SOURCE_MISMATCH", result
