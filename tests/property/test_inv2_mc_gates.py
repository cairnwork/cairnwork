"""inv2-mc: invariants mined from raise/assert/fail-closed branches, aimed at "same rule, another
entrance" bypasses. Labels live in .scratch/inv2/results/mc.json (NC-xxx ids)."""

import ast
import json
import re
import subprocess
import sys
import time
from pathlib import Path

import pytest
from conftest import commit_change, git
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from cairnwork import (
    blackbox,
    candidate_shadow,
    candidate_sys_path,
    gitcmd,
    intake_request,
    issue_hook,
    issue_runner,
    issue_task,
    lineage,
    notary,
    p2p_dead_zone,
    protected_paths,
    treecompare,
)
from cairnwork.pipeline import TaskRejected, TaskSpec, check_task
from cairnwork.protected_paths import path_refusal
from cairnwork.snapshot import snapshot_candidate
from cairnwork.workspace import (
    CandidateRejected,
    check_candidate_commit,
    create_attempt_clone,
)

SRC = Path(__file__).resolve().parents[2] / "src" / "cairnwork"
SET = settings(max_examples=60, deadline=None, suppress_health_check=list(HealthCheck))

OID_REGEXES = {
    "gitcmd.OID": gitcmd.OID,
    "candidate_shadow._OID": candidate_shadow._OID,
    "candidate_sys_path._OID": candidate_sys_path._OID,
    "notary._OID": notary._OID,
    "issue_task.COMMIT": issue_task.COMMIT,
    "issue_runner.COMMIT": issue_runner.COMMIT,
    "issue_hook.COMMIT": issue_hook.COMMIT,
    "lineage.COMMIT": lineage.COMMIT,
}
HEXSET = set("0123456789abcdef")
ALPH = "0123456789abcdefABCDEFg \n\r\x00٣é"
ids = st.one_of(
    st.text(alphabet=ALPH, min_size=38, max_size=42),
    st.text(alphabet="0123456789abcdef", min_size=40, max_size=40),
    st.text(alphabet="0123456789abcdef", min_size=39, max_size=39).map(lambda s: s + "\n"),
    st.text(alphabet="0123456789abcdefABCDEF", min_size=40, max_size=40),
    st.text(alphabet="0123456789abcdef", min_size=40, max_size=40).map(lambda s: s.upper()),
    st.tuples(st.text(alphabet="0123456789abcdef", min_size=39, max_size=39), st.integers(0, 39)).map(
        lambda t: t[0][: t[1]] + "F" + t[0][t[1]:]),
)


def _is_oid(s):
    return len(s) == 40 and set(s) <= HEXSET


# NC-001 ------------------------------------------------------------------------------------
@pytest.mark.parametrize("name", sorted(OID_REGEXES))
@SET
@given(s=ids)
def test_nc001_oid_regex_language_is_exactly_lowercase_hex40(name, s):
    assert (OID_REGEXES[name].fullmatch(s) is not None) == _is_oid(s)


@SET
@given(s=ids)
def test_nc001_treecompare_oid_is_hex40_or_hex64(s):
    ok = len(s) in (40, 64) and set(s) <= HEXSET
    assert (treecompare._OID.fullmatch(s) is not None) == ok


def test_nc001_static_dollar_anchored_regexes_only_fullmatch():
    """Every module-level re.compile whose pattern ends in $ (so match() would accept a trailing
    newline) is used only through fullmatch, except four parsers that read text, not identities."""
    parsers = {"_FLAG_HEAD", "_TEMP_SHAPE", "_IMPORTED_NAME", "_HEADER"}
    seen = 0
    alltext = {p.name: p.read_text() for p in sorted(SRC.glob("*.py"))}
    for path in sorted(SRC.glob("*.py")):
        text = path.read_text()
        for m in re.finditer(r"^(\w+)\s*=\s*re\.compile\((.*)$", text, re.M):
            name, pattern = m.groups()
            if "$" not in pattern or "\\Z" in pattern or name in parsers:
                continue
            seen += 1
            uses = [u for t in alltext.values() for u in re.findall(r"\b" + name + r"\.(\w+)\(", t)]
            assert uses and set(uses) == {"fullmatch"}, (path.name, name, uses)
    assert seen >= 7
    for path in sorted(SRC.glob("*.py")):  # and nothing named like a commit id uses match()
        for m in re.finditer(r"\b(OID|_OID|COMMIT)\.(match|search)\(", path.read_text()):
            pytest.fail(f"{path.name}: {m.group(0)}")


