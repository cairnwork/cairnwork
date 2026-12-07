# ruff: noqa: E501, BLE001
# pyright: reportArgumentType=false, reportCallIssue=false, reportOptionalMemberAccess=false, reportOptionalSubscript=false, reportIndexIssue=false, reportRedeclaration=false
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest
from conftest import commit_change, git  # noqa: F401
from test_inv_sm_models import Spec, explore
from test_issue_runner import FakeGitHub, issue, setup  # noqa: F401  (shared fixture)

import cairnwork.attempt_gate as gate_module
import cairnwork.deferred_tests as dtests
import cairnwork.intake as intake_module
import cairnwork.post_verified as pv
import cairnwork.takeover as takeover
from cairnwork.confined import Sweep
from cairnwork.deferred_store import consume
from cairnwork.intake import Intake, IntakeRefused
from cairnwork.issue_task import TRUST_CHECK_FAILED, task_block_text
from cairnwork.ownership import OwnershipUnknown

KEYS = ("k1", "k2")
_REPO: dict = {}


def _repo(_unused=None) -> Path:
    if "p" not in _REPO:
        import tempfile

        path = Path(tempfile.mkdtemp(prefix="inv-intake-repo-"))
        git(path, "init", "-q", "-b", "main", "--template=")
        git(path, "config", "user.email", "t@e.invalid")
        git(path, "config", "user.name", "t")
        (path / "src").mkdir()
        (path / "src" / "a.py").write_text("x = 1\n")
        (path / "tests").mkdir()
        (path / "tests" / "test_a.py").write_text("def test_a():\n    pass\n")
        git(path, "add", "-A")
        git(path, "commit", "-q", "-m", "base")
        _REPO["p"] = path
    return _REPO["p"]


def _payload(repo, key):
    return {
        "idempotency_key": key, "card_hash": "card-" + key, "title": "fix " + key, "instructions": "fix it " + key,
        "repo": str(repo), "base_commit": git(repo, "rev-parse", "HEAD"), "allowed_files": ["src/a.py"],
        "verifiers": [["pytest", ["python3", "-m", "pytest", "tests/test_a.py"]]],
    }  # fmt: skip


# ----------------------------------------------------------------- intake model (SM-030) ----
# model: {"acc": accepting, "t": {key: status}}; a key is absent until its first accepted submit
class IntakeEnv:
    repo = None

    def __init__(self, path):
        self.path = path
        made = Intake(path / "state")
        if not (path / "state" / "config.json").exists():
            (path / "state").mkdir(parents=True, exist_ok=True)
            (path / "state").chmod(0o700)
            (path / "state" / "config.json").write_text(
                json.dumps({"require_base_on_main": False, "verifier_python": sys.executable})
            )
        self.intake = made

    def tid(self, key):
        return self.intake.ledger.get(idempotency_key=key).task_id


def _in_patch():
    s = ExitStack()
    s.enter_context(mock.patch.object(intake_module, "_spawn", lambda argv, **kw: None))
    s.enter_context(mock.patch.object(takeover, "sweep_marked", lambda *a, **k: Sweep(listed=True)))
    return s


IN_ACTIONS = (
    [("submit", k) for k in KEYS] + [("cancel", k) for k in KEYS] + [("fail", k) for k in KEYS]
    + [("supersede", k) for k in KEYS] + [("accept", False), ("accept", True)]
)  # fmt: skip


def _in_seed(env):
    env.intake.set_accepting(True)


def in_enabled(m, a):
    if a[0] in ("cancel", "fail", "supersede"):
        return a[1] in m["t"]
    return True


def in_model(m, a):
    op, k = a
    t = m["t"]
    if op == "accept":
        m["acc"] = k
        return "ok"
    if op == "submit":
        if k in t:
            return ("dup", t[k])
        if not m["acc"]:
            return "NOT_ACCEPTING"
        t[k] = "BOUND"
        return ("new", "BOUND")
    if op == "cancel":
        if t[k] == "BOUND":
            t[k] = "CANCELLED"
            return "CANCELLED"
        return "NOT_CANCELLABLE"
    if op == "fail":  # the runner dies: only a BOUND task is failed this way
        if t[k] == "BOUND":
            t[k] = "FAILED"
            return "FAILED"
        return "noop"
    if t[k] in (
        "BOUND",
        "FAILED",
    ):  # supersede (ledger TRANSITIONS allow BOUND too), sweep gone, no marks
        t[k] = "SUPERSEDED"
        return "SUPERSEDED"
    return "NOT_SUPERSEDABLE"


def in_real(env, a):
    op, k = a
    it = env.intake
    try:
        if op == "accept":
            it.set_accepting(k)
            return "ok"
        if op == "submit":
            before = None
            try:
                before = env.tid(k)
            except OwnershipUnknown:
                pass
            out = it.submit(_payload(_repo(), k))
            if out["duplicate"]:
                assert before == out["task_id"], "a duplicate submit must return the bound task id"
                return ("dup", out["status"])
            assert before is None
            return ("new", out["status"])
        if op == "cancel":
            return it.cancel(env.tid(k))["status"]
        if op == "fail":
            if it.ledger.get(task_id=env.tid(k)).status == "BOUND":
                return it.ledger.set_status(env.tid(k), "FAILED").status
            return "noop"
        return it.supersede(env.tid(k))["status"]
    except IntakeRefused as exc:
        return exc.code


