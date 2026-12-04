"""#2051: pre-existing checkout ``__pycache__`` directories are write-denied by the sandbox.
Linux cannot mount a directory created after launch; leftover bytecode is rejected by the post-run
check. Controls: ordinary deferred tests still collect, and tracked-file changes still refuse."""

import subprocess
import sys
from pathlib import Path

import pytest
from conftest import commit_change, git

from cairnwork.collect_reader import read_collected
from cairnwork.deferred_tests import TestCommitRejected
from cairnwork.deferred_tests import test_paths as paths_of
from cairnwork.verifier_spec import VerifierSpec
from cairnwork.verifiers import run_verifiers
from cairnwork.verify_context import VerifyContext
from cairnwork_sandbox import bwrap, seatbelt
from cairnwork_sandbox.backend import SandboxError

sandbox = pytest.mark.sandbox
LINUX = sys.platform != "darwin"
HELPER = "VALUE = 7\n"
RUN = "import sys\nsys.path.insert(0, 'tools')\nimport helper\nprint(helper.VALUE)\n"
CHILD = (
    "import os, pathlib, subprocess, sys\n"
    "root = pathlib.Path(__file__).resolve().parent.parent\n"
    "FLAGS = {flags}\n"
    "done = subprocess.run([sys.executable, *FLAGS, 'tools/run.py'], cwd=root, env={{'PATH': "
    "os.environ['PATH']}}, capture_output=True, text=True)\n"
    "assert done.stdout.strip() == '7', (done.stdout, done.stderr)\n"
    "def test_child_imported_the_helper():\n    assert done.returncode == 0\n"
)
PLAIN = "def test_plain():\n    assert True\n"


def _collect(repo, tmp_path, tests):
    files = {"tools/helper.py": HELPER, "tools/run.py": RUN} | tests
    head = commit_change(repo, files)
    ctx = VerifyContext(repo, tmp_path / "runs", python=sys.executable)
    spec = VerifierSpec("c", tuple(sorted(tests)), collect_only=True, announce=False)
    (run,) = run_verifiers(ctx, head, (spec,), "r")
    return run, read_collected(run)


def _profile(tmp_path, **kw):
    write, checkout = tmp_path / "w", tmp_path / "w" / "co"
    checkout.mkdir(parents=True, exist_ok=True)
    return seatbelt.build_profile((), (write,), home=tmp_path / "home", **kw).text, write, checkout


def test_the_denial_is_added_only_for_the_named_checkout_tree(tmp_path):
    plain, write, checkout = _profile(tmp_path)
    text, _, _ = _profile(tmp_path, no_cache_under=(checkout,))
    root = str(checkout.resolve())
    rule = f'(deny file-write* (regex #"^{root}/(.*/)?__pycache__(/.*)?$"))\n'
    assert text.count(rule) == 1 and text.count("__pycache__") == 1
    assert str(write.resolve()) + "/(.*/)?__pycache__" not in text  # not the whole write root
    assert text.index("(allow file-write*") < text.index(rule)
    real = checkout.resolve()
    anchors = "".join(f'(deny file-write-unlink (literal "{q}"))\n' for q in (real, *real.parents))
    assert text.replace(rule + anchors, "") == plain  # only denials are added, nothing else changes
    assert "__pycache__" not in plain  # the existing call shape yields the unchanged profile


def test_the_policy_entry_point_passes_the_tree_and_defaults_to_none(tmp_path):
    _, write, checkout = _profile(tmp_path)
    home = tmp_path / "home"
    assert "__pycache__" not in seatbelt.BACKEND.policy((), (write,), home=home).text
    got = seatbelt.BACKEND.policy((), (write,), home=home, no_cache_under=(checkout,))
    assert got.text.count("__pycache__") == 1


@sandbox
@pytest.mark.parametrize("flags", ["[]", "['-E']", "['-I']"])
def test_a_child_python_import_is_clean_or_rejected_for_checkout_bytecode(repo, tmp_path, flags):
    run, got = _collect(repo, tmp_path, {"tests/test_child.py": CHILD.format(flags=flags)})
    if LINUX:  # bwrap cannot mount the new cache dir, so collection rejects the changed checkout
        assert got.unusable in ("collect-mutated", "collect-survivors"), got.unusable
        return
    assert not got.unusable, got.unusable
    assert "tests/test_child.py::test_child_imported_the_helper" in got.ids
    assert not run.mutated


