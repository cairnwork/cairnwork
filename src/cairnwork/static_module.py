"""Default-deny test of a Python file's import-time behaviour (#1834).

``is_static`` is True only when every module-level statement (class bodies count as module level)
is of a recognised safe kind: imports, defs and classes whose decorators, defaults, annotations and
bases are plain, assignments of plain values, a docstring or ``pass``. Anything else (a call, an
``if``, a ``try``, a ``with``, a loop, a star import, a dunder name, a non-ASCII byte, a syntax
error) is dynamic. A plain expression holds constants, names, attributes, containers, operators
and ``pytest.mark.*``/``pytest.fixture``/``pytest.param`` calls, so no import-time code can build a
name or reach the import system by reflection. The files the base itself holds that an import
names are judged the same way (``static_closure``); a name the base does not hold is a stdlib or
third-party module and runs the same code on main.
"""

import ast
from collections.abc import Callable
from pathlib import PurePosixPath

MAX_DEPTH = 4
MAX_FILES = 64
_PYTEST_CALLS = frozenset({"mark", "fixture", "param"})


def _plain(node) -> bool:
    if node is None or isinstance(node, ast.Constant):
        return True
    if isinstance(node, ast.Name):
        return not node.id.startswith("__")
    if isinstance(node, ast.Attribute):
        return not node.attr.startswith("__") and _plain(node.value)
    if isinstance(node, ast.Subscript):
        return _plain(node.value) and _plain(node.slice)
    if isinstance(node, ast.Slice):
        return all(_plain(p) for p in (node.lower, node.upper, node.step))
    if isinstance(node, ast.Tuple | ast.List | ast.Set):
        return all(_plain(e) for e in node.elts)
    if isinstance(node, ast.Dict):
        return all(k is not None and _plain(k) for k in node.keys) and all(
            _plain(v) for v in node.values
        )
    if isinstance(node, ast.UnaryOp):
        return _plain(node.operand)
    if isinstance(node, ast.BinOp):
        return _plain(node.left) and _plain(node.right)
    if isinstance(node, ast.BoolOp):
        return all(_plain(v) for v in node.values)
    if isinstance(node, ast.Compare):
        return _plain(node.left) and all(_plain(c) for c in node.comparators)
    if isinstance(node, ast.Call):
        return _pytest_call(node)
    return False


def _pytest_call(node: ast.Call) -> bool:
    func = node.func
    chain = []
    while isinstance(func, ast.Attribute):
        if func.attr.startswith("__"):
            return False
        chain.append(func.attr)
        func = func.value
    if not (isinstance(func, ast.Name) and func.id == "pytest" and chain):
        return False
    if chain[-1] not in _PYTEST_CALLS:
        return False
    return all(_plain(a) for a in node.args) and all(_plain(k.value) for k in node.keywords)


def _args_plain(args: ast.arguments) -> bool:
    every = [*args.posonlyargs, *args.args, *args.kwonlyargs, args.vararg, args.kwarg]
    notes = (a.annotation for a in every if a is not None)
    return all(_plain(d) for d in (*args.defaults, *args.kw_defaults, *notes))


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
    if isinstance(stmt, ast.FunctionDef | ast.AsyncFunctionDef):
        notes = stmt.returns
        return (
            all(_plain(d) for d in stmt.decorator_list) and _args_plain(stmt.args) and _plain(notes)
        )
    if isinstance(stmt, ast.ClassDef):
        head = (*stmt.decorator_list, *stmt.bases, *(k.value for k in stmt.keywords))
        return all(_plain(h) for h in head) and _body_ok(stmt.body, imports)
    if isinstance(stmt, ast.Assign):
        return all(_plain_target(t) for t in stmt.targets) and _plain(stmt.value)
    if isinstance(stmt, ast.AnnAssign):
        return _plain_target(stmt.target) and _plain(stmt.annotation) and _plain(stmt.value)
    if isinstance(stmt, ast.AugAssign):
        return _plain_target(stmt.target) and _plain(stmt.value)
    if isinstance(stmt, ast.Expr):
        return isinstance(stmt.value, ast.Constant)
    return isinstance(stmt, ast.Pass)


def _parse(source: bytes):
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
            found += [p for p in ("/".join(stem) + ".py", "/".join((*stem, "__init__.py")))]
        return [p for p in found if p in known]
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
            todo.extend((t, depth + 1) for t in _targets(known, path, level, module, names))
    return True
