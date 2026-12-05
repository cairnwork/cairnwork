"""#2113 redesign, static half: ``super()`` dunders by allowlist, gitlink prefixes, masked tests.

The runtime half is test_doctest_lock_2113.py. Here: every dunder not on the ordinary-method list
is refused on ``super()`` (the Gemini review found ``__import__``, ``__subclasses__``,
``__builtins__``, ``__delattr__``, ``__code__``, ``__closure__``, ``__loader__`` and ``__spec__``
missing from the old denylist); a symlink whose path runs through a gitlink is refused under any
name; and the cases the earlier tests masked are tested alone.
"""

import ast
import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_candidate_doctest_attacks_2094_round1 import LINK_COLLECTED  # noqa: E402
from test_candidate_doctest_redesign_2044 import ADD, PKG  # noqa: E402
from test_candidate_stdlib_root_1829 import _git, _write  # noqa: E402

from cairnwork.candidate_doctest_names import tree_unsafe  # noqa: E402
from cairnwork.candidate_doctest_signal import refuse_doctest_launched_members  # noqa: E402
from cairnwork.candidate_doctest_text import link_files, tree_entries  # noqa: E402
from cairnwork.changeset import read_change_set  # noqa: E402
from cairnwork.workspace import CandidateRejected  # noqa: E402


def _on_super(name):
    return f"class A:\n    def f(self):\n        return super().{name}\n"


MISSING = (
    "__import__ __subclasses__ __builtins__ __delattr__ __code__ __closure__ __loader__ __spec__"
)


@pytest.mark.parametrize("name", MISSING.split())
def test_a_dunder_off_the_allowlist_is_refused_on_super(name):
    assert tree_unsafe(ast.parse(_on_super(name)))


@pytest.mark.parametrize(
    "name", "__init__ __new__ __init_subclass__ __repr__ __eq__ __hash__".split()
)
def test_an_ordinary_dunder_method_stays_allowed_on_super(name):
    assert not tree_unsafe(ast.parse(_on_super(name)))


@pytest.mark.parametrize(
    "name", "__getattribute__ __getattr__ __dict__ __globals__ __setattr__".split()
)
def test_the_old_denylist_names_stay_refused(name):
    assert tree_unsafe(ast.parse(_on_super(name)))


FULL = "\uff50\uff59\uff54\uff45\uff53\uff54_plugins"  # fullwidth "pytest_plugins"

# Each shape alone: the earlier "shadow-super" case was refused for two reasons at once.
ALONE = {
    "rebound-def-only": "def super(*a):\n    return object\n\n\nsuper().__init__\n",
    "rebound-import-only": "from builtins import object as super\n\nsuper().__init__\n",
    "getattr-on-real-super": _on_super("__getattr__"),
    "super-keyword": "class A:\n    def f(self):\n        return super(x=1).__init__\n",
    "key-fullwidth-nfkc": f"d = {{}}\nd['{FULL}'] = 1\n",
    "key-fullwidth-setattr": (f"import sys\nsetattr(sys.modules[__name__], '{FULL}', [])\n"),
}


@pytest.mark.parametrize("src", list(ALONE.values()), ids=list(ALONE))
def test_each_shape_alone_is_refused(src):
    assert tree_unsafe(ast.parse(src))


def _tree(repo, tmp_path, files, links, gitlinks):
    index = tmp_path / "index"
    env = {**os.environ, "GIT_INDEX_FILE": str(index)}
    rows = []
    for path, body in files.items():
        oid = subprocess.run(
            ["git", "-C", str(repo), "hash-object", "-w", "--stdin"],
            input=body, check=True, capture_output=True,
        ).stdout.decode().strip()  # fmt: skip
        rows.append(("100644", oid, path))
    for path, body in links.items():
        oid = subprocess.run(
            ["git", "-C", str(repo), "hash-object", "-w", "--stdin"],
            input=body, check=True, capture_output=True,
        ).stdout.decode().strip()  # fmt: skip
        rows.append(("120000", oid, path))
    rows += [("160000", "1" * 40, path) for path in gitlinks]
    info = "".join(f"{mode} {oid}\t{path}\n" for mode, oid, path in rows).encode()
    subprocess.run(
        ["git", "-C", str(repo), "update-index", "--add", "--index-info"],
        input=info, check=True, capture_output=True, env=env,
    )  # fmt: skip
    return (
        subprocess.run(
            ["git", "-C", str(repo), "write-tree"], check=True, capture_output=True, env=env
        )
        .stdout.decode()
        .strip()
    )


@pytest.fixture
def repo(tmp_path):
    path = tmp_path / "gitrepo"
    path.mkdir()
    _git(path, "init", "-q")
    return path


PREFIX_LINKS = [
    ("sub-link", b"sub/dir"),
    ("sub-link.txt", b"sub/dir"),
    ("sub-deep", b"sub/dir/test_evil.txt"),
    ("d/sub-link", b"../sub/x"),
    ("d/sub-link.txt", b"../sub/x/test_evil.txt"),
]


@pytest.mark.parametrize(("name", "target"), PREFIX_LINKS)
def test_a_link_through_a_gitlink_prefix_is_refused_for_any_name(repo, tmp_path, name, target):
    commit = _tree(repo, tmp_path, {"d/g.txt": b"x\n"}, {name: target}, ["sub"])
    with pytest.raises(ValueError):
        link_files(repo, tree_entries(repo, commit), set(), {})


def test_a_link_into_an_ordinary_directory_is_not_refused(repo, tmp_path):
    commit = _tree(repo, tmp_path, {"d/g.txt": b"x\n"}, {"ok-link": b"d/g.txt"}, ["sub"])
    assert link_files(repo, tree_entries(repo, commit), set(), {})["ok-link"] == b"x\n"


def _doctest_gate(tmp_path, links):
    """Only the doctest gate (no other path gate): ``links`` already exist in the base."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _write(repo, PKG)
    for name, target in links.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).symlink_to(target)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "base", "--allow-empty")
    first = _git(repo, "rev-parse", "HEAD")
    _write(repo, ADD)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "candidate")
    last = _git(repo, "rev-parse", "HEAD")
    entries = read_change_set(repo, first, last).entries
    try:
        refuse_doctest_launched_members(repo, last, entries, set(ADD))
    except CandidateRejected as exc:
        return str(exc)
    return ""


@pytest.mark.parametrize(("base", "links"), LINK_COLLECTED)
def test_collected_link_refusal_comes_from_the_doctest_gate(tmp_path, base, links):
    """With the links in the base, ``candidate_stdlib_alias`` has nothing to report for them: a
    refusal here is the doctest gate's own (the 2094 round-1 version asserted it through the
    whole path gate, where the alias gate refused a candidate-added link first)."""
    assert "adds a file named like a standard-library module" in _doctest_gate(tmp_path, links)


def test_the_doctest_gate_alone_passes_without_links(tmp_path):
    assert _doctest_gate(tmp_path, {}) == ""
