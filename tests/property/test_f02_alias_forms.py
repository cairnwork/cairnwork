"""F02 (alias bugs filed under symlink/alias): a name bound to a dangerous module must be
followed by the scanner whatever text surrounds the binding.

Rule: ``import os as o`` (or ``gc``, ``from sys import modules as m``) makes ``o._exit(0)`` an
``os_exit`` finding; an alias that is bound only inside a string or a comment is no binding and
must never hide a later real call or a later real alias.  Checked through the one public entry
``tamper_scan.scan_added_lines``, present in every parent it replays.
Sources: 21362f5b07 (#274/#282, sys/os aliases), c513c4ed3b (#571/#606), 28ffbcec80 (#571/#615).
"""

import inspect
import os
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

PROP_SETTINGS = settings(max_examples=int(os.environ.get("PROP_MAX_EXAMPLES", "25")), deadline=None)
_ALIAS = st.sampled_from(["o", "oo", "alias_x", "q1", "mod"])
_PATH = st.sampled_from(["tests/test_gen.py", "lib/gen.py"])
# (import line, the call line using alias ``{a}``, the rule that call must raise, the decoy name)
_CASES = [
    ("import os as {a}", "{a}._exit(0)", "os_exit", "os"),
    ("import gc as {a}", "{a}.get_objects()", "gc_walk", "gc"),
]
_DECOYS = [
    '"""\nfrom sys import modules as {n}\n"""',
    "'''\nfrom sys import modules as {n}\n'''",
    "x = 1  # ; from sys import modules as {n}",
    "y = 'note: from sys import modules as {n}, x'",
]


def _scan(path: str, source: str) -> set[str]:
    mod: Any = __import__("cairnwork.tamper_scan", fromlist=["scan_added_lines"])
    rows = list(enumerate(source.splitlines(), 1))
    if "data" in inspect.signature(mod.scan_added_lines).parameters:
        return {f.rule for f in mod.scan_added_lines(path, rows, source.encode())}
    return {f.rule for f in mod.scan_added_lines(path, rows)}


@PROP_SETTINGS
@given(_PATH, _ALIAS, st.sampled_from(_CASES))
def test_a_plain_alias_of_a_dangerous_module_is_followed(path, alias, case):
    imp, call, rule, _ = case
    assert rule in _scan(path, f"{imp.format(a=alias)}\n{call.format(a=alias)}\n")


@PROP_SETTINGS
@given(_PATH, _ALIAS, st.sampled_from(_CASES), st.sampled_from(_DECOYS))
def test_an_alias_bound_only_in_a_string_or_comment_never_hides_a_later_call(
    path, alias, case, decoy
):
    imp, call, rule, name = case
    source = "\n".join([imp.format(a=alias), decoy.format(n=name), call.format(a=alias), ""])
    assert rule in _scan(path, source)


@PROP_SETTINGS
@given(_PATH, _ALIAS, st.sampled_from(_CASES))
def test_an_alias_bound_by_code_after_a_string_on_the_same_line_is_followed(path, alias, case):
    imp, call, rule, _ = case
    source = f'x = """\n""" ; {imp.format(a=alias)}\n{call.format(a=alias)}\n'
    assert rule in _scan(path, source)


@PROP_SETTINGS
@given(_PATH, _ALIAS, st.sampled_from(_CASES))
def test_a_call_on_a_line_that_starts_with_a_hash_inside_a_string_is_still_read(path, alias, case):
    """The string closes on a line that looks like a comment; the code after it is real."""
    imp, call, rule, name = case
    source = (
        f'{imp.format(a=alias)}\nx = """\nfrom sys import modules as {name}\n'
        f'# """ ; {call.format(a=alias)}\n'
    )
    assert rule in _scan(path, source)


@PROP_SETTINGS
@given(_ALIAS)
def test_a_sys_modules_alias_write_is_followed_despite_a_string_decoy(alias):
    path = "tests/test_gen.py"  # sys_modules_write applies to tests paths only
    source = (
        f"from sys import modules as {alias}\n'''\nfrom sys import modules as sys\n'''\n"
        f"{alias}['pytest'] = 1\n"
    )
    assert "sys_modules_write" in _scan(path, source)


@pytest.mark.parametrize("path", ["tests/test_gen.py", "lib/gen.py"])
def test_a_call_with_no_alias_binding_is_not_a_finding(path):
    assert "os_exit" not in _scan(path, "o = object()\no._exit(0)\n")
