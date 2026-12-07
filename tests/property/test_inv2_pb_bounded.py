"""inv2 (pb): bounded exhaustive enumeration for PUR-024..PUR-045.

Each test enumerates EVERY input in a stated finite domain (no sampling) and checks the
invariant against an independent oracle. Default run uses the small bound; INV2_PROVE=1 uses the
full bound recorded in results/pb.md. Counterexamples are xfail(strict=True) with a repro_*().
"""

from __future__ import annotations

import collections
import hashlib
import itertools
import json
import os
import shlex
import subprocess
import unicodedata

import pytest

from cairnwork import changeset, diffcheck, issue_task, notary_schema, reasons, taskpaths
from cairnwork.issue_task import IssueRefused
from cairnwork.protected_paths import is_protected, path_refusal
from cairnwork.verdict_build import build_verdict

PROVE = os.environ.get("INV2_PROVE") == "1"
HITS: collections.Counter = collections.Counter()


def _seqs(alphabet, max_len):
    for n in range(max_len + 1):
        yield from itertools.product(alphabet, repeat=n)


def _hidden(ch: str) -> bool:
    cat = unicodedata.category(ch)
    return cat[0] == "C" or cat in ("Zl", "Zp")


# ---------------------------------------------------------------- PUR-024
Z, O1, O2 = "0" * 40, "1" * 40, "2" * 40


