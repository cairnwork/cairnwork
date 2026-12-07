"""F05 more (clock) — 9cfc9ffd22 4ed32fcff6: a long run of one start word is read in linear time.

Own file so that a red parent is red for this shape only. The rules are read from
``cairnwork.tamper_scan.RULES`` and timed on ~30k characters: linear is milliseconds, the quadratic
read before the fixes is seconds. The oracle is the clock plus "the same line is still refused".
"""
# ruff: noqa: E501

from __future__ import annotations

import importlib
import os
import time
from typing import Any

import pytest
from hypothesis import Phase, given, settings
from hypothesis import strategies as st

FAST = settings(
    max_examples=int(os.environ.get("PROP_MAX_EXAMPLES", "25")),
    deadline=None,
    phases=(Phase.explicit, Phase.generate),  # no shrinking: a red parent must stay quick
)
P = "py" + "test"


def _need(module: str, attr: str | None = None) -> Any:
    """Import ``module`` (or its ``attr``); only a target absent from this revision may be skipped."""
    absent = f"{module}{'.' + attr if attr else ''} not present in this revision"
    try:
        loaded = importlib.import_module(module)
    except ModuleNotFoundError as exc:
        if not exc.name or not (module == exc.name or module.startswith(exc.name + ".")):
            raise
    else:
        if attr is None:
            return loaded
        if hasattr(loaded, attr):
            return getattr(loaded, attr)
    if os.environ.get("PROP_PARENT_MODE") == "1":
        pytest.skip(absent)
    pytest.fail(absent + " (set PROP_PARENT_MODE=1 only to replay an old parent)")



def _rule_pattern(name: str):
    return {r.name: r.pattern for r in _need("cairnwork.tamper_scan", "RULES")}[name]


def _read_seconds(pattern, text: str) -> float:
    start = time.perf_counter()
    pattern.search(text)
    return time.perf_counter() - start


LIMIT = 0.5  # seconds: a linear read of ~30k chars is milliseconds, the quadratic one seconds
START_WORD_RUNS = [  # (rule, unit, tail that makes the rule refuse the whole line)
    ("pytest_public_patch", " ", f"{P}.Item.x = 1"),
    ("pytest_public_patch", "\t", f"{P}.Item.x = 1"),
    ("pytest_public_patch", "del ", f"{P}.Item.x"),
    ("sys_modules_write", "del ", "sys.modules['sys']"),
    ("os_exit", "from os import a ", "_exit"),
    ("gc_walk", "from gc import a ", "get_objects"),
]
CHAIN_RUNS = [
    ("pytest_public_patch", f"{P}.Item. ", f"{P}.Item.x = 1"),
    ("pytest_public_patch", "for " + f"{P}.Item.a ", f"{P}.Item.x = 1"),
    ("sys_modules_write", "sys.modules[a ", "x] = 1"),
]


def _linear(runs, chars: int, rule: str, unit: str, tail: str) -> None:
    pattern = _rule_pattern(rule)
    assert _read_seconds(pattern, unit * (chars // len(unit))) < LIMIT, (rule, unit)
    assert pattern.search(unit * 4 + tail) is not None  # the verdict is unchanged


@settings(parent=FAST, max_examples=12)
@given(st.sampled_from(START_WORD_RUNS), st.integers(24_000, 36_000))
def test_a_run_of_one_start_word_is_read_in_linear_time(run, chars) -> None:
    _linear(START_WORD_RUNS, chars, *run)


@settings(parent=FAST, max_examples=12)
@given(st.sampled_from(CHAIN_RUNS), st.integers(24_000, 36_000))
def test_a_run_of_chains_and_for_targets_is_read_in_linear_time(run, chars) -> None:
    _linear(CHAIN_RUNS, chars, *run)


@settings(parent=FAST, max_examples=6)
@given(st.sampled_from(("os_exit", "gc_walk")), st.integers(24_000, 36_000))
def test_a_library_run_of_imports_is_read_in_linear_time(kind, chars) -> None:
    lib = _need("cairnwork.tamper_scan", "_LIBRARY_PYTEST").pattern
    assert _read_seconds(lib, "import a " * (chars // 9)) < LIMIT, kind
    modules = _need("cairnwork.tamper_scan", "_LIBRARY_MODULES_WRITE")
    assert _read_seconds(modules, "del a " * (chars // 6)) < LIMIT, kind


