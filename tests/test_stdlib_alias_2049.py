"""#2049: a stdlib-named module that a symlink makes the candidate's change reach.

Must-block under a launcher (doctest, a subprocess with a variable command, or a loose tree);
without a launcher the verdict equals main, except the ROOTED shapes, judged in their directory
like a direct add (test_stdlib_alias_2049_root.py). The passing shapes are in
test_stdlib_alias_2049_pass.py."""

import os
import subprocess
from pathlib import Path

import pytest

from cairnwork.candidate_sys_path import refuse_new_sys_path_mutation
from cairnwork.workspace import CandidateRejected
from tests.test_candidate_stdlib_root_1829 import ENV

BLOCK = "CANDIDATE_SYS_PATH_MUTATION"
L = {"pytest.ini": "[pytest]\naddopts = --doctest-modules\n"}
SP = {"run.py": "import subprocess\n\n\ndef go(cmd):\n    subprocess.run(cmd)\n"}
LOOSE = {"conftest.py": "import sys\n\nsys.path.insert(0, 'x')\n"}
LAUNCHERS = [
    pytest.param(L, id="doctest"),
    pytest.param(SP, id="subprocess"),
    pytest.param(LOOSE, id="loose"),
]
INIT = {"pkg/__init__.py": ""}
ONE, TWO = "VALUE = 1\n", "VALUE = 2\n"


class Link(str):
    """A symlink whose target is this string."""


class RawLink(bytes):
    """A symlink whose target bytes are not UTF-8, so git's link table cannot be read as text."""


def _git(repo: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
        env=ENV,
    )
    return done.stdout.strip()


def _write(repo: Path, files: dict) -> None:
    for name, content in files.items():
        target = repo / name
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.is_dir() and not target.is_symlink() and not any(target.iterdir()):
            target.rmdir()  # a directory emptied by a delete in this change, now replaced
        if target.is_symlink() or target.exists():
            target.unlink()
        if content is None:
            continue
        if isinstance(content, RawLink):
            os.symlink(bytes(content), target)
        elif isinstance(content, Link):
            target.symlink_to(str(content))
        else:
            target.write_text(content)


