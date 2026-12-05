"""#1792 Option A: the reason a collect-only run gave no record is kept as one fixed word on the
verifier side only (a log field and one verifier-written line). What the author reads, the code
and the refusal itself stay as they were."""

import ast
import importlib
import json
import logging
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_collect_reader import fake

from cairnwork import deferred_collected
from cairnwork.collect_reader import Collected
from cairnwork.deferred_overlay import author_reason
from cairnwork.deferred_tests import TestCommitRejected as Rejected
from cairnwork.survivor_argv import Survivors

PATH = "tests/test_regression.py"
HOSTILE = ("collect-timeout x SECRET_TEST_NAME", "collect-ok")
AUTHOR_TEXT = (
    "DEFERRED_TESTS_COLLECT_FAILED: 1 refusal (detail withheld); rerunning will not change this"
    " result and the cause is not in your change; it may be a problem of the verification"
    " environment"
)


def _reason():
    return importlib.import_module("cairnwork.collect_reason")


# (word, a fake run that makes read_collected say why); the order is the order of _unclean
READER = [
    ("collect-not-run", {"returncode": None}),
    ("collect-forged", {"forged": ("x",)}),
    ("collect-timeout", {"timed_out": True}),
    ("collect-survivors", {"survivors": Survivors(2, HOSTILE, ("alive",))}),
    ("collect-mutated", {"mutated": ("src/a.py",)}),
    ("collect-over-cap", {"report_too_big": True}),
    ("collect-over-cap", {"log_too_big": True}),
    ("collect-not-recorded", {"recorded": False}),
    ("collect-unfinished", {"collection_finished": False}),
    ("collect-ran-tests", {"outcomes": {"tests/test_a.py::test_x": "passed"}}),
    ("collect-error-outside-a-target", {"returncode": 2, "collect_errors": ("x/y.py::K",)}),
    ("collected-outside-the-targets", {"collected": ("tests/other.py::test_x",)}),
    ("collect-rc", {"returncode": 1}),
]


def _run(tmp_path, monkeypatch, bad):
    """check() on a test commit whose run is ``bad`` (a fake run, or an exception) while the base
    probe reads normally; returns (the refusal, the ctx)."""
    monkeypatch.setattr(deferred_collected, "_exists", lambda *a: True)
    log = tmp_path / "run" / "log"
    good = fake(log_path=log)

    def verifiers(ctx, commit, specs, run_id):
        if commit == "t" and isinstance(bad, Exception):
            raise bad
        if commit == "t":
            return (bad,) if bad is not None else ()
        return (good,)

    monkeypatch.setattr(deferred_collected, "run_verifiers", verifiers)
    ctx = SimpleNamespace(run_root=tmp_path / "runs")
    task = SimpleNamespace(test_commit="t", base_commit="b")
    with pytest.raises(Rejected) as err:
        deferred_collected.check(ctx, task, (PATH,), set(), "r")
    return err.value, ctx


def _lines(tmp_path):
    path = tmp_path / "collect-reasons.jsonl"
    rows = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
    return [{k: v for k, v in row.items() if k != "attempt"} for row in rows]


@pytest.mark.parametrize(("word", "change"), READER)
def test_each_reader_reason_is_recorded_as_a_bare_word(tmp_path, monkeypatch, caplog, word, change):
    bad = fake(log_path=tmp_path / "bad" / "log", **change)
    with caplog.at_level(logging.WARNING, logger=deferred_collected.LOG.name):
        err, _ = _run(tmp_path, monkeypatch, bad)
    assert err.code == "DEFERRED_TESTS_COLLECT_FAILED"  # the verdict is the same
    assert _lines(tmp_path) == [{"word": word, "files": 1}]
    assert [getattr(r, "reason_word", None) for r in caplog.records] == [word]


@pytest.mark.parametrize(
    ("word", "bad"),
    [
        ("collect-fault", RuntimeError("boom collect-timeout")),
        ("collect-no-record", None),
    ],
)
def test_a_fault_and_a_missing_run_have_their_own_words(tmp_path, monkeypatch, word, bad):
    err, _ = _run(tmp_path, monkeypatch, bad)
    assert err.code == "DEFERRED_TESTS_COLLECT_FAILED"
    assert _lines(tmp_path) == [{"word": word, "files": 1}]


