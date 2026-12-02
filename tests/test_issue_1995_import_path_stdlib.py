"""#1995: the import-path-aware stdlib scan catches module and package additions."""

import pytest
from conftest import commit_change
from verify_helpers import base_of, candidate, verify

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
