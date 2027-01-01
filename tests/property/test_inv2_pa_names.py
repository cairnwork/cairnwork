"""inv2 pa PUR-008/009: explicit same_name collision pairs, no z3, run in the default profile.

Both directions are asserted so a one-sided or key-0-only/key-1-only mutant cannot survive."""

from __future__ import annotations

import pytest

from cairnwork import name_keys

E_ACUTE, E_COMBINING = "é", "é"
KELVIN, IOTA_SUB = "K", "ͅ"

SAME = [
    (E_ACUTE, E_COMBINING),  # NFC equal, casefold differs
    (E_ACUTE.upper(), E_COMBINING),  # NFC key only after casefold
    ("ß", "ss"),  # casefold equal
    ("ß", "SS"),
    ("straße", "STRASSE"),
    (IOTA_SUB, "ι"),  # casefold of U+0345 is iota
    (IOTA_SUB, "Ι"),
    ("a" + IOTA_SUB, "aι"),
    (IOTA_SUB + "\u0301", "\u03b9\u0301"),  # casefold keys equal, NFC keys differ
    (IOTA_SUB + "\u0301", "\u0399\u0301"),
    ("\u1e9b", "s\u0307"),  # NFC keys equal, casefold keys differ
    (KELVIN, "k"),
    (KELVIN, "K"),
    ("a", "A"),
    ("", ""),
]
DIFFERENT = [
    ("a", "b"),
    ("e", E_ACUTE),
    ("e", E_COMBINING),
    ("ss", "s"),
    ("ß", "s"),
    ("ı", "i"),  # dotless i
    ("ı", "I"),
    ("k", "l"),
    (IOTA_SUB, "i"),
    ("", "a"),
    ("a/b", "ab"),
]


@pytest.mark.parametrize(("a", "b"), SAME)
def test_pur_008_009_same_pairs_both_directions(a, b):
    assert name_keys.same_name(a, b)
    assert name_keys.same_name(b, a)


@pytest.mark.parametrize(("a", "b"), DIFFERENT)
def test_pur_008_009_different_pairs_both_directions(a, b):
    assert not name_keys.same_name(a, b)
    assert not name_keys.same_name(b, a)
