"""Identifier rules for the doctest launch gate (#2044, replaces the #2048 enumeration).

Earlier rounds listed the ways a ``pytest_*`` hook name can be bound (def, assign, import alias,
walrus, match capture, module ``__getattr__`` ...) and each review found the next form. These rules
do not look at the binding form. ``identifiers`` yields EVERY identifier of an AST: each ``str``
or list-of-``str`` field of every node that is not a ``Constant`` (``type_comment`` and ``kind``
aside), NFKC-normalized, a dotted import name split on ``.``. A new syntax still has to write the
name, so it still shows up. The rules read those identifiers together with the node that holds
them:

K1  (closure file: conftest, plugin, in-tree module they import, ancestor ``__init__.py``) A name
    starting ``pytest_`` is allowed only as the name of a top-level ``def`` of a report-only hook
    (``SAFE_HOOKS``) or as the sole target of a top-level ``pytest_plugins = <str or list of
    str literal>``.
K3  (closure) No attribute and no subscript is stored to or deleted (also by augmented assignment):
    that closes ``ArgumentParser.parse_args = f`` and ``config.option.x = y``. A star import is
    refused. A name equal to or starting with ``_pytest``, ``pluggy`` or ``argparse``, or one of
    ``DYNAMIC_NAMES`` / ``DYNAMIC_ATTRS``, is refused, and so are ``inicfg``, a plugin
    registration, a custom or reserved option, and a constant that names a doctest switch.
T1  (every ``.py``) A dunder identifier is allowed only as a load of ``__name__`` and the like
    (``_LOAD_OK``), as ``super().__x__``, as ``from __future__``, as a ``def`` or assignment target
    directly in a class body, or as a store of ``__all__``, ``__version__``, ``__author__`` or
    ``__test__`` at module level (``__tracebackhide__`` anywhere). A module-level ``__getattr__``
    or ``__dir__`` in any form therefore fails, because module level is not a class body.
T2  (every ``.py`` that is not a closure file) No ``pytest_`` identifier.
T3  (every ``.py``) No identifier that holds ``doctest``. T4 No ``_pytest*`` or ``pluggy`` name.

The hook allowlist for the report-only hooks themselves is candidate_doctest_hooks.py (G1-G5);
the value of ``getoption`` and friends is never bound in a closure file (invariant 1,
candidate_doctest_options.py), whatever the option name or alias.

Capability ceiling: a library state change made by an ordinary method call that writes no
attribute and names nothing above (``codecs.register``, ``warnings.filterwarnings``); installed
plugins, ``PYTEST_ADDOPTS`` and other environment; code written to disk at run time and imported
later; an object injected through ``doctest_namespace``. False refusals: a closure file with an
attribute store, a private attribute or an unlisted dunder; any file with a ``doctest``, ``_pytest``
or ``pluggy`` identifier, a ``pytest_`` identifier outside a closure position or a dunder outside
the list. The price is the same refusal of a stdlib-named file next to such code.
"""

from __future__ import annotations

import ast
import re
import unicodedata
from collections.abc import Iterator

from cairnwork.candidate_doctest_hooks import PLAIN_ACTIONS, reserved, unsafe_hook_use
from cairnwork.candidate_doctest_options import getter_value_unsafe
from cairnwork.sys_path_names import DYNAMIC_ATTRS, DYNAMIC_NAMES

# Hooks that only report or run tests; any other pytest_* hook may change what is collected.
SAFE_HOOKS = frozenset(
    {
        "pytest_addoption",
        "pytest_report_header",
        "pytest_terminal_summary",
        "pytest_runtest_logreport",
    }
)
_NAME = re.compile(
    r"doctest[-_]?(modules|glob|encoding)|DoctestModule|DoctestTextfile|_pytest\.doctest",
    re.IGNORECASE,
)
_SKIP_FIELDS = frozenset({"type_comment", "kind"})
_LOAD_OK = frozenset(
    "__name__ __qualname__ __module__ __doc__ __file__ __version__ __all__ __wrapped__ "
    "__class__".split()
)
_MODULE_STORE = frozenset("__all__ __version__ __author__ __tracebackhide__ __test__".split())
_CLOSURE_PREFIXES = ("_pytest", "pluggy", "argparse")
_CLOSURE_WORDS = DYNAMIC_NAMES | DYNAMIC_ATTRS | {"inicfg"}
_FUNCS = (ast.FunctionDef, ast.AsyncFunctionDef)
_SCOPES = (*_FUNCS, ast.ClassDef, ast.Lambda)
_ASSIGNS = (ast.Assign, ast.AnnAssign, ast.AugAssign)


