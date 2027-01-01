"""inv2-mc round 2: NC-065/069/070/072. Fake interpreters (shell scripts) drive module_inventory;
the old-python probe runs in a subprocess with a planted import hook."""

import json
import stat
import subprocess
import sys

import pytest

from cairnwork import blackbox_values as bv
from cairnwork import deny_channel, deny_judge, old_python_probe
from cairnwork import module_inventory as mi

T = 60


# NC-072 : blackbox expectations ------------------------------------------------------------------
class It:
    def __init__(self, expected="", tolerance="", raises=""):
        self.expected, self.tolerance, self.raises = expected, tolerance, raises


@pytest.mark.parametrize(
    "data",
    [
        {},
        {"expected": 1, "raises": {"type": "ValueError"}},
        {"expected": 1.5},
        {"expected": 1, "tolerance": {"abs_tol": 1}},  # float <-> tolerance
        {"expected": 1.5, "tolerance": {"rel_tol": 1}},
        {"expected": 1.5, "tolerance": {"abs_tol": -1}},
        {"expected": 1.5, "tolerance": {"abs_tol": float("inf")}},
        {"expected": 1.5, "tolerance": {"abs_tol": True}},
        {"expected": 1.5, "tolerance": {}},
        {"expected": 1.5, "tolerance": {"x": 1}},
        {"expected": float("nan"), "tolerance": {"abs_tol": 1}},
        {"raises": {"type": "ValueError"}, "tolerance": {"abs_tol": 1}},
        {"raises": {"type": "NotABuiltin"}},
        {"raises": {"type": "builtins.ValueError"}},
        {"raises": {"type": "ValueError", "extra": 1}},
        {"raises": "ValueError"},
        {"raises": {"type": "ValueError", "message": 5}},
        {"expected": {bv.FLOAT: "x"}},
    ],
)
def test_nc072_bad_declarations_refused(data):
    with pytest.raises(bv.BlackboxRejected):
        bv.expectation(data, "case")


def test_nc072_good_declarations_and_judging():
    exp, tol, raises = bv.expectation({"expected": 1.5, "tolerance": {"abs_tol": 0.1}}, "c")
    item = It(exp, tol)
    assert bv.judge(item, {"ok": {bv.FLOAT: (1.55).hex()}}) == "match"
    assert bv.judge(item, {"ok": {bv.FLOAT: (1.7).hex()}}) == "mismatch"
    assert bv.judge(item, {"ok": 1.55}) == "mismatch"  # an untagged float never matches
    e2 = bv.expectation({"expected": 3}, "c")
    assert bv.judge(It(e2[0]), {"ok": 3}) == "match"
    assert bv.judge(It(e2[0]), {"ok": True}) == "mismatch"  # exact JSON types: 3 is not True
    with pytest.raises(bv.BadOutput):  # an untagged float is an unreadable report, not a match
        bv.judge(It(e2[0]), {"ok": 3.0})
    r = bv.expectation({"raises": {"type": "ValueError", "message": "m"}}, "c")
    assert bv.judge(It(raises=r[2]), {"error": "ValueError", "message": "m"}) == "match"
    assert bv.judge(It(raises=r[2]), {"error": "ValueError", "message": "n"}) == "mismatch"
    assert bv.judge(It(raises=r[2]), {"ok": 1}) == "mismatch"
    assert bv.judge(It(e2[0]), {"error": "KeyError"}).startswith("error:")
    for odd in (1, [], {}, {"ok": 1, "x": 2}, {"x": 1}, {"error": 5}, {"error": "E", "message": 5}):
        with pytest.raises(bv.BadOutput):
            bv.judge(It(e2[0]), odd)


# NC-065 : deny channel ----------------------------------------------------------------------------
def test_nc065_tag_policy_shape():
    tag = deny_channel.new_tag()
    out = deny_channel.tag_policy(
        '(version 1)\n(deny default)\n(deny file-read* (literal "/x"))', tag
    )
    assert out.count(f'(with message "{tag}")') == 2
    for bad in ("(version 1)", "(deny default", '(deny file-read* (literal "/x)'):
        with pytest.raises(ValueError):
            deny_channel.tag_policy(bad, tag)
    for bad_tag in ("", "x", tag + "\n", tag.upper() + "z"):
        with pytest.raises(ValueError, match="bad tag"):
            deny_channel.tag_policy("(deny default)", bad_tag)


