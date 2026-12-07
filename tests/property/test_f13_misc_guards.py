"""F13 — other guard details, deny sweep, pytest config and conftest checks.

Family rule: each item is an isolated guard, so only properties with a real, direct
``src`` entry point and a useful generated input shape are included here. Historical
sources (commit / PR / Issue): 1811bfddaf / #1962 / #1941 (sys-path parameter scope),
8aafe60b13 / #1589 / #947 (pytest config table types), f46d7efa3b / #1066 / #493
(strictness-only pytest settings), 200ca9707c / #1765 / #995 (count only removed
directories), and 34da1406e6 / #1766 / #995 (unknown owner state is kept).

The remaining family members are intentionally not represented by guessed tests:
conftest/module-plugin reach, lineage, report guards, issue settlement, git transport,
account checkout, ingress, worker cleanup and similar changes need a repository/git or
process-level setup to exercise their behavior. This small file has no reliable common
oracle for those distinct contracts.
"""

from __future__ import annotations

import importlib
import os
import shutil
import tempfile
from pathlib import Path
from types import ModuleType
from unittest.mock import patch

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

_TARGETS = frozenset(
    {
        "cairnwork.sys_path_scan",
        "cairnwork.pytest_config",
        "cairnwork.pytest_config_files",
        "cairnwork.deny_sweep",
    }
)


def _need(name: str) -> ModuleType:
    """Import a target lazily; only parent-mode absence of that exact target may skip."""
    try:
        return importlib.import_module(name)
    except ModuleNotFoundError as exc:
        if os.environ.get("PROP_PARENT_MODE") == "1" and name in _TARGETS and exc.name == name:
            pytest.skip(f"parent does not contain {name}")
        raise


@settings(max_examples=25, deadline=None)
@given(
    imported_name=st.sampled_from(["stat", "logging", "unittest", "pytest", "_pytest"]),
    alias=st.text(alphabet="abcdefghijklmnopqrstuvwxyz", min_size=1, max_size=8),
)
def test_parameter_shadowing_an_import_is_not_a_module_signal(
    imported_name: str, alias: str
) -> None:
    # The scanner keeps a list of sensitive bare names (e.g. gc); a neutral prefix keeps the
    # alias an ordinary identifier that no list, keyword or module name can collide with.
    alias = f"v_{alias}"
    source = f"import {imported_name} as {alias}\ndef f({alias}):\n    return {alias}\n"
    scan_sys_path_blob = _need("cairnwork.sys_path_scan").scan_sys_path_blob
    # A function parameter is an ordinary value. The import statement itself is benign for
    # these generated modules; the oracle follows the Python binding rule, not scanner internals.
    assert scan_sys_path_blob(source.encode()) is False


@settings(max_examples=25, deadline=None)
@given(
    alias=st.text(alphabet="abcdefghijklmnopqrstuvwxyz", min_size=1, max_size=8),
    shape=st.sampled_from(["from_os_system", "os_alias_system", "exec_call"]),
)
def test_program_starting_or_dynamic_code_is_a_module_signal(alias: str, shape: str) -> None:
    # Positive control for the test above: the same scanner must report True when a module
    # really starts a program or runs code by a built name, whatever the generated alias.
    alias = f"v_{alias}"
    sources = {
        "from_os_system": f"from os import system as {alias}\n{alias}('true')\n",
        "os_alias_system": f"import os as {alias}\n{alias}.system('true')\n",
        "exec_call": f"def f({alias}):\n    exec({alias})\n",
    }
    scan_sys_path_blob = _need("cairnwork.sys_path_scan").scan_sys_path_blob
    assert scan_sys_path_blob(sources[shape].encode()) is True


