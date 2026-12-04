"""#2045 D3: names the tests reach, from one commit's git objects only (never the gate host's
installed packages, AC5). Plugin names come only from the configs pytest selects, config keys split
into tokens, and calls that really run pytest or write an environment; data passed on to nothing.
A shape this module cannot see is wide: an unbounded dynamic name or ``strict_open``."""

from __future__ import annotations

import ast
import configparser
import fnmatch
import posixpath
import re
import shlex
import tomllib
from dataclasses import dataclass

from cairnwork import candidate_call_shapes as calls
from cairnwork import candidate_pytest_shapes as shapes
from cairnwork import candidate_run_shapes as runs
from cairnwork.candidate_stdlib_imports import _is_python
from cairnwork.git_read_cap import read_git_bytes

_TESTS = ("test_*.py", "*_test.py", "conftest.py", "noxfile.py")
_DOCTEST = re.compile(r"^[ \t]*>>> (.*(?:\n[ \t]*\.\.\.(?: .*)?)*)", re.M)  # with ... lines
_MODULE_ARGS = {"patch": (1, {"target"}), "setattr": (1, {"target"}), "__import__": (1, {"name"})}
_MODULE_ARGS["import_module"] = (2, {"name", "package"})
_DOTTED = re.compile(r"[A-Za-z_]\w*(\.\w+)+")
_ENV_WORD = re.compile(r"[A-Za-z_]\w*=")
_PY_FLAGS = set("bBdEhiIOPqRsSuvVx")  # python options that take no value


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
    def __init__(self, repo, files: dict[str, str], selected: set[str], is_open: bool) -> None:
        self.repo, self.files, self.strict_open, self.globs = repo, files, is_open, {"test*.txt"}
        self.named, self.strict, self.dynamic, self.plugins = (set[str]() for _ in range(4))
        self.read, self.selected, self.local = set[str](), selected, set[str]()

    def take(self, item: object, into: set[str]) -> None:
        """A module-name position: a literal names a module, anything else is dynamic."""
        item = item.value if isinstance(item, ast.Constant) else item
        if isinstance(item, str):
            top = item.strip().split(".")[0].casefold()
            into.update([top] if top and not top.startswith("no:") else [])
        else:
            self.dynamic.add(_prefix(item).casefold())

    def command(self, words: list) -> None:
        """Each ``&&`` / ``;`` / ``|`` part of a command line, with its ``VAR=x`` prefixes."""
        if words == [None]:  # a command that cannot be seen may run any module with any -p
            self.take(None, self.named)
            return self.pytest([None])
        part: list = []
        for word in [*words, ";"]:
            if word not in {"&&", "||", ";", "|"}:
                part.append(word)
                continue
            while part and isinstance(part[0], str) and _ENV_WORD.match(part[0]):
                key, sep, value = part.pop(0).partition("=")
                if sep:
                    self.env(key, value)
            self._run(part)
            part = []

    def _run(self, words: list) -> None:
        """``python [flags] -m X`` names X, wherever python stands (``uv run python``); a head
        word built at run time may be python. pytest's arguments follow ``pytest`` or ``-m pytest``.
        """
        for index, word in enumerate(words):
            python = isinstance(word, str) and (_is_python(word) or word.endswith("python}"))
            if python or index == 0 and word is None:
                module, rest = _module(words[index + 1 :])
                if module != "":
                    self.take(module, self.named)  # None: a module this step cannot see
                if module is None or module == "pytest":
                    return self.pytest(rest)
                if module == "" and rest and isinstance(rest[0], str) and rest[0].endswith(".py"):
                    self.local.add(posixpath.basename(rest[0])[:-3].casefold())  # a script file
            if isinstance(word, str) and posixpath.basename(word) in {"pytest", "py.test"}:
                return self.pytest(words[index + 1 :])
        return None

    def pytest(self, words: list) -> None:
        """pytest's own arguments: ``-p X``, ``-pX``, ``--doctest-glob``, ``-o addopts=`` and
        ``@argfile``; an argfile that is not a regular file here could hold any -p."""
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
            elif word in {"-o", "--override-ini"} or word.startswith(("-o", "--override-ini=")):
                glued = word.partition("=")[2] if word.startswith("--") else word[2:]
                value = follows if word in {"-o", "--override-ini"} else glued
                key, _, value = (value if isinstance(value, str) else "").partition("=")
                self.pytest(_split(value) if key.strip() == "addopts" else [])
                self.strict_open |= key.strip() == "python_paths"  # pytest-pythonpath: wide
            elif word.startswith("@") and (path := posixpath.normpath(word[1:])) not in self.read:
                self.read.add(path)
                self.strict_open |= path not in self.files
                text = _text(self.repo, self.files[path]) if path in self.files else ""
                self.pytest(_split(text))

    def env(self, name: object, value: object) -> None:
        value = value.value if isinstance(value, ast.Constant) else value
        if name is None:
            self.strict_open = True  # a key that cannot be seen may be either variable
        elif name == "PYTEST_PLUGINS":
            for part in value.split(",") if isinstance(value, str) else [value]:
                self.take(part, self.strict)
        elif name == "PYTEST_ADDOPTS":  # options built at run time may carry any -p
            self.pytest(_split(value) if isinstance(value, str) else [None])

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
        for args in runs.module_pytest_runs(tree, aliases):  # [None]: a run that cannot be seen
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
        if (argv := runs.command_argv(node, aliases)) is not None:
            return self.command(argv)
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