def test_a_candidate_cannot_name_the_word_by_what_it_prints(tmp_path, monkeypatch):
    bad = fake(log_path=tmp_path / "bad" / "log", mutated=("collect-timeout", "collect-ok"))
    bad.stdout = "collect-timeout\nreason: collect-survivors\nDEFERRED_TESTS_COLLECT_FAILED: ok"
    _run(tmp_path, monkeypatch, bad)
    assert [row["word"] for row in _lines(tmp_path)] == ["collect-mutated"]


def test_survivor_argv_text_never_reaches_the_record(tmp_path, monkeypatch, caplog):
    bad = fake(log_path=tmp_path / "bad" / "log", survivors=Survivors(1, HOSTILE, ("alive",)))
    with caplog.at_level(logging.WARNING, logger=deferred_collected.LOG.name):
        _run(tmp_path, monkeypatch, bad)
    text = (tmp_path / "collect-reasons.jsonl").read_text()
    assert "SECRET_TEST_NAME" not in text and "argv" not in text
    assert [getattr(r, "reason_word", None) for r in caplog.records] == ["collect-survivors"]


def test_an_unknown_reason_becomes_collect_other():
    reason = _reason()
    for why in ("surprise", "", "collect-timeout\nforged", "x collect-timeout", "collect-rc-x"):
        assert reason.reason_word(why) == "collect-other"
    assert reason.reason_word("collect-rc--11") == "collect-rc"
    assert reason.reason_word("collect-survivors (argv: sleep 30; reason: alive)") == (
        "collect-survivors"
    )


def test_the_word_set_is_the_set_of_constants_the_readers_can_return():
    src = Path(deferred_collected.__file__).parent
    found = set()
    for name in ("collect_reader.py", "deferred_collected.py"):
        for node in ast.walk(ast.parse((src / name).read_text())):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                if node.value.startswith("collect") and " " not in node.value:
                    found.add(node.value)
    found = {"collect-rc" if w == "collect-rc-" else w for w in found}
    found -= {"collect-only", "collected-974"}  # a flag name and a verifier id, not reasons
    assert found <= _reason().REASON_WORDS
    assert _reason().REASON_WORDS - found == {"collect-other"}


def test_a_failed_write_changes_nothing_about_the_refusal(tmp_path, monkeypatch):
    (tmp_path / "collect-reasons.jsonl").mkdir()  # the record cannot be opened as a file
    bad = fake(log_path=tmp_path / "bad" / "log", timed_out=True)
    err, _ = _run(tmp_path, monkeypatch, bad)
    assert err.code == "DEFERRED_TESTS_COLLECT_FAILED"


def test_a_ctx_without_a_run_root_still_refuses_and_writes_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(deferred_collected, "_exists", lambda *a: True)
    calls = iter([None, Collected()])
    monkeypatch.setattr(deferred_collected, "_collect_all", lambda *a: next(calls))
    monkeypatch.setattr(deferred_collected, "_probe_files", lambda *a: (PATH,))
    task = SimpleNamespace(test_commit="t", base_commit="b")
    with pytest.raises(Rejected):
        deferred_collected.check(object(), task, (PATH,), set(), "r")
    assert _lines(tmp_path) == []


@pytest.mark.parametrize(("word", "change"), READER[:4])
def test_the_author_sees_the_same_text_whatever_the_word(tmp_path, monkeypatch, word, change):
    bad = fake(log_path=tmp_path / "bad" / "log", **change)
    err, _ = _run(tmp_path, monkeypatch, bad)
    assert author_reason(err, True) == AUTHOR_TEXT
    assert word not in author_reason(err, True) and "reason" not in author_reason(err, True)
    assert err.code == "DEFERRED_TESTS_COLLECT_FAILED" and err.has_detail


def test_the_refusal_text_is_the_same_as_before(tmp_path, monkeypatch):
    err, _ = _run(tmp_path, monkeypatch, fake(log_path=tmp_path / "b" / "log", timed_out=True))
    assert str(err) == (
        "DEFERRED_TESTS_COLLECT_FAILED: pytest's collect-only run on the test commit gave no "
        "usable record (collect-timeout: timeout, crash, output over the cap or no report), so "
        "Cairnwork cannot tell which tests it adds; rerunning will not change this result"
    )


