"""inv2 pa: bounded exhaustive enumeration, Z3 models (with conformance) and counterexample repros
for PUR-001..PUR-023. Default bounds are small; INV2_PROVE=1 runs the bounds quoted in
~/workspace/.scratch/inv2/results/pa.md."""

from __future__ import annotations

import ast
import itertools
import os
import re
import sys
import unicodedata
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from cairnwork import changeset, name_keys, node_ids, protected_paths, receipt_binding, textclean
from cairnwork.core_request import change_manifest
from cairnwork.test_commit_paths import _keys
from cairnwork.verdict_record import Verdict
from cairnwork_protocol import change_manifest_hash

sys.path.insert(0, str(Path(__file__).parent / "models" / "inv2_pa"))


def z3_models_or_skip():
    pytest.importorskip("z3")  # z3 is not a project dependency; only the Z3 tests skip
    import z3_models  # pyright: ignore[reportMissingImports]

    return z3_models


PROVE = os.environ.get("INV2_PROVE") == "1"
prove_only = pytest.mark.skipif(not PROVE, reason="long proof; INV2_PROVE=1")
ALL_CP = range(0x110000)


def seqs(tokens, n):
    for k in range(n + 1):
        for t in itertools.product(tokens, repeat=k):
            yield "".join(t)


# ---- PUR-001..007 protected_paths -------------------------------------------------------------
PATH_TOKENS = ["a", "A", ".", "/", "..", ".gitignore", ".github", "src", "cairnwork", "-", "_"]


def _check_path(s):
    r = protected_paths.path_refusal(s)
    prot = protected_paths.is_protected(s)
    if prot:  # PUR-004
        assert r is not None and r[0] == "TASK_ALLOWED_FILES_PROTECTED", s
    assert (protected_paths.protected_note(s) == "") == (not prot), s  # PUR-006
    if r is None:  # PUR-002
        checked = s[:-10] + "x" if s == ".gitignore" or s.endswith("/.gitignore") else s
        assert protected_paths.SAFE_PATH.fullmatch(checked), s
        parts = s.split("/")
        assert ".." not in parts and all(not p.startswith(".") for p in parts[:-1]), s
        assert not parts[-1].startswith(".") or parts[-1] == ".gitignore", s


def test_pur_002_004_006_tokens_exhaustive():
    for s in seqs(PATH_TOKENS, 6 if PROVE else 3):
        _check_path(s)


def test_pur_002_004_006_chars_exhaustive():
    for s in seqs("ab./_-", 7 if PROVE else 4):
        _check_path(s)


@pytest.mark.parametrize("x", [None, 0, 1.5, b"a", ["a"], ("a",), {"a": 1}, True, object()])
def test_pur_001_non_str(x):
    assert protected_paths.path_refusal(x)[0] == "TASK_ALLOWED_FILES_INVALID"  # pyright: ignore


def test_pur_003_oversized_all_lengths():
    for n in range(513, 2048 if PROVE else 600):
        for ch in "a/.":
            assert protected_paths.path_refusal(ch * n) is not None


def _upper_mismatches():
    """Code points whose upper() casefolds differently from their own casefold, substituted at
    every position of every protected rule spelling; returns the paths whose protection flips."""
    odd = [chr(cp) for cp in ALL_CP if chr(cp).upper().casefold() != chr(cp).casefold()]
    bases = [
        r.rstrip("*") + ("x" if r.endswith("*") else "") for r in protected_paths.PROTECTED_PATHS
    ]
    bases += [n.replace("*", "x") for n in protected_paths.PROTECTED_NAMES]
    bad = []
    for c in odd:
        for base in bases:
            for i in range(len(base)):
                p = base[:i] + c + base[i + 1 :]
                if protected_paths.is_protected(p) != protected_paths.is_protected(p.upper()):
                    bad.append(p)
    return odd, bad


@pytest.mark.xfail(strict=True, reason="COUNTEREXAMPLE PUR-005: dotless i U+0131 upper()s to I")
def test_pur_005_repro():
    repro_pur_005()


