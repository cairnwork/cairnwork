"""#2113: every symlink main's resolver reports, the doctest gate refuses, whatever the link name.

Differential: a grid of target shapes (chains of 1-3 hops, suffixed and suffix-less names, at the
root and in a subdirectory) is resolved by main's ``candidate_stdlib_alias._Tree.reach`` under both
host semantics; when either reports the link (``bad``), ``link_files`` must raise ``ValueError``.
The oracle is main's own class when this tree has it, otherwise a verbatim copy pinned to main at
865e295b (the PR branch predates that module).
"""

import os
import subprocess
import unicodedata

import pytest

from cairnwork.candidate_doctest_text import link_files, tree_entries

try:
    from cairnwork.candidate_stdlib_alias import _Tree
except ImportError:  # verbatim copy of main 865e295b src/cairnwork/candidate_stdlib_alias.py
    _NONE = ("none", "")
    _OUTSIDE = "outside the repository"

    class _Unresolved(Exception):
        pass

    def _fold(name):
        return unicodedata.normalize("NFC", name).casefold()

    class _Tree:
        def __init__(self, entries, targets, folding=True):
            self.folding = folding
            self.files, self.links, self.kids = {}, {}, {"": set()}
            for path, (mode, oid) in entries.items():
                parts = path.split("/")
                for depth in range(len(parts)):
                    self.kids.setdefault("/".join(parts[:depth]), set()).add(parts[depth])
                if mode == "120000":
                    self.links[path] = targets[oid]
                elif mode in ("100644", "100755"):
                    self.files[path] = oid
                else:
                    self.kids.setdefault(path, set())
            self.folds = {}
            for directory, kids in self.kids.items():
                for kid in sorted(kids):
                    self.folds.setdefault(directory, {}).setdefault(_fold(kid), []).append(kid)

        def reach(self, start, name):
            try:
                return self._follow(start.split("/") if start else [], [name])
            except _Unresolved as exc:
                return ("bad", exc.args), True

        def _follow(self, out, pending):
            hops, seen = 0, set()
            while pending:
                seg = pending.pop()
                if seg in ("", "."):
                    continue
                if seg == "..":
                    if not out:
                        raise _Unresolved("", _OUTSIDE, b"", tuple(pending))
                    out.pop()
                    continue
                parent = "/".join(out)
                out.append(seg)
                path = "/".join(out)
                if hops and self.folding:
                    same = self.folds.get(parent, {}).get(_fold(seg), [])
                    if len(same) > 1:
                        raise _Unresolved(path, "names differ only by case", b"", tuple(pending))
                    if same and same[0] != seg:
                        out[-1] = same[0]
                        path = "/".join(out)
                if path in self.files:
                    return (_NONE if pending else ("file", self.files[path])), hops > 0
                if path in self.kids:
                    continue
                if path not in self.links:
                    return _NONE, hops > 0
                hops += 1
                mark = (path, tuple(pending))
                if mark in seen:
                    return _NONE, True
                seen.add(mark)
                target = self.links[path]
                out.pop()
                if target.startswith(b"/"):
                    raise _Unresolved(path, _OUTSIDE, target, tuple(pending))
                try:
                    if not target or b"\0" in target:
                        raise ValueError
                    pending.extend(reversed(target.decode("utf-8").split("/")))
                except ValueError:
                    raise _Unresolved(path, "not text", target, tuple(pending)) from None
                if hops > 40:
                    return _NONE, True
            return ("dir", "/".join(out)), hops > 0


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
    with pytest.raises(ValueError):
        link_files(repo, entries, set(), {})


def test_grid_reports_nul_and_ff_for_every_name(repo, tmp_path):
    """The oracle itself reports the not-text shapes, so the grid cannot skip them silently."""
    for shape in NUL_OR_FF:
        links = {"L": SHAPES[shape]}
        entries = tree_entries(repo, _tree(repo, BASE, links, tmp_path / f"i{shape}"))
        assert _reported(entries, links, "", "L")
