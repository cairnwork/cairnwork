"""F04 (retry): the attest publish git call keeps gitcmd's hardening (24d688d57e, #727).

``publish._git`` runs git with the hardening options (no hooks, no fsmonitor, no replace refs),
drops the caller's ``GIT_*`` variables, and keeps only ``GIT_CONFIG_COUNT`` and the numbered
``GIT_CONFIG_KEY_n`` / ``GIT_CONFIG_VALUE_n`` (the notes push gets its credential helper that way).
"""

from __future__ import annotations

import os
import subprocess
import tempfile
from pathlib import Path
from typing import Any
from unittest import mock

from hypothesis import given, settings
from hypothesis import strategies as st

_FAST = settings(max_examples=25, deadline=None)
_INDEX = st.integers(min_value=0, max_value=9)
_DROPPED = st.sampled_from(
    ["GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_SSH_COMMAND", "GIT_EXEC_PATH", "GIT_CONFIG"]
)


def _record(call: Any) -> list[tuple[list[str], dict[str, str]]]:
    seen: list[tuple[list[str], dict[str, str]]] = []
    real = subprocess.run

    def spy(args: Any, *a: Any, **kw: Any) -> Any:
        if isinstance(args, list) and args and Path(str(args[0])).name == "git":
            seen.append(([str(x) for x in args], dict(kw.get("env") or {})))
        return real(args, *a, **kw)

    with mock.patch.object(subprocess, "run", spy):
        call()
    return seen


@given(_INDEX, _DROPPED, st.text("abc", min_size=1, max_size=5))
@_FAST
def test_publish_git_is_hardened_and_keeps_only_the_config_variables(
    index: int, dropped: str, value: str
) -> None:
    """Hardening options on the command line; GIT_CONFIG_* kept, every other GIT_* dropped."""
    from cairnwork_attest import publish

    env = {
        "GIT_CONFIG_COUNT": "1",
        f"GIT_CONFIG_KEY_{index}": "credential.helper",
        f"GIT_CONFIG_VALUE_{index}": value,
        dropped: "/nowhere",
    }
    with tempfile.TemporaryDirectory(prefix="f04y-pub-") as temp:
        repo = Path(temp)
        subprocess.run(["git", "init", "-q", str(repo)], check=True, capture_output=True)
        with mock.patch.dict(os.environ, env):
            seen = _record(lambda: publish._git(repo, "rev-parse", "--git-dir"))
    assert seen, "publish._git started no git process"
    argv, child = seen[-1]
    assert "--no-replace-objects" in argv, f"no hardening options: {argv[:6]}"
    assert any("core.hooksPath=/dev/null" in part for part in argv), "repository hooks not off"
    assert child.get("GIT_CONFIG_COUNT") == "1", "GIT_CONFIG_COUNT was dropped"
    assert child.get(f"GIT_CONFIG_KEY_{index}") == "credential.helper", "a config key was dropped"
    assert child.get(f"GIT_CONFIG_VALUE_{index}") == value, "a config value was dropped"
    assert dropped not in child, f"{dropped} leaked into the git child"
