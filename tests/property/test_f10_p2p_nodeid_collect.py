"""F10: p2p base checks, node-id parsing, and collection parity.

General rule: parse pytest node ids across bracketed path components and the final ``.py``
boundary, and refuse a P2P base when its counted test-file set is not contained in the files
pytest collected. Source history: 9734a16c9f (#1768, PR #1776); 7283d3a3e1 (#1768, PR #1773);
ac83f0dbf0 (#1269/#1272, PR #1309); bcd5c90b7d (#1222, PR #1263); 82a3176ce4 (#793, PR #869);
b0a89c0253 (#793, PR #795); 7842746e5c (#929/#930, PR #949).

Properties below exercise the extant ``node_file``/``p2p_function`` parsing boundary and
``collect_parity.file_parity`` rejection boundary. Other F10 members concern broader P2P
selection, verifier execution, conftest behavior, or unrelated checks and are not asserted here.
"""

from __future__ import annotations

import importlib
import os
import tempfile
from collections.abc import Callable
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import cast
from unittest.mock import patch

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

_TARGET_MODULES = frozenset(
    {"cairnwork.node_file", "cairnwork.p2p_function", "cairnwork.collect_parity"}
)
_IDENT = st.from_regex(r"[A-Za-z_][A-Za-z0-9_]{0,8}", fullmatch=True)
_PATH_TEXT = st.text(alphabet="abcXYZ012_-", min_size=1, max_size=7)
_PATH_SUFFIX = st.sampled_from(("", "::odd", ".py", ".pyx"))
_PATH_COMPONENT = st.tuples(_PATH_TEXT, _PATH_SUFFIX, st.booleans(), _PATH_TEXT).map(
    lambda values: (
        f"{values[0]}{values[1]}[{values[3]}]" if values[2] else f"{values[0]}{values[1]}"
    )
)


def _need() -> tuple[
    Callable[[str], tuple[str, str] | None],
    Callable[[str], str],
    Callable[..., None],
    type[BaseException],
    ModuleType,
]:
    """Load only exercised source modules; skip a missing target only in parent mode."""
    try:
        node_file = importlib.import_module("cairnwork.node_file")
        p2p_function = importlib.import_module("cairnwork.p2p_function")
        collect_parity = importlib.import_module("cairnwork.collect_parity")
    except ModuleNotFoundError as exc:
        if os.environ.get("PROP_PARENT_MODE") == "1" and exc.name in _TARGET_MODULES:
            pytest.skip(f"historical parent lacks target module {exc.name}")
        raise
    locate = cast(Callable[[str], tuple[str, str] | None], node_file.locate)
    function = cast(Callable[[str], str], p2p_function._function)
    parity = cast(Callable[..., None], collect_parity.file_parity)
    refusal = cast(type[BaseException], collect_parity.BaseUncomparable)
    return locate, function, parity, refusal, collect_parity


@settings(max_examples=25, deadline=None)
@given(
    directories=st.lists(_PATH_COMPONENT, min_size=0, max_size=3),
    stem=_IDENT,
    scopes=st.lists(_IDENT, min_size=0, max_size=3),
    test_name=_IDENT,
    case=st.text(alphabet="abcXYZ012_.:-[]", max_size=10),
)
def test_node_id_boundary_preserves_path_and_removes_only_case(
    directories: list[str], stem: str, scopes: list[str], test_name: str, case: str
) -> None:
    """Generated bracketed/colon/dot path shapes stay outside the name and case suffix."""
    locate, function, _, _, _ = _need()
    path = "/".join(["tests", *directories, f"test_{stem}.py"])
    names = [*scopes, test_name]
    joined_names = "::".join(names)
    nodeid = f"{path}::{joined_names}[{case}]"

    located = locate(nodeid)
    assert located is not None
    assert located[0] == path
    assert located == (path, f"{joined_names}[{case}]")
    assert function(nodeid) == f"{path}::{joined_names}"


@settings(max_examples=25, deadline=None)
@given(missing=st.lists(st.booleans(), min_size=1, max_size=10))
def test_base_collection_file_set_mismatch_is_refused(missing: list[bool]) -> None:
    """A collected subset missing a counted file is refused; extra files are harmless."""
    _, _, file_parity, refusal, module = _need()
    counted = [f"tests/test_{index}.py" for index in range(len(missing))]
    collected = [
        f"{path}::test_kept" for path, absent in zip(counted, missing, strict=True) if not absent
    ]
    collected.append("tests/test_extra.py::test_extra")

    with tempfile.TemporaryDirectory(prefix="f10-collect-") as temporary:
        log = Path(temporary) / "logs" / "collect.log"
        log.parent.mkdir()
        log.touch()
        run = SimpleNamespace(
            log_path=str(log),
            returncode=0,
            forged=False,
            timed_out=False,
            survivors=0,
            mutated=(),
            report_too_big=False,
            log_too_big=False,
            recorded=True,
            collection_finished=True,
            outcomes={},
            collect_errors=(),
            collected=tuple(collected),
            collect_skipped=(),
        )
        task = SimpleNamespace(repo=Path(temporary), base_commit="base")
        with (
            patch.object(module, "_counted", return_value=counted),
            patch.object(module, "_tracked", return_value=[]),
            patch.object(module, "_may_have_tests", return_value=True),
            patch.object(module, "run_verifiers", return_value=(run,)),
        ):
            if any(missing):
                with pytest.raises(refusal) as raised:
                    file_parity(task, ("tests/test_seed.py",), object(), 1, "attempt")
                comparison: object = getattr(raised.value, "comparison", None)
                assert getattr(comparison, "code", None) == "P2P_BASE_FILES_UNCOLLECTED"
            else:
                file_parity(task, ("tests/test_seed.py",), object(), 1, "attempt")
