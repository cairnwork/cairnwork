"""Allowlist rules for how a conftest uses pytest's option machinery (#2048 round 6).

Earlier rounds refused one spelling at a time (a computed option name, a computed ``getoption``
name) and each review found the next spelling. Doctest collection is switched on by an option or
ini value that pytest reads while it parses ``addopts`` or starts up, so the question is not "which
spellings are bad" but "what may a conftest do with the objects pytest hands its early hooks".
These rules answer that with an allowlist. Everything outside it is refused:

G1  The parameters of ``pytest_addoption`` and ``pytest_report_header`` (and a group got from
    ``parser.getgroup("literal")``) never escape. Each use must be ``T.addoption(...)``,
    ``T.addini(...)``, ``T.getgroup(...)``, ``T.getoption(...)``, ``T.hasplugin(...)``,
    ``T.has_plugin(...)``, ``T.pluginmanager.hasplugin(...)``, ``T.import_plugin("literal")``,
    ``T.option`` or ``T.rootpath`` (also ``rootdir``, ``inipath``, ``inifile``), with literal
    arguments. A name used as an option name, dest, ini name or ``getoption`` name must not hold
    ``doctest`` and must not be a dest of a built-in option that changes configuration or a
    built-in ini name that decides what is collected (``python_files``, ``testpaths``, ...); an
    option string (``-o``) is covered by invariant 1 (candidate_doctest_options.py). The
    value of ``getoption(...)`` may be read, not called, indexed, spread or given an attribute
    (so no ``.append``). Storing to a parameter, ``global`` and ``nonlocal`` are refused.
G2  On any receiver, a call of an option-machinery method (``addoption``, ``getoption``,
    ``get_plugin``, ``getgroup``, ...) takes only literal positional arguments, no ``**mapping``,
    and a literal ``name`` or ``dest`` keyword; every literal name passes the reserved-name test.
G3  A ``pytest_*`` function carries no decorator but ``pytest.hookimpl`` or ``hookimpl`` (bare, or
    with ``tryfirst``, ``trylast`` or ``optionalhook`` set to a constant): ``specname=`` or a
    wrapper receives the hook arguments under another name.
G4  ``import _pytest`` and ``import pluggy`` are refused. A name taken from ``_pytest``, ``pluggy``
    or ``pytest`` (other than the helpers in ``HELPERS``) may appear in annotations only, and the
    name of the ``pytest`` module only as ``pytest.<helper>`` or inside an annotation. Decorators
    such as ``@pytest.fixture`` and ``@pytest.mark.parametrize`` keep working.
G5  No attribute whose name starts with ``_`` on any receiver, ``__name__``, ``__file__``,
    ``__doc__``, ``__version__`` and ``__init__`` aside: a public helper may hold the live config
    in a private attribute (``pytest.mark`` does), and an alias of the helper hides the receiver.

False-refusal cost: a hook that passes ``parser`` or ``config`` to a helper function, a computed
option name, an ``action`` that is not a plain argparse action, ``config.getini``,
``start_path`` used as a value, any private attribute (``self._cache``) or ``pytest.importorskip``
is refused, so a candidate that adds a stdlib-named file next to
such a conftest is refused too. The fix is a literal name or a plain call in the conftest.

Capability ceiling: these rules judge the hook functions of a closure file. Which files are
read, which identifiers and attribute stores are refused (no enumeration of binding forms) is
candidate_doctest_names.py; the walk over conftest files, plugins and the modules they import is
candidate_doctest_closure.py. Not seen: a library state change made by an ordinary method call that
writes no attribute and names nothing refused, installed plugins, ``PYTEST_ADDOPTS``, code written
to disk at run time and imported later.
"""

from __future__ import annotations

import ast
import symtable

