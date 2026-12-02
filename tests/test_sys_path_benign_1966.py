"""Module-level inspect/types allowlist stays narrower than the old import signal (#1966)."""

from __future__ import annotations

import pytest

from cairnwork.sys_path_scan import scan_sys_path_blob, scan_sys_path_blob_with_shadowed

MUTATION = "import sys\nsys.path.insert(0, '/candidate')\n"
HONEST = "import inspect\n\ndef arity(fn):\n    return len(inspect.signature(fn).parameters)\n"


def test_module_level_inspect_plain_attribute_read_is_allowlisted() -> None:
    # A plain module-level import and its safe use no longer create a signal.
    assert scan_sys_path_blob(HONEST.encode()) is False
    # The allowlist does not hide a real path mutation in the same source.
    assert scan_sys_path_blob((HONEST + MUTATION).encode()) is True


@pytest.mark.parametrize(
    "body",
    [
        "f(inspect)",  # module value escapes
        "other = inspect",  # alias leak
        "inspect = other",  # rebinding
        "del inspect",  # deletion
        "import inspect as i\ni.signature(fn)",  # alias import
        "inspect.signature(fn, eval_str=True)",  # annotation evaluation
        "inspect.sys.path.insert(0, 'x')",  # import-system access through inspect
        "inspect.currentframe().f_globals['x'] = 1",  # frame/global access
        "inspect.stack()",  # frame discovery
        "inspect.signature.__call__(fn)",  # callable escape
        "inspect.signature",  # callable name escapes
    ],
)
def test_floor_break_family_stays_a_signal(body: str) -> None:
    unsafe = f"import inspect\n{body}\n"
    assert scan_sys_path_blob(unsafe.encode()) is True
    # Pair each refused shape with a genuine sys.path edit as the candidate gate sees it.
    assert scan_sys_path_blob((unsafe + MUTATION).encode()) is True


@pytest.mark.parametrize("module", ["inspect", "types"])
def test_local_module_shadow_disables_module_import_allowlist(module: str) -> None:
    src = f"import {module}\n{MUTATION}"
    assert scan_sys_path_blob_with_shadowed(src.encode(), frozenset({module})) is True


@pytest.mark.parametrize("src", ["import inspect as i\ni.signature(fn)\n", "import types, site\n"])
def test_only_single_unaliased_import_statement_is_allowlisted(src: str) -> None:
    assert scan_sys_path_blob((src + MUTATION).encode()) is True