# NC-002 / NC-003 -----------------------------------------------------------------------------
GOOD = "a" * 40


def _task(repo=Path("/nonexistent-cairnwork-inv2"), **kw):
    base = dict(
        idempotency_key="k", card_hash="c", title="t", instructions="i", repo=repo,
        base_commit=GOOD, allowed_files=("src/a.py",),
        verifiers=(("v1", ("python3", "-m", "pytest", "-q", "tests/test_x.py")),),
    )
    base.update(kw)
    return TaskSpec(**base)


@SET
@given(s=ids)
def test_nc002_check_task_rejects_every_non_oid_base_or_test_commit(s):
    if not _is_oid(s):
        with pytest.raises(TaskRejected) as info:
            check_task(_task(base_commit=s))
        assert info.value.code == "BAD_BASE"
        if s:
            with pytest.raises(TaskRejected) as info:
                check_task(_task(test_commit=s))
            assert info.value.code == "BAD_TEST_COMMIT"


def _block(files):
    body = {"difficulty": "easy", "allowed_files": files, "verification": ["x"],
            "capability_ids": ["c"]}
    return "```eia-task\n" + json.dumps(body) + "\n```\n"


PROT = list(protected_paths.PROTECTED_PATHS) + ["Tasks/x.md", "CLAUDE.MD", "tests/conftest.py"]
paths = st.one_of(
    st.text(alphabet="ab.gGiItT/_- \n\x00é~\\", min_size=0, max_size=14),
    st.sampled_from(PROT + ["src/a.py", ".gitignore", "a/.gitignore", "a/../b", "/abs", "a//b"]),
    st.sampled_from(PROT).map(lambda p: p.upper()),
    st.sampled_from(PROT).map(lambda p: p + "/x"),
)


@SET
@given(p=paths)
def test_nc003_issue_block_and_path_refusal_agree_exactly(p):
    refusal = path_refusal(p)
    try:
        issue_task.parse_task_block(_block([p]))
        code = None
    except issue_task.IssueRefused as exc:
        code = exc.code
    if refusal is not None:
        assert code == refusal[0]
    else:
        assert code not in ("TASK_ALLOWED_FILES_INVALID", "TASK_ALLOWED_FILES_PROTECTED")


@pytest.fixture(scope="module")
def mrepo(tmp_path_factory):
    path = tmp_path_factory.mktemp("mc") / "repo"
    path.mkdir()
    git(path, "init", "-q", "-b", "main", "--template=")
    git(path, "config", "user.email", "t@example.invalid")
    git(path, "config", "user.name", "t")
    (path / "src").mkdir()
    (path / "src" / "a.py").write_text("x = 1\n")
    (path / "tests").mkdir()
    (path / "tests" / "test_x.py").write_text("def test_x():\n    pass\n")
    git(path, "add", "-A")
    git(path, "commit", "-q", "-m", "base")
    return path, git(path, "rev-parse", "HEAD")


@SET
@given(p=paths)
def test_nc003_check_task_never_accepts_a_path_the_validator_refuses(mrepo, p):
    repo, base = mrepo
    if path_refusal(p) is None:
        return
    with pytest.raises(TaskRejected) as info:
        check_task(_task(repo=repo, base_commit=base, allowed_files=(p,)))
    assert info.value.code in ("BAD_SCOPE", "TASK_ALLOWED_FILES_PROTECTED",
                               "PROTECTED_VERIFIER_INPUT")


