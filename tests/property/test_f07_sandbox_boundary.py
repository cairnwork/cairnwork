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
import posixpath
import tempfile
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

_TARGET_MODULES = {"cairnwork", "cairnwork_sandbox"}
_EXAMPLES = int(os.environ.get("PROP_MAX_EXAMPLES", "25"))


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


@settings(max_examples=_EXAMPLES, deadline=None)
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


@settings(max_examples=_EXAMPLES, deadline=None)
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
    assert _is_ro(argv, str(read))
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


@settings(max_examples=_EXAMPLES, deadline=None)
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


# The oracle supports ONE closed subset of bwrap argv; anything else raises
# AssertionError("unsupported oracle input: ...") instead of guessing.
# Class 1, bind-like mounts: option -> (argument count, destination index, access class).
_BIND_OPTIONS: dict[str, tuple[int, int, str]] = {
    "--bind": (2, 1, "w"),
    "--bind-try": (2, 1, "w"),
    "--dev-bind": (2, 1, "w"),
    "--dev-bind-try": (2, 1, "w"),
    "--bind-fd": (2, 1, "w"),
    "--bind-data": (2, 1, "w"),
    "--ro-bind": (2, 1, "ro"),
    "--ro-bind-try": (2, 1, "ro"),
    "--ro-bind-fd": (2, 1, "ro"),
    "--ro-bind-data": (2, 1, "ro"),
    "--remount-ro": (1, 0, "remount"),
}
# Class 2, namespace-altering mounts: accepted only when their destination is unrelated to the
# queried path (not equal, ancestor or descendant); otherwise path resolution is ambiguous.
_ALTERING_OPTIONS: dict[str, tuple[int, int]] = {
    "--tmpfs": (1, 0),
    "--dir": (1, 0),
    "--dev": (1, 0),
    "--proc": (1, 0),
    "--mqueue": (1, 0),
    "--tmp-overlay": (1, 0),
    "--ro-overlay": (1, 0),
    "--overlay": (3, 2),
    "--file": (2, 1),
}
# Class 3, always unsupported (more argv from an fd; aliases inside the tree).
_UNSUPPORTED_OPTIONS = {"--args", "--symlink"}
# Class 4, harmless non-mount options and their argument counts.
_INERT_ARITY = {
    "--unshare-all": 0, "--unshare-user": 0, "--unshare-user-try": 0, "--unshare-pid": 0,
    "--unshare-net": 0, "--unshare-ipc": 0, "--unshare-uts": 0, "--unshare-cgroup": 0,
    "--unshare-cgroup-try": 0, "--share-net": 0, "--new-session": 0, "--die-with-parent": 0,
    "--disable-userns": 0, "--assert-userns-disabled": 0, "--clearenv": 0, "--as-pid-1": 0,
    "--not-a-security-boundary": 0, "--level-prefix": 0, "--help": 0, "--version": 0,
    "--cap-drop": 1, "--cap-add": 1, "--perms": 1, "--size": 1, "--unsetenv": 1,
    "--chdir": 1, "--hostname": 1, "--uid": 1, "--gid": 1, "--umask": 1, "--seccomp": 1,
    "--add-seccomp-fd": 1, "--block-fd": 1, "--userns-block-fd": 1, "--overlay-src": 1,
    "--lock-file": 1, "--sync-fd": 1, "--info-fd": 1, "--json-status-fd": 1, "--userns": 1,
    "--userns2": 1, "--pidns": 1, "--exec-label": 1, "--file-label": 1, "--argv0": 1,
    "--setenv": 2, "--chmod": 2,
}  # fmt: skip
_READ_ONLY_FLAGS = {n for n, (_c, _d, kind) in _BIND_OPTIONS.items() if kind == "ro"}
_WRITABLE_BINDS = sorted(
    ["--bind", "--bind-try", "--dev-bind", "--dev-bind-try", "--bind-fd", "--bind-data"]
)


def _unsupported(reason: str) -> AssertionError:
    return AssertionError(f"unsupported oracle input: {reason}")


def _check_path(path: str, what: str) -> None:
    """Accept only normalized absolute paths: no relative, "..", "//" or trailing slash."""
    ok = path == "/" or (
        path.startswith("/") and not path.startswith("//") and posixpath.normpath(path) == path
    )
    if not ok:
        raise _unsupported(f"{what} {path!r} is not a normalized absolute path")


