"""#1698 (Refs #1671) as a property. The collected-set check adds nothing to pytest's command
line that a real run of the same files does not add, so a test cannot read from its arguments
that it is only being collected. Only the verifier runs are faked."""

from __future__ import annotations

from pathlib import Path
from unittest import mock

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
from hypothesis import example, given
from hypothesis import strategies as st

from cairnwork import deferred_collected
from cairnwork.verifier_spec import VerifierSpec

STEM = st.text("abz_09", min_size=1, max_size=6)
DIRS = st.sampled_from(["tests", "tests/unit", "test/a/b"])
FILES = st.lists(
    st.builds("{}/test_{}.py".format, DIRS, STEM), min_size=1, max_size=70, unique=True
)


@given(FILES)
@example(["tests/test_a.py"])  # the bug: the run said --collect-only
@example([f"tests/test_{n}.py" for n in range(70)])  # more than one batch
def test_the_collected_set_run_has_the_arguments_of_a_real_run(files):
    specs: list[VerifierSpec] = []

    def run_verifiers(_ctx, _commit, asked, _run_id):
        specs.extend(asked)
        return []

    with mock.patch.object(deferred_collected, "run_verifiers", run_verifiers):
        got = deferred_collected._collect_all(None, "0" * 40, tuple(files), "r")

    assert got is None  # no run, so no record: the static rule stays
    assert [t for spec in specs for t in spec.targets] == files, specs
    for spec in specs:
        real = VerifierSpec(spec.verifier_id, spec.targets)
        assert spec.flags() == real.flags(), f"{Path(spec.targets[0])}: {spec.flags()}"
        assert spec.collect_only, "a run that is ended after collection must never count as a pass"
