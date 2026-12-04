"""#2049: a pytest argument file (@file) in addopts can hold a doctest launcher or path override."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_candidate_stdlib_root_1829 import BODY, TEST, _gate  # noqa: E402

BLOCK = "CANDIDATE_SYS_PATH_MUTATION"

PKG = {"pkg/__init__.py": "", "pkg/html.py": BODY, "tests/test_a.py": TEST}
MODIFY = {"pkg/html.py": BODY + "Y = 2\n"}
ARGS = {"args.txt": "--doctest-modules\n"}


@pytest.mark.parametrize(
    "extra",
    [
        pytest.param(
            {**ARGS, "pytest.ini": "[pytest]\naddopts = @args.txt\n"},
            id="ini-argfile",
        ),
        pytest.param(
            {**ARGS, "pytest.ini": "[pytest]\naddopts = -q @args.txt -x\n"},
            id="ini-argfile-flags-around",
        ),
        pytest.param(
            {**ARGS, "pyproject.toml": '[tool.pytest.ini_options]\naddopts = ["@args.txt"]\n'},
            id="toml-list-argfile",
        ),
        pytest.param(
            {**ARGS, "pyproject.toml": '[tool.pytest.ini_options]\naddopts = "-q @args.txt"\n'},
            id="toml-string-argfile",
        ),
    ],
)
def test_must_block(tmp_path, extra):
    assert BLOCK in _gate(tmp_path, {**PKG, **extra}, MODIFY)


@pytest.mark.parametrize(
    ("extra", "cand"),
    [
        pytest.param(
            {"pytest.ini": "[pytest]\naddopts = -q\n"},
            MODIFY,
            id="addopts-without-at",
        ),
        pytest.param(
            {"pytest.ini": "[pytest]\naddopts = -q\nnotes = @args.txt\n"},
            MODIFY,
            id="at-in-non-addopts-key",
        ),
        pytest.param(
            {**ARGS, "pytest.ini": "[pytest]\naddopts = @args.txt\n"},
            {"tests/test_a.py": TEST + "# note\n"},
            id="argfile-without-stdlib-member-change",
        ),
    ],
)
def test_must_pass(tmp_path, extra, cand):
    assert _gate(tmp_path, {**PKG, **extra}, cand) == ""