def _effective_mount(argv: list[str], target: str) -> tuple[str, str]:
    """Return the (flag, destination) of the final mount covering target, in argv order.

    A later bind-like mount on an ancestor hides everything earlier below it. A --remount-ro
    only changes the mount it names. Paths are compared literally, never via the host.
    """
    _check_path(target, "queried path")
    state: tuple[str, str] | None = None
    index = 0
    while index < len(argv) and argv[index] != "--":
        flag = argv[index]
        if flag in _UNSUPPORTED_OPTIONS:
            raise _unsupported(f"option {flag}")
        if flag in _BIND_OPTIONS:
            count, dest_index, kind = _BIND_OPTIONS[flag]
        elif flag in _ALTERING_OPTIONS:
            count, dest_index = _ALTERING_OPTIONS[flag]
            kind = "altering"
        elif flag in _INERT_ARITY:
            index += 1 + _INERT_ARITY[flag]
            continue
        else:
            raise _unsupported(f"unknown bwrap option {flag!r}")
        if index + count > len(argv) - 1:
            raise _unsupported(f"truncated arguments for {flag}")
        dest = argv[index + 1 + dest_index]
        _check_path(dest, f"{flag} destination")
        index += 1 + count
        if kind == "altering":
            if _is_ancestor(dest, target) or _is_ancestor(target, dest):
                raise _unsupported(f"{flag} {dest!r} alters the namespace around {target!r}")
        elif kind == "remount":
            if state is not None and state[1] == dest:
                state = ("--ro-bind", dest)
        elif _is_ancestor(dest, target):
            state = (flag, dest)
    assert state is not None, f"no mount covers {target}"
    return state


def _is_ancestor(root: str, path: str) -> bool:
    """Whether a mount at root covers path."""
    return path == root or path.startswith(root.rstrip("/") + "/")


def _bind_argv(flag: str, dest: str, read: str) -> list[str]:
    """Read-only root, read root bound read-only, then flag mounted at dest."""
    count, dest_index, _kind = _BIND_OPTIONS[flag]
    args = ["/src"] * count
    args[dest_index] = dest
    return ["--ro-bind", "/", "/", "--ro-bind", read, read, flag, *args, "--", "true"]


def _is_ro(argv: list[str], target: str) -> bool:
    return _effective_mount(argv, target)[0] in _READ_ONLY_FLAGS


@pytest.mark.parametrize("flag", _WRITABLE_BINDS)
def test_oracle_writable_ancestor_bind_is_not_read_only(flag: str) -> None:
    assert not _is_ro(_bind_argv(flag, "/base", "/base/read"), "/base/read/file")
    assert not _is_ro(_bind_argv(flag, "/base/read", "/base/read"), "/base/read")


@pytest.mark.parametrize("flag", sorted(_READ_ONLY_FLAGS | {"--remount-ro"}))
def test_oracle_read_only_forms_and_order(flag: str) -> None:
    argv = ["--bind", "/base", "/base", "--ro-bind", "/base/read", "/base/read", "--", "x"]
    assert _is_ro(argv, "/base/read/f")
    assert not _is_ro(["--ro-bind", "/b/r", "/b/r", "--bind", "/b", "/b"], "/b/r")
    argv = ["--bind", "/b", "/b", "--remount-ro", "/b"]
    assert _is_ro(argv, "/b/r")
    assert not _is_ro([*argv, "--bind", "/b/r", "/b/r"], "/b/r")
    assert not _is_ro(["--bind", "/b", "/b", "--remount-ro", "/c"], "/b/r")
    if flag != "--remount-ro":
        assert _is_ro(_bind_argv(flag, "/base", "/base/read"), "/base/read")


@pytest.mark.parametrize("flag", sorted(_ALTERING_OPTIONS))
@pytest.mark.parametrize("dest", ["/base", "/base/read", "/base/read/deep"])
def test_oracle_rejects_altering_mount_related_to_target(flag: str, dest: str) -> None:
    count, dest_index = _ALTERING_OPTIONS[flag]
    args = ["/src"] * count
    args[dest_index] = dest
    argv = ["--ro-bind", "/", "/", flag, *args, "--ro-bind", "/base/read", "/base/read"]
    with pytest.raises(AssertionError, match="unsupported oracle input"):
        _effective_mount(argv, "/base/read")


