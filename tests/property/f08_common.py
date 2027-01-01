"""Shared helpers for the F08 stdlib-name gate properties (not a test module).

Builds throwaway git repositories (commit-tree, no work tree) and loads gate entries that exist in
every parent revision. ``need`` skips an absent target only when PROP_PARENT_MODE=1 (the gate
replaying an old parent commit); otherwise an absent target fails.
"""

from __future__ import annotations

import importlib
import os
import subprocess
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

_STATE: dict[str, Any] = {}


def need(module: str, attr: str | None = None) -> Any:
    absent = f"{module}{'.' + attr if attr else ''} not present in this revision"
    try:
        loaded = importlib.import_module(module)
    except ModuleNotFoundError as exc:
        if not exc.name or not (module == exc.name or module.startswith(exc.name + ".")):
            raise
    else:
        if attr is None:
            return loaded
        if hasattr(loaded, attr):
            return getattr(loaded, attr)
    if os.environ.get("PROP_PARENT_MODE") == "1":
        pytest.skip(absent)
    pytest.fail(absent)


def git(repo: Path, *args: str, stdin: bytes | None = None, index: str | None = None) -> str:
    env = {**os.environ, **({"GIT_INDEX_FILE": index} if index else {})}
    cmd = ["git", "-c", "core.precomposeunicode=false", *args]
    done = subprocess.run(cmd, cwd=repo, input=stdin, capture_output=True, check=True, env=env)
    return done.stdout.decode().strip()


def repo_with_empty_root() -> tuple[Path, str]:
    """One scratch repository for the module; examples only add unreferenced commits."""
    if "repo" not in _STATE:
        tmp = tempfile.TemporaryDirectory(prefix="f08c-")
        _STATE["tmp"] = tmp
        repo = Path(tmp.name)
        git(repo, "init", "-q")
        empty = git(repo, "hash-object", "-w", "-t", "tree", "--stdin", stdin=b"")
        ident = ("-c", "user.name=p", "-c", "user.email=p@x.invalid")
        _STATE["empty"] = git(repo, *ident, "commit-tree", empty, "-m", "0")
        _STATE["repo"] = repo
    return _STATE["repo"], _STATE["empty"]


def commit(repo: Path, parent: str, files: Mapping[str, str | None]) -> str:
    """A commit on ``parent`` with ``files`` written (a ``None`` body deletes the path)."""
    index = str(repo / ".git" / "f08c-index")
    git(repo, "read-tree", parent, index=index)
    lines = ""
    for path, body in files.items():
        if body is None:
            lines += f"0 {'0' * 40}\t{path}\n"
            continue
        oid = git(repo, "hash-object", "-w", "--stdin", stdin=body.encode())
        lines += f"100644 {oid}\t{path}\n"
    git(repo, "update-index", "--add", "--index-info", stdin=lines.encode(), index=index)
    tree = git(repo, "write-tree", index=index)
    ident = ("-c", "user.name=p", "-c", "user.email=p@x.invalid")
    return git(repo, *ident, "commit-tree", tree, "-p", parent, "-m", "c")


def base_and_candidate(
    base_files: Mapping[str, str | None], cand_files: Mapping[str, str | None]
) -> tuple[Path, str, str]:
    repo, empty = repo_with_empty_root()
    base = commit(repo, empty, base_files)
    return repo, base, commit(repo, base, cand_files)


def sys_path_verdict(
    base_files: Mapping[str, str | None],
    cand_files: Mapping[str, str | None],
    allowed: list[str] | None = None,
    test_files: Mapping[str, str | None] | None = None,
) -> str:
    """``candidate_sys_path.refuse_new_sys_path_mutation`` outcome: '' accepted, else the reason."""
    refuse = need("cairnwork.candidate_sys_path", "refuse_new_sys_path_mutation")
    rejected = need("cairnwork.workspace", "CandidateRejected")
    repo, base, cand = base_and_candidate(base_files, cand_files)
    test_commit = commit(repo, cand, test_files) if test_files is not None else None
    try:
        refuse(repo, base, cand, allowed if allowed is not None else list(cand_files), test_commit)
    except rejected as exc:
        return str(exc)
    return ""
