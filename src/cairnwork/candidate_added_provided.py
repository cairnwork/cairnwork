"""#2045 D4: import names the tree declares as requirements, from one commit's git objects only
(never the gate host's installed packages, AC5)."""

from __future__ import annotations

import ast
import configparser
import json
import posixpath
import re
import tomllib
from dataclasses import dataclass
from types import MappingProxyType

from cairnwork.git_read_cap import read_git_bytes
from cairnwork.gitcmd import GitCommandError

_RENAMED = {"yaml": "pyyaml", "pil": "pillow", "sklearn": "scikit-learn", "attr": "attrs"}
RENAMES = MappingProxyType(_RENAMED | {"bs4": "beautifulsoup4", "jwt": "pyjwt"})
_REQ = re.compile(r"\s*([A-Za-z0-9][A-Za-z0-9._-]*)(?=$|[\s\[(<>=!~;@,#])")
# a path (pip: a "/" or a leading "."; not ``name @ URL``), a URL or VCS
_LOCAL = re.compile(r"[.~{/]|[a-z][\w+.-]*:|(?![^/@]*@\s*[\w+.-]+://).*/", re.I)
_ARCHIVE = re.compile(r"[^\s;@]*\.(whl|zip|tar|t?[bgx]z|tlz|bz2|lzm?a?)(?=$|[\s;#\[])", re.I)
# pip options that install nothing (1: takes a value), and -r, -c, -e, which are read
_OPTIONS = dict.fromkeys(["-r", "-c", "-e", "-i", "-f", "--extra-index-url", "--no-binary"], 1)
_OPTIONS |= dict.fromkeys(["--only-binary", "--trusted-host", "--hash", "--use-feature"], 1)
_OPTIONS |= dict.fromkeys(["--no-index", "--prefer-binary", "--pre", "--require-hashes"], 0)
_LONG = {"--requirement": "-r", "--constraint": "-c", "--editable": "-e", "--index-url": "-i"}
_LONG |= {"--find-links": "-f"}
_UNRESOLVED = re.compile(r"://|[${]")
_FACTOR = re.compile(r"\s*([\w.!,-]+):\s+(?=\S)")  # tox ``py311,!py312: name``
_SETUP_DEPS = {"install_requires", "extras_require", "tests_require"}
# What a git read or a malformed file raises (open instead), configparser.Error and deep nesting
_UNREADABLE = (ValueError, TypeError, AttributeError, KeyError, SyntaxError, RecursionError)
_UNREADABLE += (MemoryError, configparser.Error, GitCommandError, OSError)


@dataclass(frozen=True)
class Provided:
    declared: frozenset[str]
    open: bool


def provided_names(repo, commit: str, *, tox_envs: tuple[str, ...] | None = ()) -> Provided:
    """Declared requirements as import names (PEP 503), minus the project's own name. Anything not
    read or resolved in the tree, a symlink, a local path or dynamic dependencies: ``open``.
    ``tox_envs``: what the gate runs with ``tox -e`` (``()`` a bare tox, ``None`` not known); tox
    deps of an environment outside them are open."""
    read = _Read(repo, {})
    read.envs = None if tox_envs is None else {e for arg in tox_envs for e in arg.split(",")}
    try:
        read.files, links = _files(repo, commit)
    except _UNREADABLE:
        return Provided(frozenset(), True)
    for path in sorted(read.files.keys() | links):
        reader, leaf = _reader(path), posixpath.basename(path.casefold())
        link = path in links and (reader is not None or leaf.startswith("requirements"))
        read.open |= link  # a link's target (a file or directory) is not read
        if reader is not None and path not in links:
            read.file(reader, path)
    own = {_norm(o) for o in read.own if isinstance(o, str)}
    dists = {_norm(d) for d in read.deps} - own
    declared = {d.replace("-", "_") for d in dists}
    return Provided(frozenset(declared | {n for n, d in RENAMES.items() if d in dists}), read.open)


def _reader(path: str):
    """By name, ignoring case: macOS opens ``PYPROJECT.TOML`` as ``pyproject.toml``."""
    folded = path.casefold()
    leaf = folded.rsplit("/", 1)[-1]
    requirements = leaf.startswith("requirements") or "requirements/" in folded
    return _READERS.get(leaf) or (_requirements if requirements and leaf.endswith(".txt") else None)


