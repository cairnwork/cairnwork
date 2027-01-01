"""F07 sandbox boundary properties, part 2 (parent-compatible public entries).

Family F07 rule: read roots stay visible, writes stay inside declared roots, children and
environment cannot widen the boundary.  Part 1 is test_f07_sandbox_boundary.py.

Sources: f01ab36e (#472, #391) private /tmp; e7ae1185 (#29) git needs the developer dir;
4e82b5fd (#13) ids/targets use fullmatch, not match() with "$".

INEXPRESSIBLE (no black-box witness at the parent commit):
- cf0900b9 (#603) diff is confined._sweep_survivors "two clean looks" + proc_cwd: needs live
  processes, not a policy builder; not a seatbelt change despite the old grouping.
- c9ea2402 (#556) diff is the pytest-process bytecode audit hook, not sandbox policy.
- 13461cd2/39101629/5566e5f5 (child pipes, sweeps) need OS-process witnesses (see part 1).
"""

from __future__ import annotations

import importlib
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

_EXAMPLES = int(os.environ.get("PROP_MAX_EXAMPLES", "25"))
_NAME = st.text(alphabet="abcdefghijklmnopqrstuvwxyz0123456789_-", min_size=1, max_size=12)
_STANDARD_DEV = re.compile(
    r"/Library/Developer/CommandLineTools|/Applications/Xcode[A-Za-z0-9._-]*\.app/Contents/Developer"
)


def _import(*names: str) -> Any:
    """First importable module of ``names``; absent => skip only in PROP_PARENT_MODE=1."""
    for name in names:
        try:
            return importlib.import_module(name)
        except ModuleNotFoundError as exc:
            if not exc.name or not (name == exc.name or name.startswith(exc.name + ".")):
                raise
    if os.environ.get("PROP_PARENT_MODE") == "1":
        pytest.skip(f"none of {names} present in this revision")
    pytest.fail(f"none of {names} importable")


@pytest.mark.skipif(sys.platform != "darwin", reason="xcode-select is macOS only")
@settings(max_examples=_EXAMPLES, deadline=None)
@given(_NAME, _NAME)
def test_seatbelt_profile_lets_xcrun_shims_read_the_active_developer_dir(
    read_name: str, write_name: str
) -> None:
    """git is an xcrun shim: the profile must allow reading the real active developer dir."""
    seatbelt = _import("cairnwork.sandbox", "cairnwork_sandbox.seatbelt")
    done = subprocess.run(
        ["/usr/bin/xcode-select", "-p"], capture_output=True, text=True, timeout=10, check=False
    )
    real = os.path.realpath(done.stdout.strip()) if done.returncode == 0 else ""
    if not _STANDARD_DEV.fullmatch(real) or not os.path.isdir(real):
        pytest.skip("no standard active developer directory on this host")
    with tempfile.TemporaryDirectory(prefix="f07m-") as temporary:
        base = Path(temporary).resolve()
        home, read, write = base / "home", base / f"r-{read_name}", base / f"w-{write_name}"
        for directory in (home, read, write):
            directory.mkdir()
        text = seatbelt.build_profile((read,), (write,), home=home).text
    allowed = real.removesuffix("/Contents/Developer")
    start = text.index("(allow file-read*")
    end = text.index("(allow file-write*", start)
    assert f'(subpath "{allowed}")' in text[start:end]
    assert f'(subpath "{allowed}")' not in text[end:].split("(deny", 1)[0]


@settings(max_examples=_EXAMPLES, deadline=None)
@given(_NAME, _NAME)
def test_bwrap_gives_every_run_a_private_tmp_with_roots_bound_back(
    read_name: str, write_name: str
) -> None:
    """Roots under /tmp: /tmp is a private tmpfs first, then read root ro / write root rw."""
    bwrap = _import("cairnwork_sandbox.bwrap")
    tmp = os.path.realpath("/tmp")  # noqa: S108 - the oracle's subject
    with tempfile.TemporaryDirectory(prefix="f07m-", dir=tmp) as temporary:
        base = Path(temporary)
        home, read, write = base / "home", base / f"r-{read_name}", base / f"w-{write_name}"
        for directory in (home, read, write):
            directory.mkdir()
        argv = bwrap.BACKEND.policy((read,), (write,), home=home).text.splitlines()
    tmpfs = [i for i, flag in enumerate(argv[:-1]) if flag == "--tmpfs" and argv[i + 1] == tmp]
    assert tmpfs, "/tmp is not a private tmpfs"
    first = tmpfs[0]
    for i, flag in enumerate(argv[:-2]):
        if flag in ("--ro-bind", "--bind") and argv[i + 2] in (str(read), str(write)):
            assert i > first, f"{argv[i + 2]} bound before the private /tmp hides it"


@settings(max_examples=_EXAMPLES, deadline=None)
@given(st.from_regex(r"tests/[a-z][a-z0-9_]{0,8}\.py", fullmatch=True), st.sampled_from("\n"))
def test_parse_verifier_refuses_a_target_with_a_trailing_newline(target: str, tail: str) -> None:
    """A target pattern must match whole: "tests/x.py\\n" is not "tests/x.py"."""
    verifiers = _import("cairnwork.verifiers")
    parse = verifiers.parse_verifier
    assert parse("pytest", ["python3", "-m", "pytest", target]).targets == (target,)
    with pytest.raises(verifiers.VerifierRejected):
        parse("pytest", ["python3", "-m", "pytest", target + tail])