def _module(words: list) -> tuple[object, list]:
    """After python: ``-m X`` (``-Im X``, ``-mX``, ``-W x -m X``) gives X and the rest; a script or
    nothing gives ``""``; ``-c``, ``-``, a long or unknown option or a word built at run time gives
    None, a module this step cannot see."""
    skip = False
    for index, word in enumerate(words):
        if skip:
            skip = False
            continue
        if not isinstance(word, str) or word == "-" or word.startswith("--"):
            return None, [None]
        if not word.startswith("-"):
            return "", words[index:]
        for at, flag in enumerate(word[1:], 2):
            rest = words[index + 1 :]
            if flag == "m" and (word[at:] or rest):
                return (word[at:], rest) if word[at:] else (rest[0], rest[1:])
            if flag in "WX":  # takes a value: the rest of this word or the next word
                skip = not word[at:]
                break
            if flag not in _PY_FLAGS:  # -c, a bare -m and unknown options
                return None, [None]
    return "", []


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


def _ini(scan: _Scan, text: str, path: str) -> None:
    """Selected ``[pytest]`` doctest_glob, tox ``commands*`` / ``setenv``, ``pytest11`` points.
    tox ``\\`` continuations join, ``{posargs:X}`` is X, other section references are open."""
    parser = configparser.RawConfigParser(strict=False, interpolation=None)
    parser.read_string(text)
    for section in parser.sections():
        items = dict(parser.items(section))
        if section in {"pytest", "tool:pytest"} and path in scan.selected:
            scan.globs.update(items.get("doctest_glob", "").split())
        if section.startswith("testenv"):
            for key in ("commands_pre", "commands", "commands_post"):
                lines = re.sub(r"\\\n", " ", items.get(key, ""))
                scan.strict_open |= "{[" in lines
                for line in re.sub(r"\{posargs:?([^}]*)\}", r"\1", lines).splitlines():
                    scan.command(_split(line))
            for line in f"{items.get('setenv', '')}\n{items.get('set_env', '')}".splitlines():
                scan.env(line.partition("=")[0].strip(), line.partition("=")[2].strip())
        for line in items.get("pytest11", "").splitlines() if "entry_points" in section else []:
            scan.take(_entry(line), scan.strict)


def _toml(scan: _Scan, text: str, path: str) -> None:
    """Selected pytest tables' doctest_glob, tox.toml or ``[tool.tox]``, ``pytest11`` tables."""
    doc = tomllib.loads(text)
    tool, leaf = doc.get("tool", {}), posixpath.basename(path)
    ini_options = tool.get("pytest", {}).get("ini_options", {})
    for table in (doc.get("pytest", {}), tool.get("pytest", {}), ini_options):
        globs = table.get("doctest_glob", []) if path in scan.selected else []
        scan.globs.update([globs] if isinstance(globs, str) else globs)
    tox = doc if leaf == "tox.toml" else tool.get("tox", {})
    if isinstance(tox.get("legacy_tox_ini"), str):
        _ini(scan, tox["legacy_tox_ini"], "")
    for env in [tox.get("env_run_base", {}), *tox.get("env", {}).values()]:
        for key in ("commands_pre", "commands", "commands_post"):
            for command in env.get(key, []):
                scan.command(_split(command) if isinstance(command, str) else command)
        for name, value in env.get("set_env", {}).items():
            scan.env(name, value)
    points = doc.get("project", {}).get("entry-points", {}).get("pytest11", {})
    points |= tool.get("poetry", {}).get("plugins", {}).get("pytest11", {})
    for value in points.values():
        scan.take(_entry(value), scan.strict)


def _setup_py(scan: _Scan, text: str, path: str) -> None:
    for node in ast.walk(ast.parse(text)):
        for keyword in node.keywords if isinstance(node, ast.Call) else ():
            if keyword.arg is None:
                raise ValueError("setup keywords from **mapping")
            if keyword.arg == "entry_points":
                specs = ast.literal_eval(keyword.value).get("pytest11", [])  # computed: raises
                for spec in [specs] if isinstance(specs, str) else specs:
                    scan.take(_entry(spec), scan.strict)


def _entry(spec: str) -> str:
    return (spec.partition("=")[2] or spec).split(":")[0].strip()  # "x = mod:attr" -> mod


_CONFIG = {"pytest.ini": _ini, ".pytest.ini": _ini, "tox.ini": _ini, "setup.cfg": _ini}
_CONFIG |= dict.fromkeys(("pytest.toml", ".pytest.toml", "pyproject.toml", "tox.toml"), _toml)
_CONFIG |= {"setup.py": _setup_py}


def reached_names(repo, commit: str) -> ReachedNames:
    """Names reached from tests, conftest, noxfile, doctest files, config and imported modules."""
    files, links = _files(repo, commit)
    configs, reasons = shapes.selected_pytest_configs(repo, commit, files)
    scan = _Scan(repo, files, {config.path for config in configs}, bool(reasons))
    for config in configs:  # a list ``addopts`` is one argument string per item
        scan.pytest([word for option in config.addopts for word in _split(option)])
    for path, oid in files.items():
        if (reader := _CONFIG.get(posixpath.basename(path))) is not None:
            try:
                reader(scan, _text(repo, oid), path)
            except (ValueError, TypeError, AttributeError, SyntaxError, configparser.Error):
                scan.strict_open = True  # an unreadable config may name a plugin
    globs = scan.globs
    for leaf in map(posixpath.basename, links):  # a link pytest may read: its source is unseen
        if leaf in _CONFIG or leaf.endswith(".py") or any(fnmatch.fnmatch(leaf, g) for g in globs):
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
    """Regular files, and the paths of symlinks (their target's source is not read here); a
    submodule entry has no source in this tree."""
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