class _Read:
    """One commit's dependency files; each include inside the tree is read once per flag."""

    def __init__(self, repo, files: dict[str, str]) -> None:
        self.repo, self.files, self.seen = repo, files, set[tuple[str, str]]()
        self.deps, self.own, self.open = set[str](), set[object](), False
        self.envs: set[str] | None = set()

    def file(self, reader, path: str) -> None:
        try:  # strict UTF-8 (a UTF-8 byte order mark is dropped, as pip does)
            raw = read_git_bytes(self.repo, "cat-file", "blob", self.files[path])
            reader(self, raw.decode("utf-8-sig"), posixpath.dirname(path))
        except _UNREADABLE:
            self.open = True

    def include(self, flag: str, ref: str, here: str) -> None:
        """A URL, a variable, a path outside the tree, or more than 64 includes is open. A ``-c``
        constraints file adds no names of its own, but pip follows a ``-r`` inside it."""
        ref = ref.replace("{toxinidir}/", "")
        path = posixpath.normpath(posixpath.join(here, ref))
        if not ref or _UNRESOLVED.search(ref) or path not in self.files or len(self.seen) > 63:
            self.open = True
        elif (path, flag) not in self.seen:
            self.seen.add((path, flag))
            self.file(lambda read, text, here: _requirements(read, text, here, flag == "-r"), path)

    def local(self, ref: str) -> None:
        """pip installs a local directory, relative to its working directory, not the file's. The
        project's own (``.``, ``.[test]``) adds nothing: its dependency files are read here. Any
        other path or a VCS URL is open."""
        ref = re.split(r"[\[;]", ref.replace("{toxinidir}", "."), maxsplit=1)[0]
        self.open |= posixpath.normpath(ref.strip()) != "."


def _files(repo, commit: str) -> tuple[dict[str, str], set[str]]:
    """Regular files (any mode bits) and symbolic links; a submodule has no source here."""
    found, links = {}, set[str]()
    if not re.fullmatch(r"[0-9a-f]{40}([0-9a-f]{24})?", commit):
        raise ValueError("a commit id, not a revision or an option")
    for item in read_git_bytes(repo, "ls-tree", "-r", "-z", commit).split(b"\0"):
        if item:
            header, raw = item.split(b"\t", 1)
            mode, _, oid = header.decode("ascii").split(" ")
            path = raw.decode("utf-8", "surrogateescape")
            if mode in {"100644", "100755"}:
                found[path] = oid
            elif mode == "120000":
                links.add(path)
    return found, links


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).casefold()


def _req(spec: object) -> str:
    if isinstance(spec, str) and (match := _REQ.match(spec)):
        return match.group(1)
    raise ValueError(f"no requirement name in {spec!r:.80}")


def _as(value, kind):
    if isinstance(value, kind):
        return value
    raise TypeError(f"{kind} expected, not {type(value).__name__}")


def _requirements(read: _Read, text: str, here: str, names: bool = True, env: str = "") -> None:
    """pip lines (a constraints file: options only). A path, URL, VCS or archive line is open; a
    line with no name (``${PKG}``) raises, so the file is open. In tox ``deps`` a factor line
    counts only for an environment it matches."""
    for line in (re.split(r"(?:^|\s)#", line)[0].strip() for line in text.splitlines()):
        if env and (factor := _FACTOR.match(line)):
            line = line[factor.end() :] if _matches(factor[1], env) else ""
        if line.startswith("-"):
            _options(read, line.split(), here)
        elif line and names and (_LOCAL.match(line) or _ARCHIVE.match(line)):
            read.local(line)
        elif line and names:
            read.deps.add(_req(line))


def _options(read: _Read, words: list[str], here: str) -> None:
    """As pip does, the first ``-r`` is followed, else the first ``-c``; ``-e`` is a path. An
    option ``_OPTIONS`` does not list is open (pip expands ``--requirem``)."""
    found = dict[str, str]()
    while words:
        word = words.pop(0)
        name, _, value = word.partition("=") if word[:2] == "--" else (word[:2], "", word[2:])
        name = _LONG.get(name, name)
        if not value and _OPTIONS.get(name) and words:
            value = words.pop(0)
        read.open |= name not in _OPTIONS
        found.setdefault(name, value)
    if "-e" in found:
        read.local(found["-e"])
    if (flag := "-r" if "-r" in found else "-c") in found:
        read.include(flag, found[flag], here)


def _pyproject(read: _Read, text: str, here: str) -> None:
    doc = tomllib.loads(text)
    project, poetry = doc.get("project", {}), doc.get("tool", {}).get("poetry", {})
    read.own.update((project.get("name", ""), poetry.get("name", "")))
    if {"dependencies", "optional-dependencies"} & set(_as(project.get("dynamic", []), list)):
        read.open = True  # the build backend computes them at install time
    lists = [project.get("dependencies", []), *project.get("optional-dependencies", {}).values()]
    lists += doc.get("dependency-groups", {}).values()
    for spec in (s for specs in lists for s in _as(specs, list)):
        if not (isinstance(spec, dict) and set(spec) == {"include-group"}):  # PEP 735
            read.deps.add(_req(spec))
    tables = [poetry.get("dependencies", {}), poetry.get("dev-dependencies", {})]
    tables += [group.get("dependencies", {}) for group in poetry.get("group", {}).values()]
    names = (name for table in tables for name in _as(table, dict))
    read.deps.update(name for name in names if name.casefold() != "python")
    if "tox" in (tool := doc.get("tool", {})):  # tox reads pyproject only with this table
        _tox(read, tool["tox"], here)


