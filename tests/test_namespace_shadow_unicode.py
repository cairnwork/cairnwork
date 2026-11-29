"""Unicode normalization comparisons in namespace shadow paths."""

import pytest

from cairnwork import namespace_shadow as ns


@pytest.mark.parametrize("candidate, base", [("é", "e\u0301"), ("e\u0301", "é")])
def test_candidate_and_base_directory_spellings_are_related(candidate, base):
    path = f"src/pkg/{candidate}/module.py"
    listing = [f"src/pkg/{base}/__init__.py"]
    assert ns._spellings(listing, (path,))[path] == [
        path,
        f"src/pkg/{base}/module.py",
    ]


@pytest.mark.parametrize("candidate, root", [("é", "e\u0301"), ("e\u0301", "é")])
def test_relative_and_under_any_match_unicode_normalization(candidate, root):
    path = f"src/{candidate}/module.py"
    assert ns._relative(path, f"src/{root}") == "module.py"
    assert ns._under_any(path, (f"src/{root}",))


@pytest.mark.parametrize(
    "left, right",
    [("cafe", "café"), ("Ａ", "A"), ("①", "1")],
)
def test_path_comparisons_do_not_apply_accent_or_compatibility_folding(left, right):
    path = f"src/{left}/module.py"
    other = f"src/{right}/__init__.py"
    assert ns._spellings([other], (path,))[path] == [path]
    assert ns._relative(path, f"src/{right}") is None
    assert not ns._under_any(path, (f"src/{right}",))


@pytest.mark.parametrize(
    "listed, chain, expected",
    [("é", "é", True), ("é", "é", True), ("cafe", "café", False), ("①", "1", False)],
)
def test_base_entry_under_another_root_matches_normalization_only(
    listed, chain, expected, tmp_path
):
    keys = {k for k in ns._keys(chain)}
    base = ns._Base(
        [f"other/{listed}/__init__.py"], ("src", "other"), keys, set(), {}, frozenset(), tmp_path
    )
    assert base.elsewhere("src", (chain,)) is expected


def test_nfd_spelled_base_directory_does_not_make_a_module_concrete(tmp_path, monkeypatch):
    """concrete() is an exemption: it keeps the old exact-root match (wider would refuse less)."""
    monkeypatch.setattr(ns, "opens_its_path", lambda *_: False)
    path = "src/e\u0301/mod.py"
    base = ns._Base(
        [path],
        ("src/\u00e9",),
        set(ns._keys("mod")),
        set(),
        {path: "100644"},
        frozenset({".py"}),
        tmp_path,
    )
    assert not base.concrete("src/\u00e9", ("mod",))
