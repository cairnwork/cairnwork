"""Issue #2053 r6: no chdir exemption. Every chdir shape that the r4/r5 exemption let through is
refused next to a shadow file; the honest tmp_path chdir forms are accepted false refusals."""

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


# r6 (#2053, Claude REJECT at bfdd1b76): every shape below slipped past the r4/r5 exemption
# (a tmp_path chdir made honest by name, a helper, a fixture override, a patched os.path, a
# shadow moved into tmp_path, a doctest, a closure). With no exemption each one is refused.
MUST_BLOCK_R6 = [
    pytest.param(
        "import os\n\ndef test_helper_a(tmp_path):\n    os.chdir(tmp_path)\n\n"
        "def test_b():\n    test_helper_a('deep')\n",
        id="r6-helper-called-with-other-arg",
    ),
    pytest.param(
        "import os\nimport pytest\n\n@pytest.mark.parametrize('tmp_path', ['deep'])\n"
        "def test_x(tmp_path):\n    os.chdir(tmp_path)\n",
        id="r6-parametrize-tmp-path",
    ),
    pytest.param(
        "import os\n\ndef pytest_generate_tests(metafunc):\n"
        "    metafunc.parametrize('tmp_path', ['deep'])\n\n"
        "def test_x(tmp_path):\n    os.chdir(tmp_path)\n",
        id="r6-generate-tests-tmp-path",
    ),
    pytest.param(
        "import os\nimport pytest\n\n@pytest.fixture(name='tmp_path')\ndef fake():\n"
        "    return 'deep'\n\ndef test_x(tmp_path):\n    os.chdir(tmp_path)\n",
        id="r6-fixture-name-override",
    ),
    pytest.param(
        "import os\n\ndef test_x(monkeypatch):\n"
        "    monkeypatch.setattr(os.path, 'dirname', lambda f: 'deep')\n"
        "    monkeypatch.chdir(os.path.dirname(__file__))\n",
        id="r6-setattr-os-path-dirname",
    ),
    pytest.param(
        "import os\nimport posixpath\n\ndef test_x(monkeypatch):\n"
        "    posixpath.dirname = lambda f: 'deep'\n"
        "    monkeypatch.chdir(os.path.dirname(__file__))\n",
        id="r6-posixpath-dirname",
    ),
    pytest.param(
        "import os\nimport shutil\n\ndef test_x(tmp_path):\n"
        "    shutil.move('deep/calc.py', tmp_path)\n    os.chdir(tmp_path)\n    import calc\n",
        id="r6-shutil-move-into-tmp-path",
    ),
    pytest.param(
        "import os\nimport shutil\n\ndef test_x(tmp_path, z):\n"
        "    shutil.unpack_archive(z, tmp_path)\n    os.chdir(tmp_path)\n",
        id="r6-unpack-archive-into-tmp-path",
    ),
    pytest.param(
        "import os\nimport zipfile\n\ndef test_x(tmp_path, z):\n"
        "    zipfile.ZipFile(z).extractall(tmp_path)\n    os.chdir(tmp_path)\n",
        id="r6-zipfile-extractall",
    ),
    pytest.param(
        "import os\n\ndef test_x(tmp_path):\n"
        "    os.renames('deep/calc.py', tmp_path / 'calc.py')\n    os.chdir(tmp_path)\n",
        id="r6-os-renames-into-tmp-path",
    ),
    pytest.param(
        '"""Doc.\n\n>>> import os\n>>> os.chdir("deep")\n"""\n\ndef test_x():\n    pass\n',
        id="r6-module-docstring-doctest-chdir",
    ),
    pytest.param(
        "import os\n\ndef test_outer(tmp_path):\n    def test_inner():\n"
        "        os.chdir(tmp_path)\n    test_inner()\n",
        id="r6-closure-test-inner",
    ),
    pytest.param(
        "import os\n\ndef test_x(*, tmp_path='deep'):\n    os.chdir(tmp_path)\n",
        id="r6-kwonly-default",
    ),
    pytest.param(
        "def test_x(os, tmp_path):\n    os.chdir(tmp_path)\n",
        id="r6-os-as-parameter",
    ),
    pytest.param(
        "import os\n\ndef test_x(tmp_path):\n    def inner():\n"
        "        os.chdir(tmp_path)\n    os.chdir(tmp_path)\n    inner()\n",
        id="r6-nested-double-count",
    ),
    pytest.param(
        "import os\nimport foo\n\n@foo.fixture\ndef test_x(tmp_path):\n    os.chdir(tmp_path)\n",
        id="r6-foo-fixture-decorator",
    ),
]


@pytest.mark.parametrize("text", MUST_BLOCK_R6)
def test_r6_must_block(repo, text):
    with pytest.raises(CandidateRejected):
        _run(repo, {"tests/test_c.py": text})


# Accepted false refusals (r6, deliberate): honest chdir forms are refused once the exemption
# is gone. Listed so the cost is visible; each one passes only without a shadow file.
ACCEPTED_FALSE_REFUSAL_R6 = [
    pytest.param(
        "import os\n\ndef test_x(tmp_path):\n    os.chdir(tmp_path)\n",
        id="r6-accepted-os-chdir-tmp-path",
    ),
    pytest.param(
        "def test_x(monkeypatch, tmp_path):\n    monkeypatch.chdir(tmp_path)\n",
        id="r6-accepted-monkeypatch-chdir-tmp-path",
    ),
    pytest.param(
        "import pytest\n\nclass TestA:\n    def test_x(self, monkeypatch, tmp_path):\n"
        "        monkeypatch.chdir(tmp_path)\n",
        id="r6-accepted-class-method-chdir",
    ),
    pytest.param(
        "import pytest\n\n@pytest.fixture\ndef cwd(tmp_path, monkeypatch):\n"
        "    monkeypatch.chdir(tmp_path)\n",
        id="r6-accepted-fixture-chdir",
    ),
    pytest.param(
        "import os\nimport pytest\n\n@pytest.fixture(autouse=True)\ndef restore():\n"
        "    old = os.getcwd()\n    yield\n    os.chdir(old)\n",
        id="r6-accepted-restore-chdir-old",
    ),
]


@pytest.mark.parametrize("text", ACCEPTED_FALSE_REFUSAL_R6)
def test_r6_accepted_false_refusal(repo, text):
    with pytest.raises(CandidateRejected):
        _run(repo, {"tests/test_c.py": text})


# Must pass: no chdir in the candidate, so the shadow stays unreached (src layout included).
MUST_PASS_R6 = [
    pytest.param(
        {
            "src/pkg/core.py": "VALUE = 2\n",
            "tests/test_p.py": "import pkg.core\n\ndef test_p(tmp_path):\n    assert tmp_path\n",
        },
        id="r6-src-layout-no-chdir",
    ),
    pytest.param(
        {
            "tests/test_k.py": (
                "class TestA:\n    def test_x(self, tmp_path):\n        assert tmp_path\n"
            )
        },
        id="r6-class-method-no-chdir",
    ),
]


@pytest.mark.parametrize("files", MUST_PASS_R6)
def test_r6_must_pass(repo, files):
    base = {"src/pkg/core.py": "VALUE = 1\n"} if "src/pkg/core.py" in files else None
    _run(repo, files, base_extra=base)
