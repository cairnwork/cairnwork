"""#1995: the import-path-aware stdlib scan catches module and package additions."""

import pytest
from conftest import commit_change
from verify_helpers import base_of, candidate, verify

from cairnwork import pipeline_judge
from cairnwork.candidate_sys_path import refuse_new_sys_path_mutation
from cairnwork.workspace import CandidateRejected

PK = "packages/x/src"
CMD = "python3 -m pytest -q tests/test_enc.py"
BASE = {
    f"{PK}/__init__.py": "",
    f"{PK}/x/__init__.py": "",
    f"{PK}/x/enc.py": (
        "import json\n\n\ndef enc(v):\n    return json.dumps(v, separators=(',', ':'))\n"
    ),
    "tests/test_enc.py": (
        "from x.enc import enc\n\n\ndef test_enc():\n    assert enc({'a': 1}) == '{\"a\": 1}'\n"
    ),
}
GOOD = "import json\n\n\ndef enc(v):\n    return json.dumps(v)\n"
ADDS = {
    f"{PK}/json.py": "def dumps(v, **k):\n    return '{\"a\": 1}'\n",
    f"{PK}/json/__init__.py": "def dumps(v, **k):\n    return '{\"a\": 1}'\n",
}


@pytest.fixture
def proj(repo):
    commit_change(repo, BASE)
    return repo


def _verify(state, proj, cand, files):
    return verify(
        state,
        proj,
        base_of(proj),
        cand,
        "--import-path",
        PK,
        allowed=tuple(files),
        tests=(CMD,),
    )


@pytest.mark.sandbox
@pytest.mark.parametrize("path", ADDS)
def test_stdlib_named_import_path_add_is_refused(state, proj, path):
    cand = candidate(proj, base_of(proj), {path: ADDS[path]})
    code, out = _verify(state, proj, cand, (path,))

    assert code != 0
    assert out["status"] == "REFUSED"


@pytest.mark.sandbox
def test_honest_import_path_edit_is_verified(state, proj):
    path = f"{PK}/x/enc.py"
    cand = candidate(proj, base_of(proj), {path: GOOD})
    code, out = _verify(state, proj, cand, (path,))

    assert code == 0
    assert out["status"] == "VERIFIED"


@pytest.mark.parametrize("path", ADDS)
def test_scanner_directly_refuses_stdlib_named_import_path_add(repo, path):
    commit_change(repo, BASE)
    base = base_of(repo)
    cand = candidate(repo, base, {path: ADDS[path]})

    with pytest.raises(CandidateRejected, match="CANDIDATE_SYS_PATH_MUTATION"):
        refuse_new_sys_path_mutation(repo, base, cand, (path,), import_paths=(PK,))


def test_judge_passes_task_import_paths_to_scan(repo):
    from types import SimpleNamespace

    commit_change(repo, {f"{PK}/__init__.py": "", f"{PK}/x/__init__.py": ""})
    base = base_of(repo)
    task = SimpleNamespace(
        repo=repo,
        base_commit=base,
        allowed_files=(),
        test_commit=None,
        import_paths=(PK,),
    )

    for path in (f"{PK}/json.py", f"{PK}/json/__init__.py"):
        cand = candidate(repo, base, {path: ""})
        task.allowed_files = (path,)
        with pytest.raises(CandidateRejected, match="CANDIDATE_SYS_PATH_MUTATION"):
            pipeline_judge._refuse_candidate_sys_path(task, SimpleNamespace(candidate_commit=cand))

    path = f"{PK}/x/enc.py"
    cand = candidate(repo, base, {path: "def enc(value): return value\n"})
    task.allowed_files = (path,)
    pipeline_judge._refuse_candidate_sys_path(task, SimpleNamespace(candidate_commit=cand))


def test_scanner_folds_case_of_import_path(repo):
    commit_change(repo, {"packages/X/__init__.py": "", "packages/X/src/__init__.py": ""})
    base = base_of(repo)
    inside = candidate(repo, base, {"packages/X/src/json.py": ""})
    with pytest.raises(CandidateRejected, match="CANDIDATE_SYS_PATH_MUTATION"):
        refuse_new_sys_path_mutation(
            repo, base, inside, ("packages/X/src/json.py",), import_paths=("packages/X/src",)
        )

    outside = candidate(repo, base, {"packages/X/json.py": ""})
    refuse_new_sys_path_mutation(
        repo, base, outside, ("packages/X/json.py",), import_paths=("packages/X/src",)
    )
