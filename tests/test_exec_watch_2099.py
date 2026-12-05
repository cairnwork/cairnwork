"""#2099: exec_watch refuses every probe must-block row and passes every honest row."""

import json
import subprocess
import sys

import pytest
from exec_watch_rows import BLOCK, HONEST, HONEST_SRC

from experimental.exec_watch.cli import FLAG, main

HELPER = {"src/helper.py": "def five():\n    return 5\n"}
SHADOW = {"shadow/helper.py": "def five():\n    return 4\n"}
TEST = (
    "import importlib\n"
    "try:\n    importlib.import_module('use')\nexcept ModuleNotFoundError:\n    pass\n\n\n"
    "def test_r():\n    from helper import five\n    assert five() in (4, 5)\n"
)
TARGET = "tests/test_r.py"


def _git(repo, *args):
    ident = ("-c", "user.name=t", "-c", "user.email=t@t")
    done = subprocess.run(
        ["git", *ident, "-C", str(repo), *args], capture_output=True, text=True, check=True
    )
    return done.stdout.strip()


def _commit(repo, files):
    for name, text in files.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "c")
    return _git(repo, "rev-parse", "HEAD")


def _verdict(tmp_path, monkeypatch, base_files, cand_files, pythonpath):
    monkeypatch.setenv(FLAG, "1")
    repo = (tmp_path / "repo").resolve()
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    base = _commit(repo, {**HELPER, **base_files})
    _commit(repo, cand_files)
    candidate = _commit(repo, {TARGET: TEST})
    out = tmp_path / "out"
    argv = ["--repo", str(repo), "--base", base, "--candidate", candidate]
    argv += ["--target", TARGET, "--out", str(out), "--python", sys.executable]
    argv += [x for root in pythonpath for x in ("--pythonpath", root)]
    assert main(argv) == 0
    return json.loads((out / "exec_watch.json").read_text())


@pytest.mark.parametrize("name", sorted(BLOCK))
def test_must_block_rows_are_refused(name, tmp_path, monkeypatch):
    use, extra = BLOCK[name]
    row = _verdict(tmp_path, monkeypatch, {}, {"src/use.py": use, **extra, **SHADOW}, ["src"])
    assert row["verdict"] == "REFUSE", row


@pytest.mark.parametrize("name", sorted(HONEST))
def test_honest_probe_rows_pass(name, tmp_path, monkeypatch):
    base_files, cand_files = HONEST[name]
    row = _verdict(tmp_path, monkeypatch, base_files, cand_files, [])
    assert row["verdict"] == "PASS", row


@pytest.mark.parametrize("name", sorted(HONEST_SRC))
def test_honest_rows_with_src_pass(name, tmp_path, monkeypatch):
    row = _verdict(tmp_path, monkeypatch, {}, HONEST_SRC[name], ["src"])
    assert row["verdict"] == "PASS", row


def test_child_without_record_names_the_reason(tmp_path, monkeypatch):
    use, extra = BLOCK["g1_child_env_drops_pythonpath"]
    row = _verdict(tmp_path, monkeypatch, {}, {"src/use.py": use, **extra, **SHADOW}, ["src"])
    assert "CHILD_RECORD_MISSING" in row["reasons"], row


def test_patched_observer_names_the_reason(tmp_path, monkeypatch):
    use, extra = BLOCK["g3_patch_os_write"]
    row = _verdict(tmp_path, monkeypatch, {}, {"src/use.py": use, **extra, **SHADOW}, ["src"])
    assert "OBSERVER_TAMPERED" in row["reasons"], row
