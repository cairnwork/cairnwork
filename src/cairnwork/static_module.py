"""Default-deny test of a Python file's import-time behaviour (#1834).

``is_static`` is True only when every module-level statement (class bodies count as module level)
is of a recognised safe kind: imports, defs and classes (decorators only ``pytest.*``, bases only
``object``, defaults constants, annotations a name or constant), assignments of plain values, a
docstring or ``pass``. Anything else (a call, an ``if``, a ``try``, a ``with``, a loop, a star
import, an augmented assignment, a dunder name, a non-ASCII byte, a syntax error) is dynamic. A
plain value is a constant, a name read, a list, tuple or dict of those (operators, attributes,
subscripts and set or dict keys only over constants) or an exact ``pytest.mark.<x>``,
``pytest.fixture`` or ``pytest.param`` call, so no user-defined method, descriptor, hash or
operator runs at import time. The files the base itself holds that an import
names are judged the same way (``static_closure``); a name the base does not hold is a stdlib or
third-party module and runs the same code on main.
"""

import ast
from collections.abc import Callable, Mapping
from pathlib import PurePosixPath

MAX_DEPTH = 4
MAX_FILES = 64
_OPAQUE_EXT = (".pyc", ".pyo", ".so", ".pyd", ".dll", ".dylib")


def _const(node) -> bool:
    """A literal built only from constants: no name is looked up, so no user code can run."""
    if isinstance(node, ast.Constant):
        return True
    if isinstance(node, ast.Tuple | ast.List | ast.Set):
        return all(_const(e) for e in node.elts)
    if isinstance(node, ast.Dict):
        return all(k is not None and _const(k) for k in node.keys) and all(
            _const(v) for v in node.values
        )
    if isinstance(node, ast.UnaryOp):
        return _const(node.operand)
    if isinstance(node, ast.BinOp):
        return _const(node.left) and _const(node.right)
    if isinstance(node, ast.BoolOp):
        return all(_const(v) for v in node.values)
    if isinstance(node, ast.Compare):
        return _const(node.left) and all(_const(c) for c in node.comparators)
    return False


def _plain(node) -> bool:
    """A value with no attribute, subscript or operator over a name (a name alone is only read)."""
    if node is None or _const(node):
        return True
    if isinstance(node, ast.Name):
        return not node.id.startswith("__")
    if isinstance(node, ast.Tuple | ast.List):
        return all(_plain(e) for e in node.elts)
    if isinstance(node, ast.Dict):
        return all(k is not None and _const(k) for k in node.keys) and all(
            _plain(v) for v in node.values
        )
    return _pytest(node)


def _pytest_attr(node) -> bool:
    """Exactly ``pytest.fixture``, ``pytest.param`` or ``pytest.mark.<name>``."""
    if not isinstance(node, ast.Attribute) or node.attr.startswith("__"):
        return False
    if isinstance(node.value, ast.Name):
        return node.value.id == "pytest" and node.attr in ("fixture", "param")
    inner = node.value
    return (
        isinstance(inner, ast.Attribute)
        and inner.attr == "mark"
        and isinstance(inner.value, ast.Name)
        and inner.value.id == "pytest"
    )


def _pytest(node) -> bool:
    """``pytest.mark.x``, ``pytest.fixture`` or a call of one with plain arguments."""
    if isinstance(node, ast.Call):
        return (
            _pytest_attr(node.func)
            and all(_plain(a) for a in node.args)
            and all(k.arg is not None and _plain(k.value) for k in node.keywords)
        )
    return _pytest_attr(node)


def _note(node) -> bool:
    return node is None or isinstance(node, ast.Constant) or _name(node)


def _name(node) -> bool:
    return isinstance(node, ast.Name) and not node.id.startswith("__")


def _args_plain(args: ast.arguments) -> bool:
    every = [*args.posonlyargs, *args.args, *args.kwonlyargs, args.vararg, args.kwarg]
    notes = (a.annotation for a in every if a is not None)
    return all(_const(d) for d in (*args.defaults, *(k for k in args.kw_defaults if k))) and all(
        _note(n) for n in notes
    )


def _plain_target(node) -> bool:
    return isinstance(node, ast.Name) and not node.id.startswith("__")