def in_obs_real(env):
    rows = []
    for k in KEYS:
        try:
            rows.append((k, env.intake.ledger.get(idempotency_key=k).status))
        except OwnershipUnknown:
            pass
    logs = len(list(env.intake.run_root.glob("*.runner.log")))
    reqs = (
        len(list((env.path / "state" / "requests").glob("*")))
        if (env.path / "state" / "requests").exists()
        else 0
    )
    return (env.intake.accepting(), tuple(rows), logs, reqs)


def in_obs_model(m):
    n = len(m["t"])
    return (
        m["acc"],
        tuple(sorted(m["t"].items())),
        n,
        n,
    )  # one runner start and one request per bound key


def _in_key(m):
    return (m["acc"], tuple(sorted(m["t"].items())))


def _in_spec(accept_toggle=True):
    actions = IN_ACTIONS if accept_toggle else [a for a in IN_ACTIONS if a[0] != "accept"]
    return Spec(
        "intake",
        lambda: {"acc": True, "t": {}},
        IntakeEnv,
        actions,
        in_enabled,
        in_model,
        in_real,
        in_obs_model,
        in_obs_real,
        _in_key,
        seed=_in_seed,
        patch=_in_patch,
    )


@pytest.fixture(scope="module")
def intake_explored(tmp_path_factory):
    return explore(_in_spec(False), tmp_path_factory.mktemp("intake"), max_states=60)


# ------------------------------------------------- SM-032 attempt_gate fails closed -----------
def _gate_case(trust, current):
    asked = []
    body = f"```eia-task\n{json.dumps({'difficulty': 'easy'})}\n```"
    sha = hashlib.sha256(task_block_text(body).encode()).hexdigest()

    def do_trust(number, label):
        asked.append("trust")
        if trust == "raises":
            raise RuntimeError("gh down")
        return {"ok": "", "unread": TRUST_CHECK_FAILED, "other": "AUTHOR_NOT_TRUSTED"}[trust]

    def do_current(number):
        asked.append("current")
        if current == "raises":
            raise RuntimeError("gh down")
        return {
            "body": {
                "same": body,
                "edited": body.replace("easy", "hard"),
                "noblock": "no block here",
                "empty": None,
            }[current]
        }

    gh = SimpleNamespace(trust=do_trust, current=do_current)
    return gate_module.attempt_gate(gh, 7, sha)(), asked


# ------------------------------------------------- SM-033 post_verified never raises ----------
def _hook_case(tmp_path, kind, calls):
    cfg = {"post_verified_hook": "/x/hook", "post_verified_hook_seconds": 5}
    outs = {
        "ok": lambda: (0, "out", "err"),
        "exit1": lambda: (1, b"o".decode(), "bad"),
        "timeout_none": lambda: (_ for _ in ()).throw(
            subprocess.TimeoutExpired("h", 5, output=None, stderr=None)
        ),
        "timeout_bytes": lambda: (_ for _ in ()).throw(
            subprocess.TimeoutExpired("h", 5, output=b"o", stderr=b"e")
        ),
        "oserror": lambda: (_ for _ in ()).throw(OSError("no exec")),
        "subproc": lambda: (_ for _ in ()).throw(subprocess.SubprocessError("odd")),
    }
    results = []
    with (
        mock.patch.object(pv, "_run", lambda *a, **k: outs[kind]()),
        mock.patch.object(pv, "alert", lambda m: None),
    ):
        for _ in range(calls):
            results.append(
                pv.run_post_verified_hook(
                    tmp_path,
                    cfg,
                    task_id="t",
                    attempt_id="a",
                    candidate="c",
                    clone=tmp_path,
                    repo_slug="o/r",
                    gh="/bin/false",
                )
            )
    return results


# ------------------------------------------------- SM-034 deferred consume is one-shot ---------
SHA_A, SHA_B = "a" * 40, "b" * 40
DF_ACTIONS = [("c", s, r) for s in (SHA_A, SHA_B, "zz") for r in (True, False)]


class DfEnv:
    def __init__(self, path):
        self.used = path / "used"


def df_model(m, a):
    _, sha, record = a
    if sha == "zz":
        return "TEST_COMMIT_INVALID"
    if sha in m:
        return "TEST_COMMIT_ALREADY_EXPOSED"
    if record:
        m.add(sha)
    return "ok"


def df_real(env, a):
    _, sha, record = a
    try:
        consume(env.used, sha, record=record)
        return "ok"
    except dtests.TestCommitRejected as exc:
        return exc.code


def df_obs_real(env):
    return tuple(sorted(p.name for p in env.used.iterdir())) if env.used.exists() else ()


DF = Spec("deferred", set, DfEnv, DF_ACTIONS, lambda m, a: True, df_model, df_real,
          lambda m: tuple(sorted(m)), df_obs_real, lambda m: tuple(sorted(m)))  # fmt: skip