# argparse actions that only store what the command line says. Any other action (a custom class,
# a helper's value) runs code while pytest parses addopts and may set any option.
PLAIN_ACTIONS = frozenset(
    "store store_true store_false store_const append append_const count extend help version".split()
)
HOOKS = frozenset({"pytest_addoption", "pytest_report_header"})  # run before collection
OPTION_CALLS = frozenset(
    "addoption _addoption add_argument addini getoption getvalue getvalueorskip getini "
    "get_plugin getplugin getgroup".split()
)
HELPERS = frozenset(
    "fixture yield_fixture mark param raises warns deprecated_call skip xfail fail exit "
    "approx hookimpl register_assert_rewrite UsageError __version__ version_tuple".split()
)
_DUNDERS = frozenset({"__name__", "__file__", "__doc__", "__version__", "__init__"})
# dests of built-in options that change configuration (a derived or explicit dest may collide),
# and built-in ini names that decide what is collected (``addini`` replaces their default)
_DESTS = frozenset(
    "overrideini plugins fileordir inifilename confcutdir importmode pythonfiles pythonclasses "
    "pythonfunctions testpaths norecursedirs addopts pythonpath usefixtures "
    "collectimportedobjects considernamespacepackages".split()
)
_PATHS = frozenset({"rootpath", "rootdir", "inipath", "inifile"})
_HASPLUGIN = frozenset({"hasplugin", "has_plugin"})
_HOOKIMPL_KEYWORDS = frozenset({"tryfirst", "trylast", "optionalhook"})
_INTERNAL = frozenset({"_pytest", "pluggy"})
_FUNCS = (ast.FunctionDef, ast.AsyncFunctionDef)


def squash(text: str) -> str:
    """Case-folded ``text`` without ``-`` and ``_``: how argparse spellings of one name compare."""
    return text.casefold().replace("-", "").replace("_", "")


def reserved(text: str) -> bool:
    flat = squash(text)
    return "doctest" in flat or flat in _DESTS


def _is_str(node: ast.AST | None) -> bool:
    return isinstance(node, ast.Constant) and isinstance(node.value, str)


def _name_ok(node: ast.AST) -> bool:
    return (
        isinstance(node, ast.Constant) and isinstance(node.value, str) and not reserved(node.value)
    )


def unsafe_hook_use(tree: ast.Module) -> bool:
    """True when ``tree`` breaks one of G1-G5(module docstring): fail closed."""
    nodes = list(ast.walk(tree))
    parents = {id(c): n for n in nodes for c in ast.iter_child_nodes(n)}
    for node in nodes:
        if isinstance(node, _FUNCS):
            if node.name in HOOKS and _unsafe_hook(node, parents):
                return True
            if node.name.startswith("pytest_") and _bad_decorators(node):
                return True
        elif isinstance(node, ast.Call) and _unsafe_option_call(node):
            return True
        elif (
            isinstance(node, ast.Attribute)
            and node.attr.startswith("_")
            and node.attr not in _DUNDERS
        ):
            return True  # G5
    return _unsafe_internals(nodes, parents)


def _call_name(call: ast.Call) -> str:
    func = call.func
    return func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")


def _unsafe_option_call(call: ast.Call) -> bool:
    """G2: option-machinery call on any receiver with a computed or reserved name."""
    if _call_name(call) not in OPTION_CALLS:
        return False
    if not all(isinstance(a, ast.Constant) for a in call.args):
        return True  # also a Starred
    if any(
        isinstance(a, ast.Constant) and isinstance(a.value, str) and reserved(a.value)
        for a in call.args
    ):
        return True
    for kw in call.keywords:
        if kw.arg is None or (kw.arg in ("name", "dest") and not _name_ok(kw.value)):
            return True
    return False


def _literal_ok(call: ast.Call, kind: str) -> bool:
    """G1 literal check of one call: constants only, no ``**mapping``, names not reserved."""
    if not all(isinstance(a, ast.Constant) for a in call.args):
        return False
    if any(kw.arg is None for kw in call.keywords):
        return False
    if kind == "addoption":
        return _addoption_ok(call)
    if not all(isinstance(kw.value, ast.Constant) for kw in call.keywords):
        return False
    names = call.args[:1] + [kw.value for kw in call.keywords if kw.arg == "name"]
    return all(_name_ok(n) for n in names)


def _addoption_ok(call: ast.Call) -> bool:
    if not call.args or not all(_is_str(a) for a in call.args):
        return False
    names = list(call.args)
    for kw in call.keywords:
        value = kw.value
        if kw.arg == "action" and not (
            isinstance(value, ast.Constant) and value.value in PLAIN_ACTIONS
        ):
            return False
        if kw.arg == "dest":
            names.append(value)
    return all(_name_ok(n) for n in names)


def _param_names(func: ast.FunctionDef | ast.AsyncFunctionDef) -> set[str]:
    spec = func.args
    names = {a.arg for a in [*spec.posonlyargs, *spec.args, *spec.kwonlyargs]}
    names.update(a.arg for a in (spec.vararg, spec.kwarg) if a is not None)
    return names