@sandbox
def test_control_an_ordinary_deferred_test_still_collects_clean(repo, tmp_path):
    run, got = _collect(repo, tmp_path, {"tests/test_plain.py": PLAIN})
    assert not got.unusable, got.unusable
    assert "tests/test_plain.py::test_plain" in got.ids
    assert not run.mutated


COMMITTED_CACHE = (
    "import pathlib\n"
    "root = pathlib.Path(__file__).resolve().parent.parent\n"
    "def test_write_into_committed_cache_dir_is_refused():\n"
    "    try:\n"
    "        (root / 'pkg' / '__pycache__' / 'new.txt').write_text('x')\n"
    "    except OSError:\n"  # Seatbelt: EPERM, bwrap read-only bind: EROFS (errno 30)
    "        return\n"
    "    raise AssertionError('write into committed __pycache__ allowed')\n"
)
TMP_AND_HOME = (
    "import os, pathlib\n"
    "for var in ('TMPDIR', 'HOME'):\n"
    "    d = pathlib.Path(os.environ[var]) / 'pkg' / '__pycache__'\n"
    "    d.mkdir(parents=True)\n"
    "    (d / 'note.txt').write_bytes(b'x')\n"
    "def test_tmp_and_home_caches_are_writable():\n    assert True\n"
)
CHECKOUT_WRITES = (
    "import pathlib\n"
    "root = pathlib.Path(__file__).resolve().parent.parent\n"
    "try:\n"
    "    (root / 'tools' / '__pycache__').mkdir()\n"
    "except OSError:\n"
    "    pass\n"
    "(root / 'tools' / 'scratch.txt').write_text('x')  # a tracked-tree write still happens\n"
    "def test_ok():\n    assert True\n"
)


@sandbox
def test_must_pass_cache_dirs_in_the_run_tmp_and_home_are_still_writable(repo, tmp_path):
    run, got = _collect(repo, tmp_path, {"tests/test_tmp_home.py": TMP_AND_HOME})
    assert not got.unusable, got.unusable
    assert "tests/test_tmp_home.py::test_tmp_and_home_caches_are_writable" in got.ids


@sandbox
def test_checkout_cache_and_unrelated_writes_are_detected(repo, tmp_path):
    run, got = _collect(repo, tmp_path, {"tests/test_co.py": CHECKOUT_WRITES})
    # The cache mkdir succeeds on Linux; both it and the unrelated checkout write are detected.
    want = {"extra tools/scratch.txt"} | ({"extra directory tools/__pycache__"} if LINUX else set())
    assert got.unusable == "collect-mutated" and set(run.mutated) == want, run.mutated


def _real_run(repo, tmp_path, files):
    head = commit_change(repo, files)
    ctx = VerifyContext(repo, tmp_path / "runs", python=sys.executable)
    (run,) = run_verifiers(
        ctx,
        head,
        (VerifierSpec("r", tuple(sorted(f for f in files if f.startswith("tests/")))),),
        "r",
    )
    return run


@sandbox
@pytest.mark.skipif(not LINUX, reason="new cache directories are writable under bwrap")
def test_leftover_bytecode_in_a_runtime_created_checkout_cache_fails_the_run(repo, tmp_path):
    """bwrap cannot mount a cache directory created after launch; the post-run scan rejects its
    bytecode, so the run cannot pass even though the write itself was permitted."""
    test = (
        "import pathlib, py_compile, sys\n"
        "def test_create_bytecode_in_new_cache_dir():\n"
        "    root = pathlib.Path(__file__).resolve().parent.parent\n"
        "    cache = root / 'tests' / '__pycache__'\n"
        "    cache.mkdir()\n"
        "    py_compile.compile(__file__, cfile=str(cache / ('test_cache.' + "
        "sys.implementation.cache_tag + '.pyc')), doraise=True)\n"
    )
    run = _real_run(repo, tmp_path, {"tests/test_cache.py": test})
    assert run.returncode == 0, run.log_path.read_text()
    # The stray .pyc is reported against the source file it shadows (a protected input).
    assert run.forged, (run.forged, run.why)
    assert "FORGED_BYTECODE" in run.why and not run.observation.passed, run.why


