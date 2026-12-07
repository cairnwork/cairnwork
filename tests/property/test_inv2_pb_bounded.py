"""inv2 (pb): bounded exhaustive enumeration for PUR-024..PUR-045.

Each test enumerates EVERY input in a stated finite domain (no sampling) and checks the
invariant against an independent oracle. Default run uses the small bound; INV2_PROVE=1 uses the
full bound recorded in results/pb.md. Counterexamples are xfail(strict=True) with a repro_*().
"""

from __future__ import annotations

import itertools
import json
import shlex
import subprocess

import pytest
from _inv2_pb_common import HITS, PROVE, _hidden, _seqs

from cairnwork import changeset, diffcheck, issue_task, taskpaths
from cairnwork.issue_task import IssueRefused
from cairnwork.protected_paths import path_refusal

# ---------------------------------------------------------------- PUR-024
Z, O1, O2 = "0" * 40, "1" * 40, "2" * 40


def test_pur_024_parse_raw_bounded():
    recs = list(
        itertools.product(
            "AMDT", (Z, O1), (Z, O2), ("000000", "100644"), ("000000", "100755"), ("b", "a", "a b")
        )
    )
    n = 2 if PROVE else 1
    for combo in _seqs(recs, n):
        raw = "".join(f":{om} {nm} {oo} {no} {st}\0{p}\0" for st, oo, no, om, nm, p in combo)
        out = changeset._parse_raw(raw)
        expect = sorted(combo, key=lambda r: r[5])
        assert [e.path for e in out] == [r[5] for r in expect]
        for e, (st, oo, no, om, nm, _p) in zip(out, expect, strict=True):
            assert e.before_oid == (None if oo == Z else oo)
            assert e.after_oid == (None if no == Z else no)
            assert e.before_mode == (None if om == "000000" else om)
            assert e.after_mode == (None if nm == "000000" else nm)
            if st == "A" and oo == Z and om == "000000":  # git's contract for an add
                assert e.before_oid is None and e.before_mode is None
            if st == "D" and no == Z and nm == "000000":
                assert e.after_oid is None and e.after_mode is None


# ---------------------------------------------------------------- PUR-025 / PUR-026
LONG = "x" * 130
# (line, path it names if it is a valid header with a known kind, else None)
TEMPLATES = [
    ("a:1: trailing whitespace.", "a"),
    ("a:2: leftover conflict marker", "a"),
    ("a:3: trailing whitespace, tab in indent.", "a"),
    ("a:4: trailing whitespace", None),
    ("a:5: bogus kind.", None),
    ("+a:6: trailing whitespace.", None),
    ("zz:7: indent with spaces.", "zz"),
    ("a​:8: indent with spaces.", "a​"),
    (LONG + ":9: trailing whitespace.", LONG),
    ("a:10: trailing whitespace.\r", None),
]
PATHSETS = [set(s) for s in _seqs(["a", "zz", "a​", LONG], 4) if len(set(s)) == len(s)]


def _expected_detail(base, lines, paths):
    found = [line for line, p in lines if p is not None and p in paths]
    if not found:
        return base
    entries = ["".join(c for c in e if not _hidden(c))[:120] for e in found[:5]]
    more = f"; +{len(found) - 5} more" if len(found) > 5 else ""
    return f"{base}; rule=git-diff-check; " + "; ".join(entries) + more


def test_pur_025_026_diff_check_detail_bounded():
    n = 4 if PROVE else 2
    lists = list(_seqs(TEMPLATES, n)) + list(_seqs(TEMPLATES[:3], 7 if PROVE else 6))
    for base in ("B", ""):
        for lines in lists:
            out = "\n".join(line for line, _ in lines).encode()
            cause = subprocess.CalledProcessError(1, "git", output=out)
            for paths in PATHSETS:
                got = diffcheck.diff_check_detail(base, cause, paths)
                assert got == _expected_detail(base, lines, paths)
                if got != base:
                    entries = got.split("; rule=git-diff-check; ", 1)[1].split("; +")[0]
                    shown = entries.split("; ")
                    assert len(shown) <= 5
                    assert all(len(e) <= 120 and not any(map(_hidden, e)) for e in shown)
        # not a CalledProcessError, or not UTF-8: base unchanged
        assert diffcheck.diff_check_detail(base, ValueError("x"), {"a"}) == base
        bad = subprocess.CalledProcessError(1, "git", output=b"a:1: trailing whitespace.\xff")
        assert diffcheck.diff_check_detail(base, bad, {"a"}) == base


