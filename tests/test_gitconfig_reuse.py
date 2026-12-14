"""A reused configuration listing equals a fresh one after any change to a file git reads.

gitcmd lists the configuration before each git command to turn declared hooks and filters off
(#737); gitconfig_reuse keeps that listing while its files are unchanged. Each case caches a
listing, changes one input, and compares the next result with a fresh listing.
"""

from __future__ import annotations

import os
import subprocess
import sys
from collections import OrderedDict
from pathlib import Path
from unittest import mock

import pytest

from cairnwork import confined, gitcmd, gitconfig_reuse

HOOK = "hook.m.enabled=false"


@pytest.fixture(autouse=True)
def _empty(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gitconfig_reuse, "_listings", OrderedDict())
    monkeypatch.setattr(gitconfig_reuse, "_config_files", {})
    monkeypatch.setattr(gitconfig_reuse, "_more", set())


@pytest.fixture
def listings(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    seen: list[list[str]] = []
    real = gitcmd.subprocess.run

    def run(argv, **kw):
        if "--list" in argv:
            seen.append(argv)
        return real(argv, **kw)

    monkeypatch.setattr(gitcmd.subprocess, "run", run)
    return seen


def _env(home: Path) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.pop("XDG_CONFIG_HOME", None)
    return {**env, "HOME": str(home)}


def _git(env: dict[str, str], *args: str) -> None:
    subprocess.run(["git", *args], check=True, env=env, capture_output=True)


def _repo(tmp_path: Path) -> tuple[Path, dict[str, str]]:
    home, repo = tmp_path / "home", tmp_path / "r"
    home.mkdir()
    env = _env(home)
    _git(env, "init", "-q", "--template=", str(repo))
    _git(env, "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q",
         "--allow-empty", "-m", "a")  # fmt: skip
    return repo, env


HOOK_TEXT = '[hook "m"]\n\tcommand = true\n\tevent = pre-commit\n'


def _hook(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as f:
        f.write(HOOK_TEXT)


def _fresh(repo: Path, env: dict[str, str]) -> tuple[str, ...]:
    with mock.patch.object(gitconfig_reuse, "reuse", lambda *a: None):
        return gitcmd.config_execution_off(repo, env)


def _cached(repo: Path, env: dict[str, str]) -> tuple[str, ...]:
    got = gitcmd.config_execution_off(repo, env)  # learns git var's files
    for _ in range(2):  # learns a vendor's built-in origin (Apple git), then keeps
        got = gitcmd.config_execution_off(repo, env)
    assert gitconfig_reuse.reuse(gitcmd.git_executable(), repo, {**env, "LC_ALL": "C"}) == got
    return got


def test_an_unchanged_repository_is_listed_twice_then_reused(tmp_path, listings) -> None:
    repo, env = _repo(tmp_path)
    _hook(repo / ".git" / "config")
    # 1: learns git var's files; 2: learns a vendor's built-in origin (Apple git) or is kept
    results = [gitcmd.config_execution_off(repo, env) for _ in range(3)]
    listed = len(listings)
    results += [gitcmd.config_execution_off(repo, env) for _ in range(3)]
    assert listed <= 3 and len(listings) == listed and HOOK in results[0]
    assert len(set(results)) == 1


def _gitfile(repo: Path, env: dict[str, str]) -> None:
    other = repo.parent / "other"
    _git(env, "init", "-q", "--template=", str(other))
    _hook(other / ".git" / "config")
    (repo / ".git").rename(repo.parent / "moved")
    (repo / ".git").write_text(f"gitdir: {other / '.git'}\n")


MUTATIONS = {
    "local config": lambda repo, env: _hook(repo / ".git" / "config"),
    "global file created": lambda repo, env: _hook(Path(env["HOME"]) / ".gitconfig"),
    "xdg file created": lambda repo, env: _hook(Path(env["HOME"]) / ".config/git/config"),
    "config.worktree created": lambda repo, env: _hook(repo / ".git" / "config.worktree"),
    ".git replaced by a gitfile": _gitfile,
    "HEAD made invalid": lambda repo, env: (repo / ".git" / "HEAD").write_text("junk\n"),
}


@pytest.mark.parametrize("change", sorted(MUTATIONS))
def test_a_change_to_any_file_git_reads_is_seen(tmp_path, change) -> None:
    repo, env = _repo(tmp_path)
    if change == "config.worktree created":
        _git(env, "-C", str(repo), "config", "extensions.worktreeConfig", "true")
    assert HOOK not in _cached(repo, env)
    MUTATIONS[change](repo, env)
    got = gitcmd.config_execution_off(repo, env)
    assert got == _fresh(repo, env)
    assert change == "HEAD made invalid" or HOOK in got


def test_a_same_size_rewrite_with_the_old_mtime_is_seen(tmp_path) -> None:
    repo, env = _repo(tmp_path)
    config = repo / ".git" / "config"
    text = config.read_text()
    config.write_text(text + "#" * (len(HOOK_TEXT) - 1) + "\n")
    before = config.stat()
    assert HOOK not in _cached(repo, env)
    config.write_text(text + HOOK_TEXT)
    assert config.stat().st_size == before.st_size
    os.utime(config, ns=(before.st_atime_ns, before.st_mtime_ns))
    assert HOOK in gitcmd.config_execution_off(repo, env)


REWRITE = """import os, sys
path, text = sys.argv[1], sys.argv[2]
st = os.stat(path)
with open(path, "r+") as f:
    f.write(text)
os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))
"""


def test_a_rewrite_inside_a_confined_run_is_seen(tmp_path) -> None:
    root = tmp_path.resolve()
    repo, env = _repo(root)
    config = repo / ".git" / "config"
    text = config.read_text()
    config.write_text(text + "#" * (len(HOOK_TEXT) - 1) + "\n")
    assert HOOK not in _cached(repo, env)
    run_env = {**os.environ, confined.RUN_TOKEN_VAR: "t-reuse"}
    argv = [sys.executable, "-c", REWRITE, str(config), text + HOOK_TEXT]
    code, timed_out, _ = confined.execute(
        argv, repo, run_env, 30, root / "run.log", scope_roots=(root,)
    )
    assert (code, timed_out) == (0, False)
    got = gitcmd.config_execution_off(repo, env)
    assert HOOK in got and got == _fresh(repo, env)


def test_a_linked_worktree_sees_the_common_config(tmp_path) -> None:
    repo, env = _repo(tmp_path)
    tree = tmp_path / "w"
    _git(env, "-C", str(repo), "worktree", "add", "-q", str(tree))
    assert HOOK not in _cached(tree, env)
    _hook(repo / ".git" / "config")
    assert HOOK in gitcmd.config_execution_off(tree, env)


def test_a_listing_with_an_include_is_never_reused(tmp_path, listings) -> None:
    repo, env = _repo(tmp_path)
    extra = tmp_path / "extra.cfg"
    _git(env, "-C", str(repo), "config", "include.path", str(extra))
    for _ in range(3):
        assert HOOK not in gitcmd.config_execution_off(repo, env)
    assert len(listings) == 3
    _hook(extra)  # a file no listing read before
    assert HOOK in gitcmd.config_execution_off(repo, env)


def test_a_global_file_over_the_size_cap_is_never_reused(tmp_path, listings) -> None:
    repo, env = _repo(tmp_path)
    (Path(env["HOME"]) / ".gitconfig").write_text("#" * (gitconfig_reuse._MAX_FILE + 1) + "\n")
    for _ in range(3):
        gitcmd.config_execution_off(repo, env)
    assert len(listings) == 3


def test_a_fifo_at_a_global_path_is_not_fingerprinted(tmp_path) -> None:
    repo, env = _repo(tmp_path)
    gitcmd.config_execution_off(repo, env)  # learns the files while the path is absent
    os.mkfifo(Path(env["HOME"]) / ".gitconfig")  # opened without blocking, never read
    assert gitconfig_reuse.watch(gitcmd.git_executable(), repo, {**env, "LC_ALL": "C"}) is None


def test_an_origin_no_plan_names_is_watched_from_then_on(tmp_path, monkeypatch) -> None:
    repo, env = _repo(tmp_path)
    home = Path(env["HOME"])
    (home / ".gitconfig").write_text("[x]\n\ty = 1\n")
    real = gitconfig_reuse._learn_files

    def without_global(exe, env):  # as if git var had not named the global file
        real(exe, env)
        key = gitconfig_reuse._var_key(exe, env)
        files = gitconfig_reuse._config_files.get(key, ())
        gitconfig_reuse._config_files[key] = tuple(f for f in files if str(home) not in f)

    monkeypatch.setattr(gitconfig_reuse, "_learn_files", without_global)
    gitcmd.config_execution_off(repo, env)  # learns the (filtered) files
    gitcmd.config_execution_off(repo, env)  # reports the global file as an origin
    assert os.path.realpath(home / ".gitconfig") in gitconfig_reuse._more
    assert HOOK not in _cached(repo, env)
    _hook(home / ".gitconfig")
    assert HOOK in gitcmd.config_execution_off(repo, env)


@pytest.mark.parametrize(
    "output",
    [["file:/x", "k"], ["file:/x", "k", "file:/y", ""], ["command line:", "k", ""]],
)
def test_output_that_is_not_file_origin_pairs_is_not_kept(tmp_path, output) -> None:
    repo, env = _repo(tmp_path)
    exe, env = gitcmd.git_executable(), {**env, "LC_ALL": "C"}
    gitconfig_reuse._learn_files(exe, env)
    before = gitconfig_reuse.watch(exe, repo, env)
    assert before is not None
    gitconfig_reuse.keep(before, exe, repo, env, output, ())
    assert not gitconfig_reuse._listings


def _root_repository(repo: Path, env: dict[str, str]) -> None:
    for name in ("objects", "refs"):
        (repo / name).mkdir()
    (repo / "HEAD").write_text("ref: refs/heads/main\n")
    _hook(repo / "config")  # git reads it once .git stops being a repository


def _parent_repository(repo: Path, env: dict[str, str]) -> None:
    _git(env, "init", "-q", "--template=", str(repo.parent))
    _hook(repo.parent / ".git" / "config")


def _deny_search(path: Path) -> None:
    if sys.platform != "darwin":
        pytest.skip("macOS ACL")
    subprocess.run(["/bin/chmod", "+a", "everyone deny search", str(path)], check=True)


FOUND = {"the worktree root": _root_repository, "a parent repository": _parent_repository}
UNFIT = {  # each leaves .git no longer a repository to git, so it looks elsewhere
    "objects mode 0600": lambda dot: (dot / "objects").chmod(0o600),
    "refs mode 0600": lambda dot: (dot / "refs").chmod(0o600),
    ".git mode 0600": lambda dot: dot.chmod(0o600),
    "objects ACL denies search": lambda dot: _deny_search(dot / "objects"),
}


@pytest.mark.parametrize("found", sorted(FOUND))
@pytest.mark.parametrize("unfit", sorted(UNFIT))
def test_git_finding_another_repository_is_seen(tmp_path, request, unfit, found) -> None:
    repo, env = _repo(tmp_path)
    dot = repo / ".git"
    FOUND[found](repo, env)  # present while .git is a repository: git does not read it yet
    assert HOOK not in _cached(repo, env)
    request.addfinalizer(lambda: _restore(dot))
    UNFIT[unfit](dot)
    got = gitcmd.config_execution_off(repo, env)
    assert HOOK in got and got == _fresh(repo, env)


def _restore(dot: Path) -> None:
    for path in (dot, dot / "objects", dot / "refs"):
        path.chmod(0o755)
        if sys.platform == "darwin":
            subprocess.run(["/bin/chmod", "-N", str(path)], check=False)


@pytest.mark.parametrize("name", ["GIT_DIR", "GIT_COMMON_DIR", "GIT_OBJECT_DIRECTORY"])
def test_an_environment_that_moves_the_repository_is_never_planned(tmp_path, name) -> None:
    repo, env = _repo(tmp_path)
    exe, env = gitcmd.git_executable(), {**env, "LC_ALL": "C", name: str(tmp_path / "x")}
    gitconfig_reuse._learn_files(exe, env)
    assert gitconfig_reuse.watch(exe, repo, env) is None


@pytest.mark.parametrize("unfit", sorted(UNFIT))
def test_a_listing_from_another_repository_is_never_reused(tmp_path, request, listings, unfit):
    repo, env = _repo(tmp_path)  # what that repository's own discovery reads is not watched
    _root_repository(repo, env)
    request.addfinalizer(lambda: _restore(repo / ".git"))
    UNFIT[unfit](repo / ".git")
    for _ in range(5):  # learn git var's files, learn an origin, then would keep
        assert HOOK in gitcmd.config_execution_off(repo, env)
    assert len(listings) == 5