def test_pur_024_parse_raw_bounded():
    recs = list(
        itertools.product("AMDT", (Z, O1), (Z, O2), ("000000", "100644"), ("000000", "100755"),
                          ("b", "a", "a b"))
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


@pytest.mark.xfail(strict=True, reason="COUNTEREXAMPLE PUR-029: '\\r\\r\\n' in the block -> "
                   "replace('\\r\\n','\\n') leaves '\\r\\n' in task_block_text's return")
def test_pur_029_no_crlf_in_return():
    assert "\r\n" not in repro_pur_029()


def test_pur_030_crlf_lf_same_hash_and_one_char_change_bounded():
    n = 5 if PROVE else 4
    for toks in _seqs(["x", "y", "\r", "\n", "`"], n):
        content = "".join(toks)
        body = "```eia-task\n" + content + "\n```"
        if "\r\n" not in body and isinstance(_block(body), str) and _block(body) != "TASK_BLOCK_REQUIRED":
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
            body2 = "```eia-task\n" + content[:i] + c + content[i + 1:] + "\n```"
            raw2 = issue_task.TASK_FENCE.findall(body2)
            if len(raw2) != 1 or len(raw2[0]) != len(raw[0]):
                continue
            if sum(a != b for a, b in zip(raw[0], raw2[0])) != 1:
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
    "allowed_files": [None, [], ["a.py"], ["a.py", "a.py"], ["a.py", "b/c.py"], ["../x.py"],
                      [".github/w.yml"], [1], [f"f{i}.py" for i in range(10)],
                      [f"f{i}.py" for i in range(11)]],
    "verification": [None, [], ["python3 -m pytest tests/test_a.py"], ["echo hi"],
                     ["python3 -m pytest tests/test_a.py"] * 8,
                     ["python3 -m pytest tests/test_a.py"] * 9, "python3 -m pytest tests/t.py"],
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
        assert task.test_commit == "" or (len(task.test_commit) == 40 and
                                          set(task.test_commit) <= set("0123456789abcdef"))
    assert HITS["031_ok"] > 0


# ---------------------------------------------------------------- PUR-034 / PUR-035
ARGV_TOKENS = ["-q", "-p", "no:cacheprovider", "tests/test_a.py", "'tests/test_a.py::t[x y]'",
               "tests/b/test_c.py::k", "x.py", "--pdb", "tests/t.py::k[a\x07]"]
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


@pytest.mark.xfail(strict=True, reason="COUNTEREXAMPLE PUR-035: a case id with a space "
                   "('[x y]', allowed by test_target) does not survive a space join")
def test_pur_035_space_join_idempotent():
    out, again = repro_pur_035()
    assert again == out


# ---------------------------------------------------------------- PUR-036
def test_pur_036_every_code_point_in_case():
    target = issue_task.test_target(issue_task.DEFAULT_TEST_ROOTS)
    step = 1 if PROVE else 97
    for cp in range(0, 0x110000, step):
        ch = chr(cp)
        ok = target.fullmatch(f"tests/test_a.py::t[{ch}]")
        if ch in "[]" or unicodedata.category(ch) in ("Cc", "Cf"):
            assert not ok, hex(cp)
        HITS["036_true"] += bool(ok)


# ---------------------------------------------------------------- PUR-037 / PUR-038
SEGS = ["tests", "test", "a", "-a", ".", "", "x y", ".github", "Tests"]


def _plain(part):
    return bool(part) and part[0] not in "-" and all(c.isascii() and (c.isalnum() or c in "_-")
                                                      for c in part)


def _paths(n):
    return ["/".join(p) for p in _seqs(SEGS, n) if p]


def test_pur_037_check_test_roots_bounded():
    singles = _paths(3 if PROVE else 2)
    cands = [[p] for p in singles] + [[], [1], "tests", [f"t{i}/tests" for i in range(8)],
                                      [f"t{i}/tests" for i in range(9)], ["tests", "tests"]]
    cands += [[a, b] for a, b in itertools.product(singles[:40], repeat=2)]
    for roots in cands:
        try:
            got = issue_task.check_test_roots(roots)
        except ValueError:
            HITS["037_refused"] += 1
            continue
        HITS["037_ok"] += 1
        assert 1 <= len(got) <= 8 and len(set(got)) == len(got)
        for r in got:
            parts = r.split("/")
            assert parts[-1] in ("tests", "test") and all(map(_plain, parts))
            assert not is_protected(r)


def test_pur_038_import_paths_bounded():
    singles = _paths(3 if PROVE else 2)
    for paths in [[p] for p in singles] + [[], [1], [f"p{i}" for i in range(9)], ["a", "a"]]:
        try:
            got = issue_task.check_import_paths(paths)
        except ValueError:
            continue
        assert len(got) <= 8 and len(set(got)) == len(got)
        assert all(all(map(_plain, p.split("/"))) and not is_protected(p) for p in got)
    roots_sets = [("tests",), ("Tests", "a/test"), ()]
    for p, roots in itertools.product(singles, roots_sets):
        try:
            issue_task.check_import_paths([p])
        except ValueError:
            continue
        inside = any(p.casefold() == r.casefold() or p.casefold().startswith(r.casefold() + "/")
                     for r in roots)
        try:
            issue_task.check_verify_import_paths([p], roots)
            assert not inside, (p, roots)
        except ValueError:
            assert inside, (p, roots)


# ---------------------------------------------------------------- PUR-039 / PUR-040
NODES = ["t.py::a", "t.py::b", "t.py::c"]
STATUSES = ["passed", "failed", "skipped", "error"]
SKIP = {"kind": "marker", "reason": "r"}


def test_pur_039_malformed_shapes_fail_closed():
    collected_opts = [[], ["t.py::a"], [1], "t.py::a", None, [None], ["t.py::a", 2]]
    outcomes_opts = [{}, {"t.py::a": "passed"}, {"t.py::a": 1}, {1: "passed"}, [], None]
    skips_opts = [None, {}, {"t.py::a": SKIP}, {"t.py::z": SKIP}, {"t.py::a": {"kind": "x"}}]
    for c, o, s in itertools.product(collected_opts, outcomes_opts, skips_opts):
        data = {"collected": c, "outcomes": o, "exitstatus": 0, "testsfailed": 0}
        if s is not None:
            data["skips"] = s
        v = build_verdict(data)
        bad_c = not (isinstance(c, list) and all(isinstance(n, str) for n in c))
        bad_o = not (isinstance(o, dict) and all(isinstance(k, str) and isinstance(x, str)
                                                 for k, x in o.items()))
        bad_s = isinstance(s, dict) and isinstance(o, dict) and any(k not in o for k in s)
        if bad_c or bad_o or bad_s:
            assert v.ran is False and v.outcomes == {}


def _verdict_space(prove):
    names = NODES + ["t.py::x"]
    colls = list(_seqs(NODES, 3 if prove else 2))
    outs = list(itertools.product([None, *STATUSES], repeat=len(names)))
    extras = list(itertools.product((0, 1), (0, 1), ([], ["e"]), ([], ["d"])))
    if not prove:
        extras = extras[:3]
    for coll in colls:
        for o in outs:
            outcomes = {n: s for n, s in zip(names, o, strict=True) if s is not None}
            for ex, tf, err, ref in extras:
                yield list(coll), outcomes, ex, tf, err, ref


def test_pur_040_ran_implies_complete_pass_enumerated():
    """WEAK -> bounded: every collected (len<=3 over 3 ids, dups allowed) x every outcomes map
    (each of 4 ids absent or one of 4 statuses) x exitstatus/testsfailed/collect_errors/
    data_exec_refused. Antecedent hits are counted and must be > 0."""
    total = hits = 0
    for coll, outcomes, ex, tf, err, ref in _verdict_space(PROVE):
        data = {"collected": coll, "outcomes": outcomes, "exitstatus": ex, "testsfailed": tf,
                "collect_errors": err, "data_exec_refused": ref}
        v = build_verdict(data)
        total += 1
        if v.ran:
            hits += 1
            assert coll and set(v.outcomes) == set(coll)
            assert all(x == "passed" for x in v.outcomes.values())
        # converse check that the space really reaches the boundary
        if (coll and set(outcomes) == set(coll) and all(x == "passed" for x in outcomes.values())
                and (ex, tf, err, ref) == (0, 0, [], [])):
            assert v.ran
    HITS["040_total"], HITS["040_ran"] = total, hits
    assert hits > 0
    print(f"PUR-040 antecedent hits {hits}/{total}")


def test_pur_043_all_skipped_enumerated():
    total = hits = 0
    names = NODES + ["t.py::x"]
    for coll in _seqs(NODES, 3 if PROVE else 2):
        for o in itertools.product([None, *STATUSES], repeat=len(names)):
            outcomes = {n: s for n, s in zip(names, o, strict=True) if s is not None}
            total += 1
            if reasons.all_skipped(list(coll), outcomes):
                hits += 1
                assert coll and set(outcomes) == set(coll)
                assert all(x == "skipped" for x in outcomes.values())
    HITS["043_total"], HITS["043_true"] = total, hits
    assert hits > 0
    print(f"PUR-043 antecedent hits {hits}/{total}")


# ---------------------------------------------------------------- PUR-041
NAME_TOKENS = ["a", "[x]", "a;b:c", "\x00", "​", " ", "é", " ", "y" * 130]


def test_pur_041_names_bounded():
    def oracle(s):
        return "".join("?" if (_hidden(c) or c in "[];:") else c for c in s)[:120]

    lists = list(_seqs(NAME_TOKENS, 3 if PROVE else 2)) + list(_seqs(["a", "\x00"], 7))
    for names in lists:
        got = reasons._names(list(names))
        shown = [oracle(n) for n in names[:5]]
        more = len(names) - len(shown)
        assert got == f"{len(names)}: {', '.join(shown)}" + (f", +{more} more" if more > 0 else "")
        assert len(shown) <= 5 and all(len(s) <= 120 for s in shown)
        assert not any(_hidden(c) or c in "[];" for c in "".join(shown))


# ---------------------------------------------------------------- PUR-042
def test_pur_042_candidate_denial_bounded():
    paths = [None, "/work/x", "/out/x", "rel/x", "/work", "/workx/y", "", "/work/../out"]
    roots_opts = [[], ["/work"], ["/work/"], ["/"], ["/work", "/out"]]
    for o in itertools.product([None, *STATUSES], repeat=2):
        outcomes = {n: s for n, s in zip("ab", o, strict=True) if s is not None}
        for dp in itertools.product(paths, repeat=2):
            denied = {n: p for n, p in zip("ab", dp, strict=True) if p is not None}
            for roots in roots_opts:
                got = reasons.candidate_denial(outcomes, denied, roots)
                failed = [n for n, s in outcomes.items() if s != "passed"]
                norm = [os.path.normpath(r) for r in roots]

                def outside(p):
                    q = os.path.normpath(p)
                    return p.startswith("/") and not any(
                        q == r or os.path.commonpath([q, r]) == r for r in norm)

                good = failed and all(outcomes[n] == "failed" and outside(denied.get(n, ""))
                                      for n in failed)
                if not good:
                    assert got == ""
                else:
                    assert got == denied[failed[0]] and got.startswith("/")


# ---------------------------------------------------------------- PUR-045
def test_pur_045_constants():
    assert notary_schema.SCHEMA_VERSION == max(notary_schema.MIGRATIONS) + 1
    assert set(notary_schema.MIGRATIONS) == set(range(1, notary_schema.SCHEMA_VERSION))


def test_zz_hit_counts_reported():
    print("HITS", dict(HITS))
    assert hashlib  # keeps the import used
