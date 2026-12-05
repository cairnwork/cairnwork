"""#2113: every symlink main's resolver reports, the doctest gate refuses, whatever the link name.

Differential: a grid of target shapes (chains of 1-3 hops, suffixed and suffix-less names, at the
root and in a subdirectory) is resolved by main's ``candidate_stdlib_alias._Tree.reach`` under both
host semantics; when either reports the link (``bad``), ``link_files`` must raise ``ValueError`` for a suffixed
(collectable) name and record a suffix-less one as unresolved (layer1 decision on #2113).
The oracle is main's own class (no copy).
"""

import os
import subprocess

import pytest

from cairnwork.candidate_doctest_text import link_files, tree_entries
from cairnwork.candidate_stdlib_alias import _Tree

SHAPES = {
    "empty": b"",
    "dot": b".",
    "dotdot": b"..",
    "missing": b"a",
    "a-up": b"a/../",
    "blank": b"   ",
    "nul": b"f.txt\0",
    "ff": b"\xff",
    "abs": b"/x",
    "twin": b"T",
}
NUL_OR_FF = ("nul", "ff")
BASE = {"f.txt": b">>> 1\n1\n", "t": b"x\n", "T": b"y\n", "d/g.txt": b"x\n", "d/t": b"x\n", "d/T": b"y\n"}


def _git(repo, *args, data=None):
    return subprocess.run(
        ["git", "-C", str(repo), *args], input=data, check=True, capture_output=True
    ).stdout.decode().strip()


@pytest.fixture(scope="module")
def repo(tmp_path_factory):
    path = tmp_path_factory.mktemp("parity")
    _git(path, "init", "-q")
    return path


def _tree(repo, files, links, index):
    env_index = {"GIT_INDEX_FILE": str(index)}
    cmds = []
    for path, body in files.items():
        cmds.append(("100644", _git(repo, "hash-object", "-w", "--stdin", data=body), path))
    for path, body in links.items():
        cmds.append(("120000", _git(repo, "hash-object", "-w", "--stdin", data=body), path))
    info = "".join(f"{mode} {oid}\t{path}\n" for mode, oid, path in cmds).encode()
    env = {**os.environ, **env_index}
    subprocess.run(
        ["git", "-C", str(repo), "update-index", "--add", "--index-info"],
        input=info, check=True, capture_output=True, env=env,
    )
    return subprocess.run(
        ["git", "-C", str(repo), "write-tree"], check=True, capture_output=True, env=env
    ).stdout.decode().strip()


CASES = [
    pytest.param(shape, hops, name, where, id=f"{shape}-{hops}hop-{name}-{where or 'root'}")
    for shape in SHAPES
    for hops in (1, 2, 3)
    for name in ("L", "L.txt")
    for where in ("", "d")
]


def _reported(entries, targets, where, name):
    oid_targets = {oid: targets[path] for path, (mode, oid) in entries.items() if mode == "120000"}
    return any(
        _Tree(entries, oid_targets, folding).reach(where, name)[0][0] == "bad"
        for folding in (True, False)
    )


@pytest.mark.parametrize(("shape", "hops", "name", "where"), CASES)
def test_main_reported_link_is_refused(repo, tmp_path, shape, hops, name, where):
    prefix = f"{where}/" if where else ""
    chain = [f"{prefix}{name}"] + [f"{prefix}h{i}" for i in range(1, hops)]
    links = {path: nxt.rsplit("/", 1)[-1].encode() for path, nxt in zip(chain, chain[1:])}
    links[chain[-1]] = SHAPES[shape]
    commit = _tree(repo, BASE, links, tmp_path / "index")
    entries = tree_entries(repo, commit)
    if not _reported(entries, links, where, name):
        pytest.skip("main does not report this shape")
    unresolved: set[str] = set()
    if "." in name:  # a name doctest collection may pick: refused
        with pytest.raises(ValueError):
            link_files(repo, entries, unresolved, {})
        return
    # suffix-less: never collected; recorded so a config naming it as a module still refuses
    link_files(repo, entries, unresolved, {})  # must not raise: an unrelated link never refuses
    assert f"{prefix}{name}" in unresolved


def test_grid_reports_nul_and_ff_for_every_name(repo, tmp_path):
    """The oracle itself reports the not-text shapes, so the grid cannot skip them silently."""
    for shape in NUL_OR_FF:
        links = {"L": SHAPES[shape]}
        entries = tree_entries(repo, _tree(repo, BASE, links, tmp_path / f"i{shape}"))
        assert _reported(entries, links, "", "L")


@pytest.mark.parametrize("name", ["sub-link", "sub-link.txt"])
def test_link_to_gitlink_is_refused_for_any_name(repo, tmp_path, name):
    """The module docstring promises a gitlink end fails closed; a suffix-less name included."""
    commit = _tree(repo, BASE, {name: b"sub"}, tmp_path / "index")
    env = {**os.environ, "GIT_INDEX_FILE": str(tmp_path / "index")}
    gitlink = f"160000 {'1' * 40}\tsub\n".encode()
    subprocess.run(
        ["git", "-C", str(repo), "update-index", "--add", "--index-info"],
        input=gitlink, check=True, capture_output=True, env=env,
    )
    commit = subprocess.run(
        ["git", "-C", str(repo), "write-tree"], check=True, capture_output=True, env=env
    ).stdout.decode().strip()
    with pytest.raises(ValueError):
        link_files(repo, tree_entries(repo, commit), set(), {})
