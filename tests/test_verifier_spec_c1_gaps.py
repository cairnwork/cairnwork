"""Gaps left by the verifier_spec mutation survivors (C1): what the gate protects and refuses."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

import cairnwork.verifier_spec as verifier_spec
from cairnwork.verifier_spec import VerifierRejected, parse_verifier, protected_verifier_inputs


def _no_modules(_python: str) -> set[str]:
    return set()


# --- parse_verifier: what the refusal says -------------------------------------------------------


@pytest.mark.parametrize("argv", ["python3 -m pytest tests/test_x.py", ["python3", 7]])
def test_unusable_argv_is_refused_with_the_list_of_strings_reason(argv: Any) -> None:
    with pytest.raises(VerifierRejected) as caught:
        parse_verifier("v", argv)

    assert str(caught.value).endswith(": argv must be a list of strings")


def test_missing_target_names_every_configured_root() -> None:
    with pytest.raises(VerifierRejected) as caught:
        parse_verifier("v", ["python3", "-m", "pytest", "-q"], ("a", "b/c"))

    assert str(caught.value).endswith(": v: no a|b/c/*.py target")


# --- protected_verifier_inputs: roots, protected file names ---------------------------------------


def test_a_test_root_and_everything_under_it_stays_protected() -> None:
    paths = ("tests", "TESTS", "tests/test_x.py", "Tests/sub/data.txt", "src/tests_not.py")

    assert protected_verifier_inputs(paths, ("tests",)) == paths[:4]


def test_protected_file_names_count_in_any_directory_and_case() -> None:
    nested = ("a/b/conftest.py", "a/b/c/Setup.PY", "docs/x/PYTEST.INI", "x/y/pyproject.toml")
    harmless = ("a/b/notes.txt", "a/b/conftest.py.bak")

    assert protected_verifier_inputs((*nested, *harmless), ("tests",)) == nested


# --- _only_entry ----------------------------------------------------------------------------------


def test_only_entry_is_true_for_a_name_the_base_does_not_list() -> None:
    assert verifier_spec._only_entry(({}, set()), "pkg", "pkg") is True


def test_only_entry_is_false_when_another_entry_carries_the_name() -> None:
    project = ({"pkg": {"pkg", "src/pkg"}, "solo": {"solo"}}, set())

    assert verifier_spec._only_entry(project, "PKG", "pkg") is False
    assert verifier_spec._only_entry(project, "Solo", "SOLO") is True
    assert verifier_spec._only_entry(None, "pkg", "pkg") is False


# --- _safe_root_modules: what git reports ---------------------------------------------------------


def test_safe_root_modules_accepts_a_tracked_executable_file(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(verifier_spec, "run_git", lambda *_a: "100755 blob abc\ttool.py\0")
    monkeypatch.setattr(verifier_spec, "_importable_names", _no_modules)

    assert verifier_spec._safe_root_modules(("tool.py",), Path("repo"), "base") == {"tool.py"}


def test_safe_root_modules_skips_the_tree_query_for_a_tracked_package_init(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    queries: list[tuple[Any, ...]] = []

    def run_git(*args: Any) -> str:
        queries.append(args)
        return "100644 blob abc\tpkg/__init__.py\0"

    monkeypatch.setattr(verifier_spec, "run_git", run_git)
    monkeypatch.setattr(verifier_spec, "_importable_names", _no_modules)

    safe = verifier_spec._safe_root_modules(("pkg/__init__.py",), Path("repo"), "base")

    assert safe == {"pkg/__init__.py"}
    assert queries == [(Path("repo"), "ls-tree", "-z", "base", "--", "pkg/__init__.py")]


def test_safe_root_modules_asks_for_the_tree_of_an_untracked_package_init(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    answers = iter(("", "040000 tree def\tsrc/pkg\0"))
    queries: list[tuple[Any, ...]] = []

    def run_git(*args: Any) -> str:
        queries.append(args)
        return next(answers)

    monkeypatch.setattr(verifier_spec, "run_git", run_git)
    monkeypatch.setattr(verifier_spec, "_importable_names", _no_modules)

    safe = verifier_spec._safe_root_modules(
        ("src/pkg/__init__.py",), Path("repo"), "base", import_paths=("src",), project=({}, set())
    )

    assert safe == {"src/pkg/__init__.py"}
    assert queries[1] == (Path("repo"), "ls-tree", "-z", "-d", "base", "--", "src/pkg")


# --- _risky_above_roots: which directories above a root count -------------------------------------


def _risky(
    paths: tuple[str, ...],
    above: tuple[str, ...],
    *,
    entries: dict[str, set[str]],
    tracked: set[str] | None = None,
    sealed: frozenset[str] = frozenset(),
    deletions: bool = True,
) -> set[str]:
    project = (entries, tracked or set())
    return verifier_spec._risky_above_roots(paths, above, set(), "py", project, deletions, sealed)


def test_a_directory_named_like_an_init_file_is_not_an_init(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(verifier_spec, "_importable_names", _no_modules)

    assert _risky(("a/__init__.d/x.py",), ("a",), entries={}) == set()
    assert _risky(("a/__init__.py",), ("a",), entries={}) == {"a/__init__.py"}


def test_a_tracked_init_in_one_above_directory_does_not_hide_the_next_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(verifier_spec, "_importable_names", lambda _python: {"b"})
    path = "a/b/__init__.py"

    risky = _risky(
        (path,),
        ("a", "a/b", "A", "A/b"),
        entries={},
        tracked={path},
        sealed=frozenset({"a"}),
        deletions=False,
    )

    assert risky == {path}


def test_a_sealed_above_directory_does_not_hide_the_next_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(verifier_spec, "_importable_names", _no_modules)
    path = "a/x/y.py"

    risky = _risky((path,), ("a", "A"), entries={"x": {"other"}}, sealed=frozenset({"a"}))

    assert risky == {path}


# --- _project_entries: which git paths are asked for ----------------------------------------------


def test_project_entries_limits_the_test_listing_to_every_configured_root(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[Any, ...]] = []

    def run_git(*args: Any) -> str:
        calls.append(args)
        return ""

    monkeypatch.setattr(verifier_spec, "run_git", run_git)

    assert verifier_spec._project_entries(Path("repo"), "base", ("t1", "t2/x"), ("", "src")) == (
        {},
        set(),
    )
    assert calls[1][-2:] == ("--", "src/")
    tests_call = calls[2]
    assert tests_call[tests_call.index("--") :] == ("--", "t1/", "t2/x/")


# --- mixed-case names (casefold) ---


def test_only_entry_compares_the_name_and_the_path_without_case() -> None:
    assert verifier_spec._only_entry(({"pkg": {"x"}}, set()), "PKG", "pkg") is False
    assert verifier_spec._only_entry(({"pkg": {"pkg"}}, set()), "pkg", "PKG") is True


def test_a_mixed_case_directory_is_judged_like_a_module_and_an_import_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(verifier_spec, "_importable_names", lambda _python: {"json"})
    project: tuple[dict[str, set[str]], set[str]] = ({}, set())
    paths = ("src/JSON/x.py",)
    risky = verifier_spec._risky_above_roots(paths, ("src",), set(), "py", project, True)
    assert risky == set(paths)  # JSON is the module json on a case-folding disk
    on_path = verifier_spec._risky_above_roots(paths, ("SRC",), {"src"}, "py", project, True)
    assert on_path == set()  # SRC is the import path src: already in front, no new shadow


# --- NFC / NFD spellings of one name (#1714) ---

NFC, NFD = "tésts", "tésts"


def test_a_root_spelled_in_another_unicode_form_stays_protected() -> None:
    # one name on APFS: the candidate path is NFD, the configured root NFC
    assert protected_verifier_inputs((f"{NFD}/test_a.py", NFD), (NFC,)) == (
        f"{NFD}/test_a.py",
        NFD,
    )


def test_a_first_level_unit_under_an_import_root_in_another_form_is_found() -> None:
    root = "särc"
    unit = verifier_spec._first_level_unit("särc/mod.py", (root,))
    assert unit is not None and unit[2] == "mod"


def test_only_entry_matches_a_name_in_another_unicode_form() -> None:
    assert verifier_spec._only_entry(({NFC: {NFC}}, set()), NFD, NFD) is True
    assert verifier_spec._only_entry(({NFC: {"x"}}, set()), NFD, NFD) is False


def test_other_names_stay_apart() -> None:
    # cafe/café, fullwidth A and circled 1 are different names: no match, so no extra refusal
    for path, root in (("café/x.py", "cafe"), ("Ａ/x.py", "A"), ("①/x.py", "1")):
        assert verifier_spec._first_level_unit(path, (root,)) is None
        assert protected_verifier_inputs((path,), (root,)) == ()


# --- the interpreter's module names, NFC vs NFD (#1714, Codex round 1 on #1947) ---


def test_a_candidate_name_in_another_form_meets_the_module_it_aliases(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(verifier_spec, "_importable_names", lambda _python: {"möd"})
    project: tuple[dict[str, set[str]], set[str]] = ({}, set())
    paths = ("src/möd/x.py",)  # NFD spelling of the module möd
    names = verifier_spec._module_keys("py")
    risky = verifier_spec._risky_above_roots(paths, ("src",), set(), "py", project, True)
    assert risky == set(paths)  # a shadow of the interpreter's module: must be refused
    assert "möd" in names and "möd" not in names  # the NFC key is what meets it


def test_a_tracked_unit_in_another_form_is_not_safe_when_it_aliases_a_module(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(verifier_spec, "run_git", lambda *_a: "100644 blob abc\tmöd.py\0")
    monkeypatch.setattr(verifier_spec, "_importable_names", lambda _python: {"möd"})
    project: tuple[dict[str, set[str]], set[str]] = ({}, set())
    safe = verifier_spec._safe_root_modules(("möd.py",), Path("."), "HEAD", project=project)
    assert safe == set()


def test_names_that_only_look_like_a_module_stay_safe(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(verifier_spec, "_importable_names", lambda _python: {"cafe"})
    project: tuple[dict[str, set[str]], set[str]] = ({}, set())
    paths = ("src/café/x.py",)  # café is not cafe
    assert verifier_spec._risky_above_roots(paths, ("src",), set(), "py", project, True) == set()
