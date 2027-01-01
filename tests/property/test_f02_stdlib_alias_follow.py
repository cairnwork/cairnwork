"""F02 (cbbf7e2308, #2049): a stdlib-named module reached through a symlink is judged as a shadow.

The base holds ``pkg/<stdlib name>.py`` as a link to ``impl.py`` (possibly through a chain of
links, possibly spelled in another case, as a case-insensitive host would resolve it). A
candidate that edits only ``impl.py`` changes what ``import <stdlib name>`` loads, so the sys.path
gate must refuse it where ``pkg`` can be an import root; an edit of an unrelated file must not.
"""

import os
import subprocess
import tempfile
from pathlib import Path
from typing import Any

import pytest
from hypothesis import assume, given, settings
from hypothesis import strategies as st

PROP_SETTINGS = settings(max_examples=10, deadline=None)
_STDLIB = ["json", "colorsys", "string", "random", "glob", "types"]
_NAME = st.text(alphabet="abcdefghijklmnopqrstuvwxyz", min_size=1, max_size=8)
_ROOT: dict[str, Any] = {}
_IDENT = ("-c", "user.name=p", "-c", "user.email=p@x.invalid")


def _need(module: str, attr: str) -> Any:
    """Return ``module.attr``; only PROP_PARENT_MODE=1 turns an absent target into a skip."""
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
    env = dict(os.environ, GIT_INDEX_FILE=index) if index else None
    done = subprocess.run(
        ["git", *args], cwd=repo, input=stdin, capture_output=True, check=True, env=env
    )
    return done.stdout.decode().strip()


def _repo() -> Path:
    if "repo" not in _ROOT:
        _ROOT["tmp"] = tempfile.TemporaryDirectory(prefix="f02-alias-")
        repo = Path(_ROOT["tmp"].name)
        _git(repo, "init", "-q")
        empty = _git(repo, "hash-object", "-w", "-t", "tree", "--stdin", stdin=b"")
        _ROOT["empty"] = _git(repo, *_IDENT, "commit-tree", empty, "-m", "0")
        _ROOT["repo"] = repo
    return _ROOT["repo"]


def _commit(repo: Path, parent: str, files: dict[str, str], links: dict[str, str]) -> str:
    index = str(repo / ".git" / "f02-alias-index")
    _git(repo, "read-tree", parent, index=index)
    lines = ""
    for mode, group in (("100644", files), ("120000", links)):
        for path, body in group.items():
            oid = _git(repo, "hash-object", "-w", "--stdin", stdin=body.encode())
            lines += f"{mode} {oid}\t{path}\n"
    _git(repo, "update-index", "--add", "--index-info", stdin=lines.encode(), index=index)
    tree = _git(repo, "write-tree", index=index)
    return _git(repo, *_IDENT, "commit-tree", tree, "-p", parent, "-m", "c")


def _gate(links: dict[str, str], edited: str) -> str:
    refuse = _need("cairnwork.candidate_sys_path", "refuse_new_sys_path_mutation")
    rejected = _need("cairnwork.workspace", "CandidateRejected")
    repo = _repo()
    files = {"tests/test_a.py": "def test_a():\n    pass\n", "pkg/impl.py": "X = 1\n",
             "pkg/other.py": "Y = 1\n"}  # fmt: skip
    base = _commit(repo, _ROOT["empty"], files, links)
    cand = _commit(repo, base, {edited: "X = 2\n"}, {})
    try:
        refuse(repo, base, cand, [edited])
    except rejected as exc:
        return str(exc)
    return ""


def _chain(name: str, hops: list[str], spell: str) -> dict[str, str]:
    """``pkg/<name>.py`` -> hops[0] -> ... -> ``impl.py``, the first target spelled by ``spell``."""
    links, target = {}, "impl.py"
    for hop in reversed(hops):
        links[f"pkg/{hop}.py"] = target
        target = f"{hop}.py"
    links[f"pkg/{name}.py"] = target
    first = links[f"pkg/{name}.py"]
    links[f"pkg/{name}.py"] = first.upper() if spell == "upper" else first
    if spell == "upper":
        links[f"pkg/{name}.py"] = first[:-3].upper() + ".py"
    return links


@PROP_SETTINGS
@given(
    st.sampled_from(_STDLIB),
    st.lists(_NAME, max_size=2, unique=True),
    st.sampled_from(["exact", "upper"]),
)
def test_an_edit_of_the_file_a_stdlib_named_link_reaches_is_refused(name, hops, spell):
    """The link is followed as a host would (also by case) to the edited ``impl.py``."""
    assume(not {"impl", "other", name} & set(hops))
    links = _chain(name, hops, spell)
    assert "CANDIDATE_SYS_PATH_MUTATION" in _gate(links, "pkg/impl.py"), links


@PROP_SETTINGS
@given(st.sampled_from(_STDLIB), st.sampled_from(["exact", "upper"]))
def test_an_edit_of_an_unrelated_file_beside_a_stdlib_named_link_is_accepted(name, spell):
    """Only a link that reaches the changed file makes its edit a shadow."""
    links = _chain(name, [], spell)
    assert _gate(links, "pkg/other.py") == "", links
