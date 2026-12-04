"""Path writers in a tree's Python sources, read from AST nodes only (#2045, D2).

A ``sys.path`` / ``site.addsitedir`` writer names one root when its argument is a path this
module can evaluate: literals, ``+``, ``os.path.join`` / ``os.sep.join``, ``Path(...)`` and ``/``,
``__file__`` with ``dirname`` / ``.parent``, and ``str`` / ``abspath`` / ``resolve`` around them.
Anything else widens (no full evaluation is tried), as do ``sys`` or ``sys.path`` used as a value
or a store target, and a root outside the repository. Inserts keep their run order.
``PYTHONPATH`` / ``PYTEST_ADDOPTS`` written to a process environment are read the same way
(the shared ``module_env_writes``): an unseen key, ``os.environ`` taken as a value, a child run
with ``cwd=`` / ``os.chdir`` after such a write, and a ``path`` list from another module (relative
and star imports too) widen. Reads such as ``os.environ.get("PYTHONPATH", default)``, plain dicts
and calls that only name a key are data."""

from __future__ import annotations

import ast
import posixpath
from typing import Protocol

from cairnwork.candidate_call_shapes import import_aliases, module_env_writes, qualname
from cairnwork.candidate_shadow import _read_source_blobs, _source_batches

_FILE = "/@"  # stands for the repository root while a ``__file__`` path is evaluated
_APPEND = frozenset({"append", "extend", "__iadd__"})
_WRITERS = frozenset({"insert", "__setitem__", *_APPEND})
_READ_FUNCS = frozenset({"len", "list", "tuple", "set", "sorted", "print", "repr", "str", "any"})
_READS = (ast.Compare, ast.For, ast.comprehension, ast.If, ast.While, ast.BoolOp, ast.UnaryOp)
_READS2 = (ast.Expr, ast.FormattedValue, ast.Starred, ast.Subscript)
_ASSIGNS = (ast.Assign, ast.AugAssign, ast.AnnAssign)
_JOIN = frozenset({"os.path.join", "posixpath.join", "Path", "pathlib.Path", "pathlib.PurePath"})
_SAME = frozenset({"str", "os.fspath", "os.path.abspath", "os.path.realpath", "os.path.normpath"})
_SEPS = {"os.sep.join": "/", "os.pathsep.join": ":"}
_STDLIB_STARS = frozenset({"os", "sys", "site", "subprocess", "pathlib", "posixpath"})
_PARSE = (SyntaxError, MemoryError, RecursionError, ValueError, UnicodeError)


class Sink(Protocol):
    def widen(self, why: str) -> None: ...

    def root(self, lane: int, path: str) -> None: ...

    def env(self, key: str, value: str) -> None: ...


def scan_sources(repo, sources: dict[str, list[str]], sink: Sink) -> None:
    """Scans each source blob (keyed by oid) once for every path that holds it."""
    for batch in _source_batches(repo, list(sources)):
        for oid, raw in _read_source_blobs(repo, batch).items():
            for path in sources[oid]:
                _Source(sink, path).scan(raw)


