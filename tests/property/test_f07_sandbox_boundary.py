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


# bwrap option -> (argument count, index of the destination argument or None, access class).
# "w" replaces the destination with something the sandbox may write; "ro" with a read-only view.
_MOUNT_OPTIONS: dict[str, tuple[int, int, str]] = {
    "--bind": (2, 1, "w"),
    "--bind-try": (2, 1, "w"),
    "--dev-bind": (2, 1, "w"),
    "--dev-bind-try": (2, 1, "w"),
    "--bind-fd": (2, 1, "w"),
    "--bind-data": (2, 1, "w"),
    "--tmpfs": (1, 0, "w"),
    "--dir": (1, 0, "w"),
    "--dev": (1, 0, "w"),
    "--proc": (1, 0, "w"),
    "--mqueue": (1, 0, "w"),
    "--tmp-overlay": (1, 0, "w"),
    "--overlay": (3, 2, "w"),
    "--file": (2, 1, "w"),
    "--symlink": (2, 1, "w"),
    "--ro-bind": (2, 1, "ro"),
    "--ro-bind-try": (2, 1, "ro"),
    "--ro-bind-fd": (2, 1, "ro"),
    "--ro-bind-data": (2, 1, "ro"),
    "--ro-overlay": (1, 0, "ro"),
    "--remount-ro": (1, 0, "remount"),
}
_NON_MOUNT_ARITY = {
    "--unshare-all": 0,
    "--unshare-user": 0,
    "--unshare-user-try": 0,
    "--unshare-pid": 0,
    "--unshare-net": 0,
    "--unshare-ipc": 0,
    "--unshare-uts": 0,
    "--unshare-cgroup": 0,
    "--unshare-cgroup-try": 0,
    "--share-net": 0,
    "--new-session": 0,
    "--die-with-parent": 0,
    "--disable-userns": 0,
    "--assert-userns-disabled": 0,
    "--clearenv": 0,
    "--cap-drop": 1,
    "--cap-add": 1,
    "--perms": 1,
    "--size": 1,
    "--setenv": 2,
    "--unsetenv": 1,
    "--chdir": 1,
    "--hostname": 1,
    "--uid": 1,
    "--gid": 1,
    "--chmod": 2,
    "--seccomp": 1,
    "--overlay-src": 1,
    "--lock-file": 1,
    "--sync-fd": 1,
    "--info-fd": 1,
    "--json-status-fd": 1,
    "--userns": 1,
    "--userns2": 1,
    "--pidns": 1,
    "--exec-label": 1,
    "--file-label": 1,
    "--argv0": 1,
}
_READ_ONLY_FLAGS = {name for name, (_n, _d, kind) in _MOUNT_OPTIONS.items() if kind == "ro"}
_WRITABLE_FLAGS = {name for name, (_n, _d, kind) in _MOUNT_OPTIONS.items() if kind == "w"}


def _mounts(argv: list[str]) -> list[tuple[str, str]]:
    """Parse argv by option arity into ordered (flag, destination) mounts; stop at "--"."""
    mounts: list[tuple[str, str]] = []
    index = 0
    while index < len(argv) and argv[index] != "--":
        flag = argv[index]
        if flag in _MOUNT_OPTIONS:
            count, dest, _kind = _MOUNT_OPTIONS[flag]
            mounts.append((flag, argv[index + 1 + dest]))
        elif flag not in _NON_MOUNT_ARITY:
            raise AssertionError(f"unknown bwrap option {flag!r}: classify it before trusting it")
        else:
            count = _NON_MOUNT_ARITY[flag]
        index += 1 + count
    return mounts


def _real(path: str) -> str:
    return os.path.realpath(path)


def _effective_mount(argv: list[str], target: str) -> tuple[str, str]:
    """Resolve the final mount covering target (realpath compare, last covering mount wins).

    A later mount on an ancestor hides everything earlier below it, so it overrides. A
    --remount-ro only changes the mount it names, never a deeper mount made after it.
    """
    real_target = _real(target)
    state: tuple[str, str] | None = None
    for flag, dest in _mounts(argv):
        real_dest = _real(dest)
        if not _is_ancestor(real_dest, real_target):
            continue
        if _MOUNT_OPTIONS[flag][2] == "remount":
            if state is not None and _real(state[1]) == real_dest:
                state = ("--ro-bind", state[1])
            continue
        state = (flag, dest)
    assert state is not None, f"no mount covers {target}"
    return state


