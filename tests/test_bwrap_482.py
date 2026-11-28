"""#482 as policy text (macOS cannot run bwrap): the daemon-socket mask honours account reach, and
the private tree refuses an unbounded number of rebuilt links. Not run on Linux: no real mount."""

# ruff: noqa: F811, F401
import os

import pytest

from cairnwork_sandbox import bwrap, bwrap_private
from cairnwork_sandbox.backend import SandboxError
from tests.test_bwrap_private_trees import _at, _policy, _real, host


@pytest.fixture
def sock(host, monkeypatch):
    rd = host / "home" / ".rd"
    rd.mkdir()
    (rd / "docker.sock").write_text("")
    (host / "run" / "docker.sock").symlink_to(rd / "docker.sock")
    monkeypatch.setattr(bwrap, "_DANGEROUS_SOCKETS", (str(host / "run" / "docker.sock"),))
    return _real(rd / "docker.sock")


def _reach(monkeypatch, answer):
    """answer True: the directory is reachable (None); False: unknown, so nothing is masked ("")."""
    seen = []

    def first_unreachable(d):
        seen.append(d)
        return None if answer else ""

    monkeypatch.setattr(bwrap, "first_unreachable_dir", first_unreachable)
    return seen


def test_reachable_socket_is_masked_in_account_mode(host, sock, monkeypatch):
    seen = _reach(monkeypatch, True)
    assert _at(_policy(host, owner=False), "--ro-bind", "/dev/null", sock) >= 0
    assert os.path.dirname(sock) in seen


def test_unreachable_socket_is_not_masked_in_account_mode(host, sock, monkeypatch):
    _reach(monkeypatch, False)
    assert _at(_policy(host, owner=False), "--ro-bind", "/dev/null", sock) == -1


@pytest.mark.parametrize("answer", [True, False])
def test_owner_mode_always_masks(host, sock, monkeypatch, answer):
    _reach(monkeypatch, answer)
    assert _at(_policy(host, owner=True), "--ro-bind", "/dev/null", sock) >= 0


def _links(host, count):
    (host / "tmp" / "t").write_text("")
    for i in range(count):
        (host / "tmp" / f"l{i}").symlink_to(host / "tmp" / "t")


def test_links_within_the_cap_are_rebuilt(host, monkeypatch):
    monkeypatch.setattr(bwrap_private, "MAX_TMP_LINKS", 5)
    _links(host, 5)
    lines = _policy(host)
    assert sum(1 for line in lines if line == "--symlink") == 5


def test_links_over_the_cap_are_refused(host, monkeypatch):
    monkeypatch.setattr(bwrap_private, "MAX_TMP_LINKS", 5)
    _links(host, 6)
    with pytest.raises(SandboxError, match="more than 5 links"):
        _policy(host)


# --- #1472: an unreachable socket is hidden by masking its first closed directory ----------------


def _closed(monkeypatch, directory):
    """Every directory is enterable except ``directory`` (a real path): the account's view."""
    from cairnwork_sandbox import bwrap_reach

    monkeypatch.setattr(bwrap_reach, "_may_enter", lambda path, info: path != str(directory))


def test_first_unreachable_dir_is_the_first_closed_one_on_the_path(host, monkeypatch):
    from cairnwork_sandbox import bwrap_reach

    deep = host / "home" / "a" / "b"
    deep.mkdir(parents=True)
    _closed(monkeypatch, _real(host / "home" / "a"))
    assert bwrap_reach.first_unreachable_dir(_real(deep)) == _real(host / "home" / "a")
    assert bwrap_reach.first_unreachable_dir(_real(host / "home")) is None


def test_an_unreachable_socket_gets_a_read_only_tmpfs_over_its_closed_directory(
    host, sock, monkeypatch
):
    closed = _real(host / "home")
    _closed(monkeypatch, closed)
    lines = _policy(host, owner=False)
    assert _at(lines, "--ro-bind", "/dev/null", sock) == -1
    assert _at(lines, "--perms", "0555", "--tmpfs", closed) >= 0  # hidden even if the mode opens
    assert _at(lines, "--perms", "0555", "--tmpfs", closed) > _at(lines, "--ro-bind", "/", "/")


def test_owner_mode_never_uses_the_directory_mask(host, sock, monkeypatch):
    _closed(monkeypatch, _real(host / "home"))
    assert "--perms" not in _policy(host, owner=True)


def test_a_closed_directory_over_a_write_root_is_not_masked(host, sock, monkeypatch):
    """Codex round 1: the tmpfs must not hide a root bound above it; that case keeps the skip."""
    work = host / "home" / "work"
    work.mkdir()
    _closed(monkeypatch, _real(host / "home"))
    lines = _policy(host, writes=(work,), owner=False)
    assert "--perms" not in lines
    assert _at(lines, "--ro-bind", "/dev/null", sock) == -1


def test_two_sockets_under_one_closed_directory_share_one_tmpfs(host, sock, monkeypatch):
    other = os.path.join(os.path.dirname(sock), "podman.sock")
    open(other, "w").close()
    monkeypatch.setattr(bwrap, "_DANGEROUS_SOCKETS", (sock, other))
    closed = _real(host / "home")
    _closed(monkeypatch, closed)
    assert _policy(host, owner=False).count(closed) == 1