def _body_ok(body, imports: list) -> bool:
    return all(_stmt_ok(s, imports) for s in body)


def _stmt_ok(stmt, imports: list) -> bool:
    if isinstance(stmt, ast.Import):
        imports.extend((0, a.name, ()) for a in stmt.names)
        return True
    if isinstance(stmt, ast.ImportFrom):
        names = tuple(a.name for a in stmt.names)
        if "*" in names:
            return False
        imports.append((stmt.level, stmt.module or "", names))
        return True
    if isinstance(stmt, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef) and (
        stmt.name.startswith("__")  # a module-level __getattr__ or __dir__ runs on import use
    ):
        return False
    if isinstance(stmt, ast.FunctionDef | ast.AsyncFunctionDef):
        return (
            all(_pytest(d) for d in stmt.decorator_list)
            and _args_plain(stmt.args)
            and _note(stmt.returns)
        )
    if isinstance(stmt, ast.ClassDef):
        bases = all(isinstance(b, ast.Name) and b.id == "object" for b in stmt.bases)
        return (
            bases
            and not stmt.keywords
            and all(_pytest(d) for d in stmt.decorator_list)
            and _body_ok(stmt.body, imports)
        )
    if isinstance(stmt, ast.Assign):
        return all(_plain_target(t) for t in stmt.targets) and _plain(stmt.value)
    if isinstance(stmt, ast.AnnAssign):
        return _plain_target(stmt.target) and _note(stmt.annotation) and _plain(stmt.value)
    if isinstance(stmt, ast.Expr):
        return isinstance(stmt.value, ast.Constant)
    return isinstance(stmt, ast.Pass)


def _parse(source: bytes):
    """The tree the interpreter builds from these bytes, only when it equals the tree of the plain
    ASCII text: a coding declaration, a BOM or a non-ASCII byte that changes what is imported
    changes the tree (``ast.parse`` of bytes applies the interpreter's own encoding rules)."""
    try:
        if not source.isascii():
            return None
        tree = ast.parse(source)
        same = ast.dump(tree) == ast.dump(ast.parse(source.decode("ascii")))
        return tree if same else None
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return None


def _bound(node) -> list[str]:
    """The names an AST node binds (the exhaustive list of binding node types, checked by a test
    that walks every ``ast`` class with a name-like field)."""
    if isinstance(node, ast.Import):
        return [a.asname or a.name.split(".")[0] for a in node.names]
    if isinstance(node, ast.ImportFrom):
        return [a.asname or a.name for a in node.names]
    if isinstance(node, ast.Name):
        return [] if isinstance(node.ctx, ast.Load) else [node.id]
    if isinstance(node, ast.arg):
        return [node.arg]
    if isinstance(node, ast.Global | ast.Nonlocal):
        return list(node.names)
    if isinstance(node, ast.MatchMapping):
        return [node.rest] if node.rest else []
    named = (
        ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.ExceptHandler,
        ast.MatchAs, ast.MatchStar, *(getattr(ast, n) for n in _TYPE_PARAMS if hasattr(ast, n)),
    )  # fmt: skip
    if isinstance(node, named):
        return [node.name] if isinstance(node.name, str) else []
    return []


_TYPE_PARAMS = ("TypeVar", "ParamSpec", "TypeVarTuple")


def _binds_pytest(tree) -> bool:
    """The rule trusts ``pytest.*`` by its name, so the name may be bound exactly once, by a
    top-level, unaliased ``import pytest``. Any other node that binds it, at any depth, is a
    refusal."""
    allowed = None
    for stmt in tree.body:
        if isinstance(stmt, ast.Import) and any(
            a.name == "pytest" and a.asname is None for a in stmt.names
        ):
            allowed = stmt
            break
    spent = False
    for node in ast.walk(tree):
        if "pytest" not in _bound(node):
            continue
        if node is allowed and not spent and _bound(node).count("pytest") == 1:
            spent = True  # the one permitted binding (a second one is a refusal)
            continue
        return True
    return False


def is_static(source: bytes) -> tuple[bool, list]:
    """(static, imports): ``imports`` holds (level, module, names) for each import statement."""
    tree = _parse(source)
    imports: list = []
    if tree is None or _binds_pytest(tree) or not _body_ok(tree.body, imports):
        return False, []
    return True, imports


