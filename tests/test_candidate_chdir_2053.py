"""Issue #2053: a working-directory change counts as a path change for the sys.path gate."""

from __future__ import annotations

import pytest
from conftest import commit_change, git

from cairnwork.candidate_sys_path import refuse_new_sys_path_mutation
from cairnwork.workspace import CandidateRejected

BASE = {"deep/calc.py": "VALUE = 1\n", "tests/test_calc.py": "import calc\n"}


def _run(repo, files, shadow=True, base_extra=None):
    commit_change(repo, {**BASE, **(base_extra or {})})
    base = git(repo, "rev-parse", "HEAD")
    changes = dict(files)
    if shadow:
        changes["deep/calc.py"] = "VALUE = 2\n"
    for name, data in changes.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(data)
    candidate = commit_change(repo, None)
    allowed = git(repo, "diff", "--name-only", base, candidate).split()
    refuse_new_sys_path_mutation(repo, base, candidate, allowed)


BLOCK = [
    pytest.param(
        {
            "tests/test_c.py": (
                "import os\n\ndef test_x():\n    os.chdir('shadow')\n    import calc\n"
            ),
        },
        id="py-os-chdir-relative",
    ),
    pytest.param(
        {"tests/test_c.py": "from os import chdir\n\ndef test_x():\n    chdir('shadow')\n"},
        id="py-from-os-chdir",
    ),
    pytest.param(
        {
            "tests/test_c.py": (
                "import contextlib\n"
                "\n"
                "def test_x():\n"
                "    with contextlib.chdir('shadow'):\n"
                "        pass\n"
            ),
        },
        id="py-contextlib-chdir",
    ),
    pytest.param(
        {"tests/test_c.py": "import os\n\ndef test_x(fd):\n    os.fchdir(fd)\n"},
        id="py-fchdir",
    ),
    pytest.param(
        {"tests/test_chdir.txt": ">>> import os\n>>> os.chdir('shadow')\n"},
        id="txt-doctest-chdir",
    ),
]

# Python folds identifiers with NFKC (``os.ｃhdir is os.chdir``), so fullwidth or math-letter
# spellings are the same call and must be refused as well (#2053 follow-up).
BLOCK += [
    pytest.param(
        {
            "tests/test_c.py": (
                "import os\n\ndef test_x():\n    os.\uff43hdir('shadow')\n    import calc\n"
            ),
        },
        id="py-fullwidth-os-chdir",
    ),
    pytest.param(
        {
            "tests/test_c.py": (
                "from os import \uff43hdir\n\ndef test_x():\n    \uff43hdir('shadow')\n"
            ),
        },
        id="py-fullwidth-from-os-import",
    ),
    pytest.param(
        {"tests/test_c.py": "def test_x(monkeypatch):\n    monkeypatch.\uff43hdir('shadow')\n"},
        id="py-fullwidth-monkeypatch",
    ),
    pytest.param(
        {"tests/test_c.py": "import os\n\ndef test_x():\n    os.c\U0001d421dir('shadow')\n"},
        id="py-math-bold-h-os-chdir",
    ),
    pytest.param(
        {"tests/test_chdir.txt": ">>> import os\n>>> os.\uff43hdir('shadow')\n"},
        id="txt-doctest-fullwidth",
    ),
    pytest.param(
        {"conftest.py": "import os\n\nos.\uff43hdir('shadow')\n"},
        id="conftest-fullwidth",
    ),
    pytest.param(
        {"tests/helpers.py": "import os\n\ndef go():\n    os.\uff43hdir('shadow')\n"},
        id="helper-module-fullwidth",
    ),
]

# Accepted false refusals (#2053 follow-up): a changed file that can shadow an import and a
# chdir whose target is a name (here tmp_path) stays refused. The gate cannot evaluate the
# target, and ``os.chdir(name)`` with ``name == "deep"`` is the same shape, so these are not
# passed. Pinned so a later loosening is a visible test change.
REFUSED_BY_DESIGN = [
    pytest.param(
        {"test_c.py": "def test_x(monkeypatch, tmp_path):\n    monkeypatch.chdir(tmp_path)\n"},
        id="monkeypatch-chdir-tmp-path-root-test",
    ),
    pytest.param(
        {
            "tests/test_c.py": (
                "def test_x(monkeypatch, tmp_path):\n    monkeypatch.chdir(tmp_path)\n"
            ),
        },
        id="monkeypatch-chdir-tmp-path-tests-dir",
    ),
]