# NC-004 : every route that creates a binding runs check_task first ----------------------------
def _calls(tree):
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            f = node.func
            name = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", "")
            yield name, node.lineno


def test_nc004_ledger_bind_sites_are_exactly_the_checked_routes():
    sites = {}
    for path in sorted(SRC.glob("*.py")):
        tree = ast.parse(path.read_text())
        for fn in ast.walk(tree):
            if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                calls = list(_calls(ast.Module(fn.body, [])))
                binds = [ln for n, ln in calls if n == "bind" or n == "bind_stored"]
                checks = [ln for n, ln in calls if n in ("check_task", "check_task_for_verify")]
                if binds and fn.name not in ("bind", "bind_stored"):
                    sites[(path.name, fn.name)] = (min(binds), checks)
    assert set(sites) == {("pipeline.py", "run_task"), ("intake.py", "_bind_and_start")}
    bind_line, checks = sites[("pipeline.py", "run_task")]
    assert checks and min(checks) < bind_line
    intake = ast.parse((SRC / "intake.py").read_text())
    submit = next(f for f in ast.walk(intake) if isinstance(f, ast.FunctionDef) and f.name == "submit")
    calls = dict()
    for n, ln in _calls(ast.Module(submit.body, [])):
        calls.setdefault(n, ln)
    assert calls["check_task"] < calls["_bind_and_start"]
    callers = [path.name for path in SRC.glob("*.py") if "_bind_and_start(" in path.read_text()
               and path.name != "intake.py"]
    assert callers == []
    assert (SRC / "intake.py").read_text().count("self._bind_and_start(") == 1


# NC-005 : both candidate entrances end in the protected-path / scope gate ---------------------
def protected_samples():
    out = []
    for p in protected_paths.PROTECTED_PATHS[:12]:
        out.append(p.rstrip("*") + ("x" if p.endswith("*") else ""))
    out += ["tasks/new.md", ".github/workflows/x.yml", "CLAUDE.md", "claude.md"]
    return sorted(set(out))


@pytest.mark.parametrize("target", protected_samples())
def test_nc005_snapshot_and_commit_entrances_both_refuse_protected_paths(repo, tmp_path, target):
    base = git(repo, "rev-parse", "HEAD")
    attempt = create_attempt_clone(repo, base, tmp_path / "att", "a1")
    full = attempt.path / target
    full.parent.mkdir(parents=True, exist_ok=True)
    full.write_text("x = 1\n")
    with pytest.raises(CandidateRejected) as info:
        snapshot_candidate(repo, attempt, (target,), python=sys.executable)
    assert info.value.code == "PROTECTED_PATH"
    commit_change(repo, {target: "x = 1\n"})
    head = git(repo, "rev-parse", "HEAD")
    with pytest.raises(CandidateRejected) as info:
        check_candidate_commit(repo, attempt, head, (target,), python=sys.executable)
    assert info.value.code == "PROTECTED_PATH"


def test_nc005_out_of_scope_beats_everything_on_both_entrances(repo, tmp_path):
    base = git(repo, "rev-parse", "HEAD")
    attempt = create_attempt_clone(repo, base, tmp_path / "att", "a1")
    for bad in ("../x.py", "/etc/x", "a/../../x"):
        with pytest.raises(CandidateRejected) as info:
            snapshot_candidate(repo, attempt, (bad,), python=sys.executable)
        assert info.value.code == "OUT_OF_SCOPE"


# NC-006 : the dead-zone constant folder cannot be made to blow up -----------------------------
atoms = st.one_of(st.integers(-3, 300), st.sampled_from([0, 1, 2, 127, 128, 129, 10**40, 2**200]),
                  st.text(alphabet="ab", max_size=5), st.floats(allow_nan=False, width=32),
                  st.booleans())
OPS = ["+", "-", "*", "/", "//", "%", "**", "<<", ">>", "|", "^", "&", "==", "<", "in", "and", "or"]


def lit(v):
    return repr(v)