def _gate(tmp_path: Path, base_files: dict, cand_files: dict, allowed: list[str]) -> str:
    """Commit base, then the candidate change; return the gate's reason or ''."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _write(repo, base_files)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "base", "--allow-empty")
    base = _git(repo, "rev-parse", "HEAD")
    _write(repo, cand_files)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "candidate", "--allow-empty")
    cand = _git(repo, "rev-parse", "HEAD")
    try:
        refuse_new_sys_path_mutation(repo, base, cand, allowed)
    except CandidateRejected as exc:
        return str(exc)
    return ""


def _case(base: dict, change: dict, case_id: str):
    """(base files, candidate change, allowed): every changed path is allowed."""
    return pytest.param((base, change, list(change)), id=case_id)


SHAPES = [
    _case(
        {**INIT, "pkg/impl.py": ONE, "pkg/json.py": Link("impl.py")},
        {"pkg/impl.py": TWO},
        "file-link",
    ),
    _case(
        {**INIT, "pkg/real/__init__.py": ONE, "pkg/json": Link("real")},
        {"pkg/real/__init__.py": TWO},
        "dir-link",
    ),
    _case(
        {**INIT, "pkg/json.py": Link("a.py"), "pkg/a.py": Link("b.py"), "pkg/b.py": ONE},
        {"pkg/b.py": TWO},
        "chain",
    ),
    _case(
        {**INIT, "pkg/json.py": Link("a.py"), "pkg/a.py": Link("b.py")}
        | {"pkg/b.py": ONE, "pkg/c.py": TWO},
        {"pkg/a.py": Link("c.py")},
        "chain-retarget-middle",
    ),
    _case(
        {**INIT, "pkg/self": Link("."), "pkg/json.py": Link("self/self/impl.py")}
        | {"pkg/impl.py": ONE},
        {"pkg/impl.py": TWO},
        "root-dot-link",
    ),
    _case(
        {"pkg/sub/__init__.py": "", "pkg/sub/json.py": Link("../impl.py"), "pkg/impl.py": ONE}
        | INIT,
        {"pkg/impl.py": TWO},
        "dotdot-target",
    ),
    _case(
        {**INIT, "pkg/json.py": Link("lib/impl.py"), "pkg/lib/impl.py": ONE}
        | {"pkg/r2/impl.py": TWO},
        {"pkg/lib/impl.py": None, "pkg/lib": Link("r2")},
        "W1-file-link-through-dir",
    ),
    _case(
        {**INIT, "pkg/json.py": Link("x.py"), "pkg/x.py": Link("lib/impl.py")}
        | {"pkg/lib/impl.py": ONE, "pkg/r2/impl.py": TWO},
        {"pkg/lib/impl.py": None, "pkg/lib": Link("r2")},
        "W2-chain",
    ),
    _case(
        {**INIT, "pkg/json": Link("lib"), "pkg/lib/__init__.py": ONE} | {"pkg/r2/__init__.py": TWO},
        {"pkg/lib/__init__.py": None, "pkg/lib": Link("r2")},
        "W3-dir-link-through-dir",
    ),
    _case(
        {**INIT, "pkg/app/__init__.py": "", "pkg/app/json.py": ONE}
        | {"pkg/v2/__init__.py": "", "pkg/v2/json.py": TWO},
        {"pkg/app/__init__.py": None, "pkg/app/json.py": None, "pkg/app": Link("v2")},
        "W4-stdlib-named-file-below",
    ),
    _case(
        {"__init__.py": "", "app": Link("v1"), "v1/__init__.py": "", "v1/json.py": ONE}
        | {"v2/__init__.py": "", "v2/json.py": TWO},
        {"app": Link("v2")},
        "X1-retarget-dir-link-holding-json",
    ),
    _case(
        {**INIT, "pkg/app": Link("v1"), "pkg/v1/json.py": ONE, "pkg/v2/json.py": TWO},
        {"pkg/app": Link("v2")},
        "X1b-same-inside-pkg",
    ),
    _case({**INIT, "pkg/v2/json.py": TWO}, {"pkg/app": Link("v2")}, "X2-add-dir-link"),
    _case(
        {**INIT, "pkg/email": Link("lib"), "pkg/lib/__init__.py": ""}
        | {"pkg/lib/mime/__init__.py": ONE, "pkg/r2/__init__.py": TWO},
        {"pkg/lib/mime/__init__.py": None, "pkg/lib/mime": Link("../r2")},
        "X4-swap-below-stdlib-alias",
    ),
    _case(
        {**INIT, "pkg/email": Link("lib"), "pkg/lib/__init__.py": ""}
        | {"pkg/lib/mime": Link("../r1"), "pkg/r1/__init__.py": ONE, "pkg/r2/__init__.py": TWO},
        {"pkg/lib/mime": Link("../r2")},
        "X5-retarget-below-stdlib-alias",
    ),
    _case(
        {**INIT, "pkg/email/__init__.py": "", "pkg/r2/__init__.py": TWO},
        {"pkg/email/mime": Link("../r2")},
        "X6-link-added-in-stdlib-package",
    ),
    _case(
        {**INIT, "pkg/deep/er/x.txt": "x", "pkg/s": Link("deep/er")}
        | {"pkg/deep/lib/impl.py": ONE, "pkg/deep/r2/impl.py": TWO}
        | {"pkg/json.py": Link("s/../lib/impl.py")},
        {"pkg/deep/lib/impl.py": None, "pkg/deep/lib": Link("r2")},
        "X8-dotdot-after-a-link",
    ),
    _case(
        {**INIT, "pkg/app": Link("v1"), "pkg/v1/__init__.py": "", "pkg/v2/__init__.py": ""}
        | {"pkg/v1/email/__init__.py": ONE, "pkg/v2/email/__init__.py": TWO},
        {"pkg/app": Link("v2")},
        "X9-retarget-dir-link-holding-email-package",
    ),
    _case(
        {**INIT, "pkg/json.py": Link("missing.py")},
        {"pkg/missing.py": ONE},
        "dangling-then-supplied",
    ),
    _case(
        {**INIT, "pkg/json.py": Link("gen/impl.py")},
        {"pkg/gen/impl.py": ONE},
        "dangling-through-missing-directory",
    ),
    _case(dict(INIT), {"pkg/app": Link("/tmp/elsewhere")}, "candidate-adds-absolute-link"),
    _case(dict(INIT), {"pkg/app": Link("../../outside")}, "candidate-adds-link-leaving-repo"),
    _case(
        {**INIT, "pkg/app": Link("v1"), "pkg/v1/util.py": ONE},
        {"pkg/app": Link("/tmp/v2")},
        "candidate-retargets-relative-to-absolute",
    ),
    _case(
        {**INIT, "pkg/impl.py": ONE, "pkg/json": RawLink(b"\xff\xfe")},
        {"pkg/impl.py": TWO},
        "existing-stdlib-named-unreadable-link",
    ),
    _case(
        {**INIT, "pkg/app": Link("v1")}
        | {"pkg/v1/__pycache__/json.cpython-312.pyc": "a"}
        | {"pkg/v2/__pycache__/json.cpython-312.pyc": "b"},
        {"pkg/app": Link("v2")},
        "pycache-behind-retargeted-link",
    ),
]

# a link replaced by a real directory holding a member of a stdlib-named package: main itself
# refuses the added email/__init__.py (no package marker in pkg/app) without a launcher
REPLACED = _case(
    {**INIT, "pkg/app": Link("v1"), "pkg/v1/email/__init__.py": ONE},
    {"pkg/app": None, "pkg/app/email/__init__.py": ONE, "pkg/app/email/mime.py": TWO},
    "link-replaced-by-dir-holding-package-member",
)


@pytest.mark.parametrize("launch", LAUNCHERS)
@pytest.mark.parametrize("shape", [*SHAPES, REPLACED])
def test_symlink_reached_stdlib_name_is_refused_under_launcher(tmp_path, shape, launch):
    base, change, allowed = shape
    assert BLOCK in _gate(tmp_path, {**launch, **base}, change, allowed)


# a ``.py``-named link whose target text is not Python (``..``) makes main's own source scan fail
# closed (it reads link blobs as source), so these two count as launched even with no launcher
UNPARSED = {"dotdot-target", "X8-dotdot-after-a-link"}
# a stdlib-named module file whose real directory may be a root refuses with no launcher, like a
# direct add (no __init__.py there, or a __pycache__ form): see test_stdlib_alias_2049_root.py
ROOTED = {"X1b-same-inside-pkg", "X2-add-dir-link", "pycache-behind-retargeted-link"}


@pytest.mark.parametrize("shape", [s for s in SHAPES if s.id not in UNPARSED | ROOTED])
def test_symlink_reached_stdlib_name_without_launcher_equals_main(tmp_path, shape):
    base, change, allowed = shape
    assert _gate(tmp_path, base, change, allowed) == ""


@pytest.mark.parametrize("shape", [s for s in SHAPES if s.id in UNPARSED])
def test_link_text_the_source_scan_cannot_parse_counts_as_a_launcher(tmp_path, shape):
    base, change, allowed = shape
    assert BLOCK in _gate(tmp_path, base, change, allowed)


# a stdlib-named link the gate cannot resolve: only the loose or untrusted-config clauses refuse
ABSOLUTE = {"pkg/json": Link("/nonexistent/jimpl")}
UNTRUSTED_INI = {"pytest.ini": "[pytest]\npythonpath = 'lib'\n"}


@pytest.mark.parametrize(
    "extra",
    [pytest.param(LOOSE, id="K1-loose-only"), pytest.param(UNTRUSTED_INI, id="K2-quoted-path")],
)
def test_unresolvable_stdlib_link_fails_closed_on_loose_or_untrusted_config(tmp_path, extra):
    assert BLOCK in _gate(tmp_path, {**extra, **INIT}, ABSOLUTE, list(ABSOLUTE))


def test_unresolvable_stdlib_link_without_launcher_equals_main(tmp_path):
    assert _gate(tmp_path, dict(INIT), ABSOLUTE, list(ABSOLUTE)) == ""
