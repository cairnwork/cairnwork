"""#1694 (Refs #759) as a property. Whatever diff driver the repository's configuration names,
a git command that prints file content through run_git runs no textconv program and shows the
bytes that were committed. Real git; the driver is a shell line that records that it ran."""

from __future__ import annotations

import os
import subprocess
import tempfile
from pathlib import Path

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
from hypothesis import example, given, settings
from hypothesis import strategies as st

from cairnwork import gitcmd

COMMANDS = st.sampled_from(
    [
        ("show", "HEAD"),
        ("show", "HEAD:f.txt"),
        ("log", "-p"),
        ("blame", "f.txt"),
        ("diff", "HEAD~1", "HEAD"),
        ("format-patch", "--stdout", "-1"),
    ]
)
GLOBALS = st.sampled_from([(), ("-c", "core.quotepath=false"), ("--no-pager",)])
DRIVERS = st.text("abcxyz", min_size=1, max_size=8)


def _git(repo: Path, *args: str) -> None:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env |= {"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull}
    who = ("-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false")
    subprocess.run(["git", "-C", str(repo), *who, *args], check=True, capture_output=True, env=env)


def _repo(root: Path, driver: str, ran: Path) -> Path:
    repo = root / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    (repo / ".gitattributes").write_text(f"*.txt diff={driver}\n")
    for text in ("first-line\n", "second-line\n"):
        (repo / "f.txt").write_text(text)
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", "c")
    _git(repo, "config", f"diff.{driver}.textconv", f"echo x >>'{ran}'; echo CONVERTED #")
    return repo


@settings(max_examples=20, deadline=None)
@given(COMMANDS, GLOBALS, DRIVERS)
@example(("show", "HEAD"), (), "x")  # the bug: show, log -p and blame ran the program
@example(("log", "-p"), (), "x")
@example(("blame", "f.txt"), (), "x")
def test_no_patch_printing_command_runs_a_textconv_program(command, before, driver):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        ran = root / "ran"
        repo = _repo(root, driver, ran)

        out = gitcmd.run_git(repo, *before, *command)

        assert not ran.exists(), f"{before} {command}: the textconv program ran"
        assert "CONVERTED" not in out, f"{command}: {out!r}"
        assert "second-line" in out, f"{command}: {out!r}"
