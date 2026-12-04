"""Option-name rule for the doctest launch gate's closure files (#2094 round 1).

``Config.getoption(name)`` first maps ``name`` through pytest's option-string table
(``Parser._opt2dest``, filled from each option's argparse ``option_strings``) and then reads
``config.option.<dest>``. argparse accepts an option string only when it starts with ``-``, so
every key of that table starts with ``-``. Two rules follow, and neither lists an option string:

O1  A literal getter name that does not start with ``-`` is the dest itself, so the reserved-dest
    test of G1 / G2 (candidate_doctest_hooks.py) is exact for it.
O2  A literal getter name that starts with ``-`` is an alias whose dest only pytest's table knows
    (``-o`` is ``override_ini``, ``-c`` is ``inifilename``, a plugin can add more, and a later
    pytest can add more). It is allowed only when the same file declares that option string with
    ``addoption`` / ``_addoption`` / ``add_argument``, whose dest G1 / G2 already check. Every other
    alias, short or long, built-in or from a plugin, present or future, is refused.
O3  An early hook (``pytest_addoption``, ``pytest_report_header``) holds no augmented assignment:
    ``v += [...]`` changes a list that ``getoption`` returned through a name, and no form of name
    binding is listed to catch it.

The getters are ``getoption``, ``getvalue`` and ``getvalueorskip`` on any receiver; their name is
the first positional argument or the ``name`` keyword (a computed one is already refused by G2).
False refusals: ``getoption('--runslow')`` in a file that does not itself declare ``--runslow``
(``getoption('runslow')`` passes), and ``n += 1`` inside an early hook.
"""

from __future__ import annotations

import ast

from cairnwork.candidate_doctest_hooks import HOOKS

_GETTERS = frozenset({"getoption", "getvalue", "getvalueorskip"})
_DECLARE = frozenset({"addoption", "_addoption", "add_argument"})
_FUNCS = (ast.FunctionDef, ast.AsyncFunctionDef)


def _call_name(call: ast.Call) -> str:
    func = call.func
    return func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")


def _literal(node: ast.AST) -> str | None:
    value = node.value if isinstance(node, ast.Constant) else None
    return value if isinstance(value, str) else None


def option_alias_unsafe(tree: ast.Module) -> bool:
    """True when ``tree`` breaks O2 or O3 (module docstring): fail closed."""
    calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call)]
    declared = {
        text
        for call in calls
        if _call_name(call) in _DECLARE
        for text in map(_literal, call.args)
        if text is not None
    }
    for call in calls:
        if _call_name(call) not in _GETTERS:
            continue
        names = call.args[:1] + [kw.value for kw in call.keywords if kw.arg == "name"]
        for text in map(_literal, names):
            if text is not None and text.startswith("-") and text not in declared:
                return True
    return any(
        isinstance(func, _FUNCS)
        and func.name in HOOKS
        and any(isinstance(node, ast.AugAssign) for node in ast.walk(func))
        for func in ast.walk(tree)
    )