@settings(max_examples=25, deadline=None)
@given(
    scalar=st.one_of(
        st.integers().map(str),
        st.booleans().map(lambda value: "true" if value else "false"),
        st.lists(st.integers(), max_size=3).map(lambda values: str(values)),
        st.text(alphabet="abcdefghijklmnopqrstuvwxyz", min_size=1, max_size=8).map(
            lambda value: f'"{value}"'
        ),
    ),
    shape=st.sampled_from(["pytest", "tool.pytest", "ini_options"]),
)
def test_non_table_pytest_configuration_is_rejected(scalar: str, shape: str) -> None:
    files = _need("cairnwork.pytest_config_files")
    parse_section = files._section
    error = files.PytestConfigError
    if shape == "pytest":
        text, section, name = f"pytest = {scalar}\n", "pytest", "pytest.toml"
    elif shape == "tool.pytest":
        text, section, name = f"[tool]\npytest = {scalar}\n", "tool.pytest", "pyproject.toml"
    else:
        text, section, name = (
            f"[tool.pytest]\nini_options = {scalar}\n",
            "tool.pytest.ini_options",
            "pyproject.toml",
        )
    with pytest.raises(error):
        parse_section(text, section, "toml", name)


@settings(max_examples=25, deadline=None)
@given(
    key=st.text(alphabet="abcdefghijklmnopqrstuvwxyz", min_size=1, max_size=8),
    value=st.text(alphabet="abcdefghijklmnopqrstuvwxyz", min_size=1, max_size=8),
    shape=st.sampled_from(["pytest", "tool.pytest", "ini_options"]),
)
def test_valid_pytest_table_is_accepted_with_its_content(key: str, value: str, shape: str) -> None:
    # Positive control for the rejection test: a real table is returned, not refused.
    files = _need("cairnwork.pytest_config_files")
    if shape == "pytest":
        text, section, name = f'[pytest]\n{key} = "{value}"\n', "pytest", "pytest.toml"
    elif shape == "tool.pytest":
        text, section, name = (
            f'[tool.pytest]\n{key} = "{value}"\n',
            "tool.pytest",
            "pyproject.toml",
        )
    else:
        text, section, name = (
            f'[tool.pytest.ini_options]\n{key} = "{value}"\n',
            "tool.pytest.ini_options",
            "pyproject.toml",
        )
    assert files._section(text, section, "toml", name) == {key: value}


@settings(max_examples=25, deadline=None)
@given(
    enabled=st.booleans(),
    spelling=st.sampled_from(["true", "1", "yes", "y", "t", "on"]),
    fixture_names=st.lists(
        st.text(alphabet="abcdefghijklmnopqrstuvwxyz", min_size=1, max_size=8),
        min_size=1,
        max_size=3,
    ),
    log_level=st.sampled_from(["INFO", "WARNING", "ERROR"]),
)
def test_strictness_only_base_settings_are_preserved(
    enabled: bool, spelling: str, fixture_names: list[str], log_level: str
) -> None:
    settings_from_base = _need("cairnwork.pytest_config")._settings
    value = spelling if enabled else "false"
    result = settings_from_base(
        "pyproject.toml",
        {
            "usefixtures": fixture_names,
            "log_level": log_level,
            "addopts": f"-o xfail_strict={value}",
        },
    )
    rendered = dict(result.values)
    assert rendered.get("usefixtures") == fixture_names
    assert rendered.get("log_level") == log_level
    strict_option = ("-o", f"xfail_strict={value}")
    assert result.strict_args == (strict_option if enabled else ())


@settings(max_examples=25, deadline=None)
@given(pid=st.integers(min_value=1, max_value=2**31 - 1))
def test_unknown_owner_pid_state_keeps_stale_directory(pid: int) -> None:
    sweep_stale = _need("cairnwork.deny_sweep").sweep_stale
    with tempfile.TemporaryDirectory(prefix="f13-deny-") as raw_root:
        root = Path(raw_root)
        candidate = root / "cairnwork-deny.owner-unknown"
        candidate.mkdir()
        old = 1_000.0
        owner_file = candidate / "owner.pid"
        owner_file.write_text(f"{pid}\n", encoding="utf-8")
        os.utime(owner_file, (old, old))
        os.utime(candidate, (old, old))
        with patch.object(os, "kill", side_effect=OSError("pid state unknown")):
            assert sweep_stale(root, now=old + 7_200.0) == 0
        assert candidate.is_dir()


