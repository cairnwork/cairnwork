"""#2050 round 5: a link the candidate adds or retargets changes the file a stdlib-named name
reaches (a directory link holding ``json.py``, a link inside a stdlib-named package, a link below
a link alias), and the two fail-closed clauses of the link check.

Must-block under a launcher (doctest, a subprocess with a variable command, or a loose tree);
must-pass: the verdict equals main 148dd6db."""

import pytest

from tests.test_stdlib_root_routes_2049 import Link, _gate
from tests.test_stdlib_root_routes_2050_r4 import LAUNCHERS, LOOSE

INIT = {"pkg/__init__.py": ""}
BLOCK = "CANDIDATE_SYS_PATH_MUTATION"
ONE, TWO = "VALUE = 1\n", "VALUE = 2\n"

X1 = (
    {"__init__.py": "", "app": Link("v1"), "v1/__init__.py": "", "v1/json.py": ONE}
    | {"v2/__init__.py": "", "v2/json.py": TWO},
    {"app": Link("v2")},
)
X1B = (
    {**INIT, "pkg/app": Link("v1"), "pkg/v1/json.py": ONE, "pkg/v2/json.py": TWO},
    {"pkg/app": Link("v2")},
)
# (base files, candidate change); every changed path is allowed
RETARGETS = [
    pytest.param(X1, id="X1-retarget-dir-link-holding-json"),
    pytest.param(X1B, id="X1b-same-inside-pkg"),
    pytest.param(({**INIT, "pkg/v2/json.py": TWO}, {"pkg/app": Link("v2")}), id="X2-add-dir-link"),
    pytest.param(
        (
            {**INIT, "pkg/email": Link("lib"), "pkg/lib/__init__.py": ""}
            | {"pkg/lib/mime/__init__.py": ONE, "pkg/r2/__init__.py": TWO},
            {"pkg/lib/mime/__init__.py": None, "pkg/lib/mime": Link("../r2")},
        ),
        id="X4-swap-below-stdlib-alias",
    ),
    pytest.param(
        (
            {**INIT, "pkg/email": Link("lib"), "pkg/lib/__init__.py": ""}
            | {"pkg/lib/mime": Link("../r1"), "pkg/r1/__init__.py": ONE, "pkg/r2/__init__.py": TWO},
            {"pkg/lib/mime": Link("../r2")},
        ),
        id="X5-retarget-below-stdlib-alias",
    ),
    pytest.param(
        (
            {**INIT, "pkg/email/__init__.py": "", "pkg/r2/__init__.py": TWO},
            {"pkg/email/mime": Link("../r2")},
        ),
        id="X6-link-added-in-stdlib-package",
    ),
    pytest.param(
        (
            {**INIT, "pkg/deep/er/x.txt": "x", "pkg/s": Link("deep/er")}
            | {"pkg/deep/lib/impl.py": ONE, "pkg/deep/r2/impl.py": TWO}
            | {"pkg/json.py": Link("s/../lib/impl.py")},
            {"pkg/deep/lib/impl.py": None, "pkg/deep/lib": Link("r2")},
        ),
        id="X8-dotdot-after-a-link",
    ),
    pytest.param(
        (
            {**INIT, "pkg/app": Link("v1"), "pkg/v1/__init__.py": "", "pkg/v2/__init__.py": ""}
            | {"pkg/v1/email/__init__.py": ONE, "pkg/v2/email/__init__.py": TWO},
            {"pkg/app": Link("v2")},
        ),
        id="X9-retarget-dir-link-holding-email-package",
    ),
]


@pytest.mark.parametrize("launch", LAUNCHERS)
@pytest.mark.parametrize("shape", RETARGETS)
def test_link_change_that_moves_a_stdlib_name_is_refused(tmp_path, shape, launch):
    base, change = shape
    assert BLOCK in _gate(tmp_path, {**launch, **base}, change, list(change))


@pytest.mark.parametrize("shape", [pytest.param(X1, id="X1"), pytest.param(X1B, id="X1b")])
def test_link_retarget_without_launcher_equals_main(tmp_path, shape):
    base, change = shape
    assert _gate(tmp_path, base, change, list(change)) == ""


UNRELATED = [
    pytest.param(({**INIT, "pkg/v2/util.py": "1"}, {"pkg/app": Link("v2")}), id="Y1-no-stdlib"),
    pytest.param(
        (
            {**INIT, "docs/v1/a.md": "a", "docs/v2/a.md": "b", "docs/latest": Link("v1")},
            {"docs/latest": Link("v2")},
        ),
        id="Y2-docs-retarget",
    ),
    pytest.param(
        ({**INIT, "pkg/v2/email/views.py": "1"}, {"pkg/app": Link("v2")}),
        id="Y3-namespace-stdlib-dir-cannot-shadow",
    ),
]


@pytest.mark.parametrize("launch", LAUNCHERS)
@pytest.mark.parametrize("shape", UNRELATED)
def test_unrelated_link_change_under_launcher_equals_main(tmp_path, shape, launch):
    base, change = shape
    assert _gate(tmp_path, {**launch, **base}, change, list(change)) == ""


# a stdlib-named link the gate cannot resolve: only the launcher clauses of the link check refuse
ABSOLUTE = {"pkg/json": Link("/nonexistent/jimpl")}
UNTRUSTED_INI = {"pytest.ini": "[pytest]\npythonpath = 'lib'\n"}


@pytest.mark.parametrize(
    "extra",
    [pytest.param(LOOSE, id="K1-loose-only"), pytest.param(UNTRUSTED_INI, id="K2-quoted-path")],
)
def test_unresolvable_stdlib_link_fails_closed_on_loose_or_untrusted_config(tmp_path, extra):
    assert BLOCK in _gate(tmp_path, {**extra, **INIT}, ABSOLUTE, list(ABSOLUTE))


def test_unresolvable_stdlib_link_without_launcher_equals_main(tmp_path):
    assert _gate(tmp_path, dict(INIT), ABSOLUTE, list(ABSOLUTE)) == ""