_REGULAR = ("100644", "100755")


def _named(known: Mapping[str, str], root: str | None, tail: str):
    """Every base entry that a module named ``tail`` could be loaded from (anchored at ``root``
    for a relative import, in any directory for an absolute one): the name itself, anything below
    it, or a file with its stem and another suffix (``.pyc``, ``.so``, in ``__pycache__`` too)."""
    stem = tail.rsplit("/", 1)[-1]
    for path, mode in known.items():
        base = path.rsplit("/", 1)[-1]
        if root is None:
            under = path == tail or path.startswith(tail + "/") or ("/" + tail + "/") in "/" + path
            under = under or ("/" + path).endswith("/" + tail)
            sibling = ("/" + path).endswith("/" + tail + base[len(stem) :]) and base.startswith(
                stem + "."
            )
        else:
            full = f"{root}/{tail}" if root else tail
            under = path == full or path.startswith(full + "/")
            sibling = path.rsplit("/", 1)[0] == full.rsplit("/", 1)[0] if "/" in full else True
            sibling = sibling and base.startswith(stem + ".")
        if under or sibling or (base.startswith(stem + ".") and path.endswith(_OPAQUE_EXT)):
            yield path, mode


def _follow(known: Mapping[str, str], here: str, level: int, module: str, names: tuple):
    """The regular base ``.py`` files an import loads, or None when it names anything else the
    resolver cannot read as a plain source file (symlink, compiled module, sourceless package)."""
    parts = [p for p in module.split(".") if p]
    root = None
    if level:
        up = list(PurePosixPath(here).parent.parts)
        up = up[: len(up) - (level - 1)] if level > 1 else up
        root = "/".join(up)
    tails = [parts[: i + 1] for i in range(len(parts))] + [[*parts, n] for n in names]
    if level:
        tails.append([])
    out: list[str] = []
    for tail in tails:
        name = "/".join(tail)
        if not name:
            continue
        for path, mode in _named(known, root, name):
            full = f"{root}/{name}" if root else name
            bare = path.rsplit("/", 1)[-1]
            exact = {f"{name}.py", f"{name}/__init__.py", f"{full}.py", f"{full}/__init__.py"}
            loads = path in exact or (root is None and path.endswith(tuple("/" + e for e in exact)))
            if loads and mode in _REGULAR:
                out.append(path)
            elif (
                loads or path == full or bare.startswith("__init__.") or path.endswith(_OPAQUE_EXT)
            ):
                return None  # a symlink, a submodule, or a file the import could load unseen
            elif mode not in _REGULAR and bare.startswith(name.rsplit("/", 1)[-1] + "."):
                return None
    return list(dict.fromkeys(out))


def _init_chain(known: Mapping[str, str], here: str) -> list[str] | None:
    """Every package ``__init__.py`` above ``here`` that exists (a non-regular one is a refusal)."""
    parts = PurePosixPath(here).parent.parts
    found = []
    for i in range(1, len(parts) + 1):
        path = "/".join((*parts[:i], "__init__.py"))
        if path in known:
            if known[path] not in _REGULAR:
                return None
            found.append(path)
    return found


def static_closure(start: str, known: Mapping[str, str], read: Callable[[str], bytes]) -> bool:
    """True when ``start`` and every base file its imports reach (depth and count capped) are
    static ordinary source files (``known`` maps each base path to its git mode). A read fault, a
    cap, a non-regular or unresolvable import target or any dynamic file is False (fail closed)."""
    seen: set[str] = set()
    todo = [(start, 0)]
    while todo:
        path, depth = todo.pop()
        if path in seen:
            continue
        if depth > MAX_DEPTH or len(seen) >= MAX_FILES or known.get(path) not in _REGULAR:
            return False
        seen.add(path)
        try:
            ok, imports = is_static(read(path))
        except Exception:  # noqa: BLE001 - unreadable is never static
            return False
        chain = _init_chain(known, path)
        if not ok or chain is None:
            return False
        todo.extend((c, depth + 1) for c in chain)
        for level, module, names in imports:
            hits = _follow(known, path, level, module, names)
            if hits is None:
                return False
            todo.extend((t, depth + 1) for t in hits)
    return True
