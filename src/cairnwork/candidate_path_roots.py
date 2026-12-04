"""Directories a candidate tree may put on the import path, and its declared dependencies (#2045).

Explicit roots: pytest ``pythonpath`` settings, ``PYTHONPATH`` set by tox / nox, and the literal
(or ``__file__``-relative) directories of ``sys.path`` writers in the tree. ``wide`` means any
directory may be a root: a ``.pth`` / startup file, a writer argument built at run time, an
unreadable config. Implicit roots are what pytest itself inserts for test and conftest files."""

from __future__ import annotations

import ast
import posixpath
import re
from dataclasses import dataclass, field
from pathlib import Path

from cairnwork.candidate_path_write import writes_import_path
from cairnwork.candidate_shadow import _is_test_file, _read_source_blobs, _source_batches
from cairnwork.candidate_stdlib_root import _STARTUP, _fold, _pythonpath_dirs
from cairnwork.git_read_cap import read_git_bytes
from cairnwork.gitcmd import GitCommandError

_WRITE_ATTRS = frozenset({"insert", "append", "extend", "addsitedir"})
_SAFE_NAMES = frozenset(
    {"os", "sys", "Path", "pathlib", "__file__", "__name__", "str", "posixpath"}
)
_ENV_LINE = re.compile(r"PYTHONPATH\W*[=:]\s*(.*)")
_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
_DEP_LEAVES = frozenset(
    {
        "pyproject.toml",
        "setup.cfg",
        "setup.py",
        "pipfile",
        "tox.ini",
        "uv.lock",
        "poetry.lock",
        "pipfile.lock",
    }
)


@dataclass
class Roots:
    explicit: set[str] = field(default_factory=set)
    wide: bool = False


def explicit_roots(
    repo: Path, candidate: str, tree: dict[str, str], active_only: bool = False
) -> Roots:
    roots = Roots()
    dirs = _pythonpath_dirs(repo, candidate, tree)
    if dirs is None:
        roots.wide = True
    else:
        roots.explicit |= dirs
    if any(p.endswith(".pth") or p.rsplit("/", 1)[-1] in _STARTUP for p in tree):
        roots.wide = True
    _source_writers(repo, tree, roots, active_only)
    _env_writers(repo, candidate, tree, roots)
    roots.explicit = {_fold(r) for r in roots.explicit}
    return roots


def _source_writers(
    repo: Path, tree: dict[str, str], roots: Roots, active_only: bool = False
) -> None:
    by_oid: dict[str, list[str]] = {}
    for path, oid in tree.items():
        if path.casefold().endswith(".py") and (not active_only or _is_test_file(path)):
            by_oid.setdefault(oid, []).append(path)
    for batch in _source_batches(repo, list(by_oid)):
        for oid, raw in _read_source_blobs(repo, batch).items():
            if writes_import_path(raw):
                for path in by_oid[oid]:
                    _writer_roots(raw, path, roots)


