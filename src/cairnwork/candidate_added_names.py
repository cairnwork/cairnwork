"""#2045 D3: names the tests reach, from one commit's git objects only (never the gate host's
installed packages, AC5). Plugin names come only from the configs pytest selects, config keys split
into tokens, and calls that really run pytest or write an environment; data passed on to nothing.
A shape this module cannot see is wide: an unbounded dynamic name or ``strict_open``."""

from __future__ import annotations

import ast
import fnmatch
import posixpath
import re
import shlex
from dataclasses import dataclass

from cairnwork import candidate_call_shapes as calls
from cairnwork import candidate_pytest_shapes as shapes
from cairnwork.git_read_cap import read_git_bytes

_CONFIG = {"pytest.ini", ".pytest.ini", "tox.ini", "setup.cfg", "setup.py"}
_CONFIG |= {"pytest.toml", ".pytest.toml", "pyproject.toml", "tox.toml"}
_TESTS = ("test_*.py", "*_test.py", "conftest.py", "noxfile.py")
_DOCTEST = re.compile(r"^[ \t]*>>> (.*(?:\n[ \t]*\.\.\.(?: .*)?)*)", re.M)  # with ... lines
_MODULE_ARGS = {"patch": (1, {"target"}), "setattr": (1, {"target"}), "__import__": (1, {"name"})}
_MODULE_ARGS["import_module"] = (2, {"name", "package"})
_DOTTED = re.compile(r"[A-Za-z_]\w*(\.\w+)+")


@dataclass(frozen=True)
class ReachedNames:
    named: frozenset[str]
    strict: frozenset[str]  # -p in any position, PYTEST_PLUGINS, pytest11 entry points
    dynamic_prefixes: tuple[str, ...]
    conftest_plugins: frozenset[str]  # ``pytest_plugins`` variables; never in ``strict``
    strict_open: bool  # a plugin source that could not be read or seen: PR3 fails closed


def matches_dynamic(names: ReachedNames, top: str) -> bool:
    """A top-level name a run-time module name may resolve to; its literal prefix bounds it."""
    top, parts = top.casefold(), [prefix.partition(".") for prefix in names.dynamic_prefixes]
    return any(top == head if dot else top.startswith(head) for head, dot, _ in parts)


class _Scan:
    def __init__(self, is_open: bool) -> None:
        self.strict_open, self.globs, self.local = is_open, {"test*.txt"}, set[str]()
        self.named, self.strict, self.dynamic, self.plugins = (set[str]() for _ in range(4))

    def take(self, item: object, into: set[str]) -> None:
        """A module-name position: a literal names a module, anything else is dynamic."""
        item = item.value if isinstance(item, ast.Constant) else item
        if isinstance(item, str):
            top = item.strip().split(".")[0].casefold()
            into.update([top] if top and not top.startswith("no:") else [])
        else:
            self.dynamic.add(_prefix(item).casefold())

    def pytest(self, words: list) -> None:
        """pytest's own arguments: ``-p X``, ``-pX`` and ``--doctest-glob``."""
        for word, follows in zip(words, [*words[1:], ""][: len(words)], strict=True):
            if not isinstance(word, str):
                self.strict_open = True  # an argument built at run time may be any -p
            elif word == "-p" and isinstance(follows, str):
                self.take(follows, self.strict)
            elif word.startswith("-p") and len(word) > 2:
                self.take(word[2:].lstrip("="), self.strict)
            elif word == "--doctest-glob" and isinstance(follows, str):
                self.globs.add(follows)
            elif word.startswith("--doctest-glob="):
                self.globs.add(word.partition("=")[2])
            elif word.startswith(("-o", "--override-ini", "@")):  # ini overrides, argfiles: 2b
                self.strict_open = True

    def env(self, name: object, value: object) -> None:
        value = value.value if isinstance(value, ast.Constant) else value
        if name is None:
            self.strict_open = True  # a key that cannot be seen may be either variable
        elif name == "PYTEST_PLUGINS":
            for part in value.split(",") if isinstance(value, str) else [value]:
                self.take(part, self.strict)
        elif name == "PYTEST_ADDOPTS":  # options built at run time may carry any -p
            self.strict_open |= not isinstance(value, str)
            self.pytest(_split(value) if isinstance(value, str) else [])

    def python(self, raw: bytes, doctest: bool = False) -> None:
        try:
            tree = ast.parse(raw)
        except (SyntaxError, ValueError, RecursionError):  # an unreadable file may name anything
            return self.dynamic.update([] if doctest else [""])
        aliases = calls.import_aliases(tree)
        for node in ast.walk(tree):  # ``imp = importlib.import_module`` is an alias too
            if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
                if (target := calls.qualname(node.value, aliases)) is not None:
                    aliases.setdefault(node.targets[0].id, target)
        for node in ast.walk(tree):
            if isinstance(node, ast.AnnAssign | ast.AugAssign) and node.value is not None:
                node = ast.Assign(targets=[node.target], value=node.value)
            if isinstance(node, ast.Import):
                self.named.update(a.name.split(".")[0].casefold() for a in node.names)
            elif isinstance(node, ast.ImportFrom) and not node.level:
                self.named.add((node.module or "").split(".")[0].casefold())
            elif isinstance(node, ast.ImportFrom):  # relative: followed through the tree's files
                local = [*(node.module or "").split("."), *(a.name for a in node.names)]
                self.local.update(name.casefold() for name in local if name)
            elif isinstance(node, ast.Call):
                self._call(node, aliases)
            elif isinstance(node, ast.Assign) and "pytest_plugins" in map(
                ast.unparse, node.targets
            ):
                for item in getattr(node.value, "elts", [node.value]):
                    self.take(item, self.plugins)
        for args in calls.module_pytest_runs(tree, aliases):  # [None]: a run that cannot be seen
            self.pytest(args)
        for key, value in calls.module_env_writes(tree, aliases):  # (None, None): unseen
            self.env(key, value)
        if not doctest:
            self.doctests(raw.decode("utf-8", "replace"))

    def doctests(self, text: str) -> None:
        for source in _DOCTEST.findall(text):
            self.python(re.sub(r"\n[ \t]*\.\.\. ?", "\n", source).encode(), doctest=True)

    def _call(self, node: ast.Call, aliases: dict[str, str]) -> None:
        func = calls.qualname(node.func, aliases) or ""
        name = func.rsplit(".", 1)[-1]  # import renames undone: ``patch as p`` is ``patch``
        if calls.command_argv(node, aliases) is not None:  # its words are read by step 2b
            return self.pytest([None]) or self.take(None, self.named)
        count, keys = _MODULE_ARGS.get(name, (0, set()))
        # requests / client .patch(url) and setattr(obj, ...) name no module; a mock patch or a
        # monkeypatch.setattr("pkg.attr") target does, and a non-mock .patch only a dotted literal
        mock = func == "patch" or func.split(".")[-2:-1] in (["mock"], ["mocker"])
        for arg in [*node.args[:count], *(k.value for k in node.keywords if k.arg in keys)]:
            text = arg.value if isinstance(arg, ast.Constant) else None
            if name == "patch" and not mock:
                if isinstance(text, str) and _DOTTED.fullmatch(text):
                    self.take(text, self.named)
            elif name != "setattr" or isinstance(text, str) or func != "setattr" and _stringy(arg):
                self.take(arg, self.named)
        return None


