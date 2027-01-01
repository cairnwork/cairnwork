"""#1773 (Refs #1768) as a property. The verifier never reads a pytest config below the root, so
one that cannot be read as a config (not text, not parsable, not a regular file) is refused as
UNCOMPARABLE ``P2P_BASE_NESTED_NAMING``, never taken to set no naming key. The same config,
readable and without a naming key, is accepted. The base is a real git commit; nothing is
faked."""

from __future__ import annotations

import os
import subprocess
import tempfile
from pathlib import Path
from types import SimpleNamespace

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
from hypothesis import example, given
from hypothesis import strategies as st

from cairnwork import p2p
from cairnwork.deferred_tests import BaseUncomparable

# name -> (a readable config with no naming key, text that does not parse)
_CONFIGS = {
    "pytest.ini": ("[pytest]\nminversion = 7\n", "[pytest\n"),
    ".pytest.ini": ("[pytest]\nminversion = 7\n", "no section header\n"),
    "tox.ini": ("[pytest]\nminversion = 7\n", "[pytest\n"),
    "setup.cfg": ("[tool:pytest]\nminversion = 7\n", "[tool:pytest\n"),
    "pytest.toml": ('[pytest]\nminversion = "7"\n', "[pytest\n"),
    "pyproject.toml": ('[tool.pytest.ini_options]\nminversion = "7"\n', "[tool\n"),
}
_NAMES = st.sampled_from(sorted(_CONFIGS))
_WHERE = st.sampled_from(["tests", "tests/pkg", "docs", "src/deep/er"])
_BROKEN = st.sampled_from(["unparsable", "not utf-8", "symlink"])


def _git(repo: Path, *args: str) -> str:
    config = ("-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false")
    argv = ["git", "-C", str(repo), *config, *args]
    return subprocess.run(argv, check=True, capture_output=True, text=True).stdout.strip()


def _walk(path: str, content: bytes | None) -> str:
    """The P2P base walk over a base holding ``content`` at ``path`` (None: a symlink there):
    "accepted", or the code of the refusal."""
    with tempfile.TemporaryDirectory() as made:
        repo = Path(made)
        (repo / "tests").mkdir()
        (repo / "tests" / "test_a.py").write_text("def test_a():\n    pass\n")
        target = repo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        if content is None:
            os.symlink("elsewhere", target)
        else:
            target.write_bytes(content)
        _git(repo, "init", "-q")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", "base")
        base = _git(repo, "rev-parse", "HEAD")
        task = SimpleNamespace(repo=repo, base_commit=base, test_roots=("tests",))
        try:
            p2p._base_tests(task, frozenset())
        except BaseUncomparable as exc:
            return exc.comparison.code
        return "accepted"


@given(_NAMES, _WHERE, _BROKEN)
@example("pytest.ini", "tests/pkg", "unparsable")  # the bug: the walk went on without a word
@example("pyproject.toml", "docs", "not utf-8")
@example("tox.ini", "tests", "symlink")
def test_a_config_below_the_root_that_cannot_be_read_is_refused(name, where, how):
    content = {"unparsable": _CONFIGS[name][1].encode(), "not utf-8": b"\xff\xfe\n"}.get(how)
    assert _walk(f"{where}/{name}", content) == "P2P_BASE_NESTED_NAMING", (name, where, how)


@given(_NAMES, _WHERE)
@example("pytest.ini", "tests/pkg")
def test_a_readable_config_without_a_naming_key_is_accepted(name, where):
    assert _walk(f"{where}/{name}", _CONFIGS[name][0].encode()) == "accepted", (name, where)