def repro_pur_005():
    p = "src/ca\u0131rnwork/x.py"  # not protected; its upper() SRC/CAIRNWORK/X.PY is
    assert protected_paths.is_protected(p) == protected_paths.is_protected(p.upper())


@prove_only
def test_pur_005_all_single_codepoint_substitutions():
    """Bounded: every single code point swapped into a protected rule; lists all flips."""
    odd, flips = _upper_mismatches()
    assert flips, "expected the U+0131 family"
    print("PUR-005 odd code points:", [hex(ord(c)) for c in odd][:60], len(odd))
    print("PUR-005 flips:", len(flips), sorted({ascii(f) for f in flips})[:40])


@pytest.mark.xfail(strict=True, reason="COUNTEREXAMPLE PUR-007: ':' at the end of the shown path")
def test_pur_007_repro_trailing_colon():
    repro_pur_007()


def repro_pur_007():
    assert "::" not in protected_paths.protected_note(".github/a:")


@pytest.mark.xfail(strict=True, reason="COUNTEREXAMPLE PUR-007: '::' expansion after the 200 cut")
def test_pur_007_repro_length():
    note = protected_paths.protected_note(".github/" + "::" * 120)
    shown = note.split(": protected by Cairnwork policy", 1)[0]
    assert "::" not in note and len(shown) <= 200


# ---- PUR-008..010 name_keys -------------------------------------------------------------------
NAME_ALPHA = ["a", "A", "e", "é", "́", "ß", "s", "S", "ı", "I", "i", "K", "k", "ͅ", "ι", "ſ"]


def test_pur_008_009_z3_models():
    z3_models = z3_models_or_skip()
    assert z3_models.prove_008() == "unsat"
    assert z3_models.prove_009() == "unsat"


@given(st.text(max_size=12), st.text(max_size=12))
@settings(max_examples=300 if PROVE else 60, deadline=None, derandomize=True)
def test_pur_008_009_conformance(a, b):
    """Model correspondence: same_name(a,b) == keys share an element, keys = (cf, NFC∘cf∘NFC)."""
    nfc = lambda x: unicodedata.normalize("NFC", x)  # noqa: E731
    assert _keys(a) == (a.casefold(), nfc(nfc(a).casefold()))
    ka, kb = (a.casefold(), nfc(nfc(a).casefold())), (b.casefold(), nfc(nfc(b).casefold()))
    assert name_keys.same_name(a, b) == any(x == y for x in ka for y in kb)


def test_pur_008_009_bounded():
    words = list(seqs(NAME_ALPHA, 2 if PROVE else 1))
    for a, b in itertools.product(words, repeat=2):
        s = name_keys.same_name(a, b)
        assert s == name_keys.same_name(b, a)
        if a.casefold() == b.casefold() or unicodedata.normalize("NFC", a) == unicodedata.normalize(
            "NFC", b
        ):
            assert s, (a, b)
    for a in words:
        assert name_keys.same_name(a, a)


def test_pur_010_bounded():
    words = list(seqs("aA/é", 5 if PROVE else 3))
    for path, top in itertools.product(words, repeat=2):
        r = name_keys.rest_under(path, top)
        pp, tp = path.split("/"), top.split("/")
        if len(pp) <= len(tp):
            assert r is None
        if r is not None:
            assert pp[len(tp) :] == r.split("/")
            assert all(name_keys.same_name(p, t) for p, t in zip(pp, tp, strict=False))


# ---- PUR-011..015 textclean -------------------------------------------------------------------
def test_pur_011_all_codepoints():
    for cp in ALL_CP:
        c = chr(cp)
        cat = unicodedata.category(c)
        assert textclean.is_hidden(c) == (cat[0] == "C" or cat in ("Zl", "Zp"))


KEEPS = ("", "\n", "\t\n", "​")


