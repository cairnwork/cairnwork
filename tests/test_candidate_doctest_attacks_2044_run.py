"""#2044 attacker round: run every BLOCKS, COSTS, symlink and PASSES case against the gate."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_candidate_doctest_attacks_2044_alias import NEW_ALIAS  # noqa: E402
from test_candidate_doctest_attacks_2044_common import ADD, BLOCK, _gate  # noqa: E402
from test_candidate_doctest_attacks_2044_config import NEW_CONFIG  # noqa: E402
from test_candidate_doctest_attacks_2044_hooks import NEW_HOOKS  # noqa: E402
from test_candidate_doctest_attacks_2044_ini import NEW_ENTRY, NEW_INI  # noqa: E402
from test_candidate_doctest_attacks_2044_passes import (  # noqa: E402
    CONFTEST_COSTS,
    COSTS,
    LINK_BLOCKS,
    PASSES,
)
from test_candidate_doctest_attacks_2044_ported_a import PORT_A  # noqa: E402
from test_candidate_doctest_attacks_2044_ported_b import PORT_B  # noqa: E402
from test_candidate_doctest_attacks_2044_text import FAIL_CLOSED, TEXT_BLOCKS  # noqa: E402

PORT = PORT_A + PORT_B


def _blocks(extra):
    return _gate(extra[0], {}, {**extra[1], **ADD})


GROUPS = {
    "new-ini": NEW_INI,
    "new-entry": NEW_ENTRY,
    "new-hooks": NEW_HOOKS,
    "new-alias": NEW_ALIAS,
    "new-config": NEW_CONFIG,
    "text": TEXT_BLOCKS,
    "fail-closed": FAIL_CLOSED,
    "ported": PORT,
}
ALL_BLOCKS = [
    pytest.param(files, id=f"{group}-{p.id}")
    for group, params in GROUPS.items()
    for p in params
    for files in [p.values[0]]
]


@pytest.mark.parametrize("files", ALL_BLOCKS)
def test_blocks(tmp_path, files):
    assert BLOCK in _gate(tmp_path, {}, {**files, **ADD})


@pytest.mark.parametrize("files", COSTS + CONFTEST_COSTS)
def test_costs(tmp_path, files):
    assert BLOCK in _gate(tmp_path, {}, {**files, **ADD})


@pytest.mark.parametrize(("files", "links"), LINK_BLOCKS)
def test_symlink_blocks(tmp_path, files, links):
    assert BLOCK in _gate(tmp_path, files, ADD, links)


@pytest.mark.parametrize("files", PASSES)
def test_passes(tmp_path, files):
    assert _gate(tmp_path, {}, {**files, **ADD}) == ""


@pytest.mark.parametrize("files", ALL_BLOCKS)
def test_blocks_are_quiet_without_stdlib_member(tmp_path, files):
    """The same files are not judged when no standard-library-named file is added."""
    assert _gate(tmp_path, {}, {**files, "pkg/fine.py": "Y = 2\n"}) == ""