def _is_getgroup(node: ast.AST, params: set[str]) -> bool:
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "getgroup"
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id in params
        and _literal_ok(node, "getgroup")
    )


def _group_aliases(body: list[ast.AST], params: set[str]) -> set[str] | None:
    """Names bound once by ``name = param.getgroup("literal")``; None when one is bound twice, or
    bound by anything else, or named like a parameter."""
    targets: dict[int, str] = {}
    for node in body:
        if (
            isinstance(node, ast.Assign)
            and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
            and _is_getgroup(node.value, params)
        ):
            targets[id(node.targets[0])] = node.targets[0].id
    names = set(targets.values())
    if len(names) != len(targets) or names & params:
        return None
    stores = [n for n in body if isinstance(n, ast.Name) and n.id in names]
    if any(not isinstance(n.ctx, ast.Load) and id(n) not in targets for n in stores):
        return None
    return names


def _rebinds(node: ast.AST, tainted: set[str]) -> bool:
    """A binding other than a Name store that takes a tainted name (import, except, match, def)."""
    if isinstance(node, ast.alias):
        return (node.asname or node.name.partition(".")[0]) in tainted
    if isinstance(node, (ast.ExceptHandler, ast.MatchAs, ast.MatchStar, *_FUNCS, ast.ClassDef)):
        return getattr(node, "name", None) in tainted
    return isinstance(node, ast.MatchMapping) and node.rest in tainted


def _scope_rebinds(func: ast.FunctionDef | ast.AsyncFunctionDef, tainted: set[str]) -> bool:
    """Compiler scope analysis (``symtable``) of every binding the AST list above could miss.

    Inside the hook's own scope an import, ``def`` / ``class``, ``global`` or ``nonlocal`` of a
    tainted name is a rebind; in any nested scope any binding of one is. Cannot analyse: unsafe."""
    try:
        top = symtable.symtable(ast.unparse(func), "<hook>", "exec")
    except (SyntaxError, ValueError, RecursionError):
        return True
    own = top.get_children()[0] if top.get_children() else top
    stack = [(own, True)]
    while stack:
        scope, is_own = stack.pop()
        for sym in scope.get_symbols():
            if sym.get_name() not in tainted:
                continue
            if sym.is_imported() or sym.is_namespace() or sym.is_declared_global():
                return True
            if sym.is_nonlocal():
                return True
            if not is_own and (sym.is_local() or sym.is_assigned() or sym.is_parameter()):
                return True
        stack.extend((child, False) for child in scope.get_children())
    return False


def _unsafe_hook(func: ast.FunctionDef | ast.AsyncFunctionDef, parents: dict) -> bool:
    """G1 for one early hook: every use of a parameter or group alias is on the allowlist."""
    params = _param_names(func)
    body = list(ast.walk(func))
    if any(isinstance(n, (ast.Global, ast.Nonlocal)) for n in body):
        return True
    aliases = _group_aliases(body, params)
    if aliases is None:
        return True
    tainted = params | aliases
    if _scope_rebinds(func, tainted):
        return True
    for node in body:
        if isinstance(node, ast.Name) and node.id in tainted:
            if isinstance(node.ctx, ast.Load):
                if not _allowed_load(node, params, parents):
                    return True
            elif node.id not in aliases:
                return True  # a store to a parameter (alias stores were checked above)
        elif _rebinds(node, tainted):
            return True
    return False


def _allowed_load(node: ast.Name, params: set[str], parents: dict) -> bool:
    attr = parents.get(id(node))
    if not (isinstance(attr, ast.Attribute) and attr.value is node):
        return False
    if not isinstance(attr.ctx, ast.Load):
        return False
    param = node.id in params
    name = attr.attr
    if name in _PATHS or name == "option":
        return param  # ``config.option`` itself is policed by ``_plain_option_read``
    call = parents.get(id(attr))
    if not (isinstance(call, ast.Call) and call.func is attr):
        return param and name == "pluginmanager" and _pm_call_ok(attr, parents)
    if name == "addoption":
        return _literal_ok(call, "addoption")
    if not param:
        return False  # a group alias only adds options
    if name == "addini":
        return _literal_ok(call, "addini")
    if name == "getgroup":
        return _literal_ok(call, "getgroup") and _group_use_ok(call, parents)
    if name in ("getoption", "getvalue", "getvalueorskip"):
        return _literal_ok(call, "getoption") and _plain_value(call, parents)
    if name in _HASPLUGIN:
        return _literal_ok(call, "hasplugin")
    if name == "import_plugin":  # the module is read and checked like a conftest
        return len(call.args) == 1 and not call.keywords and _is_str(call.args[0])
    return False