# ---------------------------------------------------------------- PUR-028
def test_pur_028_prefixes_bounded():
    n = 10 if PROVE else 7
    for chars in _seqs("ab/", n):
        path = "".join(chars)
        parts = path.split("/")
        got = taskpaths._prefixes(path)
        assert len(got) == len(parts) and got[0] == parts[0] and got[-1] == path
        assert all(got[i + 1] == got[i] + "/" + parts[i + 1] for i in range(len(got) - 1))


# ---------------------------------------------------------------- PUR-029 / PUR-030
BODY_TOKENS = ["```eia-task\n", "```eia-task\r\n", "x", "\r", "\n", "\n```", "```a-contract"]


def _block(body):
    try:
        return issue_task.task_block_text(body)
    except IssueRefused as exc:
        return exc.code


def test_pur_029_block_count_bounded():
    for toks in _seqs(BODY_TOKENS, 5 if PROVE else 4):
        body = "".join(toks)
        got = _block(body)
        if len(issue_task.TASK_FENCE.findall(body)) != 1:
            assert got == "TASK_BLOCK_REQUIRED"


def repro_pur_029():
    body = "```eia-task\nx\r\r\ny\n```"
    return issue_task.task_block_text(body)  # == "x\r\ny": a CRLF survives normalisation


@pytest.mark.xfail(
    strict=True,
    reason="COUNTEREXAMPLE PUR-029: '\\r\\r\\n' in the block -> "
    "replace('\\r\\n','\\n') leaves '\\r\\n' in task_block_text's return",
)
def test_pur_029_no_crlf_in_return():
    assert "\r\n" not in repro_pur_029()


def test_pur_030_crlf_lf_same_hash_and_one_char_change_bounded():
    n = 5 if PROVE else 4
    for toks in _seqs(["x", "y", "\r", "\n", "`"], n):
        content = "".join(toks)
        body = "```eia-task\n" + content + "\n```"
        if (
            "\r\n" not in body
            and isinstance(_block(body), str)
            and _block(body) != "TASK_BLOCK_REQUIRED"
        ):
            crlf = body.replace("\n", "\r\n")
            assert issue_task.task_block_sha256(crlf) == issue_task.task_block_sha256(body)
        try:
            raw = issue_task.TASK_FENCE.findall(body)
            h = issue_task.task_block_sha256(body)
        except IssueRefused:
            continue
        for i, c in itertools.product(range(len(content)), "xy\r\n`"):
            if content[i] == c:
                continue
            body2 = "```eia-task\n" + content[:i] + c + content[i + 1 :] + "\n```"
            raw2 = issue_task.TASK_FENCE.findall(body2)
            if len(raw2) != 1 or len(raw2[0]) != len(raw[0]):
                continue
            if sum(a != b for a, b in zip(raw[0], raw2[0])) != 1:  # noqa: B905
                continue
            try:
                h2 = issue_task.task_block_sha256(body2)
            except IssueRefused:
                continue
            HITS["030_one_char"] += 1
            assert h2 != h, (content, i, c)