exprs = st.recursive(
    atoms.map(lit),
    lambda kids: st.tuples(kids, st.sampled_from(OPS), kids).map(lambda t: f"({t[0]} {t[1]} {t[2]})")
    | kids.map(lambda k: f"(not {k})") | kids.map(lambda k: f"(-{k})"),
    max_leaves=8,
)


@SET
@given(src=exprs)
def test_nc006_dead_zone_truth_is_bounded_and_total(src):
    tree = ast.parse(src, mode="eval").body
    start = time.monotonic()
    truth = p2p_dead_zone._truth(tree, False)
    assert time.monotonic() - start < 2
    assert truth in (True, False, None)
    try:
        value = p2p_dead_zone._constant(tree)
    except (TypeError, ValueError, ZeroDivisionError, OverflowError, MemoryError):
        return
    if isinstance(value, int):
        assert value.bit_length() <= 2 * p2p_dead_zone.MAX_INT_BITS + 2
    if isinstance(value, (str, bytes)):
        assert len(value) <= p2p_dead_zone.MAX_SEQUENCE_LENGTH


# NC-007 : declaration parser: only Declaration or BlackboxRejected ----------------------------
SALT = "0" * 64
GOODDECL = {"salt": SALT, "checks": [{"id": "c1", "module": "m", "function": "f",
            "cases": [{"calls": [{"args": [], "kwargs": {}}], "expected": 1}]}]}


def _mutate(raw: bytes, i: int, b: int) -> bytes:
    return raw[:i] + bytes([b]) + raw[i + 1:] if raw else raw


@SET
@given(i=st.integers(0, 400), b=st.integers(0, 255), junk=st.binary(max_size=30))
def test_nc007_blackbox_parse_never_raises_foreign_exceptions(i, b, junk):
    raw = json.dumps(GOODDECL).encode()
    for candidate in (_mutate(raw, i % len(raw), b), raw + junk, junk):
        try:
            blackbox.parse(candidate)
        except blackbox.BlackboxRejected:
            pass


@pytest.mark.parametrize("raw", [
    b'{"salt": "%s", "salt": "%s", "checks": []}' % (SALT.encode(), SALT.encode()),
    b'{"salt": "%s", "checks": NaN}' % SALT.encode(),
    b'{"salt": "%s", "checks": [Infinity]}' % SALT.encode(),
    b'{"salt": "%s", "checks": [-Infinity]}' % SALT.encode(),
    b'{"salt": "%s\\n", "checks": []}' % SALT.encode(),
    b"\xff\xfe",
])
def test_nc007_blackbox_strict_json_cases(raw):
    with pytest.raises(blackbox.BlackboxRejected):
        blackbox.parse(raw)


# NC-008 : closed request schema, fail closed with IntakeRefused only --------------------------
def _payload():
    return {"idempotency_key": "k", "card_hash": "c", "title": "t", "instructions": "i",
            "repo": "/r", "base_commit": GOOD, "allowed_files": ["src/a.py"],
            "verifiers": [["v1", ["python3", "-m", "pytest", "-q", "tests/test_x.py"]]]}


json_vals = st.recursive(
    st.one_of(st.none(), st.booleans(), st.integers(), st.text(max_size=5)),
    lambda k: st.lists(k, max_size=3) | st.dictionaries(st.text(max_size=3), k, max_size=3),
    max_leaves=5,
)


@SET
@given(key=st.sampled_from(sorted(intake_request.FIELDS | {"test_commit", "origin_url", "zzz"})),
       val=json_vals, drop=st.booleans())
def test_nc008_task_from_payload_is_closed_and_total(key, val, drop):
    payload = _payload()
    if drop:
        payload.pop(key, None)
    else:
        payload[key] = val
    try:
        task = intake_request.task_from_payload(payload)
    except intake_request.IntakeRefused:
        return
    assert set(payload) <= intake_request.FIELDS | {"test_commit"}
    assert isinstance(task.allowed_files, tuple) and all(isinstance(f, str) for f in task.allowed_files)
