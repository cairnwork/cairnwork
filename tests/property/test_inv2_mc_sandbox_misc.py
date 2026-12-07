"""inv2-mc round 2: NC-036/058/060/073/075. Fakes stand in for the bwrap backend; the report parts
source is executed as the verifier's pytest plugin would."""

import os
import types

import pytest

from cairnwork import blackbox_once, mask_recheck, p2p_selection, report_guard_parts
from cairnwork.mask_recheck import MaskChanged, PolicyChanged
from cairnwork.pipeline import TaskRejected, TaskSpec, check_task
from cairnwork.protection import PREFIX, reserved

GOOD = "a" * 40


# NC-036 : mask recheck ---------------------------------------------------------------------------
class Backend:
    name = "bwrap"
    masked_home_paths = ()

    def __init__(self, text=None, exc=None):
        self.text, self.exc = text, exc

    def policy(self, *inputs):
        if self.exc:
            raise self.exc
        return types.SimpleNamespace(text=self.text, inputs=inputs)


def pol(text, inputs=("a", "b", None)):
    return types.SimpleNamespace(text=text, inputs=inputs)


def test_nc036_masks_must_hold_for_the_whole_run(tmp_path):
    secret = tmp_path / "cred"
    secret.write_text("s")
    text = f"--tmpfs\n{secret}\n--ro-bind\n/dev/null\n{tmp_path / 'other'}\n--end"
    assert mask_recheck.mask_paths(text) == [str(secret), str(tmp_path / "other")]
    with mask_recheck.guard(Backend(text), pol(text)):  # unchanged: passes  # pyright: ignore[reportArgumentType]
        pass
    with pytest.raises(MaskChanged):  # replaced during the run (new inode)
        with mask_recheck.guard(Backend(text), pol(text)):  # pyright: ignore[reportArgumentType]
            secret.unlink()
            secret.write_text("s2")
    # a rebuilt policy with another mask list
    with pytest.raises(MaskChanged):
        with mask_recheck.guard(Backend("--tmpfs\n/x\n"), pol(text)):  # pyright: ignore[reportArgumentType]
            pass
    # same masks, other policy text: PolicyChanged (a MaskChanged)
    with pytest.raises(PolicyChanged):
        with mask_recheck.guard(Backend(text + "\n--bind\nx\ny"), pol(text)):  # pyright: ignore[reportArgumentType]
            pass
    assert issubclass(PolicyChanged, MaskChanged)


def test_nc036_recheck_error_and_missing_inputs_fail_closed():
    text = "--tmpfs\n/x\n"
    with pytest.raises(MaskChanged, match="could not be re-checked"):
        with mask_recheck.guard(Backend(exc=OSError("boom")), pol(text)):  # pyright: ignore[reportArgumentType]
            pass
    with pytest.raises(MaskChanged, match="no build inputs"):
        with mask_recheck.guard(Backend(text), pol(text, inputs=None)):  # pyright: ignore[reportArgumentType]
            pass
    with pytest.raises(ZeroDivisionError):  # the run's own error propagates untouched
        with mask_recheck.guard(Backend(text), pol(text)):  # pyright: ignore[reportArgumentType]
            raise ZeroDivisionError

    class NotBwrap(Backend):
        name = "seatbelt"

    with mask_recheck.guard(NotBwrap("different"), pol(text, inputs=None)):  # pyright: ignore[reportArgumentType]
        pass  # other backends: a no-op (observation)


# NC-058 : verifier ids ---------------------------------------------------------------------------
def task(**kw):
    base = dict(
        idempotency_key="k",
        card_hash="c",
        title="t",
        instructions="i",
        repo=__import__("pathlib").Path("/nonexistent-cairnwork-inv2"),
        base_commit=GOOD,
        allowed_files=("src/a.py",),
        verifiers=(("v1", ("python3", "-m", "pytest", "-q", "tests/test_x.py")),),
    )
    base.update(kw)
    return TaskSpec(**base)  # pyright: ignore[reportArgumentType]


