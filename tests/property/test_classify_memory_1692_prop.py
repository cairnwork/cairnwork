"""#1692 (Refs #1246) as a property. The answer of the P2P classifier child is used only if the
child's process group stayed under the memory limit: a child that took more is refused with
TEST_COMMIT_ANALYSIS_LIMIT even when it wrote a valid answer. The child is a stand-in that holds
a drawn amount of memory, itself or in a process it starts, then answers."""

from __future__ import annotations

import json
import sys
from unittest import mock

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
from hypothesis import example, given, settings
from hypothesis import strategies as st

from cairnwork import deferred_tests, p2p_collect

MIB = 1 << 20
LIMIT = 128 * MIB  # far above an idle interpreter, far below a heavy child
AMOUNTS = st.one_of(st.integers(0, 8), st.integers(256, 320))  # MiB, clear of the limit
ANSWER = json.dumps({"removed": ["t.py::a"], "dropped": []})
HOLD = "import time; held = b'x' * ({} << 20); time.sleep(1.0)"


def _child(mib: int, in_grandchild: bool) -> list[str]:
    hold = HOLD.format(mib)
    if in_grandchild:  # the same process group
        hold = f"import subprocess, sys; subprocess.run([sys.executable, '-c', {hold!r}])"
    code = f"import sys; sys.stdin.read()\n{hold}\nsys.stdout.write({ANSWER!r})"
    return [sys.executable, "-I", "-c", code]


@settings(max_examples=6, deadline=None)
@given(AMOUNTS, st.booleans())
@example(256, False)  # the bug: nothing measured the child, so its answer was used
@example(256, True)
@example(0, False)
def test_an_answer_from_a_child_over_the_memory_limit_is_never_used(mib, in_grandchild):
    argv = _child(mib, in_grandchild)
    with (
        mock.patch.object(p2p_collect, "_classify_argv", lambda: argv),
        mock.patch.object(p2p_collect, "CLASSIFY_MEMORY_LIMIT", LIMIT, create=True),
    ):
        try:
            got = p2p_collect.classify(
                {"t.py::a"}, set(), set(), lambda _: "", lambda _: "", exposed=()
            )
        except deferred_tests.TestCommitRejected as exc:
            assert mib * MIB > LIMIT, f"{mib} MiB refused: {exc}"
            assert exc.code == "TEST_COMMIT_ANALYSIS_LIMIT", str(exc)
        else:
            assert mib * MIB < LIMIT, f"{mib} MiB, grandchild={in_grandchild}: answer used"
            assert got.removed == {"t.py::a"}
