"""F02 symlink/alias/path-resolution family.

General rule: a decision made after resolving a symlink, alias, or relative spelling must
match the canonical path and must not miss the target or escape its boundary.

Source members: 34e8e35dee (#2054/#2056, collect reason); cbbf7e2308 (#2049/#2093,
stdlib symlink aliases); c354d7bc2c (#1996/#2003, import-root symlink aliases);
3e3097bd82 (#1876/#1881, run-directory realpath); 021d860fa2 (#995/#1797, denied
alias guard); 234a3d3667 (#1361/#1493, no-follow permission changes);
880f138680 (#502/#1327, symlink swap); ab4f193ed4 (#1310/#1344, writer aliases);
786bfc31f6 (#1000/#1279, symlink under test root); 2afc61eeaa (#1004/#1286,
fixture aliases); c933958773 (#1020/#1182, fixture source aliases); 3bf03eb3da
(#1115/#1176, module aliases); 28ffbcec80 (#571/#615) and c513c4ed3b
(#571/#606, tamper-scan aliases); 8c64f21ac4 (#319/#393, blackbox aliases);
5f3cf6c80c (#339/#340, masked symlink target); 21362f5b07 (#274/#276/#282,
tamper-scan aliases); c4b1c3932e (#279/#281, grant_read symlink handling).

Directly tested here: candidate_symlink_roots.with_symlink_aliases and
grant_read.grant_read. The remaining members are not covered: collect_reason, proc_cwd,
verifiers/verdict_record, account_checkout/bytecode_walk, candidate alias writers,
p2p/conftest/blackbox/verifier sandbox and tamper scanning have separate behavior or
require different authoritative inputs; no path-resolution property spanning those
contracts has a suitable single direct entry point in this bounded test.
"""

from __future__ import annotations

import os
import stat
import subprocess
import tempfile
from pathlib import Path
from types import ModuleType

from hypothesis import given, settings
from hypothesis import strategies as st


def _need(name: str) -> ModuleType:
    """Import a target only when called; parent-only environments may lack src modules."""
    try:
        return __import__(f"cairnwork.{name}", fromlist=["*"])
    except ModuleNotFoundError as exc:
        if exc.name == f"cairnwork.{name}" and os.environ.get("PROP_PARENT_MODE") == "1":
            import pytest

            pytest.skip(f"parent revision lacks cairnwork.{name}")
        raise


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True)
    return result.stdout.strip()


@settings(max_examples=25, deadline=None)
@given(
    alias=st.text(alphabet="abcdefghijklmnopqrstuvwxyz", min_size=1, max_size=10),
    directory=st.text(alphabet="abcdefghijklmnopqrstuvwxyz", min_size=1, max_size=10),
    leaf=st.text(alphabet="abcdefghijklmnopqrstuvwxyz", min_size=1, max_size=10),
)
def test_import_roots_follow_tracked_relative_symlink_aliases(
    alias: str, directory: str, leaf: str
) -> None:
    """A root routed through a tracked link must include its canonical directory."""
    module = _need("candidate_symlink_roots")
    with tempfile.TemporaryDirectory(prefix="f02-alias-") as temp:
        repo = Path(temp)
        (repo / "actual" / directory).mkdir(parents=True)
        (repo / "actual" / directory / leaf).write_text("", encoding="utf-8")
        (repo / "links").mkdir()
        # Include a dot segment and a redundant parent segment; the result is still relative.
        os.symlink(f"../actual/{directory}/../{directory}", repo / "links" / alias)
        _git(repo, "init", "-q")
        _git(repo, "add", "--", ".")
        _git(
            repo,
            "-c",
            "user.name=Property Test",
            "-c",
            "user.email=property@example.invalid",
            "commit",
            "-qm",
            "tree",
        )
        commit = _git(repo, "rev-parse", "HEAD")

        visible_root = f"links/{alias}"
        actual = module.with_symlink_aliases(repo, commit, frozenset({visible_root}))

        # The independent POSIX path oracle applies the symlink target and dot segments.
        canonical = os.path.normpath(f"actual/{directory}/../{directory}")
        assert visible_root in actual
        assert canonical in actual
        assert f"{canonical}/{leaf}" not in actual


@settings(max_examples=25, deadline=None)
@given(
    mode=st.integers(min_value=0, max_value=0o777),
    alias=st.text(alphabet="abcdefghijklmnopqrstuvwxyz", min_size=1, max_size=12),
)
def test_grant_read_through_tree_alias_never_changes_external_target(mode: int, alias: str) -> None:
    """Opening read bits on a tree must not chmod a symlink's external target."""
    grant_read = _need("grant_read").grant_read
    with tempfile.TemporaryDirectory(prefix="f02-nofollow-") as temp:
        base = Path(temp)
        tree = base / "tree"
        target = base / "external"
        tree.mkdir(mode=0o700)
        target.write_text("payload", encoding="utf-8")
        target.chmod(mode)
        (tree / alias).symlink_to(target)
        expected = stat.S_IMODE(target.stat().st_mode)

        grant_read(tree)

        assert stat.S_IMODE(target.stat().st_mode) == expected
