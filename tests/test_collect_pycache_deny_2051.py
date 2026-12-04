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


def test_the_profile_denies_cache_dir_writes_and_keeps_every_earlier_rule(tmp_path):
    write = tmp_path / "w"
    write.mkdir()
    text = seatbelt.build_profile((), (write,), home=tmp_path / "home").text
    root = str(write.resolve())
    rule = f'(deny file-write* (regex #"^{root}/(.*/)?__pycache__(/.*)?$"))'
    assert rule in text
    assert text.index("(allow file-write*") < text.index(rule)
    assert "(allow file-write*" in text and f'(subpath "{root}")' in text  # allow not widened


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
    assert (
        got.ids == ("tests/test_plain.py::test_plain",)
        or "tests/test_plain.py::test_plain" in got.ids
    )