def test_nc065_judge_stream_unavailable_not_clean():
    w = deny_judge.Window(tag=deny_channel.new_tag())
    assert deny_judge.judge(b"", w).state == "UNAVAILABLE"
    head = b"Filtering the log data using ...\n"
    for raw in (
        head + b'{"eventMessage": 1, "timestamp": "x"}\n',
        head + b"not json\n",
        head + b'{"eventMessage": "m", "timestamp": "2026-01-01T00:00:00"}',  # half line
        head + b'{"eventMessage": "Sandbox: x(1) deny(1) file-read-data /x\\nbad", '
        b'"timestamp": "2026-01-01T00:00:00"}\n',
    ):
        ev = deny_judge.judge(raw, w)
        assert ev.state == "UNAVAILABLE", (raw, ev)
    w2 = deny_judge.Window(tag=w.tag, problem="recorder failed")
    assert deny_judge.judge(head, w2).state == "UNAVAILABLE"


def test_nc065_group_kill_refused_is_reported(monkeypatch):
    class P:
        pid = 424242

    deny_channel._GROUPS.add(P.pid)
    monkeypatch.setattr(deny_channel, "safe_killpg", lambda pid, sig: False)
    with pytest.raises(OSError, match="group kill refused"):
        deny_channel._end_group(P)
    deny_channel._end_group(P)  # a second call must not signal again (reused group id)


# NC-069 : module inventory with fake interpreters ----------------------------------------------
def fake_py(tmp_path, name, script):
    p = tmp_path / name
    p.write_text("#!/bin/sh\n" + script + "\n")
    p.chmod(p.stat().st_mode | stat.S_IXUSR)
    return str(p)


def test_nc069_version_and_probe_checks(tmp_path):
    with pytest.raises(mi.VerifierInventoryError, match="version question"):
        mi.importable_names(str(tmp_path / "missing"))
    with pytest.raises(mi.VerifierInventoryError):
        mi.importable_names(fake_py(tmp_path, "junkv", "echo hello"))
    with pytest.raises(mi.VerifierInventoryError, match="not supported"):
        mi.importable_names(fake_py(tmp_path, "py35", "echo 3 5"))
    # 3.9 (old path): the probe reply must be exactly one JSON line with the same version
    for reply in (
        '{"v":1,"version":[3,9],"names":["x"]}\n\n',  # two lines
        '{"v":2,"version":[3,9],"names":["x"]}',  # wrong v
        '{"v":1,"version":[3,8],"names":["x"]}',  # version changed
        '{"v":1,"version":[3,9],"names":["x"],"more":1}',  # extra key
        '{"v":1,"version":[3,9],"names":[1]}',  # non-str names
        '{"v":1,"version":[3.0,9],"names":[]}',
    ):
        py = fake_py(
            tmp_path,
            "py39",
            f'case "$3" in *"print(sys.version_info"*) echo 3 9;; '
            f"*) printf '%s\\n' '{reply}';; esac",
        )
        with pytest.raises(mi.VerifierInventoryError):
            mi.importable_names(py)
    ok = fake_py(
        tmp_path,
        "py39ok",
        'case "$3" in *"print(sys.version_info"*) echo 3 9;; *) '
        'echo \'{"v":1,"version":[3,9],"names":["Foo"]}\';; esac',
    )
    names = mi.importable_names(ok)
    assert "foo" in names and "_cairnwork_report_guard" in names
    bad_exit = fake_py(
        tmp_path, "py39bad", 'case "$3" in *"print(sys.version_info"*) echo 3 9;; *) exit 3;; esac'
    )
    with pytest.raises(mi.VerifierInventoryError):
        mi.importable_names(bad_exit)


# NC-070 : old python probe ------------------------------------------------------------------------
WARM = "import json, json.decoder, json.encoder, json.scanner, re, pkgutil, zipimport\n"


def probe(prefix):
    code = open(old_python_probe.__file__).read()
    return subprocess.run(
        [sys.executable, "-I", "-c", WARM + prefix + "\n" + code],
        capture_output=True,
        text=True,
        timeout=T,
        check=False,
    )


def test_nc070_clean_run_then_foreign_hooks_exit_nonzero():
    base = probe("")
    if base.returncode != 0:
        pytest.skip(f"baseline probe cannot run in this venv: {base.stderr[-200:]}")
    assert json.loads(base.stdout)["v"] == 1
    hook = probe("import sys\nsys.path_hooks.insert(0, lambda p: None)")
    assert hook.returncode != 0 and "unknown path hook" in hook.stderr
    finder = probe(
        "import sys\nclass F:\n    def find_spec(self, *a, **k):\n        return None\n"
        "sys.meta_path.insert(0, F())"
    )
    assert finder.returncode != 0, finder.stdout[-200:]
