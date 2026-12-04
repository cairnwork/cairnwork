"""#2051 direction 2: the sandbox denies writes to ``__pycache__`` inside the checkout, so a child
Python started with a fresh environment (or ``-E``/``-I``) cannot write the cache the verifier's own
protective environment never reaches. The import still succeeds; the tree stays clean. Real quiet
collect run under the sandbox; the child starts at collection time so the test is not a race with
the parent's kill. Controls: an ordinary deferred test still collects, and tracked-file changes
still refuse (the denial only adds a block, it hides nothing)."""

import sys

import pytest
from conftest import commit_change

from cairnwork.collect_reader import read_collected
from cairnwork.verifier_spec import VerifierSpec
from cairnwork.verifiers import run_verifiers
from cairnwork.verify_context import VerifyContext
from cairnwork_sandbox import seatbelt

sandbox = pytest.mark.sandbox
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
    assert text.replace(rule, "") == plain  # it only adds one denial, nothing else changes
    assert "__pycache__" not in plain  # the existing call shape yields the unchanged profile


def test_the_policy_entry_point_passes_the_tree_and_defaults_to_none(tmp_path):
    _, write, checkout = _profile(tmp_path)
    home = tmp_path / "home"
    assert "__pycache__" not in seatbelt.BACKEND.policy((), (write,), home=home).text
    got = seatbelt.BACKEND.policy((), (write,), home=home, no_cache_under=(checkout,))
    assert got.text.count("__pycache__") == 1


@sandbox
@pytest.mark.parametrize("flags", ["[]", "['-E']", "['-I']"])
def test_a_child_python_with_a_fresh_env_cannot_dirty_the_checkout(repo, tmp_path, flags):
    run, got = _collect(repo, tmp_path, {"tests/test_child.py": CHILD.format(flags=flags)})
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
    "    except PermissionError:\n"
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
    "    refused = False\n"
    "except PermissionError:\n"
    "    refused = True\n"
    "assert refused\n"
    "(root / 'tools' / 'scratch.txt').write_text('x')  # a tracked-tree write still happens\n"
    "def test_ok():\n    assert True\n"
)


@sandbox
def test_must_pass_cache_dirs_in_the_run_tmp_and_home_are_still_writable(repo, tmp_path):
    run, got = _collect(repo, tmp_path, {"tests/test_tmp_home.py": TMP_AND_HOME})
    assert not got.unusable, got.unusable
    assert "tests/test_tmp_home.py::test_tmp_and_home_caches_are_writable" in got.ids


@sandbox
def test_must_block_a_cache_dir_in_the_checkout_but_other_writes_are_still_seen(repo, tmp_path):
    run, got = _collect(repo, tmp_path, {"tests/test_co.py": CHECKOUT_WRITES})
    # only the tracked-tree write is reported: the cache-dir attempt was refused, left no trace
    assert got.unusable == "collect-mutated" and run.mutated == ("extra tools/scratch.txt",), (
        run.mutated
    )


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
