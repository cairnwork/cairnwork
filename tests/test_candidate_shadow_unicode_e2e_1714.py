"""#1714 end to end: NFC/NFD module names through ``find_shadow_file`` and the sys.path gate.

Trees are written with git plumbing and ``core.precomposeunicode=false`` so NFD path bytes
survive, as on Linux CI. The widened keys may only refuse more; the exemption stays exact.
"""

import os
import subprocess

import pytest
from conftest import git

from cairnwork import candidate_shadow, candidate_sys_path
from cairnwork.workspace import CandidateRejected

NFC, NFD = "café", "café"
REDIRECT = "import sys\nsys.path.insert(0, 'deep')\n"


def _git(repo, *args, stdin=None, env=None):
    cmd = ["git", "-c", "core.precomposeunicode=false", *args]
    done = subprocess.run(cmd, cwd=repo, input=stdin, capture_output=True, check=True, env=env)
    return done.stdout.decode().strip()


def _commit(repo, parent, files):
    env = {**os.environ, "GIT_INDEX_FILE": str(repo / ".git" / "nfd-index")}
    _git(repo, "read-tree", parent, env=env)
    lines = ""
    for path, body in files.items():
        oid = _git(repo, "hash-object", "-w", "--stdin", stdin=body.encode())
        lines += f"100644 {oid}\t{path}\n"
    _git(repo, "update-index", "--index-info", stdin=lines.encode(), env=env)
    return _git(repo, "commit-tree", _git(repo, "write-tree", env=env), "-p", parent, "-m", "c")


def _shadow(repo, base_files, cand_files, changed):
    base = _commit(repo, git(repo, "rev-parse", "HEAD"), base_files)
    cand = _commit(repo, base, cand_files)
    return candidate_shadow.find_shadow_file(repo, cand, None, changed, base)


def _dyn(name):
    return f"import importlib\nimportlib.import_module({name!r})\n"


# (base files, candidate files, changed) -> the path find_shadow_file must name (refusals)
MUST_BLOCK = {
    "added NFC module, hidden test imports the NFD string": (
        {"tests/test_t.py": _dyn(NFD)},
        {f"deep/{NFC}.py": "X = 0\n"},
        {f"deep/{NFC}.py": "ADD"},
    ),
    "same name spelled NFC and NFD in two directories counts as a duplicate": (
        {
            f"a/{NFC}.py": "X = 1\n",
            "a/app.py": f"import {NFC}\n",
            f"b/{NFD}.py": "X = 1\n",
            "tests/test_t.py": f"import {NFC}\n",
        },
        {f"a/{NFC}.py": "X = 2\n"},
        {f"a/{NFC}.py": "MODIFY"},
    ),
    "package member also imported elsewhere under the NFD string": (
        {
            "a/__init__.py": "",
            f"a/{NFC}.py": "X = 1\n",
            "b/x.py": _dyn(NFD),
        },
        {f"a/{NFC}.py": "X = 2\n"},
        {f"a/{NFC}.py": "MODIFY"},
    ),
    "NFD package member also imported elsewhere under the NFC name": (
        {
            "a/__init__.py": "",
            f"a/{NFD}.py": "X = 1\n",
            "b/x.py": f"import {NFC}\n",
        },
        {f"a/{NFD}.py": "X = 2\n"},
        {f"a/{NFD}.py": "MODIFY"},
    ),
    "NFC importer next to it does not exempt a modified NFD module": (
        {
            f"deep/{NFD}.py": "X = 1\n",
            "deep/app.py": f"import {NFC}\n",
            "tests/test_t.py": _dyn(NFD),
        },
        {f"deep/{NFD}.py": "X = 2\n"},
        {f"deep/{NFD}.py": "MODIFY"},
    ),
}


def _member_edit(name, importer):
    """A package member edit that stays exempt unless another name is wrongly folded onto it."""
    path = f"pkg/{name}.py"
    base = {"pkg/__init__.py": "", path: "X = 1\n", "b/x.py": importer}
    return base, {path: "X = 2\n"}, {path: "MODIFY"}


MUST_PASS = {
    "cafe is not café": _member_edit("cafe", f"import {NFC}\n"),
    "fullwidth Ａ is not A": _member_edit("\uff21", "import A\n"),
    "circled one is not 1": _member_edit("\u2460", _dyn("1")),
    "package member edit under an __init__.py package": (
        {
            "pkg/__init__.py": "",
            f"pkg/{NFC}.py": "X = 1\n",
            "tests/test_t.py": f"from pkg import {NFC}\n",
        },
        {f"pkg/{NFC}.py": "X = 2\n"},
        {f"pkg/{NFC}.py": "MODIFY"},
    ),
    "same-directory importer with the identical spelling": (
        {
            f"deep/{NFD}.py": "X = 1\n",
            "deep/app.py": _dyn(NFD),
            "tests/test_t.py": _dyn(NFD),
        },
        {f"deep/{NFD}.py": "X = 2\n"},
        {f"deep/{NFD}.py": "MODIFY"},
    ),
}


@pytest.mark.parametrize("case", MUST_BLOCK)
def test_nfc_nfd_candidates_are_shadows(repo, case):
    base_files, cand_files, changed = MUST_BLOCK[case]
    assert _shadow(repo, base_files, cand_files, changed) == next(iter(changed))


@pytest.mark.parametrize("case", MUST_PASS)
def test_honest_candidates_are_not_shadows(repo, case):
    base_files, cand_files, changed = MUST_PASS[case]
    assert _shadow(repo, base_files, cand_files, changed) is None


def test_modified_nfd_module_with_nfc_importer_is_refused_by_the_gate(repo):
    """Same bad candidate main refuses (CANDIDATE_SYS_PATH_MUTATION) must not pass this PR."""
    base_files = {
        f"deep/{NFD}.py": "X = 1\n",
        "deep/app.py": f"import {NFC}\n",
        "tests/test_t.py": _dyn(NFD),
    }
    base = _commit(repo, git(repo, "rev-parse", "HEAD"), base_files)
    cand = _commit(repo, base, {f"deep/{NFD}.py": "X = 2\n", "conftest.py": REDIRECT})
    allowed = tuple(p for p in _git(repo, "diff", "--name-only", "-z", base, cand).split("\0") if p)
    with pytest.raises(CandidateRejected) as refused:
        candidate_sys_path.refuse_new_sys_path_mutation(repo, base, cand, allowed)
    assert refused.value.code == "CANDIDATE_SYS_PATH_MUTATION"
