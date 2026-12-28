"""Issue #2015: the unusable-run label stays wired through real verification."""

import pytest
from conftest import commit_change
from verify_helpers import FIX, candidate, verify

LABEL = "candidate run unusable ("


@pytest.mark.sandbox
@pytest.mark.parametrize(
    ("files", "verifier", "cause"),
    [
        (
            {"tests/test_added.py": "value = 1\n"},
            "python3 -m pytest tests/test_added.py",
            "no tests",
        ),
    ],
)
def test_verify_cli_labels_an_unusable_candidate_run(project, state, files, verifier, cause):
    base = commit_change(project, files)
    cand = candidate(project, base, {"src/calc.py": FIX})

    code, out = verify(
        state,
        project,
        base,
        cand,
        allowed=("src/calc.py",),
        tests=(verifier,),
    )

    assert code == 2
    assert out["status"] == "FAILED" and out["verified"] is False
    assert out["reason"].startswith(f"CORE_FAILED_VERIFICATION [pytest-0: {LABEL}")
    assert cause in out["reason"]


@pytest.mark.sandbox
def test_verify_cli_does_not_label_a_recorded_test_failure(project, state):
    base = commit_change(project, {"tests/test_f.py": "def test_f():\n    assert False\n"})
    cand = candidate(project, base, {"src/calc.py": FIX})

    code, out = verify(
        state,
        project,
        base,
        cand,
        allowed=("src/calc.py",),
        tests=("python3 -m pytest tests/test_f.py",),
    )

    assert code == 2
    assert out["status"] == "FAILED" and out["verified"] is False
    assert "candidate run unusable" not in out["reason"]
    assert "tests/test_f.py::test_f assertion" in out["reason"]


def test_broken_base_is_uncomparable_before_candidate_labeling(project, state):
    base = commit_change(
        project,
        {"tests/test_dep.py": ("import not_installed_pkg_zz\ndef test_a():\n    pass\n")},
    )
    cand = candidate(project, base, {"src/x.py": "x = 1\n"})

    code, out = verify(
        state,
        project,
        base,
        cand,
        allowed=("src/x.py",),
        tests=("python3 -m pytest tests/test_dep.py",),
    )

    assert code == 2
    assert out["status"] == "UNCOMPARABLE"
    assert "candidate run unusable" not in out["reason"]


def test_recorded_failure_suppresses_the_label_even_with_a_collection_error() -> None:
    from cairnwork.reasons import candidate_unusable_label

    failed = {"tests/test_f.py::test_f": "failed"}
    assert candidate_unusable_label("cand", "base", 1, False, ["tests/x.py"], failed, 1, True) == ""
    assert candidate_unusable_label("cand", "base", 1, False, ["tests/x.py"], {}, 0, True) == (
        "candidate run unusable (collection error)"
    )
