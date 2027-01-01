"""F08: candidate patches must not shadow stdlib or protected import names across equivalent
spellings, while a symlink name must resolve to the same changed target. General rule: gates
compare the names and targets an import can actually reach, independent of spelling or AST form.
Sources: eeaaf1a006 (#1714/#1955), e71456605a (#1714/#1956), 0a77802f77 (#1829/#1868),
43d007e786 (#1869/#1822/#1920), 148dd6db85 (#2035/#2043), fc2945f1df (#1973/#2019).
"""
# ruff: noqa: E501  (來源 commit 清單與長斷言說明)

import importlib
import keyword
import os
import unicodedata
from typing import Any

import pytest
from hypothesis import assume, given, settings
from hypothesis import strategies as st

from cairnwork import candidate_shadow

PROP_SETTINGS = settings(max_examples=int(os.environ.get("PROP_MAX_EXAMPLES", "25")), deadline=None)


def _need(module: str, attr: str | None = None) -> Any:
    """Import ``module`` (or its ``attr``); only a target absent from this revision may be skipped.

    Any other ImportError (a real import regression, even inside an existing module) propagates.
    Strict by default: an absent target fails, so CI cannot go green by skipping. Only
    PROP_PARENT_MODE=1 (the gate replaying an old parent commit) turns "absent" into a skip.
    """
    absent = f"{module}{'.' + attr if attr else ''} not present in this revision"
    try:
        loaded = importlib.import_module(module)
    except ModuleNotFoundError as exc:
        if not exc.name or not (module == exc.name or module.startswith(exc.name + ".")):
            raise
    else:
        if attr is None:
            return loaded
        if hasattr(loaded, attr):
            return getattr(loaded, attr)
    if os.environ.get("PROP_PARENT_MODE") == "1":
        pytest.skip(absent)
    pytest.fail(absent + " (set PROP_PARENT_MODE=1 only to replay an old parent)")


_LETTERS = "abcdefghijklmnopqrstuvwxyzéèêëïöüçñßåÅÉ"


@st.composite
def _names(draw):
    base = draw(st.text(alphabet=_LETTERS, min_size=1, max_size=8))
    spelling = draw(st.sampled_from(["nfc", "nfd", "upper", "mixed"]))
    if spelling == "nfd":
        name = unicodedata.normalize("NFD", base)
    elif spelling == "upper":
        name = base.upper()
    elif spelling == "mixed":
        name = "".join(ch.upper() if i % 2 else ch for i, ch in enumerate(base))
    else:
        name = unicodedata.normalize("NFC", base)
    # the name must be a legal module identifier (a keyword or odd start is no import)
    assume(name.isidentifier() and not keyword.iskeyword(name))
    return name


@PROP_SETTINGS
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


@PROP_SETTINGS
@given(_names())
def test_ast_equivalent_import_spellings_produce_same_shadow_names(name):
    """Direct, aliased, from-import and importlib forms all report the imported module name."""
    # ast.parse NFKC-normalises identifiers, so the NFD spelling legitimately reports the NFC
    # name for identifier forms; a string literal passed to import_module is kept verbatim.
    folded = unicodedata.normalize("NFKC", name)
    variants = (
        (f"import {name}\n", {folded}),
        (f"import {name} as chosen\n", {folded}),
        (f"from {name} import member\n", {folded, "member"}),
        (f"from {name}.sub import member as other\n", {folded, "sub", "member"}),
        (f"from . import {name}\n", {folded}),
        (f"from .{name} import member\n", {folded, "member"}),
        (f'import importlib\nimportlib.import_module("{name}")\n', {"importlib", name}),
        (f'__import__("{name}")\n', {name}),
    )
    for text, expected in variants:
        assert candidate_shadow._parse_imports(text.encode(), "app.py") == expected, text


@PROP_SETTINGS
@given(_names())
def test_namespace_path_spellings_include_nfc_nfd_alias(name):
    """A listed directory in the alternate normalization is considered the same visible path."""
    alternate = unicodedata.normalize("NFD", name)
    if alternate == name:
        alternate = unicodedata.normalize("NFC", name)
    candidate = f"src/{name}/module.py"
    base = f"src/{alternate}/__init__.py"

    namespace_shadow_paths = _need("cairnwork.namespace_shadow_paths")
    spellings = namespace_shadow_paths._spellings([base], (candidate,))[candidate]
    assert candidate in spellings
    assert f"src/{alternate}/module.py" in spellings


_HOPS = st.lists(st.sampled_from(["./", "a/../", "./a/../"]), max_size=3).map("".join)
# pkg/a/keep.py makes "a" a real directory: POSIX fails "a/.." when "a" does not exist.
_ENTRIES = {
    "pkg/impl.py": ("100644", "blob-1"),
    "pkg/other.py": ("100644", "blob-3"),
    "pkg/a/keep.py": ("100644", "blob-2"),
}


def _tree(alias, target, impl_blob="blob-1"):
    entries = {**_ENTRIES, "pkg/impl.py": ("100644", impl_blob), "pkg/json.py": ("120000", "link")}
    return alias._Tree(entries, {"link": target.encode()})


@PROP_SETTINGS
@given(_HOPS, st.sampled_from(["impl.py", "other.py", "missing.py"]))
def test_symlink_alias_resolves_to_exactly_its_target(hops, leaf):
    """A stdlib-named link reaches its own target: a hit is the linked blob, a miss is not."""
    alias = _need("cairnwork.candidate_stdlib_alias")
    hit, traversed = _tree(alias, hops + leaf).reach("pkg", "json.py")
    expected = {"impl.py": ("file", "blob-1"), "other.py": ("file", "blob-3")}.get(leaf)
    assert hit == (expected or ("none", ""))
    assert traversed
    if leaf != "impl.py":
        assert hit != ("file", "blob-1")


@PROP_SETTINGS
@given(_HOPS, st.sampled_from(["impl.py", "other.py", "missing.py"]))
def test_only_a_link_that_reaches_the_changed_file_is_a_shadow(hops, leaf):
    """Changing impl.py is reported for a link that reaches it, never for a link that misses."""
    alias = _need("cairnwork.candidate_stdlib_alias")
    before = _tree(alias, hops + leaf)
    after = _tree(alias, hops + leaf, impl_blob="blob-changed")
    found = alias._walk(before, after, frozenset({"json"}))
    assert bool(found) == (leaf == "impl.py")
