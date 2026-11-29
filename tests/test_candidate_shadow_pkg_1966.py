"""#1966: a module inside a regular package whose name matches a standard-library module is not
a shadow (``pkg/html.py`` is ``pkg.html``). Only that narrow shape is let through; every other
shape stays refused. Paths and contents are made up."""

import os
import subprocess
from pathlib import Path

import pytest

from cairnwork import candidate_shadow
from cairnwork.candidate_sys_path import refuse_new_sys_path_mutation
from cairnwork.workspace import CandidateRejected

TEST = "import pkg\n\n\ndef test_x():\n    assert pkg\n"
BODY = "X = 1\n"
ENV = {
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@t",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@t",
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_CONFIG_SYSTEM": "/dev/null",
    "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin",
}
BASE_PKG = {"tests/test_a.py": TEST, "pkg/__init__.py": "", "pkg/sub/__init__.py": ""}


def _git(repo: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
        env=ENV,
    )
    return done.stdout.strip()


def _write(repo: Path, files: dict) -> None:
    for name, content in files.items():
        target = repo / name
        target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, tuple):  # ("link", target)
            os.symlink(content[1], target)
        else:
            target.write_text(content)


def _commits(tmp_path: Path, base: dict, cand: dict) -> tuple[Path, str, str]:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _write(repo, base)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "base", "--allow-empty")
    first = _git(repo, "rev-parse", "HEAD")
    _write(repo, cand)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "candidate")
    return repo, first, _git(repo, "rev-parse", "HEAD")


def _gate(tmp_path: Path, base: dict, cand: dict) -> str:
    repo, first, last = _commits(tmp_path, base, cand)
    try:
        refuse_new_sys_path_mutation(repo, first, last, list(cand))
    except CandidateRejected as exc:
        return str(exc)
    return ""


def root_names():
    from cairnwork import candidate_stdlib_root

    return candidate_stdlib_root._NAMES


def _shadow(tmp_path: Path, base: dict, cand: dict, kind: str = "ADD") -> str | None:
    repo, first, last = _commits(tmp_path, base, cand)
    changed = {p: kind for p in cand}
    return candidate_shadow.find_shadow_file(
        repo, last, changed=changed, base_commit=first, exempt_names=root_names()
    )


# must-pass: the shadow check does not name a module of a regular package
@pytest.mark.parametrize(
    ("added", "kind"),
    [
        pytest.param("pkg/html.py", "ADD", id="added-submodule"),
        pytest.param("pkg/html.py", "MODIFY", id="modified-submodule"),
        pytest.param("pkg/sub/json.py", "ADD", id="two-level-package"),
        pytest.param("pkg/logging.py", "ADD", id="other-stdlib-name"),
    ],
)
def test_submodule_of_regular_package_is_not_a_shadow(tmp_path, added, kind):
    base = dict(BASE_PKG)
    if kind == "MODIFY":
        base[added] = "X = 0\n"
    assert _shadow(tmp_path, base, {added: BODY}, kind) is None


def test_issue_minimal_example_passes_the_whole_gate(tmp_path):
    assert _gate(tmp_path, BASE_PKG, {"pkg/html.py": BODY}) == ""


def test_src_layout_package_passes(tmp_path):
    base = {"tests/test_a.py": TEST, "src/pkg/__init__.py": ""}
    assert _shadow(tmp_path, base, {"src/pkg/html.py": BODY}) is None


# must-block at the gate: a root-level file has no package to hide in
@pytest.mark.parametrize("added", ["html.py", "html/__init__.py", "src/html.py"])
def test_top_level_shapes_stay_refused_by_the_gate(tmp_path, added):
    base = BASE_PKG if added != "src/html.py" else {"tests/test_a.py": TEST}
    assert "CANDIDATE_SYS_PATH_MUTATION" in _gate(tmp_path, base, {added: BODY})