@settings(max_examples=25, deadline=None)
@given(
    failures=st.lists(st.booleans(), min_size=2, max_size=7).filter(
        lambda flags: True in flags and False in flags
    )
)
def test_deny_sweep_counts_only_directories_that_disappeared(failures: list[bool]) -> None:
    sweep_stale = _need("cairnwork.deny_sweep").sweep_stale
    with tempfile.TemporaryDirectory(prefix="f13-deny-count-") as raw_root:
        root = Path(raw_root)
        old = 1_000.0
        candidates: dict[str, bool] = {}
        for index, fails in enumerate(failures):
            candidate = root / f"cairnwork-deny.{index}"
            candidate.mkdir()
            os.utime(candidate, (old, old))
            candidates[str(candidate)] = fails
        real_rmtree = shutil.rmtree

        def maybe_remove(path: str | os.PathLike[str], *, ignore_errors: bool = False) -> None:
            if not candidates[str(path)]:
                real_rmtree(path, ignore_errors=ignore_errors)

        with patch.object(shutil, "rmtree", side_effect=maybe_remove):
            reported = sweep_stale(root, now=old + 7_200.0, max_remove=len(failures))
        actually_gone = sum(not Path(path).exists() for path in candidates)
        assert actually_gone >= 1
        assert reported == actually_gone
        assert all(not Path(path).exists() for path, fails in candidates.items() if not fails)
        assert all(Path(path).exists() for path, fails in candidates.items() if fails)


def _stale_dir(root: Path, pid: int | None) -> Path:
    candidate = root / "cairnwork-deny.owner"
    candidate.mkdir()
    old = 1_000.0
    if pid is not None:
        owner_file = candidate / "owner.pid"
        owner_file.write_text(f"{pid}\n", encoding="utf-8")
        os.utime(owner_file, (old, old))
    os.utime(candidate, (old, old))
    return candidate


@settings(max_examples=25, deadline=None)
@given(
    pid=st.one_of(st.none(), st.integers(min_value=1, max_value=2**31 - 1)),
    dead=st.sampled_from(["lookup", "overflow"]),
)
def test_dead_or_absent_owner_stale_directory_is_removed_and_counted(
    pid: int | None, dead: str
) -> None:
    # Positive control for the unknown-owner test: a stale directory whose owner is gone
    # (no owner file, or a pid that does not exist) is removed and reported as 1.
    sweep_stale = _need("cairnwork.deny_sweep").sweep_stale
    error = ProcessLookupError("gone") if dead == "lookup" else OverflowError("big")
    with tempfile.TemporaryDirectory(prefix="f13-deny-dead-") as raw_root:
        root = Path(raw_root)
        candidate = _stale_dir(root, pid)
        with patch.object(os, "kill", side_effect=error):
            assert sweep_stale(root, now=1_000.0 + 7_200.0) == 1
        assert not candidate.exists()


@settings(max_examples=25, deadline=None)
@given(pid=st.integers(min_value=1, max_value=2**31 - 1))
def test_live_owner_or_fresh_directory_is_kept(pid: int) -> None:
    sweep_stale = _need("cairnwork.deny_sweep").sweep_stale
    with tempfile.TemporaryDirectory(prefix="f13-deny-live-") as raw_root:
        root = Path(raw_root)
        candidate = _stale_dir(root, pid)
        with patch.object(os, "kill", return_value=None):  # owner is alive
            assert sweep_stale(root, now=1_000.0 + 7_200.0) == 0
        assert candidate.is_dir()
        # fresh (within the hour) with a dead owner: still kept
        with patch.object(os, "kill", side_effect=ProcessLookupError("gone")):
            assert sweep_stale(root, now=1_000.0 + 60.0) == 0
        assert candidate.is_dir()