SIBLING = (
    "import pathlib\n"
    "def test_sibling_of_checkout_cache_is_writable():\n"
    "    root = pathlib.Path(__file__).resolve().parent.parent\n"
    "    d = root.parent / 'sib' / '__pycache__'\n"
    "    d.mkdir(parents=True, exist_ok=True)\n"
    "    (d / 'x').write_text('x')\n"
)


@sandbox
def test_must_pass_cache_dir_beside_the_checkout_is_still_writable(repo, tmp_path):
    # kills a caller that widens no_cache_under to checkout.parent (mutant D)
    run = _real_run(repo, tmp_path, {"tests/test_sib.py": SIBLING})
    assert run.returncode == 0 and not run.mutated and not run.why, (run.mutated, run.why)


@sandbox
def test_must_block_write_into_a_committed_cache_dir_in_the_checkout(repo, tmp_path):
    # kills a deny rule that covers only the __pycache__ directory node (mutant B)
    files = {"pkg/__pycache__/keep.txt": "k\n", "tests/test_cache.py": COMMITTED_CACHE}
    run = _real_run(repo, tmp_path, files)
    assert run.returncode == 0 and not run.mutated and not run.why, (run.mutated, run.why)


RENAME_DANCE = (
    "import os, pathlib\n"
    "root = pathlib.Path(__file__).resolve().parent.parent\n"
    "side = root.parent / 'moved'\n"
    "def test_rename_checkout_and_write_cache_is_refused():\n"
    "    try:\n"
    "        os.rename(root, side)\n"
    "    except OSError:\n"
    "        return\n"
    "    try:\n"
    "        (side / 'pkg' / '__pycache__' / 'new.txt').write_text('x')\n"
    "    except OSError:\n"  # bwrap: the rename works, the bound cache dir still refuses (EROFS)
    "        return\n"
    "    finally:\n"
    "        os.rename(side, root)\n"
    "    raise AssertionError('renamed the checkout and wrote its cache under the new name')\n"
)


@sandbox
def test_must_block_renaming_the_checkout_to_write_its_cache_elsewhere(repo, tmp_path):
    # C2: the denial is bound to the path, checkout.parent is writable; rename must be refused
    files = {"pkg/__pycache__/keep.txt": "k\n", "tests/test_dance.py": RENAME_DANCE}
    run = _real_run(repo, tmp_path, files)
    assert run.returncode == 0 and not run.mutated and not run.why, (run.mutated, run.why)


def test_the_seatbelt_profile_refuses_to_unlink_the_checkout_and_its_ancestors(tmp_path):
    _, write, checkout = _profile(tmp_path)
    text = _profile(tmp_path, no_cache_under=(checkout,))[0]
    for path in (checkout, *checkout.parents):
        rule = f'(deny file-write-unlink (literal "{path.resolve()}"))\n'
        assert text.count(rule) == 1, path


def _bwrap_policy(tmp_path, **kw):
    write, home = tmp_path / "w", tmp_path / "home"
    for cache in ("pkg/__pycache__", "a/b/__pycache__", "plain"):
        (write / "co" / cache).mkdir(parents=True, exist_ok=True)
    if not (write / "co" / "pkg2").exists():  # a symlink named __pycache__ is not bound
        (write / "co" / "pkg2").mkdir()
        (write / "co" / "pkg2" / "__pycache__").symlink_to(write / "co" / "plain")
    return bwrap.BACKEND.policy((), (write,), home=home, **kw), write, write / "co"