def _stringy(node: object) -> bool:
    """Text built from a literal: an f-string, ``+`` / ``%``, or a method of a literal."""
    func = getattr(node, "func", None)
    return isinstance(node, ast.JoinedStr | ast.BinOp) or (
        isinstance(func, ast.Attribute) and isinstance(func.value, ast.Constant | ast.JoinedStr)
    )


def _prefix(node: object) -> str:
    """The literal text a run-time name starts with; ``'{}'.format`` keeps its head only."""
    if isinstance(node, ast.JoinedStr) and node.values:
        return _prefix(node.values[0])
    if isinstance(node, ast.BinOp):
        return _prefix(node.left).split("%")[0]
    if isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "format":
        return _prefix(getattr(node.func, "value", None)).split("{")[0]
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return ""


def _split(text: str) -> list[str]:
    try:
        return shlex.split(text, comments=True)
    except ValueError:
        return text.split()


def reached_names(repo, commit: str) -> ReachedNames:
    """Names reached from tests, conftest, noxfile, doctest files, config and imported modules."""
    files, links = _files(repo, commit)
    configs, reasons = shapes.selected_pytest_configs(repo, commit, files)
    scan = _Scan(bool(reasons))
    for config in configs:  # a list ``addopts`` is one argument string per item
        scan.pytest([word for option in config.addopts for word in _split(option)])
    for path in files:  # tox, setup and pytest config sections: read by the stacked config PR
        if posixpath.basename(path) in _CONFIG:
            scan.strict_open = True
            scan.dynamic.add("")
    if links:  # a symlink's source is not in this tree: step 2b narrows this to what pytest reads
        scan.strict_open = True
        scan.dynamic.add("")
    index: dict[str, set[str]] = {}
    for path, oid in files.items():
        if path.endswith(".py"):
            for part in path[:-3].split("/"):
                index.setdefault(part.casefold(), set()).add(path)
        elif any(fnmatch.fnmatch(posixpath.basename(path), glob) for glob in scan.globs):
            scan.doctests(_text(repo, oid))
    queue = [p for p in files if any(fnmatch.fnmatch(posixpath.basename(p), t) for t in _TESTS)]
    done: set[str] = set()
    while queue:
        if (path := queue.pop()) not in done:
            done.add(path)
            scan.python(read_git_bytes(repo, "cat-file", "blob", files[path]))
            follow = scan.named | scan.local
            queue += [p for name in follow for p in index.get(name, ()) if p not in done]
    named, strict, plugins = frozenset(scan.named), frozenset(scan.strict), frozenset(scan.plugins)
    return ReachedNames(named, strict, tuple(sorted(scan.dynamic)), plugins, scan.strict_open)


def _files(repo, commit: str) -> tuple[dict[str, str], list[str]]:
    """Regular files and symlink paths; a submodule entry has no source in this tree."""
    found, links, rows = {}, [], read_git_bytes(repo, "ls-tree", "-r", "-z", commit).split(b"\0")
    for header, path in (row.split(b"\t", 1) for row in rows if row):
        mode, _, oid = header.decode("ascii").split(" ")
        name = path.decode("utf-8", "surrogateescape")
        if mode in {"100644", "100755"}:
            found[name] = oid
        elif mode == "120000":
            links.append(name)
    return found, links


def _text(repo, oid: str) -> str:
    return read_git_bytes(repo, "cat-file", "blob", oid).decode("utf-8", "replace")
