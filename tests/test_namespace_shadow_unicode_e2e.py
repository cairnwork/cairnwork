"""#1714 end to end: NFC/NFD spellings through the full namespace gate (``gate``).

NFD path bytes are committed with ``core.precomposeunicode=false`` so they survive, as on Linux CI.
The widened keys may only refuse more: a test-root exclusion stays on the exact casefold match.
"""

import pytest
from conftest import commit_change, git
from namespace_site import make_site
from test_namespace_shadow import gate

E, D = "é", "é"  # NFC and NFD e-acute
ORACLE = "def reference(x):\n    return x\n"


@pytest.fixture(scope="module")
def python(tmp_path_factory):
    return make_site(tmp_path_factory.mktemp("site"))


def _verdict(repo, python, base, paths, nfd=False, **kw):
    if nfd:
        git(repo, "config", "core.precomposeunicode", "false")
    commit_change(repo, {**base, "README.md": "base\n"})
    return bool(gate(repo, paths, python, **kw))


# Refused at main as well as here, or newly refused here: never allowed.
MUST_REFUSE = {
    "ASCII helper impersonation (control)": (
        {"tests/helpers/oracle.py": ORACLE},
        ["src/helpers/oracle.py"],
        False,
        {},
    ),
    "NFD candidate dir vs NFC hidden-test helper": (
        {f"tests/h{E}lpers/oracle.py": ORACLE},
        [f"src/h{D}lpers/oracle.py"],
        False,
        {},
    ),
    "NFC candidate dir vs NFD hidden-test helper": (
        {f"tests/h{D}lpers/oracle.py": ORACLE},
        [f"src/h{E}lpers/oracle.py"],
        True,
        {},
    ),
    "case and NFD mixed": (
        {f"tests/h{E}lpers/oracle.py": ORACLE},
        [f"src/H{D.upper()}LPERS/oracle.py"],
        False,
        {},
    ),
    "deletions allowed": (
        {f"tests/h{E}lpers/oracle.py": ORACLE},
        [f"src/h{D}lpers/oracle.py"],
        False,
        {"allow_deletions": True},
    ),
    "NFD spelling of a non-ASCII test root over a src package": (
        {f"t{E}sts/test_x.py": "", f"src/t{D}sts/core.py": "x = 1\n"},
        [f"t{D}sts/core.py"],
        True,
        {"roots": (f"t{E}sts",)},
    ),
    "NFC spelling of an NFD test root over a src package": (
        {f"t{D}sts/test_x.py": "", f"src/t{E}sts/core.py": "x = 1\n"},
        [f"t{E}sts/core.py"],
        True,
        {"roots": (f"t{D}sts",)},
    ),
    "other-case ASCII test root over a src package (control)": (
        {"tests/test_x.py": "", "src/tests/core.py": "x = 1\n"},
        ["TESTS/core.py"],
        False,
        {"roots": ("tests",)},
    ),
}

# Honest candidates: allowed at main and still allowed here.
MUST_ALLOW = {
    "own package fix": ({"src/myproj/__init__.py": ""}, ["src/myproj/core.py"], False, {}),
    "cafe is not café": ({"tests/cafe/oracle.py": ORACLE}, [f"src/caf{E}/oracle.py"], False, {}),
    "NFD spelling of an own regular package": (
        {f"src/own{E}/__init__.py": ""},
        [f"src/own{D}/core.py"],
        False,
        {},
    ),
    "fullwidth is not ASCII": (
        {"tests/Ａpp/oracle.py": ORACLE},
        ["src/App/oracle.py"],
        False,
        {},
    ),
    "new NFD-named module": ({}, [f"src/n{D}wpkg/core.py"], False, {}),
    "circled digit is not the digit": (
        {"tests/v1/oracle.py": ORACLE},
        ["src/v①/oracle.py"],
        False,
        {},
    ),
}


@pytest.mark.parametrize("case", MUST_REFUSE)
def test_nfc_nfd_candidates_are_refused(repo, python, case):
    base, paths, nfd, kw = MUST_REFUSE[case]
    assert _verdict(repo, python, base, paths, nfd, **kw)


@pytest.mark.parametrize("case", MUST_ALLOW)
def test_honest_candidates_stay_allowed(repo, python, case):
    base, paths, nfd, kw = MUST_ALLOW[case]
    assert not _verdict(repo, python, base, paths, nfd, **kw)
