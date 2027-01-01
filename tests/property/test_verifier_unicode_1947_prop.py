"""#1947 (Refs #1714): whether ``protected_verifier_inputs`` protects a candidate path does not
depend on which Unicode form (NFC or NFD) spells a name that the base tree or the verifier's
interpreter also holds: the two are one file on APFS. A name that only looks alike (the accents
dropped) stays another name. Test roots and import paths cannot be non-ASCII, so only the names
found in the base tree and the interpreter are at stake."""

from __future__ import annotations

import subprocess
import sys
import tempfile
import unicodedata
from pathlib import Path
from typing import Any, Literal

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
import pytest
from hypothesis import example, given
from hypothesis import strategies as st

from cairnwork import verifier_spec as vs
from cairnwork.import_path_tree import ImportPathError, normalize_import_paths
from cairnwork.issue_task import check_test_roots

# "zq" keeps a name clear of real modules; the rest has an NFC and a different NFD spelling
_STEMS = st.text(alphabet="\u00e9\u00f6\u00e5\u00f1\u00fc", min_size=1, max_size=5).map(
    "zq".__add__
)
_FORMS: st.SearchStrategy[Literal["NFC", "NFD"]] = st.sampled_from(["NFC", "NFD"])


def _form(name: str, form: Literal["NFC", "NFD"]) -> str:
    return unicodedata.normalize(form, name)


def _bare(name: str) -> str:
    """The look-alike with the accents dropped: a different name on every filesystem."""
    return "".join(c for c in _form(name, "NFD") if not unicodedata.combining(c))


def _git(repo: Path, *args: str, stdin: str | None = None) -> str:
    who = ("-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false")
    done = subprocess.run(  # noqa: S603
        ["git", "-C", str(repo), *who, *args],  # noqa: S607
        input=None if stdin is None else stdin.encode(),
        capture_output=True,
        check=True,
    )
    return done.stdout.decode().strip()


def _commit(repo: Path, paths: list[str]) -> str:
    """A base tree holding ``paths`` in exactly these spellings (never through the filesystem)."""
    _git(repo, "init", "-q")
    _git(repo, "config", "core.precomposeunicode", "false")  # macOS would respell argv as NFC
    blob = _git(repo, "hash-object", "-w", "--stdin", stdin="x = 1\n")
    index = "".join(f"100644 {blob}\t{path}\n" for path in paths)
    _git(repo, "update-index", "--index-info", stdin=index)
    _git(repo, "commit", "-q", "-m", "base")
    return _git(repo, "rev-parse", "HEAD")


def _protected(paths: list[str], candidate: str, **task: Any) -> bool:
    with tempfile.TemporaryDirectory() as raw:
        repo = Path(raw)
        base = _commit(repo, paths)
        found = vs.protected_verifier_inputs(
            (candidate,), repo=repo, base_commit=base, python=sys.executable, **task
        )
        assert found in ((), (candidate,))
        return bool(found)


@given(_STEMS, _FORMS, _FORMS)
@example("zq\u00e9", "NFC", "NFD")  # the base spells it composed, the candidate decomposed
@example("zq\u00e9", "NFD", "NFC")
def test_above_a_test_root_a_base_name_clashes_in_either_form(
    stem: str, held: Literal["NFC", "NFD"], spelled: Literal["NFC", "NFD"]
) -> None:
    candidate = f"a/{_form(stem, spelled)}/x.py"  # a/ may be put at the front of sys.path
    tracked = [candidate, "a/tests/test_a.py"]
    clash = f"{_form(stem, held)}.py"
    assert _protected([*tracked, clash], candidate, roots=("a/tests",))
    assert not _protected([*tracked, f"{_bare(stem)}.py"], candidate, roots=("a/tests",))


@given(_STEMS, _FORMS, _FORMS)
@example("zq\u00f6", "NFC", "NFD")
@example("zq\u00f6", "NFD", "NFC")
def test_a_new_package_marker_is_not_safe_beside_the_name_in_either_form(
    stem: str, held: Literal["NFC", "NFD"], spelled: Literal["NFC", "NFD"]
) -> None:
    package = f"src/{_form(stem, spelled)}"
    marker = f"{package}/__init__.py"  # would make the directory win over the root module
    tracked = [f"{package}/m.py", "tests/test_a.py"]
    clash = f"{_form(stem, held)}.py"
    assert _protected([*tracked, clash], marker, import_paths=("src",))
    assert not _protected([*tracked, f"{_bare(stem)}.py"], marker, import_paths=("src",))


@given(_STEMS, _FORMS, _FORMS)
@example("zq\u00e5", "NFC", "NFD")
@example("zq\u00e5", "NFD", "NFC")
def test_an_interpreter_module_is_met_in_either_form(
    stem: str, held: Literal["NFC", "NFD"], spelled: Literal["NFC", "NFD"]
) -> None:
    name = _form(stem, spelled)
    cases = (  # a first-level module under an import path, and a package above a test root
        (f"src/{name}.py", ["tests/test_a.py"], {"import_paths": ("src",)}),
        (f"a/{name}/x.py", ["a/tests/test_a.py"], {"roots": ("a/tests",)}),
    )
    for candidate, others, task in cases:
        for module, wanted in ((_form(stem, held), True), (_bare(stem), False)):
            with pytest.MonkeyPatch.context() as patch:
                patch.setattr(vs, "_importable_names", lambda _python, m=module: {m})
                assert _protected([candidate, *others], candidate, **task) is wanted, candidate


@given(_STEMS, _FORMS)
@example("zq\u00f1", "NFD")
def test_configured_directories_cannot_be_non_ascii(stem: str, form: Literal["NFC", "NFD"]) -> None:
    """The limit the above leans on: a non-ASCII root or import path never reaches the gate."""
    name = _form(stem, form)
    with pytest.raises(ValueError, match="test_roots entry"):
        check_test_roots([f"{name}/tests"])
    with pytest.raises(ImportPathError):
        normalize_import_paths((name,))
