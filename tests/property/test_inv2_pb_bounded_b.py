"""inv2 (pb): bounded enumeration, PUR-036..045 (split from test_inv2_pb_bounded.py)."""

from __future__ import annotations

import hashlib
import itertools
import os
import unicodedata
from pathlib import Path

import pytest
from _inv2_pb_common import HITS, PROVE, _hidden, _seqs
from hypothesis import given
from hypothesis import strategies as st

from cairnwork import issue_task, notary_schema, reasons, treecompare
from cairnwork.gitcmd import GitCommandError
from cairnwork.protected_paths import is_protected
from cairnwork.verdict_build import build_verdict

# ---------------------------------------------------------------- PUR-027 program gate (no z3)
_GATE_MSG = "full lowercase hex"


def _gate_raises(commit):
    try:
        treecompare.tree_differences(Path("/nonexistent"), commit, Path("/x"))
    except GitCommandError as e:
        return _GATE_MSG in str(e)
    except Exception:  # noqa: BLE001 - got past the gate into git/IO
        return False
    return False


@given(st.text(alphabet="0123456789abcdefA^~", max_size=70))
def test_pur_027_program_gate_is_the_regex(commit):
    """tree_differences raises the id error iff _OID does not fullmatch (before any git call)."""
    assert _gate_raises(commit) == (not treecompare._OID.fullmatch(commit))


def test_pur_027_program_gate_edges():
    h = "a" * 40
    for bad in (h + "^", h + "~1", h + "x", "a" * 88, "a" * 41, "A" * 40, "0" * 39 + "\n"):
        with pytest.raises(GitCommandError, match=_GATE_MSG):
            treecompare.tree_differences(Path("/nonexistent"), bad, Path("/x"))
    for good in (h, "a" * 64):
        assert not _gate_raises(good), good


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
    return (
        bool(part)
        and part[0] not in "-"
        and all(c.isascii() and (c.isalnum() or c in "_-") for c in part)
    )


def _paths(n):
    return ["/".join(p) for p in _seqs(SEGS, n) if p]


def test_pur_037_check_test_roots_bounded():
    singles = _paths(3 if PROVE else 2)
    cands = [[p] for p in singles] + [
        [],
        [1],
        "tests",
        [f"t{i}/tests" for i in range(8)],
        [f"t{i}/tests" for i in range(9)],
        ["tests", "tests"],
    ]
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
        inside = any(
            p.casefold() == r.casefold() or p.casefold().startswith(r.casefold() + "/")
            for r in roots
        )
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
        bad_o = not (
            isinstance(o, dict)
            and all(isinstance(k, str) and isinstance(x, str) for k, x in o.items())
        )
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
        data = {
            "collected": coll,
            "outcomes": outcomes,
            "exitstatus": ex,
            "testsfailed": tf,
            "collect_errors": err,
            "data_exec_refused": ref,
        }
        v = build_verdict(data)
        total += 1
        if v.ran:
            hits += 1
            assert coll and set(v.outcomes) == set(coll)
            assert all(x == "passed" for x in v.outcomes.values())
        # converse check that the space really reaches the boundary
        if (
            coll
            and set(outcomes) == set(coll)
            and all(x == "passed" for x in outcomes.values())
            and (ex, tf, err, ref) == (0, 0, [], [])
        ):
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
                        q == r or os.path.commonpath([q, r]) == r
                        for r in norm  # noqa: B023 (called within this iteration only)
                    )

                good = failed and all(
                    outcomes[n] == "failed" and outside(denied.get(n, "")) for n in failed
                )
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
