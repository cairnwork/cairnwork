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
import re
from collections.abc import Callable
from pathlib import PurePosixPath

MAX_DEPTH = 4
MAX_FILES = 64
_PYTEST_CALLS = frozenset({"mark", "fixture", "param"})
_COOKIE = re.compile(rb"^[ \t\f]*#.*?coding[:=]")  # PEP 263: the source may be decoded otherwise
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
    if any(_COOKIE.match(line) for line in source.split(b"\n", 2)[:2]):
        return None
    try:
        text = source.decode("ascii")  # a look-alike character is never plain
        return ast.parse(text)
    except (UnicodeDecodeError, SyntaxError, ValueError, RecursionError, MemoryError):
        return None


def is_static(source: bytes) -> tuple[bool, list]:
    """(static, imports): ``imports`` holds (level, module, names) for each import statement."""
    tree = _parse(source)
    imports: list = []
    if tree is None or not _body_ok(tree.body, imports):
        return False, []
    return True, imports


def _targets(known: frozenset, here: str, level: int, module: str, names: tuple) -> list:
    """The base files an import may load (its package ``__init__`` files included)."""
    parts = [p for p in module.split(".") if p]
    if level:
        base = list(PurePosixPath(here).parent.parts)
        base = base[: len(base) - (level - 1)] if level > 1 else base
        found = []
        stems = [[*base, *parts]] + [[*base, *parts, n] for n in names]
        for stem in stems:
            found += ["/".join(stem) + ".py", "/".join((*stem, "__init__.py"))]
        for i in range(1, len([*base, *parts]) + 1):  # every package initializer up the chain
            found.append("/".join([*base, *parts][:i] + ["__init__.py"]))
        found += ["/".join([*base[:i], "__init__.py"]) for i in range(1, len(base) + 1)]
        return [p for p in dict.fromkeys(found) if p in known]
    out = []
    wanted = [parts] + [[*parts, n] for n in names]
    for stem in wanted:
        tail = "/".join(stem)
        for path in known:
            if path in (f"{tail}.py", f"{tail}/__init__.py") or path.endswith(
                (f"/{tail}.py", f"/{tail}/__init__.py")
            ):
                out.append(path)
    for i in range(1, len(parts)):  # the parent packages run too
        tail = "/".join(parts[:i])
        out += [
            p for p in known if p == f"{tail}/__init__.py" or p.endswith(f"/{tail}/__init__.py")
        ]
    return out


def _opaque(known: frozenset, here: str, level: int, module: str, names: tuple) -> bool:
    """True when an import names a base entry the ``.py`` resolver cannot read: a symlink (file or
    directory, which has no ``.py`` suffix) or a compiled module."""
    parts = [p for p in module.split(".") if p]
    root = ""
    if level:
        up = list(PurePosixPath(here).parent.parts)
        up = up[: len(up) - (level - 1)] if level > 1 else up
        root = "/".join(up)
    tails = [parts[: i + 1] for i in range(len(parts))] + [[*parts, n] for n in names]
    for tail in tails:
        stem = "/".join(([root] if root else []) + tail)
        for path in known:
            hit = path == stem or (not level and path.endswith("/" + stem))
            if hit:
                return True
            base = path.rsplit("/", 1)[-1]
            want = stem.rsplit("/", 1)[-1] + "."
            same_dir = (
                path.rsplit("/", 1)[0] == stem.rsplit("/", 1)[0] if "/" in stem else "/" not in path
            )
            if base.startswith(want) and base.endswith(_OPAQUE_EXT) and (same_dir or not level):
                return True
    return False


def static_closure(start: str, known: frozenset, read: Callable[[str], bytes]) -> bool:
    """True when ``start`` and every base file its imports reach (depth and count capped) are
    static. A read fault, a cap or any dynamic file is False (fail closed)."""
    seen: set[str] = set()
    todo = [(start, 0)]
    while todo:
        path, depth = todo.pop()
        if path in seen:
            continue
        if depth > MAX_DEPTH or len(seen) >= MAX_FILES:
            return False
        seen.add(path)
        try:
            ok, imports = is_static(read(path))
        except Exception:  # noqa: BLE001 - unreadable is never static
            return False
        if not ok:
            return False
        for level, module, names in imports:
            if _opaque(known, path, level, module, names):
                return False
            todo.extend((t, depth + 1) for t in _targets(known, path, level, module, names))
    return True