# must-block at the shadow check: shapes under a directory that is not a plain package chain
@pytest.mark.parametrize(
    ("base", "added"),
    [
        pytest.param(
            {"tests/test_a.py": TEST, "src/__init__.py": ""}, "src/html.py", id="src-init"
        ),
        pytest.param({"tests/test_a.py": TEST, "pkg/m.py": BODY}, "pkg/html.py", id="no-init"),
        pytest.param(
            {"tests/test_a.py": TEST, "html/__init__.py": ""}, "html/json.py", id="stdlib-package"
        ),
        pytest.param(
            {"tests/test_a.py": TEST, "pkg/__init__.py": "", "pkg/sub/m.py": BODY},
            "pkg/sub/json.py",
            id="middle-init-missing",
        ),
        pytest.param(BASE_PKG, "pkg/conftest.py", id="conftest-in-package"),
        pytest.param(BASE_PKG, "pkg/HTML.py", id="case-variant-leaf"),
    ],
)
def test_other_shapes_stay_refused(tmp_path, base, added):
    assert _shadow(tmp_path, base, {added: BODY}) == added


def test_compiled_suffix_and_main_are_not_exempt():
    from cairnwork.candidate_pkg_submodule import packaged_submodule

    for added in ("pkg/html.pyc", "pkg/__main__.py", "pkg/conftest.py"):
        modes = {added: 0o100644, "pkg/__init__.py": 0o100644}
        assert not packaged_submodule(added, modes, {"pkg"}, {"html"})


def test_conftest_at_root_is_judged_by_the_old_rules(tmp_path):
    assert _shadow(tmp_path, BASE_PKG, {"conftest.py": BODY}) is None  # depth 0: no change


def test_candidate_added_inner_init_is_not_trusted(tmp_path):
    base = {"tests/test_a.py": TEST, "pkg/__init__.py": ""}
    cand = {"pkg/sub/__init__.py": "", "pkg/sub/json.py": BODY}
    assert _shadow(tmp_path, base, cand) == "pkg/sub/json.py"


def test_candidate_added_init_blocks_a_stdlib_named_submodule(tmp_path):
    base = {"tests/test_a.py": TEST}
    got = _shadow(tmp_path, base, {"pkg/__init__.py": "", "pkg/html.py": BODY})
    assert got == "pkg/html.py"


def test_sys_path_signal_in_the_file_still_refused(tmp_path):
    body = "import sys\nsys.path.insert(0, 'pkg')\n"
    reason = _gate(tmp_path, BASE_PKG, {"pkg/html.py": body})
    assert "CANDIDATE_SYS_PATH_MUTATION" in reason


def test_sys_path_signal_in_a_sibling_file_still_refused(tmp_path):
    cand = {"pkg/html.py": BODY, "pkg/helper.py": "import sys\nsys.path.insert(0, 'pkg')\n"}
    reason = _gate(tmp_path, BASE_PKG, cand)
    assert "CANDIDATE_SYS_PATH_MUTATION" in reason


def test_symlinked_submodule_is_not_exempt(tmp_path):
    cand = {"pkg/html.py": ("link", "m.py")}
    assert _shadow(tmp_path, BASE_PKG, cand) == "pkg/html.py"


def test_symlinked_init_in_the_chain_is_not_exempt(tmp_path):
    base = {"tests/test_a.py": TEST, "pkg/__init__.py": ("link", "../x.py")}
    assert _shadow(tmp_path, base, {"pkg/html.py": BODY}) == "pkg/html.py"


@pytest.mark.parametrize("added", ["pkg/../html.py", "pkg/./html.py", "pkg\\html.py"])
def test_dot_segments_and_backslashes_are_not_exempt(added):
    from cairnwork.candidate_pkg_submodule import packaged_submodule

    modes = {added: 0o100644, "pkg/__init__.py": 0o100644}
    assert not packaged_submodule(added, modes, {"pkg"}, {"html"})


def test_unicode_lookalike_names_are_not_exempt():
    from cairnwork.candidate_pkg_submodule import packaged_submodule

    for added in ("pkg/hтml.py", "pкg/html.py", "pkg/htKml.py"):
        modes = {added: 0o100644, "pkg/__init__.py": 0o100644}
        assert not packaged_submodule(added, modes, {"pkg"}, {"html"})


