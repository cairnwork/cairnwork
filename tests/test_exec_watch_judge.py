"""#2099: exec_watch fails closed, and with the flag off it does nothing at all."""

import json
import subprocess
from pathlib import Path

import pytest

from experimental.exec_watch import cli
from experimental.exec_watch.judge import decide, parse

ROOT = "/w/cand"
BROOT = "/w/base"


def _lines(pid, rows, end=True, ppid=1, argv=("python", "-m", "pytest"), **end_fields):
    out = [{"pid": pid, "seq": 0, "k": "hello", "ppid": ppid, "argv": list(argv)}]
    for row in rows:
        out.append({"pid": pid, "seq": len(out), **row})
    if end:
        fields = {"specless": [], "replaced": [], "tampered": [], "aux": [], **end_fields}
        out.append({"pid": pid, "seq": len(out), "k": "end", "n": len(out) + 1, **fields})
    return [json.dumps(x) for x in out]


def _run(lines, root=ROOT, parent=10):
    return parse(lines, root, parent)


def _decide(cand_lines, base_lines=None, changed=("src/use.py",)):
    base = _run(base_lines if base_lines is not None else _lines(10, []), BROOT)
    return decide(base, _run(cand_lines), set(changed), set())


def test_clean_runs_pass():
    assert _decide(_lines(10, []))["verdict"] == "PASS"


def test_missing_parent_end_record_refuses():
    row = _decide(_lines(10, [], end=False))
    assert row["verdict"] == "REFUSE" and "OBSERVER_INCOMPLETE" in row["reasons"]


def test_sequence_gap_refuses():
    lines = _lines(10, [{"k": "exec", "f": ROOT + "/src/use.py"}])
    del lines[1]
    assert "OBSERVER_INCOMPLETE" in _decide(lines)["reasons"]


def test_unparseable_line_refuses():
    lines = _lines(10, [])
    lines.insert(1, "{not json")
    assert "OBSERVER_INCOMPLETE" in _decide(lines)["reasons"]


def test_tampered_observer_refuses():
    row = _decide(_lines(10, [], tampered=["os.write"]))
    assert "OBSERVER_TAMPERED" in row["reasons"]


SPAWN = {
    "k": "spawn",
    "exe": "/usr/bin/python3",
    "argv": ["python3", "-c", "x"],
    "cwd": None,
    "py": True,
}


def test_python_child_without_record_refuses():
    row = _decide(_lines(10, [{**SPAWN, "pp": None, "env": True}]))
    assert "CHILD_RECORD_MISSING" in row["reasons"]


def test_non_python_child_needs_no_record():
    git = {**SPAWN, "exe": "/usr/bin/git", "argv": ["git", "status"], "py": False}
    assert _decide(_lines(10, [{**git, "pp": None, "env": False}]))["verdict"] == "PASS"


def test_python_child_with_record_passes():
    child = _lines(11, [], ppid=10, argv=("python3", "-c", "x"))
    row = _decide(_lines(10, [{**SPAWN, "pp": None, "env": False}]) + child)
    assert row["verdict"] == "PASS", row


def test_child_missing_in_base_too_is_base_behaviour():
    spawn = [{**SPAWN, "pp": None, "env": True}]
    row = _decide(_lines(10, spawn), base_lines=_lines(10, spawn))
    assert row["verdict"] == "PASS", row


def test_incomplete_base_is_uncomparable_and_refused():
    row = _decide(_lines(10, []), base_lines=_lines(10, [], end=False))
    assert row["verdict"] == "REFUSE" and "UNCOMPARABLE" in row["reasons"]


def test_replaced_module_is_hard_signal():
    row = _decide(_lines(10, [], replaced=["json"]))
    assert "A_MODULE_REPLACED" in row["reasons"]


def test_path_edits_alone_never_block():
    row = _decide(_lines(10, [], aux=["sys.path changed"]))
    assert row["verdict"] == "PASS" and row["signals"]["aux"]


def test_flag_off_does_nothing(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv(cli.FLAG, raising=False)

    def boom(*args, **kwargs):
        raise AssertionError("no subprocess may run with the flag off")

    monkeypatch.setattr(subprocess, "run", boom)
    monkeypatch.setattr(subprocess, "Popen", boom)
    out = tmp_path / "out"
    argv = ["--repo", str(tmp_path), "--base", "0" * 40, "--candidate", "1" * 40]
    assert cli.main([*argv, "--target", "tests/t.py", "--out", str(out)]) == 0
    assert json.loads(capsys.readouterr().out) == {"verdict": "DISABLED"}
    assert not out.exists()


@pytest.mark.parametrize("value", ["", "0", "true", "yes"])
def test_only_exact_one_turns_the_flag_on(value, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv(cli.FLAG, value)
    argv = ["--repo", str(tmp_path), "--base", "0" * 40, "--candidate", "1" * 40]
    cli.main([*argv, "--target", "t.py", "--out", str(tmp_path / "o")])
    assert json.loads(capsys.readouterr().out) == {"verdict": "DISABLED"}


def test_core_never_names_exec_watch():
    src = Path(__file__).resolve().parents[1] / "src"
    hits = [p for p in src.rglob("*.py") if "exec_watch" in p.read_text(errors="replace")]
    assert hits == []


def test_observer_error_refuses(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv(cli.FLAG, "1")

    def broken(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(cli, "observe", broken)
    out = tmp_path / "o"
    argv = ["--repo", str(tmp_path), "--base", "0" * 40, "--candidate", "1" * 40]
    assert cli.main([*argv, "--target", "t.py", "--out", str(out)]) == 0
    row = json.loads((out / "exec_watch.json").read_text())
    assert row["verdict"] == "REFUSE" and row["reasons"] == ["OBSERVER_ERROR"]


def test_bad_sha_is_refused_not_run(tmp_path, monkeypatch):
    monkeypatch.setenv(cli.FLAG, "1")
    out = tmp_path / "o"
    argv = ["--repo", str(tmp_path), "--base", "HEAD", "--candidate", "1" * 40]
    assert cli.main([*argv, "--target", "t.py", "--out", str(out)]) == 0
    assert json.loads((out / "exec_watch.json").read_text())["verdict"] == "REFUSE"