def _writer_roots(raw: bytes, path: str, roots: Roots) -> None:
    """Roots one writer file names. A writer whose argument is built from anything but literals,
    ``__file__`` and path helpers can name any directory."""
    try:
        tree = ast.parse(raw)
    except (SyntaxError, ValueError, UnicodeError, MemoryError, RecursionError):
        roots.wide = True
        return
    exprs: list[ast.AST] = []
    parents = {id(c): n for n in ast.walk(tree) for c in ast.iter_child_nodes(n)}
    sys_names, direct = {"sys"}, {"addsitedir"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            sys_names |= {a.asname for a in node.names if a.name == "sys" and a.asname}
        elif isinstance(node, ast.ImportFrom) and node.module in ("sys", "site"):
            for alias in node.names:
                if alias.name == "path" and alias.asname:
                    roots.wide = True  # ``path`` renamed: its writes are not recognised
                if alias.name == "addsitedir" and alias.asname:
                    direct.add(alias.asname)
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            owner = ast.unparse(node.func.value)
            if node.func.attr in _WRITE_ATTRS and (owner.endswith("path") or owner == "site"):
                exprs.extend(node.args)
        elif isinstance(node, ast.Call) and getattr(node.func, "id", None) in direct:
            exprs.extend(node.args)
        elif (
            isinstance(node, ast.Assign | ast.AugAssign)
            and "path" in ast.unparse(node).split("=")[0]
        ):
            exprs.append(node.value)
        elif _path_alias(node, parents, sys_names):
            roots.wide = True  # ``sys.path`` (or a method of it) taken as a value
    if not exprs and not path.endswith("noxfile.py"):  # nox: PYTHONPATH is read by _env_writers
        roots.wide = True
    here = path.rpartition("/")[0]
    for expr in exprs:
        _expr_roots(expr, here, roots)


_READS = (ast.Subscript, ast.Compare, ast.For, ast.If, ast.While, ast.BoolOp, ast.UnaryOp, ast.Expr)
_RUN_TIME = frozenset({"format", "format_map", "getcwd", "cwd", "home", "expanduser", "environ"})


def _path_alias(node: ast.AST, parents: dict[int, ast.AST], sys_names: set[str]) -> bool:
    """``sys.path`` used as a value (bound, passed on, returned) or one of its writing methods
    taken without being called: later writes through the name are not seen."""
    if not (
        isinstance(node, ast.Attribute)
        and node.attr == "path"
        and isinstance(node.value, ast.Name)
        and node.value.id in sys_names
    ):
        return False
    parent = parents.get(id(node))
    if isinstance(parent, ast.Attribute):
        if parent.attr not in _WRITE_ATTRS:
            return False
        call = parents.get(id(parent))
        return not (isinstance(call, ast.Call) and call.func is parent)
    if isinstance(parent, ast.Assign | ast.AugAssign):
        return parent.value is node
    return not isinstance(parent, _READS)


class _Fold(ast.NodeTransformer):
    """Joins ``'a' + 'b'`` into one string, as the interpreter does before the call."""

    def visit_BinOp(self, node: ast.BinOp) -> ast.AST:
        self.generic_visit(node)
        left, right = node.left, node.right
        if (
            isinstance(node.op, ast.Add)
            and isinstance(left, ast.Constant)
            and isinstance(right, ast.Constant)
            and isinstance(left.value, str)
            and isinstance(right.value, str)
        ):
            return ast.copy_location(ast.Constant(left.value + right.value), node)
        return node


def _built_at_run_time(nodes: list[ast.AST]) -> bool:
    """A path made by formatting, a working-directory call or a join of non-literals."""
    return any(
        isinstance(n, ast.JoinedStr)
        or (isinstance(n, ast.BinOp) and isinstance(n.op, ast.Mod | ast.Add))
        or (isinstance(n, ast.Attribute) and n.attr in _RUN_TIME)
        or (isinstance(n, ast.Name) and n.id in ("getcwd", "getenv"))
        for n in nodes
    )


def _expr_roots(expr: ast.AST, here: str, roots: Roots) -> None:
    if isinstance(expr, ast.Constant) and not isinstance(expr.value, str):
        return  # the index of an insert
    expr = _Fold().visit(expr)
    nodes = list(ast.walk(expr))
    if _built_at_run_time(nodes):
        roots.wide = True
    names = {n.id for n in nodes if isinstance(n, ast.Name)}
    environ = any(isinstance(n, ast.Attribute) and n.attr in ("environ", "getenv") for n in nodes)
    if (
        environ
        or (names - _SAFE_NAMES)
        or any(isinstance(n, ast.Call) and getattr(n.func, "id", "") == "getenv" for n in nodes)
    ):
        roots.wide = True
    literals = [n.value for n in nodes if isinstance(n, ast.Constant) and isinstance(n.value, str)]
    for lit in literals:
        _add_literal(lit, here, roots)
    if "__file__" in names or not literals:
        parts = here.split("/") if here else []
        roots.explicit |= {"/".join(parts[:i]) for i in range(len(parts) + 1)}


def _add_literal(lit: str, here: str, roots: Roots) -> None:
    if not lit or len(lit) > 300 or "\n" in lit:
        return
    plain = posixpath.normpath(lit.replace("\\", "/"))
    stripped = re.sub(r"^(\.\./)+", "", plain).lstrip("./")
    for cand in (plain, stripped, posixpath.normpath(posixpath.join(here, plain))):
        if cand != "." and not cand.startswith("/"):
            roots.explicit.add(cand.rstrip("/"))
    if plain == "." or plain.startswith("/"):
        roots.explicit.add(here if plain == "." else "")
        roots.wide = roots.wide or plain.startswith("/")


def _env_writers(repo: Path, candidate: str, tree: dict[str, str], roots: Roots) -> None:
    """``PYTHONPATH`` set by tox (tox.ini, setup.cfg, pyproject) or nox (noxfile.py)."""
    for path in sorted(tree):
        leaf = path.rsplit("/", 1)[-1]
        if leaf not in ("tox.ini", "tox.toml", "setup.cfg", "pyproject.toml", "noxfile.py"):
            continue
        try:
            text = read_git_bytes(repo, "cat-file", "blob", f"{candidate}:{path}").decode("utf-8")
        except (GitCommandError, OSError, UnicodeError, ValueError):
            roots.wide = True  # an unreadable config may write the path
            continue
        if re.search(r"PYTEST_ADDOPTS|PYTEST_PLUGINS", text):
            roots.wide = True  # the run's pytest options come from the environment
        if "PYTHONPATH" not in text:
            continue
        if leaf == "noxfile.py":
            roots.wide = True
            continue
        here = path.rpartition("/")[0]
        values = [m for line in text.splitlines() for m in _ENV_LINE.findall(line)]
        if not values:
            roots.wide = True
        for value in values:
            for part in re.split(r"[:;,\s\"']+", value):
                _tox_part(part, here, roots)


def _tox_part(part: str, here: str, roots: Roots) -> None:
    if not part:
        return
    if "$" in part or ("{" in part and "{toxinidir}" not in part):
        roots.wide = True
        return
    rel = part.replace("{toxinidir}", "").strip("/")
    roots.explicit.add(posixpath.normpath(posixpath.join(here, rel)) if rel else here)
    roots.explicit.add(rel)


def declared_dependencies(
    repo: Path, candidate: str, tree: dict[str, str]
) -> tuple[set[str], bool]:
    """Every word of the dependency files (loose on purpose), and True when one cannot be read."""
    words: set[str] = set()
    for path in sorted(tree):
        leaf = path.rsplit("/", 1)[-1].casefold()
        if leaf not in _DEP_LEAVES and not (
            leaf.startswith("requirements") and leaf.endswith(".txt")
        ):
            continue
        try:
            text = read_git_bytes(repo, "cat-file", "blob", f"{candidate}:{path}").decode(
                "utf-8", "replace"
            )
        except (GitCommandError, OSError, ValueError):
            return words, True  # unreadable: every name may be declared
        for token in _TOKEN.findall(text):
            norm = re.sub(r"[-.]", "_", token.casefold())
            words.add(norm)
            words.update(re.sub(r"[-.]", "_", t.casefold()) for t in re.split(r"[-.]", token))
    return words, False
