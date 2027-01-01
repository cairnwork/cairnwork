"""inv2 (pb): Z3 proofs for the regex cores of PUR-027 (treecompare._OID) and PUR-044
(lineage.ORIGIN), with conformance tests binding each Z3 model to Python's re.

Trust base: Z3's string/regex theory; Z3 characters range over 0..0x2FFFF (Python's over
0..0x10FFFF). The proved properties only name ASCII characters, and the [^...] class is modelled as
the complement within Z3's domain, so the result holds modulo that model correspondence.
"""

from __future__ import annotations

from importlib.util import find_spec
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from cairnwork import lineage, treecompare

# Not a module-level importorskip: that hides every test from `pytest --collect-only`, which the
# macOS shard check (tests/test_ci_macos_shard.py) compares against the shard file list.
z3: Any = pytest.importorskip("z3") if find_spec("z3") else None
pytestmark = pytest.mark.skipif(z3 is None, reason="z3-solver not installed (see #2165)")


def _hex():
    return z3.Union(z3.Range("0", "9"), z3.Range("a", "f"))


def oid_re():
    h = _hex()
    return z3.Concat(z3.Loop(h, 40, 40), z3.Option(z3.Loop(h, 24, 24)))


def _seg():
    """An over-approximation of [^/:@\\s]+: only '/', ':', '@' and ' ' are excluded, so the
    model language is a SUPERSET of ORIGIN's; a property proved for every model member holds
    for every ORIGIN match (conformance: Python match => model match)."""
    r = lambda a, b: z3.Range(chr(a), chr(b))  # noqa: E731
    return z3.Plus(
        z3.Union(r(0, 0x1F), r(0x21, 0x2E), r(0x30, 0x39), r(0x3B, 0x3F), r(0x41, 0x2FFFF))
    )


def origin_re():
    return z3.Concat(z3.Re("https://github.com/"), _seg(), z3.Re("/"), _seg())


def _unsat(*facts):
    s = z3.Solver()
    s.set("timeout", 120_000)
    s.add(*facts)
    return s.check()


def test_pur_027_z3_oid_only_full_lower_hex():
    x = z3.String("x")
    inre = z3.InRe(x, oid_re())
    assert _unsat(inre, z3.Not(z3.Or(z3.Length(x) == 40, z3.Length(x) == 64))) == z3.unsat
    assert _unsat(inre, z3.Not(z3.InRe(x, z3.Star(_hex())))) == z3.unsat


def test_pur_044_z3_origin_never_userinfo_or_trailing_slash():
    x = z3.String("x")
    inre = z3.InRe(x, origin_re())
    for bad in (
        z3.Contains(x, z3.StringVal("@")),
        z3.SuffixOf(z3.StringVal("/"), x),
        z3.Not(z3.PrefixOf(z3.StringVal("https://github.com/"), x)),
        z3.Contains(x, z3.StringVal(" ")),
        z3.Contains(z3.SubString(x, 19, z3.Length(x)), z3.StringVal("//")),
        z3.Contains(z3.SubString(x, 19, z3.Length(x)), z3.StringVal(":")),
    ):
        assert _unsat(inre, bad) == z3.unsat, bad


def _z3_member(s: str, regex) -> bool:
    if any(ord(c) >= 0x30000 for c in s):
        pytest.skip("outside z3 char domain")
    solver = z3.Solver()
    solver.add(z3.InRe(z3.StringVal(s), regex))
    return solver.check() == z3.sat


_OID_EDGES = ["a" * 40, "a" * 64, "a" * 41, "A" * 40, "g" * 40, "a" * 63, "", "0" * 39 + "\n"]


@settings(max_examples=150, deadline=None)
@given(
    st.one_of(
        st.text(alphabet="0123456789abcdefABg^\n", min_size=38, max_size=66),
        st.sampled_from(_OID_EDGES),
    )
)
def test_pur_027_model_conformance(s):
    assert _z3_member(s, oid_re()) == bool(treecompare._OID.fullmatch(s))


_ORIGIN_EDGES = [
    "https://github.com/a/b",
    "https://github.com/a/b/",
    "https://u@github.com/a/b",
    "https://github.com/a/b c",
    "https://github.com/a//b",
    "https://github.com/a/b　",
    "https://github.com/a/b.git",
    "https://github.com/a:b/c",
    "http://github.com/a/b",
]


@settings(max_examples=150, deadline=None)
@given(
    st.one_of(
        st.text(alphabet="ab/:@ .\t　é").map(lambda t: "https://github.com/" + t),
        st.sampled_from(_ORIGIN_EDGES),
    )
)
def test_pur_044_model_conformance(s):
    if lineage.ORIGIN.fullmatch(s):  # one-directional: the model over-approximates
        assert _z3_member(s, origin_re())


def test_pur_027_conformance_edges():
    """Fixed edge cases (incl. the 88-hex that the length-66 generator never reaches)."""
    blocked = ["a" * 88, "a" * 64 + "a" * 24, "a" * 63, "a" * 41, "A" * 40, "0" * 39 + "\n"]
    for s in blocked:
        assert not _z3_member(s, oid_re()), s
        assert not treecompare._OID.fullmatch(s), s
    for s in ("a" * 40, "a" * 64):
        assert _z3_member(s, oid_re()), s
        assert treecompare._OID.fullmatch(s), s


def test_pur_044_conformance_edges():
    """Fixed ORIGIN edges: the host dot is literal; no userinfo, trailing slash or space."""
    rejected = [
        "https://githubXcom/a/b",
        "https://github.com/a@b/c",
        "https://github.com/a/b/",
        "https://github.com/a b/c",
    ]
    for s in rejected:
        assert not lineage.ORIGIN.fullmatch(s), s
        assert not _z3_member(s, origin_re()), s
    ok = "https://github.com/a/b"
    assert lineage.ORIGIN.fullmatch(ok)
    assert _z3_member(ok, origin_re())
