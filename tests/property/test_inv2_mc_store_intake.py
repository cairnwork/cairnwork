"""inv2-mc round 2: NC-012/013/016/018/019/022/023/026/033. Real tmp repos; uid cases are
simulated (monkeypatch os.getuid), since a foreign owner needs root or a second user."""

import json
import os
import subprocess

import pytest
from conftest import git

from cairnwork import deferred_data, deferred_store, gitcmd, gitversion, intake_request
from cairnwork.deferred_store import DeferredStore
from cairnwork.gitcmd import GitCommandError
from cairnwork.intake import Intake, IntakeRefused
from cairnwork.issue_github import GitHub
from cairnwork.pipeline import TestCommitRejected

T = 30


# NC-012 : store dir must be ours and 0700 -------------------------------------------------------
def test_nc012_store_dir_ours_and_0700(tmp_path, monkeypatch):
    d = tmp_path / "deferred-tests"
    st = DeferredStore(d)
    with pytest.raises(TestCommitRejected) as e:  # missing
        st.check_dir()
    assert e.value.code == "TEST_STORE_UNSAFE"
    d.mkdir(mode=0o700)
    st.check_dir()
    for mode in (0o755, 0o770, 0o707, 0o750):
        d.chmod(mode)
        with pytest.raises(TestCommitRejected, match="0700"):
            st.check_dir()
    d.chmod(0o700)
    f = tmp_path / "file"
    f.write_text("x")
    with pytest.raises(TestCommitRejected, match="not our directory"):
        DeferredStore(f).check_dir()
    (tmp_path / "ln").symlink_to(d)  # lstat: a symlink to our own 0700 dir is not a directory
    with pytest.raises(TestCommitRejected, match="not our directory"):
        DeferredStore(tmp_path / "ln").check_dir()
    # SIMULATED: a directory another user owns (needs root / a second account to be real)
    me = os.getuid()
    monkeypatch.setattr(deferred_store.os, "getuid", lambda: me + 1)
    with pytest.raises(TestCommitRejected, match="not our directory"):
        st.check_dir()


# NC-013 : bundle shape ---------------------------------------------------------------------------
@pytest.fixture()
def brepo(tmp_path):
    r = tmp_path / "repo"
    r.mkdir()
    git(r, "init", "-q", "-b", "main", "--template=")
    git(r, "config", "user.email", "t@example.invalid")
    git(r, "config", "user.name", "t")
    (r / "a").write_text("1\n")
    git(r, "add", "-A")
    git(r, "commit", "-q", "-m", "base")
    return r


def make_bundle(r, out, *refs):
    subprocess.run(
        ["git", "-C", str(r), "bundle", "create", str(out), *refs],
        check=True,
        capture_output=True,
        timeout=T,
    )


def test_nc013_bundle_with_two_heads_or_a_tag_is_refused(brepo, tmp_path):
    base = git(brepo, "rev-parse", "HEAD")
    git(brepo, "checkout", "-q", "-b", "t1")
    (brepo / "t.py").write_text("x\n")
    git(brepo, "add", "-A")
    git(brepo, "commit", "-q", "-m", "test")
    git(brepo, "branch", "t2")
    two = tmp_path / "two.bundle"
    make_bundle(brepo, two, "t1", "t2", "--not", base)
    zero = tmp_path / "ok.bundle"
    make_bundle(brepo, zero, "t1", "--not", base)
    mirror = tmp_path / "m"
    subprocess.run(
        ["git", "clone", "-q", "--bare", str(brepo), str(mirror)],
        check=True,
        capture_output=True,
        timeout=T,
    )
    store_dir = tmp_path / "state" / "deferred-tests"
    store_dir.mkdir(parents=True, mode=0o700)
    st = DeferredStore(store_dir)
    used = store_dir.parent / "used"
    with pytest.raises(TestCommitRejected) as e:
        st.import_bundle(mirror, two, used)
    assert e.value.code == "TEST_BUNDLE_SHAPE"
    # a tag pointing at a tree object is not a commit head
    tree = git(brepo, "rev-parse", "t1^{tree}")
    git(brepo, "tag", "tt", tree)
    tagb = tmp_path / "tag.bundle"
    try:
        make_bundle(brepo, tagb, "tt")
    except subprocess.CalledProcessError:
        pytest.skip("git refuses to bundle a tree tag")
    with pytest.raises(TestCommitRejected) as e2:
        st.import_bundle(mirror, tagb, used)
    assert e2.value.code.startswith("TEST_") and e2.value.code != "TEST_COMMIT_NOT_ON_BASE"


