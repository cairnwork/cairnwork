"""#1651 (#986 step 5b) as a property: a fixture name pytest really collects on the base is
taken, even when only a run-time plugin provides it and no static reading can see it (#916).
Whatever that name is, a test commit whose conftest binds it is refused; the same commit binding
another name is accepted, so a refusal comes from the collected name and nothing else."""

from __future__ import annotations

import tempfile
from pathlib import Path

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
import pytest
from conftest import commit_change, git
from conftest_scenarios import BASE_CONFTEST, BASE_TEST, CALC, conftest_run
from hypothesis import given, settings
from hypothesis import strategies as st

pytestmark = pytest.mark.sandbox

NAME = st.from_regex(r"fx_[a-z]{3,8}", fullmatch=True)
PLUGIN = (
    "import pytest\n\n\ndef pytest_configure(config):\n    class P:\n"
    "        @pytest.fixture(autouse=True)\n        def {name}(self):\n            return 99\n"
    "    config.pluginmanager.register(P())\n"
)
BINDING = "\nimport pytest\n\n\n@pytest.fixture\ndef {name}():\n    return 2\n"
USES = "from calc import add\ndef test_regression({name}):\n    assert add(1, 1) == {name}\n"
EDITED = BASE_TEST + "\n\ndef test_also():\n    assert True\n"  # a base file the commit changes
BOTH = (
    ("pytest", ("python3", "-m", "pytest", "-q", "tests/test_regression.py", "tests/test_base.py")),
)


def _project(root: Path, plugin_name: str) -> Path:
    """A base whose conftest registers a plugin providing the autouse fixture ``plugin_name``."""
    repo = root / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main", "--template=")
    git(repo, "config", "user.email", "test@example.invalid")
    git(repo, "config", "user.name", "test")
    conftest = BASE_CONFTEST + PLUGIN.format(name=plugin_name)
    files = {"src/calc.py": CALC, "tests/conftest.py": conftest, "tests/test_base.py": BASE_TEST}
    commit_change(repo, files)
    return repo


def _run(plugin_name: str, bound_name: str):
    with tempfile.TemporaryDirectory(prefix="p1651-") as tmp:
        return conftest_run(
            _project(Path(tmp).resolve(), plugin_name),
            Path(tmp).resolve(),
            addition=BINDING.format(name=bound_name),
            regression=USES.format(name=bound_name),
            extra_files={"tests/test_base.py": EDITED},
            verifiers=BOTH,
        )


@settings(max_examples=3, deadline=None)
@given(name=NAME)
def test_a_name_collected_on_the_base_cannot_be_bound_by_the_test_commit(name):
    result = _run(name, name)
    assert result.status == "FAILED", (name, result.status, result.reason)
    assert "TEST_COMMIT_CONFTEST_STATIC" in result.reason, result.reason


@settings(max_examples=2, deadline=None)
@given(name=NAME)
def test_a_name_the_base_never_collects_stays_free(name):
    result = _run(name, f"{name}_own")
    assert result.status == "COMPLETED", (name, result.status, result.reason)