def _tox(read: _Read, tox: dict, here: str) -> None:
    """tox.toml or ``[tool.tox]``: native ``deps``, or a ``legacy_tox_ini`` string."""
    if "legacy_tox_ini" in tox:
        _tox_ini(read, _parse_ini(tox["legacy_tox_ini"]), "tox", here)
    base, envs = tox.get("env_run_base", {}).get("deps", []), tox.get("env", {})
    for env in _selected(read, _as(tox.get("env_list", ["py"]), list)):
        deps = _as(envs.get(env, {}).get("deps", base), list)  # an environment's replaces base
        _requirements(read, "\n".join(deps), here, env=env)


def _tox_ini(read: _Read, parser: configparser.RawConfigParser, top: str, here: str) -> None:
    """tox.ini, ``legacy_tox_ini`` or setup.cfg ``[tox:tox]``; ``[metadata]`` is not tox's."""
    base = parser.get("testenv", "deps", fallback="")
    names = parser.get(top, "envlist", fallback=parser.get(top, "env_list", fallback="py"))
    for env in _selected(read, names.replace(",", " ").split()):
        _requirements(read, parser.get(f"testenv:{env}", "deps", fallback=base), here, env=env)


def _selected(read: _Read, names: list) -> list:
    """The environments a bare ``tox`` runs (``env_list``, else ``py``): another environment
    installs nothing until someone names it. A generated name (``py3{10,11}``), or a gate
    environment that is not one of them or not known, is open."""
    read.open |= any("{" in name for name in names) or read.envs is None
    read.open |= not (read.envs or set()) <= set(names)
    return [name for name in names if "{" not in name]


def _matches(condition: str, env: str) -> bool:
    """tox factor conditions: ``a,b`` either, ``a-b`` both, ``!a`` not ``a``."""
    factors = set(env.split("-"))
    alternatives = (alt.split("-") for alt in condition.split(","))
    return any(
        all(f[1:] not in factors if f[:1] == "!" else f in factors for f in alt)
        for alt in alternatives
    )


def _parse_ini(text: str) -> configparser.RawConfigParser:
    parser = configparser.RawConfigParser(strict=False, interpolation=None)
    parser.read_string(text)
    return parser


def _setup_cfg(read: _Read, text: str, here: str) -> None:
    """``[metadata] name``, ``install_requires``, ``extras_require`` and ``[tox:tox]``."""
    parser = _parse_ini(text)
    read.own.add(parser.get("metadata", "name", fallback=""))
    values = [parser.get("options", "install_requires", fallback="")]
    if parser.has_section("options.extras_require"):
        values += [value for _, value in parser.items("options.extras_require")]
    if any(value.lstrip().startswith(("file:", "attr:")) for value in values):
        read.open = True  # setuptools reads these at build time
    _requirements(read, "\n".join(values), here)
    if parser.has_section("tox:tox"):  # tox reads setup.cfg only with this section
        _tox_ini(read, parser, "tox:tox", here)


def _setup_py(read: _Read, text: str, here: str) -> None:
    """The keywords of a call that runs at import (a module-level statement, or one under
    ``if __name__ == "__main__"``), literal lists only. A requirement keyword in any other call
    (a ``def`` setuptools never runs), a computed one, a string, or a ``**mapping`` is open."""
    tree = ast.parse(text)
    main = "__name__ == '__main__'"
    ifs = [i for i in tree.body if isinstance(i, ast.If) and ast.unparse(i.test) == main]
    guard = [s for i in ifs for s in i.body]
    runs = {id(s.value) for s in tree.body + guard if isinstance(s, ast.Expr | ast.Assign)}
    for node in ast.walk(tree):
        for kw in node.keywords if isinstance(node, ast.Call) else ():
            if kw.arg is None or kw.arg in _SETUP_DEPS and id(node) not in runs:
                raise ValueError("setup keywords that may not run, or from **mapping")
            if id(node) not in runs:
                continue
            if kw.arg == "name" and isinstance(name := getattr(kw.value, "value", None), str):
                read.own.add(name)
            elif kw.arg in _SETUP_DEPS:
                value = ast.literal_eval(kw.value)
                lists = value.values() if isinstance(value, dict) else [value]
                read.deps.update(_req(spec) for specs in lists for spec in _as(specs, list | tuple))


def _locks(read: _Read, text: str, here: str) -> None:
    """Pipfile tables, uv.lock / poetry.lock packages and Pipfile.lock sections."""
    doc = json.loads(text) if text.lstrip().startswith("{") else tomllib.loads(text)
    read.deps.update(_req(package["name"]) for package in _as(doc.get("package", []), list))
    tables = ("packages", "dev-packages", "default", "develop")
    read.deps.update(name for key in tables for name in _as(doc.get(key, {}), dict))


_READERS = {"pyproject.toml": _pyproject, "setup.cfg": _setup_cfg, "setup.py": _setup_py}
_READERS |= {"tox.ini": lambda read, text, here: _tox_ini(read, _parse_ini(text), "tox", here)}
_READERS |= {"tox.toml": lambda read, text, here: _tox(read, tomllib.loads(text), here)}
_READERS |= dict.fromkeys(("pipfile", "pipfile.lock", "uv.lock", "poetry.lock"), _locks)