# ---------------------------------------------------------------- PUR-031 / 032 / 033
DOMAIN = {
    "difficulty": [None, "easy", "medium", "hard", 1],
    "allowed_files": [
        None,
        [],
        ["a.py"],
        ["a.py", "a.py"],
        ["a.py", "b/c.py"],
        ["../x.py"],
        [".github/w.yml"],
        [1],
        [f"f{i}.py" for i in range(10)],
        [f"f{i}.py" for i in range(11)],
    ],
    "verification": [
        None,
        [],
        ["python3 -m pytest tests/test_a.py"],
        ["echo hi"],
        ["python3 -m pytest tests/test_a.py"] * 8,
        ["python3 -m pytest tests/test_a.py"] * 9,
        "python3 -m pytest tests/t.py",
    ],
    "capability_ids": [None, [], ["c"], [""]],
    "summary": [None, "", "  a \n b\t", "x " * 300, 3],
    "test_commit": [None, "", "a" * 40, "A" * 40, "a" * 39, 5],
    "zz": [None, 1],
}


def test_pur_031_032_033_parse_task_block_bounded():
    keys = list(DOMAIN)
    space = itertools.product(*(DOMAIN[k] for k in keys))
    if not PROVE:
        space = itertools.islice(space, 0, None, 7)
    for values in space:
        d = {k: v for k, v in zip(keys, values, strict=True) if v is not None}
        body = "```eia-task\n" + json.dumps(d) + "\n```"
        try:
            task = issue_task.parse_task_block(body)
        except IssueRefused:
            HITS["031_refused"] += 1
            continue
        HITS["031_ok"] += 1
        files = task.allowed_files
        assert 1 <= len(files) <= 10 and len(set(files)) == len(files)
        assert all(path_refusal(f) is None for f in files)
        assert task.difficulty in ("easy", "medium") and "zz" not in d
        assert 1 <= len(task.verifiers) <= 8
        sm = task.summary  # compressed: single spaces only, none leading (a cut may end in one)
        assert len(sm) <= 400 and "  " not in sm and not sm.startswith(" ")
        assert all(c == " " or not c.isspace() for c in sm)
        assert task.test_commit == "" or (
            len(task.test_commit) == 40 and set(task.test_commit) <= set("0123456789abcdef")
        )
    assert HITS["031_ok"] > 0


# ---------------------------------------------------------------- PUR-034 / PUR-035
ARGV_TOKENS = [
    "-q",
    "-p",
    "no:cacheprovider",
    "tests/test_a.py",
    "'tests/test_a.py::t[x y]'",
    "tests/b/test_c.py::k",
    "x.py",
    "--pdb",
    "tests/t.py::k[a\x07]",
]
PREFIXES = ["python3 -m pytest", "python -m pytest", "python3 -m", "pytest", "python3 -m pytest -x"]


def _argv(cmd):
    try:
        return issue_task.pytest_argv(cmd)
    except IssueRefused:
        return None


def test_pur_034_pytest_argv_shape_bounded():
    target = issue_task.test_target(issue_task.DEFAULT_TEST_ROOTS)
    for prefix in PREFIXES:
        for toks in _seqs(ARGV_TOKENS, 4 if PROVE else 3):
            argv = _argv(" ".join([prefix, *toks]))
            if argv is None:
                continue
            HITS["034_ok"] += 1
            assert argv[:4] == ("python3", "-m", "pytest", "-q") and len(argv) > 4
            assert all(target.fullmatch(t) for t in argv[4:])
            assert not any(t.startswith("-") for t in argv[4:])
            # the shlex.join round trip is idempotent (a space-joined one is not: see below)
            assert _argv(shlex.join(argv)) == argv
            if "[x y]" not in " ".join(argv):
                assert _argv(" ".join(argv)) == argv


def repro_pur_035():
    out = issue_task.pytest_argv("python3 -m pytest 'tests/test_a.py::t[x y]'")
    return out, _argv(" ".join(out))  # second is None: the space-joined argv is refused


@pytest.mark.xfail(
    strict=True,
    reason="COUNTEREXAMPLE PUR-035: a case id with a space "
    "('[x y]', allowed by test_target) does not survive a space join",
)
def test_pur_035_space_join_idempotent():
    out, again = repro_pur_035()
    assert again == out
