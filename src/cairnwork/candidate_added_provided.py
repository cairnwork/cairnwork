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

RENAMES = MappingProxyType({"yaml": "pyyaml", "pil": "pillow", "sklearn": "scikit-learn"})
RENAMES = MappingProxyType({**RENAMES, "attr": "attrs", "bs4": "beautifulsoup4", "jwt": "pyjwt"})
_REQ = re.compile(r"\s*([A-Za-z0-9][A-Za-z0-9._-]*)(?=$|[\s\[(<>=!~;@,#])")
_INCLUDE = re.compile(r"\s*(-r|--requirement|-c|--constraint)[=\s]*(\S*)")
_EDITABLE = re.compile(r"(-e|--editable)(?=[\s=.])[=\s]*")
_LOCAL = re.compile(r"[./~{]|[^\s#;@-][^\s;@]*/")  # a path or a VCS URL, not a name
_UNRESOLVED = re.compile(r"://|[${]")
_SETUP_DEPS = {"install_requires", "extras_require", "tests_require"}
# What a git read or a malformed file raises; the result is open instead. configparser.Error is
# not a ValueError; deep nesting raises RecursionError.
_UNREADABLE = (ValueError, TypeError, AttributeError, KeyError, SyntaxError, RecursionError)
_UNREADABLE += (MemoryError, configparser.Error, GitCommandError, OSError)


@dataclass(frozen=True)
class Provided:
    declared: frozenset[str]
    open: bool


def provided_names(repo, commit: str) -> Provided:
    """Declared requirements as import names (PEP 503, ``-`` and ``_`` alike), minus the
    project's own name. A commit or file git cannot read, a dependency file that is a symlink or
    cannot be decoded or parsed, a value of an unexpected shape, a requirement line with no name,
    a local path other than the project's own, an include that does not resolve inside the tree,
    or dynamic dependencies make the result ``open``; names already read stay."""
    read = _Read(repo, {})
    try:
        read.files, links = _files(repo, commit)
    except _UNREADABLE:
        return Provided(frozenset(), True)
    for path in sorted(read.files.keys() | links):
        read.open |= posixpath.basename(path.casefold()) in {"tox.ini", "tox.toml"}  # next step
        if (reader := _reader(path)) is not None and path in links:
            read.open = True  # the target is not read here
        elif reader is not None:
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
    """One commit's dependency files; each ``-r`` include inside the tree is read once."""

    def __init__(self, repo, files: dict[str, str]) -> None:
        self.repo, self.files, self.seen = repo, files, set[str]()
        self.deps, self.own, self.open = set[str](), set[object](), False

    def file(self, reader, path: str) -> None:
        try:  # strict UTF-8 (a UTF-8 byte order mark is dropped, as pip does)
            raw = read_git_bytes(self.repo, "cat-file", "blob", self.files[path])
            reader(self, raw.decode("utf-8-sig"), posixpath.dirname(path))
        except _UNREADABLE:
            self.open = True

    def include(self, flag: str, ref: str, here: str) -> None:
        """A URL, a variable, or a path outside the tree is open. A ``-c`` constraints file
        installs nothing, so a resolved one adds no names."""
        path = posixpath.normpath(posixpath.join(here, ref))
        if not ref or _UNRESOLVED.search(ref) or path not in self.files:
            self.open = True
        elif flag in {"-r", "--requirement"} and path not in self.seen:
            self.seen.add(path)
            self.file(_requirements, path)

    def local(self, ref: str, here: str) -> None:
        """pip installs a local directory. The project's own (``.``, ``.[test]``) adds nothing:
        its dependency files are read here. Any other path or a VCS URL is open."""
        ref = re.split(r"[\s\[;]", ref.replace("{toxinidir}", "."), maxsplit=1)[0]
        self.open |= "." not in {posixpath.normpath(ref), posixpath.normpath(here + "/" + ref)}


def _files(repo, commit: str) -> tuple[dict[str, str], set[str]]:
    """Regular files (any mode bits) and symbolic links; a submodule has no source here."""
    found, links = {}, set[str]()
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
    """A string where a list belongs would otherwise read as one name per character."""
    if isinstance(value, kind):
        return value
    raise TypeError(f"{kind} expected, not {type(value).__name__}")


def _requirements(read: _Read, text: str, here: str) -> None:
    """pip lines; other options name nothing. A line with no name (``${PKG}``) raises, so the
    file is open."""
    for line in (line.strip() for line in text.splitlines()):
        if include := _INCLUDE.match(line):
            read.include(include[1], include[2], here)
        elif editable := _EDITABLE.match(line):
            read.local(line[editable.end() :], here)
        elif _LOCAL.match(line):
            read.local(line, here)
        elif line and not line.startswith(("-", "#")):
            read.deps.add(_req(line))


def _pyproject(read: _Read, text: str, here: str) -> None:
    doc = tomllib.loads(text)
    project, poetry = doc.get("project", {}), doc.get("tool", {}).get("poetry", {})
    read.own.update((project.get("name", ""), poetry.get("name", "")))
    read.open |= "tox" in doc.get("tool", {})  # tox deps: read by the stacked step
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


def _setup_cfg(read: _Read, text: str, here: str) -> None:
    """``[metadata] name``, ``install_requires`` and ``extras_require``."""
    parser = configparser.RawConfigParser(strict=False, interpolation=None)
    parser.read_string(text)
    read.own.add(parser.get("metadata", "name", fallback=""))
    read.open |= parser.has_section("tox:tox")  # tox deps: read by the stacked step
    values = [parser.get("options", "install_requires", fallback="")]
    if parser.has_section("options.extras_require"):
        values += [value for _, value in parser.items("options.extras_require")]
    if any(value.lstrip().startswith(("file:", "attr:")) for value in values):
        read.open = True  # setuptools reads these at build time
    _requirements(read, "\n".join(values), here)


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
_READERS |= dict.fromkeys(("pipfile", "pipfile.lock", "uv.lock", "poetry.lock"), _locks)