# NC-016 : data declaration ----------------------------------------------------------------------
MSG = "subject\n\nbody\n\n"


@pytest.mark.parametrize(
    "message,bad",
    [
        (MSG + f"{deferred_data.DATA_TRAILER}: a/b.py", False),
        (MSG + f"{deferred_data.DATA_TRAILER}: a/b.py\r", True),
        (f"subject\n{deferred_data.DATA_TRAILER}: a/b.py", True),  # one paragraph
        (MSG + f"{deferred_data.DATA_TRAILER}: a.py\n{deferred_data.DATA_TRAILER}: b.py", True),
        (f"s\n\n{deferred_data.DATA_TRAILER}: a.py\n\nlater", True),  # not last paragraph
        (MSG + f"{deferred_data.DATA_TRAILER}:", True),  # empty
        (MSG + f"{deferred_data.DATA_TRAILER}: a.py a.py", True),  # duplicate
        (MSG + f"{deferred_data.DATA_TRAILER}: ../x.py", True),  # bad path
    ],
)
def test_nc016_declared_data(message, bad):
    if bad:
        with pytest.raises(TestCommitRejected) as e:
            deferred_data.declared_data(message)
        assert e.value.code == "DATA_DECLARATION"
    else:
        assert deferred_data.declared_data(message) == ("a/b.py",)
    assert deferred_data.declared_data("no trailer here\n") == ()


# NC-018 : gitcmd --------------------------------------------------------------------------------
def test_nc018_timeout_oid_and_failure_class(brepo, tmp_path, monkeypatch):
    for bad in (0, -1, None):
        with pytest.raises(ValueError, match="positive"):
            gitcmd.run_git(brepo, "status", timeout=bad)  # pyright: ignore[reportArgumentType]
    assert gitcmd.OID.fullmatch(gitcmd.hash_blob(brepo, b"abc"))
    with pytest.raises(GitCommandError):
        gitcmd.run_git(brepo, "no-such-subcommand")
    with pytest.raises(GitCommandError):
        gitcmd.run_git(tmp_path / "absent-dir", "status")
    monkeypatch.setattr(
        gitcmd.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, stdout=b"zzz\n")
    )
    with pytest.raises(GitCommandError, match="hash-object returned"):
        gitcmd.hash_blob(brepo, b"abc")


# NC-019 : git without --no-lazy-fetch -----------------------------------------------------------
def test_nc019_old_git_refuses_to_run(tmp_path, monkeypatch):
    fake = tmp_path / "git"
    fake.write_text("#!/bin/sh\nexit 129\n")
    fake.chmod(0o755)
    check = gitversion.require_no_lazy_fetch.__wrapped__
    monkeypatch.setattr(gitversion, "git_executable", lambda: str(fake))
    with pytest.raises(gitversion.GitVersionError, match="refusing to run git"):
        check()
    monkeypatch.setattr(gitversion, "git_executable", lambda: str(tmp_path / "missing"))
    with pytest.raises(gitversion.GitVersionError, match="could not verify"):
        check()
    slow = tmp_path / "slowgit"
    slow.write_text("#!/bin/sh\nsleep 30\n")
    slow.chmod(0o755)
    monkeypatch.setattr(gitversion, "git_executable", lambda: str(slow))
    monkeypatch.setattr(gitversion, "_TIMEOUT", 1)
    with pytest.raises(gitversion.GitVersionError):
        check()
    good = tmp_path / "goodgit"
    good.write_text("#!/bin/sh\nexit 0\n")
    good.chmod(0o755)
    monkeypatch.setattr(gitversion, "git_executable", lambda: str(good))
    check()


# NC-022 / NC-023 : intake config and state ------------------------------------------------------
def cfg(tmp_path, obj):
    s = tmp_path / "state"
    s.mkdir(exist_ok=True, mode=0o700)
    (s / "config.json").write_text(json.dumps(obj))
    return Intake(s)


