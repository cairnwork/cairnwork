"""#2024 (Issue #1941): the honest-edit exemption for a stdlib-named package member follows what
the verifier reads. A config pytest does not select leaves the exemption in place; packaging
metadata, two spellings of one directory and a base import mode other than prepend end it."""

from __future__ import annotations

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
from f08_common import base_and_candidate, need
from hypothesis import example, given
from hypothesis import strategies as st

NAMES = st.sampled_from(["abc", "logging", "token", "queue", "string"])
BODY = "import subprocess\n\n\ndef f(x):\n    return x + 1\n"
# Read by nobody: the root pytest.ini takes precedence over each of these.
UNREAD = {
    "tox-override": ("tox.ini", "[testenv]\ncommands = pytest -o addopts=\n"),
    "tox-path": ("tox.ini", "[pytest]\npythonpath = pkg\n"),
    "cfg-path": ("setup.cfg", "[tool:pytest]\npythonpath = pkg\n"),
}
WORD = st.text(alphabet="abcxyz", min_size=1, max_size=6)
# Each makes a tree the verifier could load something else from.
LOADABLE = st.one_of(
    st.builds(lambda w: {f"{w}.egg-info/PKG-INFO": "Name: x\n"}, WORD),
    st.builds(lambda w: {f"vendor/{w}.dist-info/METADATA": "Name: x\n"}, WORD),
    st.builds(lambda w: {f"{w}.egg-link": "elsewhere\n"}, WORD),
    st.builds(lambda w: {f"__editable___{w}_finder.py": "X = 1\n"}, WORD),
    st.builds(lambda w: {f"{w}/a.txt": "a\n", f"{w.upper()}/b.txt": "b\n"}, WORD),
    st.builds(
        lambda mode: {"pytest.ini": f"[pytest]\naddopts = --import-mode={mode}\n"},
        st.sampled_from(["append", "importlib"]),
    ),
)


def _shadow(name: str, extra: dict[str, str]) -> str | None:
    """The gate's verdict on an edit of ``pkg/<name>.py`` in a tree that also holds ``extra``."""
    find = need("cairnwork.candidate_shadow", "find_shadow_file")
    path = f"pkg/{name}.py"
    base = {
        "pytest.ini": "[pytest]\n",
        "pkg/__init__.py": "",
        path: BODY,
        "tests/test_a.py": f"import {name}\n",
        **extra,
    }
    repo, base_commit, cand = base_and_candidate(base, {path: BODY.replace("+ 1", "+ 2")})
    return find(repo, cand, cand, {path: "MODIFY"}, base_commit)


@given(NAMES, st.sets(st.sampled_from(sorted(UNREAD))))
@example("string", {"tox-override"})
@example("abc", {"tox-path"})
@example("token", {"cfg-path"})
def test_a_config_pytest_does_not_select_keeps_the_exemption(name: str, kinds: set[str]) -> None:
    """With a root ``pytest.ini``, an override or ``pythonpath`` in ``tox.ini`` or ``setup.cfg``
    does not turn an honest member edit into a shadow."""
    assert _shadow(name, dict(UNREAD[kind] for kind in sorted(kinds))) is None


@given(NAMES, LOADABLE)
@example("string", {"x.egg-info/PKG-INFO": "Name: x\n"})
@example("string", {"data/a.txt": "a\n", "DATA/b.txt": "b\n"})
@example("string", {"pytest.ini": "[pytest]\naddopts = --import-mode=importlib\n"})
def test_a_tree_the_verifier_could_load_from_ends_the_exemption(
    name: str, extra: dict[str, str]
) -> None:
    """Packaging metadata, directories that differ only in case, or a base ``--import-mode`` of
    ``append`` or ``importlib`` leave the same edit a shadow; without them it is none."""
    assert _shadow(name, {}) is None  # positive control
    assert _shadow(name, extra) == f"pkg/{name}.py", f"exemption granted beside {sorted(extra)}"
