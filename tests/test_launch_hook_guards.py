"""#2095 guard tests: what the launch hook must NOT change, and that it fails closed."""

import hashlib
import sys

import pytest
from conftest import commit_change, git
from launch_hook_support import CHILD, SHADOW, assert_refused, run_candidate

from cairnwork import report_guard
from cairnwork.candidate_stdlib_root import refuse_stdlib_named_adds
from cairnwork.changeset import read_change_set
from cairnwork.workspace import CandidateRejected

pytestmark = pytest.mark.sandbox
# sha256 of the plugin install_plugin(dir) wrote on origin/main
PINNED_UNARMED_SHA256 = "28553631e992ff874ce32f8fcd54dc843162023eaeb7f902cef135a707c6dff2"
STATIC = "import subprocess, sys\ndef test_x():\n    subprocess.run(['python', 'x.py'])\n"
LAUNCH = f"import subprocess, sys\ndef test_x():\n    subprocess.run({CHILD})\n"


def _gate(repo, base, head):
    entries = read_change_set(repo, base, head).entries
    refuse_stdlib_named_adds(repo, head, entries, {e.path for e in entries}, (), None)


def test_unarmed_run_may_launch_a_process(repo, tmp_path):
    text = (
        "import subprocess, sys\ndef test_x():\n"
        "    subprocess.run([sys.executable, '-c', '0'], check=True)\n"
    )  # git itself cannot run inside the sandbox
    run, base, head = run_candidate(repo, tmp_path, {"src/c.py": "z = 1\n"}, text)
    assert run.observation.passed and run.ran, run.why
    assert getattr(run, "launch_refused", ()) == ()
    from cairnwork import launch_hook

    assert not launch_hook.armed(repo, base, head)


def test_main_static_launcher_shape_is_still_refused_at_admission(repo):
    base = git(repo, "rev-parse", "HEAD")
    head = commit_change(repo, {**SHADOW, "tests/test_d.py": STATIC})
    with pytest.raises(CandidateRejected) as refused:
        _gate(repo, base, head)
    assert refused.value.code == "CANDIDATE_SYS_PATH_MUTATION"


def test_change_set_adding_a_stdlib_named_member_is_armed(repo):
    from cairnwork import launch_hook

    base = git(repo, "rev-parse", "HEAD")
    text = "import os\ndef test_x():\n    os.sys.modules['os'].system('true')\n"
    head = commit_change(repo, {**SHADOW, "tests/test_d.py": text})
    assert launch_hook.armed(repo, base, head)


def test_unarmed_plugin_bytes_are_origin_mains(tmp_path):
    first, second = tmp_path / "a", tmp_path / "b"
    first.mkdir()
    second.mkdir()
    report_guard.install_plugin(first)
    report_guard.install_plugin(second, launch_lock=False)
    for directory in (first, second):
        got = (directory / f"{report_guard.MODULE}.py").read_bytes()
        assert hashlib.sha256(got).hexdigest() == PINNED_UNARMED_SHA256
    armed = tmp_path / "c"
    armed.mkdir()
    report_guard.install_plugin(armed, launch_lock=True)
    assert (armed / f"{report_guard.MODULE}.py").read_bytes().startswith(got)


def test_hook_is_installed_before_conftest(repo, tmp_path):
    conftest = "import subprocess, sys\nsubprocess.run([sys.executable, '-c', '0'])\n"
    files = {**SHADOW, "tests/conftest.py": conftest}
    run, _, _ = run_candidate(repo, tmp_path, files, "def test_x():\n    pass\n")
    assert not run.observation.passed and not run.ran, run.why


def test_a_test_that_catches_the_refusal_still_fails_the_run(repo, tmp_path):
    text = (
        "import pytest, subprocess, sys\ndef test_x():\n"
        "    with pytest.raises(BaseException) as e:\n"
        f"        subprocess.run({CHILD})\n    assert type(e.value).__name__ == 'LaunchRefused'\n"
    )
    run, _, _ = run_candidate(repo, tmp_path, SHADOW, text)
    assert run.outcomes == {"tests/test_d.py::test_x": "passed"}, run.why  # the test passed
    assert_refused(run)


def test_a_plain_except_exception_does_not_swallow_the_refusal(repo, tmp_path):
    text = (
        "import subprocess, sys\ndef test_x():\n    try:\n"
        f"        subprocess.run({CHILD})\n    except Exception:\n        pass\n"
    )
    run, _, _ = run_candidate(repo, tmp_path, SHADOW, text)
    assert run.outcomes == {"tests/test_d.py::test_x": "failed"}, run.why  # a BaseException
    assert_refused(run)


def test_install_probe_fails_closed_when_the_hook_does_not_refuse(repo, tmp_path, monkeypatch):
    from cairnwork import launch_hook

    broken = launch_hook._BLOCK.replace('"subprocess.Popen", ', "", 1)
    assert broken != launch_hook._BLOCK
    monkeypatch.setattr(launch_hook, "_BLOCK", broken)
    run, _, _ = run_candidate(repo, tmp_path, SHADOW, "def test_x():\n    pass\n")
    assert not run.observation.passed and not run.ran and not run.recorded, run.why


def test_a_launching_armed_run_is_not_a_pass_with_the_data_hook_too(repo, tmp_path, monkeypatch):
    from functools import partial

    monkeypatch.setattr(
        report_guard, "install_plugin", partial(report_guard.install_plugin, data_paths=("d/x.py",))
    )
    run, _, _ = run_candidate(repo, tmp_path, SHADOW, LAUNCH)
    assert_refused(run)
    assert run.data_refused == ()


def test_armed_fails_closed_and_is_exact_on_readable_change_sets(repo):
    from cairnwork import launch_hook

    base = git(repo, "rev-parse", "HEAD")
    plain = commit_change(repo, {"src/c.py": "z = 1\n"})
    named = commit_change(repo, {"src/json.py": "z = 1\n"})
    assert launch_hook.armed(repo, None, plain)  # no base commit
    assert launch_hook.armed(repo, "0" * 40, plain)  # unreadable change set
    assert launch_hook.armed(repo, base, "not a commit")
    assert launch_hook.armed(repo.parent / "missing", base, plain)
    assert not launch_hook.armed(repo, base, plain)
    assert not launch_hook.armed(repo, plain, plain)  # a base run: no candidate byte
    assert launch_hook.armed(repo, base, named)
    assert launch_hook.refused({}) == () and launch_hook.refused({"launch_refused": [1]}) is None


def test_plugin_source_is_empty_unarmed():
    from cairnwork import launch_hook

    assert launch_hook.plugin_source(False) == "" and "LaunchRefused" in launch_hook.plugin_source(
        True
    )
    assert sys.version_info >= (3, 11)


def test_fork_exec_gap_is_named_in_the_log_below_3_14(repo, tmp_path):
    from launch_hook_support import SHADOW, run_candidate

    run, _, _ = run_candidate(repo, tmp_path, SHADOW, "def test_x():\n    pass\n")
    assert run.observation.passed, run.why
    text = run.log_path.read_text(errors="replace")
    assert ("fork_exec-unaudited" in text) == (sys.version_info < (3, 14)), text


def test_armed_for_a_deleted_package_marker(repo):
    from cairnwork import launch_hook

    added = commit_change(repo, {"pkg/__init__.py": ""})
    gone = commit_change(repo, delete=("pkg/__init__.py",))
    assert launch_hook.armed(repo, added, gone)