# a test run with the package directory as working directory resolves a bare import to the file
PROBES = {
    "import-html": "import html\n\n\ndef test_p():\n    assert html\n",
    "from-import": "from html import escape\n\n\ndef test_p():\n    assert escape\n",
    "dotted-import": "import html.parser\n\n\ndef test_p():\n    assert html\n",
    "importlib": "import importlib\n\n\ndef test_p():\n    importlib.import_module('html')\n",
    "dynamic-name": "def test_p(n):\n    __import__(n)\n",
}


@pytest.mark.parametrize("probe", sorted(PROBES))
def test_stdlib_name_imported_anywhere_in_the_tree_is_not_exempt(tmp_path, probe):
    base = {**BASE_PKG, "pkg/test_probe.py": PROBES[probe]}
    assert _shadow(tmp_path, base, {"pkg/html.py": BODY}) == "pkg/html.py"


def test_import_in_a_non_test_module_is_not_exempt(tmp_path):
    base = {**BASE_PKG, "pkg/util.py": "import html\n"}
    assert _shadow(tmp_path, base, {"pkg/html.py": BODY}) == "pkg/html.py"


def test_import_of_another_stdlib_name_keeps_the_exemption(tmp_path):
    base = {**BASE_PKG, "pkg/test_probe.py": PROBES["import-html"]}
    assert _shadow(tmp_path, base, {"pkg/json.py": BODY}) is None


def test_cwd_inside_package_resolves_to_the_candidate_file(tmp_path):
    """Evidence for the guard: from the repository root the standard library wins, from the
    package directory the candidate file does."""
    import sys

    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    (pkg / "html.py").write_text(BODY)
    code = "import html; print(html.__file__)"

    def run(cwd):
        done = subprocess.run(
            [sys.executable, "-c", code], cwd=cwd, capture_output=True, text=True, timeout=60
        )
        return done.stdout

    assert "pkg" not in run(tmp_path)
    assert run(pkg).strip().endswith("html.py") and str(pkg) in run(pkg)


# names only the running interpreter lists (not the fixed list that backs the check) stay refused
@pytest.mark.parametrize(
    "name", ["_compression", "_crypt", "_msi", "_sha256", "_sha512", "_bootsubprocess"]
)
@pytest.mark.parametrize("kind", ["ADD", "MODIFY"])
def test_names_outside_the_fixed_list_are_never_exempt(tmp_path, monkeypatch, name, kind):
    from cairnwork import candidate_shadow as shadow
    from cairnwork import candidate_stdlib_root as root

    monkeypatch.setattr(root, "_NAMES", root._NAMES - {name})  # as on an interpreter lacking it
    monkeypatch.setattr(shadow.sys, "stdlib_module_names", frozenset({name}), raising=False)
    path = f"pkg/{name}.py"
    base = dict(BASE_PKG)
    if kind == "MODIFY":
        base[path] = "X = 0\n"
    assert _shadow(tmp_path, base, {path: BODY}, kind) == path


def test_every_exempt_name_is_on_the_fixed_list():
    from cairnwork.candidate_pkg_submodule import pkg_exempt
    from cairnwork.candidate_stdlib_root import _NAMES

    modes = {"pkg/_compression.py": 0o100644, "pkg/__init__.py": 0o100644}
    assert "_compression" not in _NAMES  # the known gap (#1966 review), judged elsewhere
    assert not pkg_exempt("pkg/_compression.py", modes, {"pkg"}, {"_compression"}, set(), _NAMES)


def test_no_fixed_list_means_no_exemption(tmp_path):
    repo, first, last = _commits(tmp_path, BASE_PKG, {"pkg/html.py": BODY})
    got = candidate_shadow.find_shadow_file(
        repo, last, changed={"pkg/html.py": "ADD"}, base_commit=first
    )
    assert got == "pkg/html.py"