def test_nc058_reserved_ids_are_refused_by_check_task_and_the_predicate(monkeypatch):
    from cairnwork import pipeline

    # the repo-dependent gates are stubbed so the verifier-id checks (not git) decide the code
    monkeypatch.setattr(pipeline, "gate_import_paths", lambda *a, **k: ())
    monkeypatch.setattr(pipeline, "protected_verifier_inputs", lambda *a, **k: ())
    assert reserved(f"{PREFIX}anything") and not reserved("v1")
    v = ("python3", "-m", "pytest", "-q", "tests/test_x.py")
    check_task(task())  # the stubbed gates let a plain id through
    with pytest.raises(TaskRejected) as e:
        check_task(task(verifiers=((f"{PREFIX}x", v),)))
    assert e.value.code == "BAD_VERIFIER"


# NC-060 : p2p selection ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "cfg,ok",
    [
        ({}, True),
        ({"p2p_selection": "off"}, True),
        ({"p2p_selection": "bogus"}, False),
        ({"p2p_selection": 1}, False),
        ({"p2p_time_budget_seconds": 0}, False),
        ({"p2p_time_budget_seconds": 86401}, False),
        ({"p2p_time_budget_seconds": True}, False),
        ({"p2p_time_budget_seconds": 1.5}, False),
        ({"p2p_time_budget_seconds": "5"}, False),
        ({"p2p_time_budget_seconds": 86400}, True),
    ],
)
def test_nc060_config_strict(cfg, ok):
    if ok:
        p2p_selection.check_p2p_config(cfg)
    else:
        with pytest.raises(ValueError):
            p2p_selection.check_p2p_config(cfg)


def test_nc060_modes():
    tests = ("tests/test_a.py", "tests/test_b.py")
    sel = p2p_selection.select_p2p_targets
    with pytest.raises(ValueError, match="unknown p2p_selection"):
        sel(("src/a.py",), tests, ("tests",), "nope")
    assert sel(("src/a.py",), tests, ("tests",), "off") == ()
    assert sel(("src/a.py",), (), ("tests",), "whole-suite") == ()
    assert sel(("src/a.py",), tests, ("tests",), "whole-suite") == tests
    assert set(sel(("src/a.py",), tests, ("tests",), "module-dir")) <= set(tests)


# NC-073 : blackbox claim dir ----------------------------------------------------------------------
def test_nc073_claim_directory_never_a_symlink(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    (tmp_path / "ln").symlink_to(real)
    with pytest.raises(OSError, match="symlink"):
        blackbox_once.consume(tmp_path / "ln", "k" * 16)
    assert list(real.iterdir()) == []
    blackbox_once.consume(tmp_path / "ok", "k" * 16)
    with pytest.raises(blackbox_once.AlreadyExposed):  # a second claim is refused
        blackbox_once.consume(tmp_path / "ok", "k" * 16)
    assert oct(os.stat(tmp_path / "ok").st_mode & 0o777) == "0o700"


# NC-075 : report_guard_parts exact-str filenames ----------------------------------------------
@pytest.fixture(scope="module")
def parts():
    ns = {"__name__": "parts"}
    exec(
        "import os, pytest\nfrom _pytest._code.code import ExceptionInfo\n"
        "from _pytest.reports import CollectReport\nfrom _pytest.mark import Mark\n"
        "from _pytest.fixtures import FixtureLookupErrorRepr\n",
        ns,
    )
    exec(compile(report_guard_parts.PARTS_SOURCE, "parts", "exec"), ns)
    return ns


class S(str):
    pass


def test_nc075_non_str_filename_or_name_raises(parts):
    code = compile("0", "/top/x.py", "exec")
    assert parts["_checkout_rel"](code, "/top") == "x.py"
    assert parts["_checkout_rel"](compile("0", "<string>", "exec"), "/top") is None
    assert parts["_checkout_rel"](compile("0", "/elsewhere/x.py", "exec"), "/top") is None
    fake = types.SimpleNamespace(co_filename=S("/top/x.py"), co_name="f")
    with pytest.raises(TypeError, match="co_filename"):
        parts["_checkout_rel"](fake, "/top")
    frame = types.SimpleNamespace(
        f_code=types.SimpleNamespace(co_filename="/top/x.py", co_name=S("f"))
    )
    tb = types.SimpleNamespace(tb_frame=frame, tb_lineno=3, tb_next=None)
    with pytest.raises(TypeError, match="co_name"):
        parts["_checkout_frame"](tb, "/top")