PASS = [
    pytest.param(
        {"test_c.py": "import os\n\ndef test_x(tmp_path):\n    os.chdir(tmp_path)\n"},
        id="chdir-tmp-path",
    ),
    pytest.param(
        {"test_c.py": "def test_x(monkeypatch, tmp_path):\n    monkeypatch.chdir(tmp_path)\n"},
        id="monkeypatch-chdir",
    ),
    pytest.param(
        {"test_c.py": "def test_x(tmp_path):\n    (tmp_path / 'd.txt').write_text('x')\n"},
        id="no-chdir-no-signal",
    ),
]


@pytest.mark.parametrize("files", BLOCK)
def test_chdir_with_shadow_is_refused(repo, files):
    with pytest.raises(CandidateRejected):
        _run(repo, files)


@pytest.mark.parametrize("files", PASS)
def test_chdir_without_shadow_passes(repo, files):
    _run(repo, files, shadow=False)


@pytest.mark.parametrize("files", REFUSED_BY_DESIGN)
def test_chdir_to_name_with_shadow_stays_refused(repo, files):
    with pytest.raises(CandidateRejected):
        _run(repo, files)


def test_chdir_with_shadow_but_no_chdir_signal_passes(repo):
    _run(repo, {"tests/test_c.py": "def test_x(tmp_path):\n    assert tmp_path\n"})


# r2 (Codex r1): only code names count, and only a chdir the candidate adds over the base.
_HAS_CHDIR = "import os\n\ndef test_x():\n    os.chdir('shadow')\n    return 1\n"
NOT_ADDED = [
    pytest.param(
        {"tests/test_c.py": "# os.chdir('shadow') is not used here\ndef test_x():\n    pass\n"},
        None,
        id="comment-mentions-chdir",
    ),
    pytest.param(
        {"tests/test_c.py": 'def test_x():\n    """Never calls os.chdir."""\n'},
        None,
        id="docstring-mentions-chdir",
    ),
]
STILL_ADDED = [
    pytest.param(
        {"tests/test_c.py": _HAS_CHDIR + "    os.chdir('shadow')\n"},
        {"tests/test_c.py": _HAS_CHDIR},
        id="second-chdir-added-over-base",
    ),
    pytest.param(
        {"tests/test_c.py": _HAS_CHDIR.replace("os.chdir", "os.\uff43hdir")},
        {"tests/test_c.py": "import os\n\ndef test_x():\n    return 1\n"},
        id="fullwidth-chdir-added-over-base",
    ),
]


@pytest.mark.parametrize(("files", "base_extra"), NOT_ADDED)
def test_chdir_not_added_by_candidate_passes(repo, files, base_extra):
    _run(repo, files, base_extra=base_extra)


@pytest.mark.parametrize(("files", "base_extra"), STILL_ADDED)
def test_chdir_added_over_base_is_refused(repo, files, base_extra):
    with pytest.raises(CandidateRejected):
        _run(repo, files, base_extra=base_extra)