@pytest.mark.parametrize("flag", sorted(_ALTERING_OPTIONS))
def test_oracle_accepts_unrelated_altering_mount(flag: str) -> None:
    count, dest_index = _ALTERING_OPTIONS[flag]
    args = ["/src"] * count
    args[dest_index] = "/elsewhere"
    argv = ["--ro-bind", "/base/read", "/base/read", flag, *args, "--", "x"]
    assert _is_ro(argv, "/base/read/f")


def test_oracle_rejects_codex_symlink_bind_counterexample() -> None:
    argv = [
        "--tmpfs", "/f07-base",
        "--symlink", "/f07-safe", "/f07-base/link",
        "--ro-bind", "/f07-ro", "/f07-base/link/read",
        "--bind", "/f07-writable", "/f07-safe/read",
    ]  # fmt: skip
    with pytest.raises(AssertionError, match="unsupported oracle input"):
        _effective_mount(argv, "/f07-base/link/read/file")
    with pytest.raises(AssertionError, match="unsupported oracle input"):
        _effective_mount(["--symlink", "/a", "/elsewhere", "--ro-bind", "/r", "/r"], "/r")


@pytest.mark.parametrize("option", ["--args", "--symlink"])
def test_oracle_rejects_always_unsupported_options(option: str) -> None:
    with pytest.raises(AssertionError, match=f"unsupported oracle input: option {option}"):
        _effective_mount(["--ro-bind", "/", "/", option, "3"], "/x")


@pytest.mark.parametrize("flag", sorted(_INERT_ARITY))
def test_oracle_skips_inert_options_by_exact_arity(flag: str) -> None:
    args = ["--bind"] * _INERT_ARITY[flag]
    argv = ["--ro-bind", "/r", "/r", flag, *args, "--ro-bind", "/r/x", "/r/x"]
    assert _effective_mount(argv, "/r/x/y") == ("--ro-bind", "/r/x")


def test_oracle_rejects_unknown_option_and_truncation() -> None:
    with pytest.raises(AssertionError, match="unsupported oracle input: unknown bwrap option"):
        _effective_mount(["--brand-new-mount", "a", "b"], "/x")
    with pytest.raises(AssertionError, match="unsupported oracle input: truncated"):
        _effective_mount(["--ro-bind", "/x"], "/x")


@pytest.mark.parametrize(
    "bad", ["relative/p", "", "/a/../b", "/a/./b", "//a", "/a//b", "/a/", "./a", "/.."]
)
def test_oracle_rejects_non_normalized_paths(bad: str) -> None:
    ok = ["--ro-bind", "/", "/"]
    with pytest.raises(AssertionError, match="unsupported oracle input"):
        _effective_mount(ok, bad)
    with pytest.raises(AssertionError, match="unsupported oracle input"):
        _effective_mount(["--ro-bind", "/", bad], "/x")
    with pytest.raises(AssertionError, match="unsupported oracle input"):
        _effective_mount(["--tmpfs", bad, *ok], "/x")


@pytest.mark.parametrize("good", ["/", "/a", "/a/b-c_d", "/a.b/.hidden"])
def test_oracle_accepts_normalized_paths(good: str) -> None:
    assert _is_ro(["--ro-bind", "/", good, "--", "x"], good)
    assert _is_ro(["--ro-bind", "/", "/"], good)


@settings(max_examples=_EXAMPLES, deadline=None)
@given(_COMPONENT, _COMPONENT, st.sampled_from(_WRITABLE_BINDS))
def test_oracle_real_policy_is_read_only_and_writable_ancestor_flips_it(
    read_name: str, write_name: str, flag: str
) -> None:
    """The real builder output is read-only; any appended writable ancestor mount is not."""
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
    assert _is_ro(argv, str(read))
    for ancestor in (str(base), str(read)):
        assert not _is_ro(_with_mount(argv, flag, ancestor), str(read))


def _with_mount(argv: list[str], flag: str, dest: str) -> list[str]:
    count, dest_index, _kind = _BIND_OPTIONS[flag]
    args = ["/src"] * count
    args[dest_index] = dest
    if "--" in argv:
        cut = argv.index("--")
        return [*argv[:cut], flag, *args, *argv[cut:]]
    return [*argv, flag, *args]


def _profile_access_sections(profile: str) -> tuple[str, str]:
    """Extract the read and write allow-list bodies."""
    read_start = profile.index("(allow file-read*")
    write_start = profile.index("(allow file-write*", read_start)
    deny_start = profile.index("(deny file-read* file-write*", write_start)
    return profile[read_start:write_start], profile[write_start:deny_start]
