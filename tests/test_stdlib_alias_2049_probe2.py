"""#2049 round 2 probes: what a host reaches behind a link the walk did not follow.

Found by the second independent attack. An unchanged link the walk would not follow (a target
spelled in another case, more than 32 hops, a target segment with a case twin) was skipped when
both trees stopped alike, so a change a host reaches through that link was reported by no one.
The walk now follows a link as far as any host would, and always reports one it still cannot
follow, unless it only points out of the repository. The last test bounds the work per directory.

Not covered, by design (the capability ceiling in the module text): an unchanged link that leaves
the repository and comes back in by naming the checkout directory (``../../repo/pkg/v1``)."""

import pytest

from cairnwork import candidate_stdlib_alias as alias
from tests.test_stdlib_alias_2049 import BLOCK, INIT, LAUNCHERS, ONE, TWO, L, Link, _gate

MEMBER = "pkg/v1/email/views.py"
PKG = {**INIT, "pkg/v1/email/__init__.py": ONE, MEMBER: ONE}
EDIT = {MEMBER: TWO}
HOP = {
    **INIT,
    "pkg/one/in1/x.py": ONE,
    "pkg/two/in2/x.py": ONE,
    "pkg/one/json.py": ONE,
    "pkg/two/json.py": TWO,
    "pkg/self": Link("."),
    "pkg/hop": Link("one/in1"),
}
RETARGET = {"pkg/hop": Link("two/in2")}


def _p(base: dict, change: dict, case_id: str):
    return pytest.param(base, change, id=case_id)


CASES = [
    # the twin makes the link target ambiguous between hosts
    _p(
        {**INIT, "pkg/strasse/email/__init__.py": ONE, "pkg/strasse/email/views.py": ONE}
        | {"pkg/straße/x.py": "1", "pkg/app": Link("strasse")},
        {"pkg/strasse/email/views.py": TWO},
        "R1-twin-of-link-target-segment",
    ),
    # macOS reaches pkg/v1 through the link; the name differs only by case
    _p({**PKG, "pkg/app": Link("V1")}, EDIT, "R2-link-target-spelled-with-other-case"),
    # 34 links resolve on Linux (limit 40); the filler links alias only x, not pkg/v1
    _p(
        {**PKG, "x/__init__.py": "", "x/self": Link(".")}
        | {"app": Link("x/" + "self/" * 33 + "../pkg/v1")},
        EDIT,
        "R4-hops-34-through-filler-links",
    ),
    # 35 links, then the parent of a link the candidate retargets: pkg/app is pkg/one, then pkg/two
    _p(
        {**HOP, "pkg/app": Link("self/" * 33 + "hop/..")},
        RETARGET,
        "P2-hops-35-then-parent-of-retargeted-link",
    ),
]


@pytest.mark.parametrize("launch", LAUNCHERS)
@pytest.mark.parametrize(("base", "change"), CASES)
def test_probe2_change_behind_an_unfollowed_link_is_refused(tmp_path, base, change, launch):
    assert BLOCK in _gate(tmp_path, {**launch, **base}, change, list(change))


def test_probe2_hub_of_directory_links_does_not_stall_the_walk(tmp_path, monkeypatch):
    """1000 directory links to one 10000-file directory: each directory's names are read once."""
    folds = []
    real = alias._fold
    monkeypatch.setattr(alias, "_fold", lambda name: folds.append(1) or real(name))
    hub = {f"hub/f{i}.txt": "x" for i in range(10_000)}
    fan = {f"fan/l{i}": Link("../hub") for i in range(1_000)}
    base = {**L, **INIT, **hub, **fan, "pkg/impl.py": ONE}
    _gate(tmp_path, base, {"pkg/impl.py": TWO}, ["pkg/impl.py"])
    assert len(folds) < 1_000_000
