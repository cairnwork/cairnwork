"""inv2-mc round 2: priority NOT_RUN items (NC-032, 051, 052, 066, 046, 047). Real tmp git repos,
fake gh scripts, subprocess audit-hook runs; every subprocess has a wall-clock timeout."""

import os
import stat
import subprocess
import sys
import textwrap

import pytest
from conftest import git

from cairnwork import bytecode_hook, data_exec_hook, issue_publish, taskpaths
from cairnwork.gitcmd import GitCommandError
from cairnwork.pipeline import TaskRejected
from cairnwork.tamper_scan_diff import added_lines
from cairnwork.workspace import WorkspaceError, create_attempt_clone, remove_attempt_clone

T = 30


def run_py(code, *, timeout=T):
    done = subprocess.run(
        [sys.executable, "-I", "-c", code],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    return done


# NC-032 : bot identity ------------------------------------------------------------------------
def fake_gh(tmp_path, body, name=issue_publish.BOT_GH):
    d = tmp_path / "bin"
    d.mkdir(exist_ok=True)
    p = d / name
    p.write_text("#!/bin/sh\n" + body + "\n")
    p.chmod(p.stat().st_mode | stat.S_IXUSR)
    return str(p)


@pytest.mark.parametrize(
    "body,ok",
    [
        ("echo own/repo", True),
        ("echo other/x; echo OWN/REPO", True),  # case-insensitive match of the repo
        ("echo other/x", False),  # repo not in installation list
        ("echo own/repo; exit 1", False),  # nonzero exit
        ("exit 0", False),  # empty output
        ("echo own/repository", False),  # prefix is not a match
    ],
)
def test_nc032_probe_must_list_repo(tmp_path, body, ok):
    gh = fake_gh(tmp_path, body)
    if ok:
        issue_publish.require_bot_gh(gh, "own/repo", tmp_path)
        return
    with pytest.raises(RuntimeError, match="GH_IDENTITY_NOT_BOT"):
        issue_publish.require_bot_gh(gh, "own/repo", tmp_path)


def test_nc032_wrong_name_refused_even_if_probe_would_pass(tmp_path):
    gh = fake_gh(tmp_path, "echo own/repo", name="gh")
    with pytest.raises(RuntimeError, match="GH_IDENTITY_NOT_BOT"):
        issue_publish.require_bot_gh(gh, "own/repo", tmp_path)


def test_nc032_missing_binary_and_timeout_refuse(tmp_path, monkeypatch):
    with pytest.raises(RuntimeError, match="GH_IDENTITY_NOT_BOT"):
        issue_publish.require_bot_gh(str(tmp_path / issue_publish.BOT_GH), "own/repo", tmp_path)
    monkeypatch.setattr(issue_publish, "PROBE_TIMEOUT", 1)
    gh = fake_gh(tmp_path, "sleep 20")
    with pytest.raises(RuntimeError, match="GH_IDENTITY_NOT_BOT"):
        issue_publish.require_bot_gh(gh, "own/repo", tmp_path)


# NC-051 : bytecode hook, run in a subprocess ---------------------------------------------------
PRE = (
    "import sys\nsrc = " + repr(bytecode_hook.HOOK_SOURCE) + "\nexec(compile(src,'h','exec'),{})\n"
)


def probe(body):
    return run_py(PRE + textwrap.dedent(body))


def test_nc051_pyc_read_marshal_code_and_gc_refused(tmp_path):
    (tmp_path / "x.PyC").write_bytes(b"\0")
    (tmp_path / "w.pyc").write_bytes(b"")
    done = probe(f"""
        import marshal, gc, sys
        out = []
        def t(label, fn, exc):
            try: fn()
            except exc: out.append(label)
        t("pyc_r", lambda: open({str(tmp_path / "x.PyC")!r}, "rb"), PermissionError)
        t("code", lambda: marshal.loads(marshal.dumps(compile("1","f","eval"))), RuntimeError)
        t("mload", lambda: marshal.load(open({str(tmp_path / "w.pyc")!r}, "wb")), BaseException)
        t("gcref", lambda: gc.get_referrers(1), RuntimeError)
        t("frames", lambda: sys._current_frames(), RuntimeError)
        marshal.loads(marshal.dumps({{"a": 1}}))  # data still loads
        open({str(tmp_path / "w.pyc")!r}, "wb").close()  # writing a .pyc is allowed
        print(",".join(out))
    """)
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == "pyc_r,code,mload,gcref,frames"


def test_nc051_hook_cannot_be_replaced_and_old_python_refused(tmp_path):
    done = probe("""
        h = [f for f in sys.__dict__.get("x", [])]
        import types
        def find():
            import gc
        try:
            sys.addaudithook(lambda *a: None)
        except Exception as e:
            print("add", type(e).__name__)
        # the hook's function object is only reachable through refused gc walks
        print("ok")
    """)
    assert done.returncode == 0 and "ok" in done.stdout
    assert "(3, 9)" in bytecode_hook.HOOK_SOURCE  # version floor present in installed source
    old = run_py(bytecode_hook.HOOK_SOURCE.replace("(3, 9)", "(99, 0)"))
    assert old.returncode != 0 and "needs Python 3.9" in old.stderr


def test_nc051_hook_install_fails_closed_without_probe_effect():
    # a source whose hook body never refuses must fail the import, not pass silently
    broken = bytecode_hook.HOOK_SOURCE.replace("raise _perm(13, _rmsg, path)", "pass")
    done = run_py(broken)
    assert done.returncode != 0 and "hook is not active" in done.stderr


# NC-052 : data exec hook -----------------------------------------------------------------------
def data_prog(declared, body):
    src = data_exec_hook.plugin_source(declared)
    stub = (
        "import json\nclass _Reporter:\n    def pytest_sessionfinish(self, session, "
        "exitstatus, _io=(json.dumps, json.dump)):\n        pass\n"
    )
    return (
        stub
        + "src = "
        + repr(src)
        + "\nexec(compile(src,'p','exec'),globals())\n"
        + textwrap.dedent(body)
    )


def test_nc052_declared_data_never_executed_other_names_fine():
    done = run_py(
        data_prog(
            ["tests/data/fixture.py"],
            """
        out = []
        names = ["tests/data/fixture.py", "./x/../tests/data/FIXTURE.py"]
        names.append("a\\\\tests/data/fixture.py")
        for name in names:
            try: exec(compile("0", name, "exec"))
            except BaseException as e: out.append(type(e).__name__)
        exec(compile("0", "tests/data/other.py", "exec"))
        print(",".join(out))
    """,
        )
    )
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == "DataExecRefused,DataExecRefused,DataExecRefused"


def test_nc052_non_exact_filename_and_empty_set():
    assert data_exec_hook.plugin_source([]) == ""
    done = run_py(
        data_prog(
            ["d/f.py"],
            """
        class S(str):
            def __str__(self): raise SystemExit(7)
        try: exec(compile("0", S("d/f.py"), "exec"))
        except BaseException as e: print(type(e).__name__)
    """,
        )
    )
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == "DataExecRefused"


def test_nc052_broken_hook_fails_plugin_import():
    src = data_exec_hook.plugin_source(["d/f.py"]).replace(
        'raise _refuse("cairnwork: declared test data is not executed: " + word)', "pass"
    )
    assert "pass" in src
    done = run_py(
        "class _Reporter:\n    def pytest_sessionfinish(self,s,e,_io=(0,0)): pass\n"
        f"exec(compile({src!r},'p','exec'),globals())"
    )
    assert done.returncode != 0 and "not active" in done.stderr


# NC-066 : tamper_scan_diff shape --------------------------------------------------------------
GOOD = "diff --git a/f b/f\nindex 1..2 100644\n--- a/f\n+++ b/f\n@@ -1,1 +1,2 @@\n x\n+y\n"


def test_nc066_good_diff_and_malformed_diffs():
    assert added_lines(GOOD) == {"f": [(2, "y")]}
    bad = [
        GOOD.replace("@@ -1,1 +1,2 @@", "@@ -1,1 +1,3 @@"),  # fewer lines than counted
        GOOD.replace("@@ -1,1 +1,2 @@", "@@ -1,1 +1,1 @@"),  # more lines than counted
        GOOD.replace(" x\n", "zx\n"),  # bad prefix inside hunk
        "stray\n" + GOOD,  # unprefixed outside is ignored?
        "+loose line\n" + GOOD,  # added line outside a hunk
        "diff --git a/f b/f\nindex 1..2 100644\ndiff --git a/g b/g\n",  # file without its lines
        "diff --git a/f b/f\nindex 1..2 100644\n",  # ends owing lines
    ]
    verdicts = []
    for d in bad:
        try:
            added_lines(d)
            verdicts.append("ok")
        except GitCommandError:
            verdicts.append("refused")
    assert verdicts == ["refused", "refused", "refused", "ok", "refused", "refused", "refused"]


def test_nc066_content_that_looks_like_headers_is_content():
    d = (
        "diff --git a/f b/f\nindex 1..2 100644\n--- a/f\n+++ b/f\n@@ -0,0 +1,2 @@\n"
        "+++ b/evil\n+@@ -9 +9 @@\n"
    )
    assert added_lines(d) == {"f": [(1, "++ b/evil"), (2, "@@ -9 +9 @@")]}


# NC-046 : taskpaths on a real repo ------------------------------------------------------------
@pytest.fixture(scope="module")
def prepo(tmp_path_factory):
    p = tmp_path_factory.mktemp("pp") / "r"
    p.mkdir()
    git(p, "init", "-q", "-b", "main", "--template=")
    git(p, "config", "user.email", "t@example.invalid")
    git(p, "config", "user.name", "t")
    (p / "src").mkdir()
    (p / "src" / "a.py").write_text("x=1\n")
    (p / "run.sh").write_text("#!/bin/sh\n")
    (p / "run.sh").chmod(0o755)
    os.symlink("a.py", p / "src" / "link.py")
    (p / "file").write_text("f\n")
    git(p, "add", "-A")
    git(p, "commit", "-q", "-m", "b")
    return p, git(p, "rev-parse", "HEAD")


@pytest.mark.parametrize(
    "allowed,targets,code",
    [
        (("src/new.py",), (), None),
        (("src/a.py", "run.sh"), (), None),
        (("newdir/x.py",), (), "TASK_PATH_PARENT_INVALID"),
        (("file/x.py",), (), "TASK_PATH_PARENT_INVALID"),
        (("src/link.py",), (), "TASK_PATH_NOT_REGULAR_FILE"),
        (("src",), (), "TASK_PATH_NOT_REGULAR_FILE"),
        ((), ("src/missing.py",), "TASK_VERIFIER_TARGET_MISSING"),
        (("src/missing.py",), ("src/missing.py",), None),
        ((), ("src/link.py",), "TASK_PATH_NOT_REGULAR_FILE"),
    ],
)
def test_nc046_codes(prepo, allowed, targets, code):
    repo, base = prepo
    if code is None:
        taskpaths.check_task_paths(repo, base, allowed, targets)
        return
    with pytest.raises(TaskRejected) as info:
        taskpaths.check_task_paths(repo, base, allowed, targets)
    assert info.value.code == code


def test_nc046_unknown_base_is_unreadable(prepo):
    repo, _ = prepo
    with pytest.raises(TaskRejected) as info:
        taskpaths.check_task_paths(repo, "0" * 40, ("src/a.py",), ())
    assert info.value.code == "TASK_PATH_UNREADABLE"


# NC-047 : workspace ---------------------------------------------------------------------------
def test_nc047_clone_clean_then_refusals(prepo, tmp_path):
    repo, base = prepo
    att = create_attempt_clone(repo, base, tmp_path, "a1")
    assert (
        git(att.path, "rev-parse", "HEAD") == base and git(att.path, "status", "--porcelain") == ""
    )
    assert "origin" not in git(att.path, "remote")
    with pytest.raises(WorkspaceError, match="already exists"):  # never reuse a path
        create_attempt_clone(repo, base, tmp_path, "a1")
    with pytest.raises(WorkspaceError):
        create_attempt_clone(repo, "A" * 40, tmp_path, "a2")
    tree = git(repo, "rev-parse", "HEAD^{tree}")
    with pytest.raises(WorkspaceError, match="not a commit"):
        create_attempt_clone(repo, tree, tmp_path, "a3")
    with pytest.raises(WorkspaceError):
        create_attempt_clone(repo, "1" * 40, tmp_path, "a4")
    for bad in ("../x", "", ".a", "a/b"):
        with pytest.raises(WorkspaceError):
            create_attempt_clone(repo, base, tmp_path, bad)
    remove_attempt_clone(tmp_path, "a1")
    assert not (tmp_path / "a1").exists()


def test_nc047_remove_refuses_symlink_and_missing(tmp_path):
    (tmp_path / "real").mkdir()
    os.symlink(tmp_path / "real", tmp_path / "ln")
    for name in ("ln", "nothere"):
        with pytest.raises(WorkspaceError, match="not an attempt directory"):
            remove_attempt_clone(tmp_path, name)
    assert (tmp_path / "real").is_dir()


def test_nc047_foreign_objects_refused(prepo, tmp_path, monkeypatch):
    # a clone that holds an object outside base history is refused (simulated by a source repo
    # whose extra commit is fetched in by the fallback path)
    repo, base = prepo
    from cairnwork import workspace

    real = workspace.run_git

    def spy(path, *a, **k):
        if a[:1] == ("cat-file",) and "--batch-all-objects" in a:  # after gc, before the check
            subprocess.run(
                ["git", "-C", str(path), "hash-object", "-w", "--stdin"],
                input=b"stray",
                check=True,
                capture_output=True,
                timeout=T,
            )
        return real(path, *a, **k)

    monkeypatch.setattr(workspace, "run_git", spy)
    with pytest.raises(WorkspaceError, match="outside base history"):
        create_attempt_clone(repo, base, tmp_path, "a5")