def _is_ancestor(root: str, path: str) -> bool:
    """Whether a mount at root can replace path or one of its parent directories."""
    return path == root or path.startswith(root.rstrip("/") + "/")


@pytest.mark.parametrize("flag", sorted(_WRITABLE_FLAGS))
def test_effective_mount_flags_writable_ancestor_as_not_read_only(
    flag: str, tmp_path: Path
) -> None:
    """Deterministic oracle check: every writable ancestor mount defeats the read-only claim."""
    argv = _synthetic_argv(flag, str(tmp_path), str(tmp_path / "read"))
    assert _effective_mount(argv, str(tmp_path / "read"))[0] not in _READ_ONLY_FLAGS


def test_effective_mount_reports_plain_ro_bind_as_read_only(tmp_path: Path) -> None:
    read = tmp_path / "read"
    argv = ["--ro-bind", "/", "/", "--ro-bind", str(tmp_path), str(tmp_path), "--", "x"]
    assert _effective_mount(argv, str(read))[0] in _READ_ONLY_FLAGS
    # an earlier writable ancestor is hidden by the later read-only exact mount
    argv = ["--bind", str(tmp_path), str(tmp_path), "--ro-bind", str(read), str(read)]
    assert _effective_mount(argv, str(read))[0] in _READ_ONLY_FLAGS
    # remount-ro on the mount that covers the target makes it read-only
    argv = ["--bind", str(tmp_path), str(tmp_path), "--remount-ro", str(tmp_path)]
    assert _effective_mount(argv, str(read))[0] in _READ_ONLY_FLAGS


def test_effective_mount_resolves_symlink_alias_ancestor(tmp_path: Path) -> None:
    real = tmp_path / "real"
    (real / "read").mkdir(parents=True)
    alias = tmp_path / "alias"
    alias.symlink_to(real)
    argv = ["--ro-bind", str(real / "read"), str(real / "read"), "--bind", str(alias), str(alias)]
    assert _effective_mount(argv, str(real / "read"))[0] == "--bind"
    # and the alias form of the target is covered by a mount named through the real path
    argv = ["--ro-bind", "/", "/", "--bind", str(real), str(real)]
    assert _effective_mount(argv, str(alias / "read"))[0] == "--bind"


def test_effective_mount_rejects_unknown_option() -> None:
    with pytest.raises(AssertionError, match="unknown bwrap option"):
        _mounts(["--brand-new-mount", "a", "b"])


def _synthetic_argv(flag: str, ancestor: str, read: str) -> list[str]:
    """Read-only root, read root bound read-only, then a writable mount at the ancestor."""
    count, dest, _kind = _MOUNT_OPTIONS[flag]
    args = ["x"] * count
    args[dest] = ancestor
    return ["--ro-bind", "/", "/", "--ro-bind", read, read, flag, *args, "--", "true"]


@settings(max_examples=25, deadline=None)
@given(_COMPONENT, _COMPONENT, st.sampled_from(sorted(_WRITABLE_FLAGS)))
def test_oracle_flags_any_writable_ancestor_appended_to_real_policy(
    read_name: str, write_name: str, flag: str
) -> None:
    """The oracle has teeth: a writable ancestor appended to a real policy is never read-only."""
    _need()
    bwrap = importlib.import_module("cairnwork_sandbox.bwrap")
    with tempfile.TemporaryDirectory(prefix="f07-oracle-") as temporary:
        base = Path(temporary).resolve()
        home = base / "home"
        read = base / f"read-{read_name}"
        write = base / f"write-{write_name}"
        home.mkdir()
        read.mkdir()
        write.mkdir()
        argv = bwrap.BACKEND.policy((read,), (write,), home=home).text.splitlines()
        assert _effective_mount(argv, str(read))[0] in _READ_ONLY_FLAGS
        count, dest, _kind = _MOUNT_OPTIONS[flag]
        args = ["x"] * count
        args[dest] = str(base)
        tampered = [*argv, flag, *args]
        assert _effective_mount(tampered, str(read))[0] not in _READ_ONLY_FLAGS


def _profile_access_sections(profile: str) -> tuple[str, str]:
    """Extract allow-list bodies so assertions inspect effective rule placement."""
    read_start = profile.index("(allow file-read*")
    write_start = profile.index("(allow file-write*", read_start)
    deny_start = profile.index("(deny file-read* file-write*", write_start)
    return profile[read_start:write_start], profile[write_start:deny_start]