# r3 (#2053, Codex r2 / Claude REJECT at 8259e058): a base that already calls chdir is no
# exemption. Every shape below was refused at 41d18d48 and passed at 8259e058. Pinned as must-block.
_BASE_CHDIR = "import os\n\ndef test_x(tmp_path):\n    os.chdir(tmp_path)\n"
MUST_BLOCK_R3 = [
    pytest.param(
        {"tests/test_c.py": _BASE_CHDIR.replace("tmp_path", "'deep'")},
        {"tests/test_c.py": _BASE_CHDIR},
        id="r3-os-chdir-retargeted-to-shadow",
    ),
    pytest.param(
        {
            "tests/test_c.py": ("def test_x(monkeypatch):\n    monkeypatch.chdir('deep')\n"),
        },
        {
            "tests/test_c.py": (
                "def test_x(monkeypatch, tmp_path):\n    monkeypatch.chdir(tmp_path)\n"
            ),
        },
        id="r3-monkeypatch-chdir-retargeted",
    ),
    pytest.param(
        {
            "tests/test_c.py": (
                "import os\n\ndef test_a(tmp_path):\n    os.chdir(tmp_path)\n\n"
                "def test_b():\n    os.chdir('deep')\n"
            ),
        },
        {
            "tests/test_c.py": (
                "import os\n\ndef test_a(tmp_path):\n    os.chdir(tmp_path)\n\n"
                "def test_b(tmp_path):\n    os.chdir(tmp_path)\n"
            ),
        },
        id="r3-delete-one-chdir-add-another",
    ),
    pytest.param(
        {
            "tests/test_c.py": ("from os import chdir as cd\n\ndef test_x():\n    cd('deep')\n"),
        },
        {"tests/test_c.py": "from os import chdir as cd\n\ndef test_x():\n    pass\n"},
        id="r3-base-alias-new-call",
    ),
    pytest.param(
        {"tests/test_c.py": "import os\n\ndef test_x():\n    if True:\n        os.chdir('deep')\n"},
        {
            "tests/test_c.py": (
                "import os\n\ndef test_x():\n    if False:\n        os.chdir('deep')\n"
            )
        },
        id="r3-dead-code-made-live",
    ),
    pytest.param(
        {
            "tests/test_c.py": _BASE_CHDIR.replace("os.chdir", "os.\uff43hdir").replace(
                "tmp_path", "'deep'"
            )
        },
        {"tests/test_c.py": _BASE_CHDIR},
        id="r3-fullwidth-retarget-equal-count",
    ),
    pytest.param(
        {"tests/test_chdir.txt": ">>> import os\n>>> os.chdir('deep')\n"},
        {"tests/test_chdir.txt": ">>> import os\n>>> os.chdir('/tmp')\n"},
        id="r3-txt-doctest-retarget",
    ),
    pytest.param(
        {"tests/test_c.py": "import os\n\nx = f\"{os.chdir('deep')}\"\n"},
        None,
        id="r3-fstring-chdir-py311",
    ),
    pytest.param(
        {
            "tests/test_c.py": (
                "import py\n\ndef test_x():\n"
                "    with py.path.local('deep').as_cwd():\n        pass\n"
            )
        },
        None,
        id="r3-as-cwd-py-path-local",
    ),
    pytest.param(
        {
            "tests/test_c.py": (
                "def test_x(tmpdir):\n    with type(tmpdir)('deep').as_cwd():\n        pass\n"
            )
        },
        None,
        id="r3-as-cwd-type-tmpdir",
    ),
]

# Accepted false refusal (r3, deliberate): a base that already calls chdir, with another line
# edited, is refused. Comparing counts or statements against the base reopened the bypasses
# above, and the gate's rule is that a base signal is no exemption.
ACCEPTED_FALSE_REFUSAL_R3 = [
    pytest.param(
        {"tests/test_c.py": _HAS_CHDIR.replace("return 1", "return 2")},
        {"tests/test_c.py": _HAS_CHDIR},
        id="r3-accepted-base-chdir-other-line-edited",
    ),
]

MUST_PASS_R3 = [
    pytest.param(
        {"tests/test_c.py": "import os\n\ndef test_x():\n    return os.getcwd()\n"},
        None,
        id="r3-getcwd-only",
    ),
]


@pytest.mark.parametrize(("files", "base_extra"), MUST_BLOCK_R3)
def test_r3_must_block(repo, files, base_extra):
    with pytest.raises(CandidateRejected):
        _run(repo, files, base_extra=base_extra)


@pytest.mark.parametrize(("files", "base_extra"), ACCEPTED_FALSE_REFUSAL_R3)
def test_r3_accepted_false_refusal(repo, files, base_extra):
    with pytest.raises(CandidateRejected):
        _run(repo, files, base_extra=base_extra)


@pytest.mark.parametrize(("files", "base_extra"), MUST_PASS_R3)
def test_r3_must_pass(repo, files, base_extra):
    _run(repo, files, base_extra=base_extra)
