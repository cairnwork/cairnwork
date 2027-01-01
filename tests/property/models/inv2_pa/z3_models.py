"""inv2 pa: Z3 models for PUR-008/009 (same_name) and PUR-020 (request_matches).

Each ``prove_*`` returns the solver result of the negated invariant (``unsat`` = proved for the
model). The model-to-code correspondence is checked by ``conform_*`` in test_inv2_pa_pure.py.
"""

from __future__ import annotations

import z3  # pyright: ignore[reportMissingImports]

S = z3.StringSort()


def same_name_model():
    """keys(x) = (cf(x), nfc(cf(nfc(x)))) with cf and nfc uninterpreted; same_name = keys share one
    element (name_keys.same_name over test_commit_paths._keys)."""
    cf = z3.Function("cf", S, S)
    nfc = z3.Function("nfc", S, S)

    def keys(x):
        return cf(x), nfc(cf(nfc(x)))

    def same(a, b):
        ka, kb = keys(a), keys(b)
        return z3.Or([x == y for x in ka for y in kb])

    return cf, nfc, same


def prove_008() -> str:
    _, _, same = same_name_model()
    a, b = z3.Strings("a b")
    s = z3.Solver()
    s.add(z3.Or(same(a, b) != same(b, a), z3.Not(same(a, a))))
    return str(s.check())


def prove_009() -> str:
    cf, nfc, same = same_name_model()
    a, b = z3.Strings("a b")
    s = z3.Solver()
    s.add(z3.Or(cf(a) == cf(b), nfc(a) == nfc(b)), z3.Not(same(a, b)))
    return str(s.check())


FIELDS = ("diff_hash", "change_manifest", "paths", "deleted_paths", "source", "target")


def prove_020() -> str:
    """request_matches = is_dict(stored) AND every stored/derived field equal; claim: not is_dict ->
    False, and any one field differing from the derived value -> False."""
    is_dict = z3.Bool("is_dict")
    stored = {f: z3.String("s_" + f) for f in FIELDS}
    derived = {f: z3.String("d_" + f) for f in FIELDS}
    matches = z3.And(is_dict, *[stored[f] == derived[f] for f in FIELDS])
    claim = z3.And(
        z3.Implies(z3.Not(is_dict), z3.Not(matches)),
        *[z3.Implies(stored[f] != derived[f], z3.Not(matches)) for f in FIELDS],
    )
    s = z3.Solver()
    s.add(z3.Not(claim))
    return str(s.check())


if __name__ == "__main__":
    print("PUR-008", prove_008(), "PUR-009", prove_009(), "PUR-020", prove_020())
