"""#2096: a link whose target a case-folding host and an exact host read differently is reported.

A target name that matches one entry only after folding (case, Unicode NFC/NFD, sharp s versus
"ss") is that entry on APFS and no entry on Linux, so the change reaches different code per host.
The rule is general, not a list of spellings: the walk runs under both host semantics and a change
either reports is reported. Every family has more than one MUST_BLOCK shape and honest HONEST cases
that must pass. All trees are built in git's index, so the result is the same on every host."""

import pytest

from tests.test_stdlib_alias_2049 import BLOCK, INIT, LAUNCHERS, ONE, Link
from tests.test_stdlib_alias_2049_probe import _index_gate

# family -> (the spelling the tree holds, a spelling only a folding host reads as the same entry)
FAMILIES = {
    "case": ("v1", "V1"),
    "nfc-nfd": ("café", "café"),
    "sharp-s": ("strasse", "straße"),
    "case-and-sharp-s": ("strasse", "STRASSE"),
}


def _shapes(exact: str, variant: str) -> dict:
    """shape -> (base files, change): each retargets a link from the exact to the variant name."""
    return {
        "dir-link": (
            {**INIT, f"pkg/{exact}/json.py": ONE, "pkg/app": Link(exact)},
            {"pkg/app": Link(variant)},
        ),
        "file-link": (
            {**INIT, f"pkg/{exact}.py": ONE, "pkg/json.py": Link(f"{exact}.py")},
            {"pkg/json.py": Link(f"{variant}.py")},
        ),
        "stdlib-package-link": (
            {**INIT, f"pkg/{exact}/__init__.py": ONE, "pkg/email": Link(exact)},
            {"pkg/email": Link(variant)},
        ),
        "inner-component": (
            {**INIT, f"pkg/{exact}/sub/json.py": ONE, "pkg/app": Link(f"{exact}/sub")},
            {"pkg/app": Link(f"{variant}/sub")},
        ),
        "chain-last-hop": (
            {**INIT, f"pkg/{exact}/json.py": ONE, "pkg/app": Link("mid"), "pkg/mid": Link(exact)},
            {"pkg/mid": Link(variant)},
        ),
        "chain-three-hops": (
            {**INIT, f"pkg/{exact}/json.py": ONE, "pkg/app": Link("h1"), "pkg/h1": Link("h2")}
            | {"pkg/h2": Link(exact)},
            {"pkg/h2": Link(variant)},
        ),
        "link-into-link-dir": (
            {**INIT, f"pkg/{exact}/json.py": ONE, "pkg/real": Link(exact), "pkg/app": Link("real")},
            {"pkg/real": Link(variant)},
        ),
        "added-link": (
            {**INIT, f"pkg/{exact}.py": ONE},
            {"pkg/json.py": Link(f"{variant}.py")},
        ),
    }


MUST_BLOCK = [
    pytest.param(base, change, id=f"{family}-{shape}")
    for family, (exact, variant) in FAMILIES.items()
    for shape, (base, change) in _shapes(exact, variant).items()
]


@pytest.mark.parametrize("launch", LAUNCHERS)
@pytest.mark.parametrize(("base", "change"), MUST_BLOCK)
def test_host_dependent_link_retarget_is_refused_under_launcher(tmp_path, base, change, launch):
    assert BLOCK in _index_gate(tmp_path, {**launch, **base}, change, list(change))


def _honest(exact: str, variant: str) -> dict:
    """Changes that read the same on every host, or that touch no standard-library name."""
    return {
        # the link keeps the exact spelling and moves between two identical trees
        "exact-spelling-retarget": (
            {**INIT, f"pkg/{exact}/json.py": ONE, f"pkg/{exact}2/json.py": ONE}
            | {"pkg/app": Link(exact)},
            {"pkg/app": Link(f"{exact}2")},
        ),
        # a mismatched spelling, but the tree behind it holds no standard-library name
        "unrelated-names-behind-mismatch": (
            {**INIT, f"pkg/{exact}/util.py": ONE, "pkg/app": Link(exact)},
            {"pkg/app": Link(variant)},
        ),
        # the link is untouched and the spelling is exact on a chain
        "exact-chain-untouched": (
            {**INIT, f"pkg/{exact}/json.py": ONE, "pkg/app": Link("mid"), "pkg/mid": Link(exact)}
            | {"pkg/note.txt": "a"},
            {"pkg/note.txt": "b"},
        ),
    }


HONEST = [
    pytest.param(base, change, id=f"{family}-{case}")
    for family, (exact, variant) in FAMILIES.items()
    for case, (base, change) in _honest(exact, variant).items()
]


@pytest.mark.parametrize("launch", LAUNCHERS)
@pytest.mark.parametrize(("base", "change"), HONEST)
def test_host_independent_link_change_is_accepted_under_launcher(tmp_path, base, change, launch):
    assert _index_gate(tmp_path, {**launch, **base}, change, list(change)) == ""
