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
from cairnwork.candidate_shadow import _read_source_blobs, _source_batches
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


def explicit_roots(repo: Path, candidate: str, tree: dict[str, str]) -> Roots:
    roots = Roots()
    dirs = _pythonpath_dirs(repo, candidate, tree)
    if dirs is None:
        roots.wide = True
    else:
        roots.explicit |= dirs
    if any(p.endswith(".pth") or p.rsplit("/", 1)[-1] in _STARTUP for p in tree):
        roots.wide = True
    _source_writers(repo, tree, roots)
    _env_writers(repo, candidate, tree, roots)
    roots.explicit = {_fold(r) for r in roots.explicit}
    return roots


def _source_writers(repo: Path, tree: dict[str, str], roots: Roots) -> None:
    by_oid: dict[str, list[str]] = {}
    for path, oid in tree.items():
        if path.casefold().endswith(".py"):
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
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            owner = ast.unparse(node.func.value)
            if node.func.attr in _WRITE_ATTRS and (owner.endswith("path") or owner == "site"):
                exprs.extend(node.args)
        elif (
            isinstance(node, ast.Assign | ast.AugAssign)
            and "path" in ast.unparse(node).split("=")[0]
        ):
            exprs.append(node.value)
    if not exprs and not path.endswith("noxfile.py"):  # nox: PYTHONPATH is read by _env_writers
        roots.wide = True
    here = path.rpartition("/")[0]
    for expr in exprs:
        _expr_roots(expr, here, roots)


def _expr_roots(expr: ast.AST, here: str, roots: Roots) -> None:
    if isinstance(expr, ast.Constant) and not isinstance(expr.value, str):
        return  # the index of an insert
    nodes = list(ast.walk(expr))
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
        if leaf not in ("tox.ini", "setup.cfg", "pyproject.toml", "noxfile.py"):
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
