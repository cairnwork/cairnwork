"""Path writers in a tree's Python sources, read from AST nodes only (#2045, D2).

A ``sys.path`` / ``site.addsitedir`` writer names one root when its argument is a path this
module can evaluate: literals, ``+``, ``os.path.join`` / ``os.sep.join``, ``Path(...)`` and ``/``,
``__file__`` with ``dirname`` / ``.parent``, and ``str`` / ``abspath`` / ``resolve`` around them.
Anything else widens (no full evaluation is tried), as do ``sys`` or ``sys.path`` used as a value
or a store target, and a root outside the repository. Inserts keep their run order."""

from __future__ import annotations

import ast
import posixpath
from typing import Protocol

from cairnwork.candidate_call_shapes import _text, import_aliases, qualname
from cairnwork.candidate_shadow import _read_source_blobs, _source_batches

_FILE = "/@"  # stands for the repository root while a ``__file__`` path is evaluated
_APPEND = frozenset({"append", "extend", "__iadd__"})
_WRITERS = frozenset({"insert", "__setitem__", *_APPEND})
_READ_FUNCS = frozenset({"len", "list", "tuple", "set", "sorted", "print", "repr", "str", "any"})
_READS = (ast.Compare, ast.For, ast.comprehension, ast.If, ast.While, ast.BoolOp, ast.UnaryOp)
_READS2 = (ast.Expr, ast.FormattedValue, ast.Starred, ast.Subscript)
_ASSIGNS = (ast.Assign, ast.AugAssign, ast.AnnAssign)
_JOIN = frozenset({"os.path.join", "posixpath.join", "Path", "pathlib.Path", "pathlib.PurePath"})
_SAME = frozenset({"str", "os.fspath", "os.path.realpath"})
_LEXICAL = frozenset({"os.path.abspath", "os.path.normpath"})  # collapse ``..`` without links
_SEPS = {"os.sep.join": "/", "os.pathsep.join": ":"}
_PARSE = (SyntaxError, MemoryError, RecursionError, ValueError, UnicodeError)


class Sink(Protocol):
    def widen(self, why: str) -> None: ...

    def root(self, lane: int, path: str) -> None: ...


def scan_sources(repo, sources: dict[str, list[str]], sink: Sink) -> None:
    """Scans each source blob (keyed by oid) once for every path that holds it."""
    froms: set[str] = set()  # names imported from another module
    sysnames: set[str] = set()  # names a source binds to sys under another name
    for batch in _source_batches(repo, list(sources)):
        for oid, raw in _read_source_blobs(repo, batch).items():
            for path in sources[oid]:
                src = _Source(sink, path)
                src.scan(raw)
                froms |= src.froms
                sysnames |= src.sysnames
    if froms & sysnames:
        sink.widen("a module hands sys on under another name")


class _Source:
    def __init__(self, acc: Sink, path: str) -> None:
        self.acc, self.path, self.here = acc, path, path.rpartition("/")[0]
        self.aliases: dict[str, str] = {}
        self.front: list[list[str]] = []  # sys.path entries put in front, in their run order
        self.froms: set[str] = set()
        self.sysnames: set[str] = set()

    def scan(self, raw: bytes) -> None:
        try:
            self._scan(ast.parse(raw))
        except _PARSE:
            self.acc.widen(f"source {self.path} cannot be parsed or is too deep")

    def _scan(self, tree: ast.Module) -> None:
        self.aliases = import_aliases(tree)
        if any(
            v.startswith("?") and v[1:].split(".")[0] in ("sys", "site")
            for v in self.aliases.values()
        ):
            self.acc.widen(f"sys or site is rebound in {self.path}")
        self.sysnames = {n for n, v in self.aliases.items() if v == "sys" and n != "sys"}
        parents = {id(c): n for n in ast.walk(tree) for c in ast.iter_child_nodes(n)}
        nodes = [n for n in ast.walk(tree) if isinstance(n, ast.stmt | ast.expr)]
        for node in sorted(nodes, key=lambda n: (n.lineno, n.col_offset)):
            if self._sys_hop(node):
                self.acc.widen(f"sys is reached without its name in {self.path}")
            elif isinstance(node, ast.ImportFrom):
                self._from(node)
            if isinstance(node, ast.Call):
                self._call(node)
            elif isinstance(node, _ASSIGNS):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                for t in targets:
                    if self._is_path(t) or (
                        isinstance(t, ast.Subscript) and self._is_path(t.value)
                    ):
                        self._items(node.value, 2 if isinstance(node, ast.AugAssign) else 0)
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

    def _sys_hop(self, node: ast.AST) -> bool:
        """``x.sys``, ``sys.modules`` or a dunder of sys, ``getattr(x, "sys")``."""
        if isinstance(node, ast.Attribute):
            dunder = node.attr.startswith("__") or node.attr == "modules"
            return node.attr == "sys" or (dunder and qualname(node.value, self.aliases) == "sys")
        if not (isinstance(node, ast.Call) and len(node.args) > 1):
            return False
        return qualname(node.func, self.aliases) == "getattr" and _text(node.args[1]) == "sys"

    def _from(self, node: ast.ImportFrom) -> None:
        for a in node.names:
            self.froms.add(a.name)
            bound = a.asname or a.name
            if (a.name == "sys" and node.module != "sys") or (
                bound in ("sys", "site") and node.module != bound
            ):
                self.acc.widen(f"sys or site is imported from elsewhere in {self.path}")

    def _is_path(self, node: ast.AST) -> bool:
        return (
            isinstance(node, ast.Name | ast.Attribute)
            and qualname(node, self.aliases) == "sys.path"
        )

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

    def _place(self, node: ast.AST, lane: int, at: int | None) -> None:
        text = self._value(node)
        if text is None:
            self.acc.widen(f"a path argument cannot be read in {self.path}")
        elif at is not None:
            if at > len(self.front):  # it lands among entries this reader cannot see
                self.acc.widen(f"sys.path.insert at {at} follows unseen entries in {self.path}")
            self.front.insert(at, self._roots(text))
        else:
            for root in self._roots(text):
                self.acc.root(lane, root)

    def _roots(self, text: str) -> list[str]:
        """Repository roots one ``sys.path`` entry may stand for; leaving the repository widens."""
        if ".." in text.split("/")[1:]:  # the kernel resolves ``link/..`` through the link
            self.acc.widen(f"path {text!r} has '..' after a component in {self.path}")
            return []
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
            return None if inner is None else posixpath.dirname(inner.rstrip("/"))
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
        if name in _LEXICAL and len(texts) == 1:
            return posixpath.normpath(texts[0])
        if name == "os.path.dirname" and len(texts) == 1:
            return posixpath.dirname(texts[0].rstrip("/"))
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
