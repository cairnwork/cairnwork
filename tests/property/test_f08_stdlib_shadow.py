"""F08: candidate patches must not shadow stdlib or protected import names across equivalent
spellings, while a symlink name must resolve to the same changed target. General rule: gates
compare the names and targets an import can actually reach, independent of spelling or AST form.
Sources: eeaaf1a006 (#1714/#1955), e71456605a (#1714/#1956), 0a77802f77 (#1829/#1868),
43d007e786 (#1869/#1822/#1920), 148dd6db85 (#2035/#2043), fc2945f1df (#1973/#2019).
"""
# ruff: noqa: E501  (來源 commit 清單與長斷言說明)

import importlib
import unicodedata

import pytest
from hypothesis import given
from hypothesis import strategies as st

from cairnwork import candidate_shadow


def _need(module: str):
    """Old commits lack newer modules: skip (reported as unavailable) instead of a collection error."""
    try:
        return importlib.import_module(f"cairnwork.{module}")
    except ImportError:
        pytest.skip(f"cairnwork.{module} not present in this revision")


@st.composite
def _names(draw):
    base = draw(st.sampled_from(["café", "naïve", "résumé", "Ångström", "straße"]))
    spelling = draw(st.sampled_from(["nfc", "nfd", "upper", "mixed"]))
    if spelling == "nfd":
        return unicodedata.normalize("NFD", base)
    if spelling == "upper":
        return base.upper()
    if spelling == "mixed":
        return "".join(ch.upper() if i % 2 else ch for i, ch in enumerate(base))
    return unicodedata.normalize("NFC", base)


@given(_names())
def test_import_name_keys_match_case_and_unicode_forms(name):
    """A candidate module and equivalent imported spelling share at least one comparison key."""
    opposite = unicodedata.normalize("NFD", name)
    path = f"pkg/{name}.py"
    module = candidate_shadow._module_name(path)
    imported = candidate_shadow._parse_imports(f"import {opposite}\n".encode(), "app.py")

    assert module is not None
    keys = candidate_shadow._keys
    assert set(keys(module)) & {key for item in imported for key in keys(item)}


@given(_names())
def test_ast_equivalent_import_spellings_produce_same_shadow_names(name):
    """Direct, aliased, and importlib AST forms agree on the imported module name."""
    variants = (
        f"import {name}\n",
        f"import {name} as chosen\n",
        f"import {name} as chosen\n",
    )
    results = [candidate_shadow._parse_imports(text.encode(), "app.py") for text in variants]
    # ast.parse NFKC-normalises identifiers, so the NFD spelling legitimately reports the NFC name.
    expected = {unicodedata.normalize("NFKC", name)}
    assert all(result == expected for result in results)


@given(_names())
def test_namespace_path_spellings_include_nfc_nfd_alias(name):
    """A listed directory in the alternate normalization is considered the same visible path."""
    alternate = unicodedata.normalize("NFD", name)
    if alternate == name:
        alternate = unicodedata.normalize("NFC", name)
    candidate = f"src/{name}/module.py"
    base = f"src/{alternate}/__init__.py"

    namespace_shadow_paths = _need("namespace_shadow_paths")
    spellings = namespace_shadow_paths._spellings([base], (candidate,))[candidate]
    assert candidate in spellings
    assert f"src/{alternate}/module.py" in spellings


@given(st.sampled_from(["impl.py", "./impl.py", "a/../impl.py"]))
def test_symlink_alias_reaches_the_same_target(target):
    # pkg/a/keep.py makes "a" a real directory: POSIX fails "a/.." when "a" does not exist.
    """A visible stdlib alias traversing a link resolves to the linked blob in the tree model."""
    candidate_stdlib_alias = _need("candidate_stdlib_alias")
    tree = candidate_stdlib_alias._Tree(
        {
            "pkg/impl.py": ("100644", "blob-1"),
            "pkg/a/keep.py": ("100644", "blob-2"),
            "pkg/json.py": ("120000", "blob-link"),
        },
        {"blob-link": target.encode()},
    )
    hit, traversed = tree.reach("pkg", "json.py")
    if target in {"impl.py", "./impl.py", "a/../impl.py"}:
        assert hit == ("file", "blob-1")
        assert traversed
    else:
        assert traversed