def _pm_call_ok(attr: ast.Attribute, parents: dict) -> bool:
    """``T.pluginmanager.hasplugin("literal")``."""
    outer = parents.get(id(attr))
    if not (isinstance(outer, ast.Attribute) and outer.value is attr and outer.attr in _HASPLUGIN):
        return False
    call = parents.get(id(outer))
    return isinstance(call, ast.Call) and call.func is outer and _literal_ok(call, "hasplugin")


def _group_use_ok(call: ast.Call, parents: dict) -> bool:
    """A ``getgroup(...)`` call is either the receiver of a literal ``.addoption(...)`` or the value
    of a single-name assignment (the alias that ``_group_aliases`` recorded)."""
    parent = parents.get(id(call))
    if isinstance(parent, ast.Attribute) and parent.value is call and parent.attr == "addoption":
        outer = parents.get(id(parent))
        return (
            isinstance(outer, ast.Call) and outer.func is parent and _literal_ok(outer, "addoption")
        )
    return (
        isinstance(parent, ast.Assign)
        and parent.value is call
        and len(parent.targets) == 1
        and isinstance(parent.targets[0], ast.Name)
    )


def _plain_value(call: ast.Call, parents: dict) -> bool:
    """The value of ``getoption(...)`` is only read: not called, indexed, spread or dotted."""
    parent = parents.get(id(call))
    if isinstance(parent, ast.Call):
        return parent.func is not call
    if isinstance(parent, ast.Subscript):
        return parent.value is not call
    return not isinstance(parent, (ast.Attribute, ast.Starred))


def _bad_decorators(func: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    """G3: a ``pytest_*`` function with a decorator other than a plain ``hookimpl``."""
    return not all(_hookimpl(dec) for dec in func.decorator_list)


def _is_hookimpl_name(node: ast.AST) -> bool:
    if isinstance(node, ast.Name):
        return node.id == "hookimpl"
    return (
        isinstance(node, ast.Attribute)
        and node.attr == "hookimpl"
        and isinstance(node.value, ast.Name)
        and node.value.id == "pytest"
    )


def _hookimpl(dec: ast.AST) -> bool:
    if not isinstance(dec, ast.Call):
        return _is_hookimpl_name(dec)
    return (
        _is_hookimpl_name(dec.func)
        and not dec.args
        and all(
            kw.arg in _HOOKIMPL_KEYWORDS and isinstance(kw.value, ast.Constant)
            for kw in dec.keywords
        )
    )


def _in_annotation(node: ast.AST, parents: dict) -> bool:
    child, parent = node, parents.get(id(node))
    while parent is not None:
        if isinstance(parent, ast.arg):
            return parent.annotation is child
        if isinstance(parent, _FUNCS):
            return parent.returns is child
        if isinstance(parent, ast.AnnAssign):
            return parent.annotation is child
        if isinstance(parent, ast.stmt):
            return False
        child, parent = parent, parents.get(id(parent))
    return False


def _unsafe_internals(nodes: list[ast.AST], parents: dict) -> bool:
    """G4: pytest internals and the pytest module itself, outside the helper allowlist."""
    internal: set[str] = set()
    modules: set[str] = set()
    for node in nodes:
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.partition(".")[0]
                if root in _INTERNAL:
                    return True
                if root == "pytest":
                    modules.add(alias.asname or "pytest")
        elif isinstance(node, ast.ImportFrom) and not node.level:
            module = node.module or ""
            root = module.partition(".")[0]
            for alias in node.names:
                if root in _INTERNAL or (
                    root == "pytest" and (module != "pytest" or alias.name not in HELPERS)
                ):
                    if alias.name == "*":
                        return True
                    internal.add(alias.asname or alias.name)
    for node in nodes:
        if not isinstance(node, ast.Name) or _in_annotation(node, parents):
            continue
        if node.id in internal:
            return True
        if node.id in modules and not _helper_attribute(node, parents):
            return True
    return False


def _helper_attribute(node: ast.Name, parents: dict) -> bool:
    attr = parents.get(id(node))
    return (
        isinstance(node.ctx, ast.Load)
        and isinstance(attr, ast.Attribute)
        and attr.value is node
        and isinstance(attr.ctx, ast.Load)
        and attr.attr in HELPERS
    )
