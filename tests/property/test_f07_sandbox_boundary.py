"""F07 sandbox boundary properties.

Family: F07 (bwrap/seatbelt/confined/recovery). Common rule: for any mount, mask, and
child-process combination, read roots stay visible, writes stay inside declared roots, and
children cannot make execute hang.

Historical sources: 961a1c5c (#378, PR #395) rejected bwrap credential masks over read roots;
f01ab36e (#391, PR #472) ordered private trees before declared write mounts;
43ddac29 (#1997, PR #1998) added a narrowly scoped Seatbelt system read;
5566e5f5 (#499, PR #1162) bounded execute when a descendant retained stdout;
13461cd2 (#1849, PR #1858) bounded process-sweep scope; 39101629 (#1796, PR #1800)
made recovery cleanup depend on confirmed process and directory cleanup.

This file exercises the directly callable policy builders and their mount semantics. It
covers the policy properties introduced by 43ddac29, f01ab36e, and 961a1c5c. It does not cover
confined child-process timing or recovery: the child-pipe behavior requires an OS process witness
to test meaningfully, and recovery requires its ledger/notary/journal contract rather than a
standalone pure oracle. Uncovered family members: 13461cd2, 39101629, 22914153, e7a1e95d,
5566e5f5, cf0900b9, c9ea2402, b5fa9008, 632e3d96, fab50aae, 3e0242ed, 1c638114, 972551e0,
e7ae1185, 4e82b5fd. The cited child-pipe, process-sweep, and recovery changes need dedicated
integration witnesses.
"""

from __future__ import annotations

import importlib
import os
import tempfile
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

_TARGET_MODULES = {"cairnwork", "cairnwork_sandbox"}


def _need() -> tuple[Any, Any]:
    """Load the existing source modules; only parent-mode may skip their absence."""
    try:
        sandbox = importlib.import_module("cairnwork_sandbox")
        seatbelt = importlib.import_module("cairnwork_sandbox.seatbelt")
    except ModuleNotFoundError as exc:
        if os.environ.get("PROP_PARENT_MODE") == "1" and exc.name in _TARGET_MODULES:
            pytest.skip(f"target module unavailable in parent checkout: {exc.name}")
        raise
    return sandbox, seatbelt


_COMPONENT = st.text(alphabet="abcdefghijklmnopqrstuvwxyz0123456789_-", min_size=1, max_size=12)


@settings(max_examples=25, deadline=None)
@given(_COMPONENT)
def test_bwrap_rejects_any_generated_read_root_below_a_credential_mask(
    suffix: str,
) -> None:
    """An existing credential mask must not silently cover any descendant read root."""
    _sandbox, _seatbelt = _need()
    bwrap = importlib.import_module("cairnwork_sandbox.bwrap")
    error = importlib.import_module("cairnwork_sandbox.backend").SandboxError
    with tempfile.TemporaryDirectory(prefix="f07-home-") as temporary:
        home = Path(temporary) / "home"
        cred = home / ".config"
        read = cred / "generated" / suffix
        read.mkdir(parents=True)
        try:
            bwrap.BACKEND.policy((read,), (), home=home)
        except error as exc:
            assert "read root" in str(exc)
        else:
            raise AssertionError(f"credential mask hid generated read root {read}")


@settings(max_examples=25, deadline=None)
@given(_COMPONENT, _COMPONENT)
def test_bwrap_declared_write_mount_wins_over_read_only_root(
    read_name: str,
    write_name: str,
) -> None:
    """The generated write root's final mount is writable, while the host root is read-only."""
    _sandbox, _seatbelt = _need()
    bwrap = importlib.import_module("cairnwork_sandbox.bwrap")
    with tempfile.TemporaryDirectory(prefix="f07-roots-") as temporary:
        base = Path(temporary).resolve()
        home = base / "home"
        read = base / f"read-{read_name}"
        write = base / f"write-{write_name}"
        home.mkdir()
        read.mkdir()
        write.mkdir()
        argv = bwrap.BACKEND.policy((read,), (write,), home=home).text.splitlines()

    assert _last_mount(argv, "/") == ("--ro-bind", "/")
    assert _last_mount(argv, str(write)) == ("--bind", str(write))
    assert _last_mount(argv, str(read)) != ("--bind", str(read))
    assert _effective_mount(argv, str(read))[0] in _READ_ONLY_FLAGS
    write_mount = next(
        index
        for index, flag in enumerate(argv[:-2])
        if flag == "--bind" and argv[index + 2] == str(write)
    )
    assert all(
        index < write_mount
        for index, flag in enumerate(argv[:-1])
        if flag == "--tmpfs" and _is_ancestor(argv[index + 1], str(write))
    )


@settings(max_examples=25, deadline=None)
@given(_COMPONENT, _COMPONENT)
def test_seatbelt_generated_roots_are_in_their_distinct_access_sets(
    read_name: str,
    write_name: str,
) -> None:
    """Generated read and write roots appear in their respective default-deny profile rules."""
    _sandbox, seatbelt = _need()
    with tempfile.TemporaryDirectory(prefix="f07-seatbelt-") as temporary:
        base = Path(temporary).resolve()
        home = base / "home"
        read = base / f"read-{read_name}"
        write = base / f"write-{write_name}"
        home.mkdir()
        read.mkdir()
        write.mkdir()
        with (
            patch.object(seatbelt, "_local_directory_only", return_value=False),
            patch.object(seatbelt, "developer_dirs", return_value=()),
        ):
            profile = seatbelt.build_profile((read,), (write,), home=home).text

    read_rules, write_rules = _profile_access_sections(profile)
    assert f'(subpath "{read}")' in read_rules
    assert f'(subpath "{write}")' in read_rules
    assert f'(subpath "{write}")' in write_rules
    assert f'(subpath "{read}")' not in write_rules
    assert '(literal "/private/etc/apache2/mime.types")' in read_rules


def _last_mount(argv: list[str], target: str) -> tuple[str, str] | None:
    """Return the kind and source of the last bind-like mount for a target path."""
    mounts: list[tuple[str, str]] = []
    for index, flag in enumerate(argv[:-2]):
        if flag in {"--bind", "--ro-bind"} and argv[index + 2] == target:
            mounts.append((flag, argv[index + 1]))
    return mounts[-1] if mounts else None


_BIND_FLAGS = {"--bind", "--ro-bind", "--bind-try", "--ro-bind-try", "--dev-bind"}
_READ_ONLY_FLAGS = {"--ro-bind", "--ro-bind-try"}


def _effective_mount(argv: list[str], target: str) -> tuple[str, str]:
    """Resolve the final mount covering target: exact or ancestor destination, last wins."""
    covering = [
        (flag, argv[index + 2])
        for index, flag in enumerate(argv[:-2])
        if flag in _BIND_FLAGS and _is_ancestor(argv[index + 2], target)
    ]
    assert covering, f"no mount covers {target}"
    return covering[-1]


def _is_ancestor(root: str, path: str) -> bool:
    """Whether a mount at root can replace path or one of its parent directories."""
    return path == root or path.startswith(root.rstrip("/") + "/")


def _profile_access_sections(profile: str) -> tuple[str, str]:
    """Extract allow-list bodies so assertions inspect effective rule placement."""
    read_start = profile.index("(allow file-read*")
    write_start = profile.index("(allow file-write*", read_start)
    deny_start = profile.index("(deny file-read* file-write*", write_start)
    return profile[read_start:write_start], profile[write_start:deny_start]