def test_pur_012_013_all_codepoints():
    """Per-character half of the proof: every code point (and every keep set used)."""
    for cp in ALL_CP:
        c = chr(cp)
        out = textclean.shown(c)
        assert out[0] == out[-1] == "'" and not any(textclean.is_hidden(x) for x in out)
        for keep in KEEPS:
            once = textclean.replace_hidden(c, "", keep)
            assert all(not textclean.is_hidden(x) or x in keep for x in once)
            assert textclean.replace_hidden(once, "", keep) == once


@given(st.text(max_size=30), st.sampled_from(KEEPS))
@settings(max_examples=300 if PROVE else 60, deadline=None, derandomize=True)
def test_pur_012_013_homomorphism_conformance(text, keep):
    """Composition half: both functions are per-character maps (join over chars)."""
    assert textclean.replace_hidden(text, "", keep) == "".join(
        textclean.replace_hidden(c, "", keep) for c in text
    )
    assert textclean.shown(text) == "'" + "".join(textclean.shown(c)[1:-1] for c in text) + "'"


@prove_only
def test_pur_014_all_codepoints_roundtrip():
    for cp in ALL_CP:
        c = chr(cp)
        assert ast.literal_eval(textclean.shown(c)) == c, hex(cp)


def test_pur_014_pairs_bounded():
    alpha = [
        "a",
        "0",
        "f",
        "\\",
        "'",
        '"',
        "\n",
        "\x00",
        "\x7f",
        "​",
        "\ud800",
        "\U000e0001",
        "x",
        "u",
        "U",
    ]
    for s in seqs(alpha, 3 if PROVE else 2):
        assert ast.literal_eval(textclean.shown(s)) == s


def test_pur_015_bounded():
    for s in seqs(":#[\\'x\n", 8 if PROVE else 5):
        out = textclean.log_safe(s)
        assert "::" not in out and "##[" not in out, s
        assert not any(textclean.is_hidden(c) for c in out), s


# ---- PUR-016..019 node_ids --------------------------------------------------------------------
NODE_TOKENS = ["a", ".py", "::", ":", "[", "]", "/", "1"]


def test_pur_016_bounded():
    for s in seqs(NODE_TOKENS, 6 if PROVE else 4):
        once = node_ids.without_case(s)
        assert node_ids.without_case(once) == once, s


def test_pur_017_bounded(monkeypatch):
    """Two roots (checkout and an alias realpath): any collision -> verdict returned as is; else
    every id converted."""
    monkeypatch.setattr(node_ids.os.path, "realpath", lambda p: "/s")
    params = list(seqs(["/r", "/s", "a", "<cw-checkout>", "\\"], 3 if PROVE else 2))
    ids = ["t.py::f[" + p + "]" for p in params]
    roots = tuple(sorted({"/r", "/s"}, key=len, reverse=True))  # same construction as the code
    for x, y in itertools.combinations(ids, 2):
        v = Verdict(False, {x: "passed", y: "failed"})
        out = node_ids.normalise_run_ids(v, "/r")
        cx, cy = (node_ids._normalise_id(i, roots) for i in (x, y))
        if cx == cy:
            assert out is v
        else:
            assert set(out.outcomes) == {cx, cy}


def test_pur_018_bounded():
    toks = ["a", "/r", "/", "[", "\\", "<cw-checkout>", "x"]
    seen = {}
    pat = re.compile(r"(?<![A-Za-z0-9._/-])/r(?=$|/|[^A-Za-z0-9._/-])")
    for p in seqs(toks, 6 if PROVE else 4):
        nid = "t.py::f[" + p
        out = node_ids._normalise_id(nid, ("/r",))
        if node_ids.PLACEHOLDER not in p and not pat.search(p):
            assert out == nid
        assert seen.setdefault(out, nid) == nid, (nid, seen[out])  # injective for one root


@pytest.mark.xfail(
    strict=True, reason="COUNTEREXAMPLE PUR-019: '//' leaves the tail of an absolute path"
)
def test_pur_019_repro():
    repro_pur_019()