class _Source:
    def __init__(self, acc: Sink, path: str) -> None:
        self.acc, self.path, self.here = acc, path, path.rpartition("/")[0]
        self.aliases: dict[str, str] = {}
        self.front: list[list[str]] = []  # sys.path entries put in front, in their run order

    def scan(self, raw: bytes) -> None:
        try:
            self._scan(ast.parse(raw))
        except _PARSE:
            self.acc.widen(f"source {self.path} cannot be parsed or is too deep")
        except Exception:  # noqa: BLE001 - any read failure (an argfile, a link) widens
            self.acc.widen(f"source {self.path} cannot be read")

    def _scan(self, tree: ast.Module) -> None:
        self.aliases = import_aliases(tree)
        if any(
            v.startswith("?") and v[1:].split(".")[0] in ("sys", "site")
            for v in self.aliases.values()
        ):
            self.acc.widen(f"sys or site is rebound in {self.path}")
        self._imports(tree)
        pairs = module_env_writes(tree, self.aliases)
        for key, value in pairs:
            self._env(key, value)
        env_set = any(k in (None, "PYTHONPATH", "PYTEST_ADDOPTS") for k, _ in pairs)
        parents = {id(c): n for n in ast.walk(tree) for c in ast.iter_child_nodes(n)}
        nodes = [n for n in ast.walk(tree) if isinstance(n, ast.stmt | ast.expr)]
        for node in sorted(nodes, key=lambda n: (n.lineno, n.col_offset)):
            if isinstance(node, ast.Call):
                self._call(node)
                if env_set and self._moves(node):
                    self.acc.widen(
                        f"a child runs in another directory after an env write in {self.path}"
                    )
            elif isinstance(node, _ASSIGNS):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                for t in targets:
                    t = t.value if isinstance(t, ast.Subscript) else t
                    if self._is_path(t):
                        self._items(node.value, 2 if isinstance(node, ast.AugAssign) else 0)
                    elif self._foreign(t):
                        self.acc.widen(f"a path list from another module is set in {self.path}")
            if self._is_path(node) and self._taken(node, parents):
                self.acc.widen(f"sys.path is taken as a value in {self.path}")
            elif isinstance(node, ast.Name) and self._is_sys(node, parents.get(id(node))):
                self.acc.widen(f"sys is taken as a value in {self.path}")
            elif qualname(node, self.aliases) == "site.addsitedir" and not (
                isinstance(up := parents.get(id(node)), ast.Call) and up.func is node
            ):
                self.acc.widen(f"site.addsitedir is taken as a value in {self.path}")
        for entry in self.front:
            for root in entry:
                self.acc.root(0, root)

    def _is_path(self, node: ast.AST) -> bool:
        return (
            isinstance(node, ast.Name | ast.Attribute)
            and qualname(node, self.aliases) == "sys.path"
        )

    def _foreign(self, node: ast.AST) -> bool:
        """A ``path`` reached through a name imported from another module (``from m import s``)."""
        name, root = qualname(node, self.aliases) or "", node
        while isinstance(root, ast.Attribute):
            root = root.value
        rid = getattr(root, "id", "")
        if isinstance(node, ast.Name) and (rid in self.paths or (self.star and rid == "path")):
            return True
        if isinstance(node, ast.Attribute) and node.attr == "path":
            if rid in self.mods or (self.star and rid not in self.aliases):
                return True
        return (
            name.endswith(".path")
            and name != "sys.path"
            and getattr(root, "id", "") in self.aliases
        )

    def _imports(self, tree: ast.Module) -> None:
        """Names bound by relative imports (``paths``: a ``path`` itself, ``mods``: anything else)
        and whether a star import from a non-stdlib-guarded module may bind more."""
        self.paths: set[str] = set()
        self.mods: set[str] = set()
        self.star = False
        for n in ast.walk(tree):
            if not isinstance(n, ast.ImportFrom):
                continue
            for a in n.names:
                if a.name == "*":
                    top = (n.module or "").split(".")[0]
                    self.star |= bool(n.level) or top not in _STDLIB_STARS
                elif n.level:
                    (self.paths if a.name == "path" else self.mods).add(a.asname or a.name)

    def _moves(self, node: ast.Call) -> bool:
        """A call that runs a child (or this process) in another working directory."""
        name = qualname(node.func, self.aliases) or ""
        if name in ("os.chdir", "os.fchdir") or name.endswith(".chdir"):
            return True
        popen = name == "subprocess.Popen" and len(node.args) > 9
        return popen or any(k.arg in ("cwd", None) for k in node.keywords)

    def _is_sys(self, node: ast.Name, parent: ast.AST | None) -> bool:
        """``sys`` itself passed on or bound; ``setattr(sys, "argv", ...)``-like calls are reads."""
        if self.aliases.get(node.id, node.id) != "sys" or isinstance(parent, ast.Attribute):
            return False
        if isinstance(parent, ast.Call) and parent.args[:1] == [node] and parent.args[1:]:
            name = parent.args[1]
            return not (isinstance(name, ast.Constant) and name.value not in ("path", None))
        return True

    def _call(self, node: ast.Call) -> None:
        func, args = node.func, node.args
        if qualname(func, self.aliases) == "site.addsitedir":
            for arg in args:
                self._place(arg, 2, None)
        if isinstance(func, ast.Attribute) and func.attr in _WRITERS and self._foreign(func.value):
            self.acc.widen(f"a path list from another module is written in {self.path}")
        if not (isinstance(func, ast.Attribute) and self._is_path(func.value)):
            return
        if func.attr == "insert" and len(args) == 2:
            at = args[0].value if isinstance(args[0], ast.Constant) else None
            if isinstance(at, int) and not isinstance(at, bool) and at >= 0:
                self._place(args[1], 0, at)
            else:
                self.acc.widen(f"sys.path.insert at an unknown index in {self.path}")
        elif func.attr == "append" and len(args) == 1:
            self._place(args[0], 2, None)
        elif func.attr in _APPEND and len(args) == 1:
            self._items(args[0], 2)
        elif func.attr in _WRITERS:
            self.acc.widen(f"sys.path.{func.attr} cannot be read in {self.path}")

    def _items(self, value: ast.AST | None, lane: int) -> None:
        if not isinstance(value, ast.List | ast.Tuple):
            self.acc.widen(f"sys.path gets a value that cannot be read in {self.path}")
            return
        for i, item in enumerate(value.elts):
            self._place(item, lane, i if lane == 0 else None)

    def _env(self, key: str | None, value: ast.AST | None) -> None:
        if key is not None and key not in ("PYTHONPATH", "PYTEST_ADDOPTS"):
            return
        text = None if value is None else self._value(value)
        if key is None or text is None:
            self.acc.widen(f"an environment write cannot be read in {self.path}")
        elif key == "PYTEST_ADDOPTS":
            self.acc.env(key, text)
        else:
            for part in text.replace(";", ":").split(":"):
                for root in self._roots(part):
                    self.acc.root(1, root)

    def _place(self, node: ast.AST, lane: int, at: int | None) -> None:
        text = self._value(node)
        if text is None:
            self.acc.widen(f"a path argument cannot be read in {self.path}")
        elif at is not None:
            self.front.insert(at, self._roots(text))
        else:
            for root in self._roots(text):
                self.acc.root(lane, root)

    def _roots(self, text: str) -> list[str]:
        """Repository roots one ``sys.path`` entry may stand for; leaving the repository widens."""
        path = posixpath.normpath(text)
        if path == _FILE or path.startswith(_FILE + "/"):
            found = [path[len(_FILE) + 1 :]]
        elif path.startswith("/"):
            found = [None]
        else:  # relative to the working directory: the repository root or the file's own
            found = [path, posixpath.normpath(posixpath.join(self.here, path))]
        if any(r is None or r == ".." or r.startswith(("../", "/")) for r in found):
            self.acc.widen(f"path {text!r} leaves the repository in {self.path}")
            return []
        return ["" if r == "." else r for r in found if r is not None]

    def _value(self, node: ast.AST) -> str | None:
        """The path ``node`` evaluates to (``__file__`` under ``_FILE``), or None."""
        if isinstance(node, ast.Constant):
            return node.value if isinstance(node.value, str) else None
        if isinstance(node, ast.Name):
            return posixpath.join(_FILE, self.path) if node.id == "__file__" else None
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add | ast.Div):
            left, right = self._value(node.left), self._value(node.right)
            if left is None or right is None:
                return None
            return left + right if isinstance(node.op, ast.Add) else posixpath.join(left, right)
        if isinstance(node, ast.Attribute) and node.attr == "parent":
            inner = self._value(node.value)
            return None if inner is None else posixpath.dirname(posixpath.normpath(inner))
        if not isinstance(node, ast.Call) or node.keywords:
            return None
        func = node.func
        if isinstance(func, ast.Attribute) and func.attr in ("resolve", "absolute"):
            return None if node.args else self._value(func.value)
        name = qualname(func, self.aliases) or ""
        if name in _SEPS and len(node.args) == 1 and isinstance(node.args[0], ast.List | ast.Tuple):
            items = [self._value(e) for e in node.args[0].elts]
            return None if None in items else _SEPS[name].join(i for i in items if i is not None)
        args = [self._value(a) for a in node.args]
        if not args or None in args:
            return None
        texts = [a for a in args if a is not None]
        if name in _JOIN:
            return posixpath.join(*texts)
        if name in _SAME and len(texts) == 1:
            return texts[0]
        if name == "os.path.dirname" and len(texts) == 1:
            return posixpath.dirname(posixpath.normpath(texts[0]))
        return None

    def _taken(self, node: ast.AST, parents: dict[int, ast.AST]) -> bool:
        parent = parents.get(id(node))
        if isinstance(node, ast.Name | ast.Attribute) and isinstance(node.ctx, ast.Store):
            return not isinstance(parent, _ASSIGNS)
        if isinstance(parent, ast.Attribute):
            call = parents.get(id(parent))
            return parent.attr in _WRITERS and not (
                isinstance(call, ast.Call) and call.func is parent
            )
        if isinstance(parent, _ASSIGNS):
            return parent.value is node
        if isinstance(parent, ast.Call):
            return getattr(parent.func, "id", None) not in _READ_FUNCS
        return not isinstance(parent, (*_READS, *_READS2))