def parents_of(tree: ast.AST) -> dict[int, ast.AST]:
    return {id(child): node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}


def identifiers(tree: ast.AST) -> Iterator[tuple[str, ast.AST, str]]:
    """Every identifier string of ``tree`` with the node and the field that hold it."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant):
            continue
        for field, value in ast.iter_fields(node):
            if field in _SKIP_FIELDS:
                continue
            for item in value if isinstance(value, list) else [value]:
                if isinstance(item, str):
                    for part in item.split("."):  # an import name may be dotted
                        yield unicodedata.normalize("NFKC", part), node, field


def tree_unsafe(tree: ast.AST, closure: bool) -> bool:
    """T1-T4 for one Python file; ``closure`` allows the K1 positions of a ``pytest_`` name."""
    parents = parents_of(tree)
    for ident, node, field in identifiers(tree):
        if len(ident) > 4 and ident.startswith("__") and ident.endswith("__"):
            if not _dunder_allowed(ident, node, field, parents):
                return True
        if "doctest" in ident.casefold() or ident.startswith("_pytest") or ident == "pluggy":
            return True
        if ident.startswith("pytest_") and not (
            closure and _hook_position(ident, node, field, parents)
        ):
            return True
    return False


def _hook_position(ident: str, node: ast.AST, field: str, parents: dict) -> bool:
    """K1: the two closure positions where a ``pytest_`` name is allowed."""
    if isinstance(node, _FUNCS):
        return (
            field == "name"
            and ident in SAFE_HOOKS
            and isinstance(parents.get(id(node)), ast.Module)
        )
    if isinstance(node, ast.Name) and ident == "pytest_plugins" and isinstance(node.ctx, ast.Store):
        assign = parents.get(id(node))
        return (
            isinstance(assign, ast.Assign)
            and len(assign.targets) == 1
            and assign.targets[0] is node
            and isinstance(parents.get(id(assign)), ast.Module)
            and literal_plugins(assign.value) is not None
        )
    return False


def literal_plugins(value: ast.AST | None) -> list[str] | None:
    """The module names of a literal ``str`` / list / tuple of ``str``; None when not literal."""
    if isinstance(value, ast.Constant) and isinstance(value.value, str):
        return [value.value]
    if isinstance(value, (ast.List, ast.Tuple)):
        names = [e.value for e in value.elts if isinstance(e, ast.Constant)]
        if len(names) == len(value.elts) and all(isinstance(n, str) for n in names):
            return [str(n) for n in names]
    return None


def _dunder_allowed(ident: str, node: ast.AST, field: str, parents: dict) -> bool:
    if isinstance(node, ast.Name):
        if isinstance(node.ctx, ast.Load):
            return ident in _LOAD_OK
        return isinstance(node.ctx, ast.Store) and _store_ok(ident, node, parents)
    if isinstance(node, ast.Attribute):
        return isinstance(node.ctx, ast.Load) and (ident in _LOAD_OK or _on_super(node))
    if isinstance(node, ast.ImportFrom):
        return field == "module" and ident == "__future__"
    if isinstance(node, _FUNCS):
        return field == "name" and isinstance(parents.get(id(node)), ast.ClassDef)
    return False


def _on_super(node: ast.Attribute) -> bool:
    call = node.value
    return (
        isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id == "super"
    )


def _store_ok(ident: str, node: ast.Name, parents: dict) -> bool:
    if ident == "__tracebackhide__":
        return True
    statement = parents.get(id(node))
    if isinstance(statement, _ASSIGNS) and isinstance(parents.get(id(statement)), ast.ClassDef):
        return True  # ``__slots__ = ...`` directly in a class body
    if ident not in _MODULE_STORE:
        return False
    scope = parents.get(id(node))
    while scope is not None and not isinstance(scope, _SCOPES):
        scope = parents.get(id(scope))
    return scope is None


def closure_unsafe(tree: ast.Module) -> bool:
    """K3 and the constant checks for one closure file, then the hook allowlist G1-G5."""
    parents = parents_of(tree)
    for node in ast.walk(tree):
        if isinstance(node, (ast.Attribute, ast.Subscript)) and not isinstance(node.ctx, ast.Load):
            return True
        if isinstance(node, ast.ImportFrom) and any(a.name == "*" for a in node.names):
            return True
        if isinstance(node, ast.Attribute) and node.attr == "option":
            if not _plain_option_read(node, parents):
                return True
        if registers_plugin(node) or _custom_option(node) or _mentions_doctest(node):
            return True
    for ident, _node, _field in identifiers(tree):
        if ident.startswith(_CLOSURE_PREFIXES) or ident in _CLOSURE_WORDS:
            return True
    return unsafe_hook_use(tree) or getter_value_unsafe(tree)


def _plain_option_read(node: ast.Attribute, parents: dict) -> bool:
    """``config.option.name`` read as a value: no private name, no bound method, no alias."""
    attr = parents.get(id(node))
    if not (isinstance(attr, ast.Attribute) and isinstance(attr.ctx, ast.Load)):
        return False
    if attr.attr.startswith("_") or reserved(attr.attr):
        return False  # ``file_or_dir`` and the like are live lists that pytest reads later
    outer = parents.get(id(attr))
    if isinstance(outer, ast.Call) and outer.func is attr:
        return False
    return not isinstance(outer, (*_ASSIGNS, ast.NamedExpr, ast.Attribute, ast.Starred))


def call_name(call: ast.Call) -> str:
    func = call.func
    return func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")


def registers_plugin(node: ast.AST) -> bool:
    """``.register(...)`` on anything, or ``import_plugin`` that is not one string literal."""
    if not isinstance(node, ast.Call):
        return False
    if isinstance(node.func, ast.Attribute) and node.func.attr == "register":
        return True
    if call_name(node) == "import_plugin":
        arg = node.args[0] if node.args else None
        return not (
            len(node.args) == 1
            and not node.keywords
            and isinstance(arg, ast.Constant)
            and isinstance(arg.value, str)
        )
    return False


def _custom_option(node: ast.AST) -> bool:
    """argparse imported, or a call whose ``action`` or ``dest`` is not a plain literal or whose
    keywords come from ``**mapping``: parsing addopts may then set doctestmodules."""
    if isinstance(node, ast.Import):
        return any(a.name.split(".")[0] == "argparse" for a in node.names)
    if isinstance(node, ast.ImportFrom):
        return (node.module or "").split(".")[0] == "argparse"
    if not isinstance(node, ast.Call):
        return False
    for kw in node.keywords:
        value = kw.value.value if isinstance(kw.value, ast.Constant) else None
        if kw.arg is None or (kw.arg == "action" and value not in PLAIN_ACTIONS):
            return True
        if kw.arg == "dest" and not (isinstance(value, str) and not _NAME.search(value)):
            return True
    return False


def _mentions_doctest(node: ast.AST) -> bool:
    """Any closure string or bytes constant that holds ``doctest`` (a plugin name such as
    ``xdoctest``, an option, a module path), case aside."""
    value = node.value if isinstance(node, ast.Constant) else None
    if isinstance(value, bytes):
        value = value.decode("latin-1")
    return isinstance(value, str) and "doctest" in value.casefold()


def loaded_plugins(tree: ast.Module) -> list[str] | None:
    """Module names the closure file loads by a literal ``pytest_plugins`` or ``import_plugin``;
    None when one of them is not literal."""
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "pytest_plugins" for t in node.targets
        ):
            value: ast.AST | None = node.value
        elif isinstance(node, ast.Call) and call_name(node) == "import_plugin":
            value = node.args[0] if node.args else None
        else:
            continue
        names = literal_plugins(value)
        if names is None:
            return None
        found.extend(names)
    return found