MARK = "HIDDENMARK_7f3a"


def _marked(change):
    """A fake run whose every candidate-controlled field carries the hidden test's marker."""
    hidden = f"tests/test_{MARK}.py::test_{MARK}"
    fields = {
        "forged": (hidden,), "mutated": (f"tests/test_{MARK}.py",), "collected": (hidden,),
        "collect_errors": (hidden,), "outcomes": {hidden: "passed"}, "collect_skipped": (hidden,),
        "survivors": Survivors(1, (f"sleep {MARK}", MARK), (MARK,)),
    }  # fmt: skip
    keep = {k: v for k, v in fields.items() if k in change}
    return change | keep


@pytest.mark.parametrize(("word", "change"), READER)
def test_the_hidden_tests_marker_reaches_no_verifier_output(
    tmp_path, monkeypatch, caplog, word, change
):
    log = tmp_path / "bad" / "log"
    log.parent.mkdir()
    log.write_text(f"FAILED tests/test_{MARK}.py::test_{MARK} {MARK}\n")
    bad = fake(log_path=log, **_marked(change))
    bad.stdout = MARK
    with caplog.at_level(logging.DEBUG, logger=deferred_collected.LOG.name):
        err, _ = _run(tmp_path, monkeypatch, bad)
    seen = [
        (tmp_path / "collect-reasons.jsonl").read_text(),
        author_reason(err, True),
        *(repr(r.__dict__.get("reason_word")) for r in caplog.records),
    ]
    if word != "collect-survivors":  # only that warning prints the survivor argv text (#2052)
        seen += [r.getMessage() for r in caplog.records]
    assert all(MARK not in text for text in seen)
    assert [r["word"] for r in _lines(tmp_path)] == [word]
    assert set(_lines(tmp_path)[0]) == {"word", "files"}


@pytest.mark.parametrize("bad", [RuntimeError(f"boom {MARK}"), None])
def test_the_hidden_tests_marker_is_not_in_a_fault_record(tmp_path, monkeypatch, caplog, bad):
    with caplog.at_level(logging.DEBUG, logger=deferred_collected.LOG.name):
        err, _ = _run(tmp_path, monkeypatch, bad)
    assert MARK not in (tmp_path / "collect-reasons.jsonl").read_text()
    assert MARK not in author_reason(err, True)
    assert all(MARK not in r.getMessage() for r in caplog.records)


def _ctx(tmp_path):
    return SimpleNamespace(run_root=tmp_path / "runs")


def test_a_symlink_at_the_record_path_is_not_followed(tmp_path):
    target = tmp_path / "victim.txt"
    target.write_text("keep me\n")
    (tmp_path / "collect-reasons.jsonl").symlink_to(target)
    assert _reason().record(_ctx(tmp_path), "collect-timeout", 1) == "collect-timeout"
    assert target.read_text() == "keep me\n"


def test_the_record_file_is_private_and_appends(tmp_path):
    reason = _reason()
    reason.record(_ctx(tmp_path), "collect-timeout", 1)
    reason.record(_ctx(tmp_path), "collect-mutated", 2)
    path = tmp_path / "collect-reasons.jsonl"
    assert path.stat().st_mode & 0o777 == 0o600
    assert [r["word"] for r in _lines(tmp_path)] == ["collect-timeout", "collect-mutated"]


def test_an_over_long_line_is_capped(tmp_path):
    _reason().record(_ctx(tmp_path), "collect-timeout", 10**3000)
    (line,) = (tmp_path / "collect-reasons.jsonl").read_bytes().splitlines()
    assert len(line) <= 256
    assert json.loads(line)["word"] == "collect-timeout"


def test_each_line_carries_an_attempt_id(tmp_path):
    reason = _reason()
    for _ in range(2):
        reason.record(_ctx(tmp_path), "collect-timeout", 1)
    ids = [
        json.loads(line)["attempt"]
        for line in (tmp_path / "collect-reasons.jsonl").read_text().splitlines()
    ]
    assert all(isinstance(i, str) and i for i in ids) and len(set(ids)) == 2