@pytest.mark.parametrize(
    "obj",
    [
        {"unknown_key": 1},
        {"gh": "relative/gh"},
        {"mirror": 5},
        {"verifier_python": "py"},
        {"model": "a\nb"},
        {"origin_url": "x\ny"},
        {"post_verified_hook_seconds": 1.5},
        {"post_verified_hook_seconds": True},
        {"core_identity": "str"},
        {"test_source": "zip"},
        {"core_url": "http://example.invalid", "core_token_file": "/nonexistent/token"},
        [1, 2],
    ],
)
def test_nc022_bad_config_refused(tmp_path, obj):
    with pytest.raises(IntakeRefused) as e:
        cfg(tmp_path, obj).config()
    assert e.value.code == "BAD_CONFIG"


def test_nc022_bool_defaults_are_strict_and_empty_config_ok(tmp_path):
    from cairnwork.intake import DEFAULT_CONFIG

    assert cfg(tmp_path, {}).config() == DEFAULT_CONFIG
    for key, default in DEFAULT_CONFIG.items():
        if isinstance(default, bool):
            for bad in ("true", 1, "yes", None):
                if bad is None:
                    continue
                with pytest.raises(IntakeRefused) as e:
                    cfg(tmp_path, {key: bad}).config()
                assert e.value.code == "BAD_CONFIG"


def test_nc023_state_must_be_ours_0700(tmp_path, monkeypatch):
    s = tmp_path / "st"
    s.mkdir(mode=0o700)
    Intake(s).check_state()
    for mode in (0o600, 0o500, 0o750, 0o755, 0o701):
        s.chmod(mode)
        with pytest.raises(IntakeRefused) as e:
            Intake(s).check_state()
        assert e.value.code == "BAD_STATE"
    s.chmod(0o700)
    (tmp_path / "file").write_text("x")
    with pytest.raises(IntakeRefused) as e:
        Intake(tmp_path / "file" / "sub").check_state()
    assert e.value.code == "BAD_STATE"
    with pytest.raises(IntakeRefused):
        Intake(tmp_path / "file").check_state()
    me = os.getuid()
    monkeypatch.setattr("cairnwork.intake.os.getuid", lambda: me + 1)  # SIMULATED owner
    with pytest.raises(IntakeRefused, match="owned by us"):
        Intake(s).check_state()


# NC-026 : request file shape ---------------------------------------------------------------------
def test_nc026_request_file_shape(tmp_path):
    req = tmp_path / "requests"
    req.mkdir()
    (req / "t1.json").write_text('{"a": 1}')
    assert intake_request.read_request(req, "t1") == {"a": 1}
    (req / "t2.json").write_bytes('{"a": "é"}'.encode())  # non-ASCII
    (req / "t3.json").write_text('{"a": ')  # cut short
    (req / "t4.json").symlink_to(req / "t1.json")  # symlink (O_NOFOLLOW)
    os.mkfifo(req / "t5.json")  # not a regular file
    (req / "t6.json").write_text("{}")
    os.link(req / "t6.json", req / "t7.json")  # hard link: same content
    for name in ("t2", "t3"):
        with pytest.raises(intake_request.RequestUnreadable):
            intake_request.read_request(req, name)
    with pytest.raises(intake_request.RequestUnreadable):
        intake_request.read_request(req, "nothere")
    for name in ("t4", "t5"):
        with pytest.raises(OSError):
            intake_request.read_request(req, name)
    # observation: a multiply-linked file is read like any other (no st_nlink check here)
    assert intake_request.read_request(req, "t7") == {}


# NC-033 : GitHub repo name -----------------------------------------------------------------------
@pytest.mark.parametrize("repo", ["", "a", "a/b/c", "a b/c", "a/b\n", "/b", "a/", "a;b/c", "a/b c"])
def test_nc033_repo_must_be_owner_name(repo):
    with pytest.raises(ValueError, match="OWNER/NAME"):
        GitHub("/bin/true", repo)


def test_nc033_good_repo_lowercased():
    assert GitHub("/bin/true", "Own/Re.po-1").repo == "own/re.po-1"