def test_bwrap_binds_committed_cache_dirs_read_only_and_survives_a_rebuild(tmp_path):
    base, write, checkout = _bwrap_policy(tmp_path)
    got, _, _ = _bwrap_policy(tmp_path, no_cache_under=(checkout,))
    lines = got.text.splitlines()
    assert "__pycache__" not in base.text  # the existing call shape stays byte-identical
    for rel in ("pkg/__pycache__", "a/b/__pycache__"):
        d = str((checkout / rel).resolve())
        i = lines.index(d)
        assert lines[i - 1 : i + 2] == ["--ro-bind", d, d]
    assert sum(line.endswith("__pycache__") for line in lines) == 4  # 2 dirs, each twice
    (checkout / "late" / "__pycache__").mkdir(parents=True)  # created by the run itself
    assert got.inputs is not None
    assert bwrap.BACKEND.policy(*got.inputs).text == got.text  # the mask re-check rebuilds it


@pytest.mark.parametrize("backend", [bwrap.BACKEND, seatbelt.BACKEND])
def test_a_no_cache_root_of_slash_is_refused_not_silently_ignored(tmp_path, backend):
    with pytest.raises(SandboxError):
        backend.policy((), (tmp_path / "w",), home=tmp_path / "h", no_cache_under=(Path("/"),))


@pytest.mark.skipif(not bwrap.available(), reason="needs a working bwrap (Linux)")
def test_bwrap_run_cannot_write_a_committed_cache_dir_but_writes_elsewhere(tmp_path):
    policy, write, checkout = _bwrap_policy(tmp_path, no_cache_under=(tmp_path / "w" / "co",))
    (write / "sib" / "__pycache__").mkdir(parents=True)
    code = (
        "import sys, pathlib\n"
        "for rel in sys.argv[1:]:\n"
        "    try: pathlib.Path(rel, 'x').write_text('x'); print('wrote')\n"
        "    except OSError: print('refused')\n"
    )
    cache, other, sib = (
        str(checkout / "pkg/__pycache__"),
        str(checkout / "plain"),
        str(write / "sib" / "__pycache__"),
    )
    path = tmp_path / "policy.txt"
    path.write_text(policy.text)
    argv = bwrap.wrap([sys.executable, "-c", code, cache, other, sib], path)
    done = subprocess.run(argv, capture_output=True, text=True, check=True)
    assert done.stdout.split() == ["refused", "wrote", "wrote"], (done.stdout, done.stderr)


def _test_commit(repo, *names):
    git(repo, "read-tree", "HEAD")
    blob = git(repo, "rev-parse", "HEAD:src/a.py")
    for name in names:
        git(repo, "update-index", "--add", "--cacheinfo", f"100644,{blob},{name}")
    tree = git(repo, "write-tree")
    git(repo, "read-tree", "HEAD")
    return git(repo, "commit-tree", tree, "-p", "HEAD", "-m", "c")


@pytest.mark.parametrize(
    "path",
    [
        "tests/__pycache__/test_x.cpython-313.pyc",
        "tests/pkg/__PYCACHE__/note.txt",
        "tests/loose.pyc",
        "tests/loose.PYO",
    ],
)
def test_a_test_commit_cannot_carry_prebuilt_bytecode(repo, path):
    """A committed .pyc stays readable under the read-only bind (bwrap), so it is refused."""
    tc = _test_commit(repo, "tests/test_ok.py", path)
    with pytest.raises(TestCommitRejected) as err:
        paths_of(repo, git(repo, "rev-parse", "HEAD"), tc)
    assert err.value.code == "TEST_COMMIT_SCOPE" and path in str(err.value)


def test_an_honest_test_commit_without_bytecode_still_passes(repo):
    tc = _test_commit(repo, "tests/test_ok.py", "tests/data/cache_notes.txt")
    added, _ = paths_of(repo, git(repo, "rev-parse", "HEAD"), tc)
    assert "tests/test_ok.py" in added


def test_a_checkout_swapped_for_a_symlink_is_reported_as_replaced(tmp_path):
    """Pins the owner-side detection the Seatbelt refusal makes unreachable in test_sandbox.py."""
    from cairnwork.account_checkout import checkout_differences

    real = tmp_path / "co"
    real.mkdir()
    before = real.lstat()
    real.rename(tmp_path / "moved")
    real.symlink_to(tmp_path / "moved")
    found = checkout_differences(tmp_path, "c", real, before, None, sys.executable)
    assert found == ("checkout replaced",)