def repro_pur_019():
    out = node_ids.mask_paths("see /home//james/secret now")
    assert not re.search(r"(?<![A-Za-z0-9._/-])/(?:[^\s/'\"<>\]]+/)+", out), out


def test_pur_019_length_printable_bounded():
    for s in seqs("a/ \n\x00", 6 if PROVE else 4):
        out = node_ids.mask_paths(s * 50)
        assert len(out) <= 200 and out.isprintable()


# ---- PUR-020..023 changeset / receipt_binding -------------------------------------------------
def _entry(p, k):
    return changeset.ManifestEntry(p, k, None, "1" * 40, None, "100644")


def _cs(entries, cand="c" * 40):
    return changeset.GitChangeSet("b" * 40, cand, "t" * 40, "u" * 40, tuple(entries))


def _request(c):
    m = change_manifest(c)
    return {
        "change_manifest": m,
        "change_set": {
            "diff_hash": change_manifest_hash(m),
            "paths": c.paths,
            "deleted_paths": c.deleted_paths,
            "source_revision": f"git-commit:{c.base_commit}",
            "target_revision": f"git-commit:{c.candidate_commit}",
        },
    }


def test_pur_020_z3_model():
    z3_models = z3_models_or_skip()
    assert z3_models.prove_020() == "unsat"


ENTRY_SETS = [[], [("a", "ADD")], [("a", "DELETE")], [("b", "MODIFY"), ("a", "DELETE")]]


def test_pur_020_conformance_and_mutations():
    for es in ENTRY_SETS:
        c = _cs([_entry(*e) for e in es])
        req = _request(c)
        assert receipt_binding.request_matches(req, c)
        for bad in (None, [], "x", 1, ()):
            assert not receipt_binding.request_matches({**req, "change_set": bad}, c)
        for key in req["change_set"]:
            for val in ("x", [], None, ["zz"]):
                mutated = {**req, "change_set": {**req["change_set"], key: val}}
                assert receipt_binding.request_matches(mutated, c) == (
                    req["change_set"][key] == val
                )
        assert not receipt_binding.request_matches({**req, "change_manifest": {}}, c)
        for other in ENTRY_SETS:  # the change itself differs
            c2 = _cs([_entry(*e) for e in other])
            assert receipt_binding.request_matches(req, c2) == (other == es)
        assert not receipt_binding.request_matches(req, _cs([_entry(*e) for e in es], "d" * 40))


def test_pur_021_bounded():
    atoms = [(p, k) for p in "abc" for k in ("ADD", "MODIFY", "DELETE")]
    for n in range(4 if PROVE else 3):
        for es in itertools.product(atoms, repeat=n):
            c = _cs([_entry(*e) for e in es])
            assert c.paths == sorted(c.paths) and c.deleted_paths == sorted(c.deleted_paths)
            assert set(c.deleted_paths) <= set(c.paths)


def test_pur_022_enumerated():
    for tt in (False, True):
        for rev in ("", "a", "0" * 40):
            g = changeset.GitChangeSet("b", rev, "t", rev + "x", (), tt)
            assert g.target_revision == (f"git-tree:{rev}x" if tt else f"git-commit:{rev}")


RAW_TOKENS = ["\0", " ", ":", "A", "X", "p", ":0 0 0 0 A", "1 1 1 1 D", "0 0 0 0 X"]


def _bad(raw):
    fields = raw.split("\0")
    if fields and fields[-1] == "":
        fields.pop()
    if len(fields) % 2:
        return True
    for h in fields[0::2]:
        parts = h.lstrip(":").split(" ")
        if len(parts) != 5 or parts[4] not in ("A", "M", "D", "T"):
            return True
    return False


def test_pur_023_bounded():
    for raw in seqs(RAW_TOKENS, 7 if PROVE else 5):
        try:
            changeset._parse_raw(raw)
            raised = False
        except changeset.ChangeSetError:
            raised = True
        assert raised == _bad(raw), repr(raw)
