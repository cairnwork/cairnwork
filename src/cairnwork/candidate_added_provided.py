"""#2045 D4: import names the tree declares as requirements, from one commit's git objects only
(never the gate host's installed packages, AC5)."""

from __future__ import annotations

import configparser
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
_LOCAL = re.compile(r"[./~{]|[^\s#;@-][^\s;@]*/|[a-z][\w+.-]*:", re.I)  # a path, URL or VCS
_ARCHIVE = re.compile(r"[^\s;@]*\.(whl|zip|tar|t?[bgx]z|tlz|bz2|lzm?a?)(?=$|[\s;#])", re.I)
# pip options that install nothing (1: takes a value), and -r, -c, -e, which are read
_OPTIONS = dict.fromkeys(["-r", "-c", "-e", "-i", "-f", "--extra-index-url", "--no-binary"], 1)
_OPTIONS |= dict.fromkeys(["--only-binary", "--trusted-host", "--hash", "--use-feature"], 1)
_OPTIONS |= dict.fromkeys(["--no-index", "--prefer-binary", "--pre", "--require-hashes"], 0)
_LONG = {"--requirement": "-r", "--constraint": "-c", "--editable": "-e", "--index-url": "-i"}
_LONG |= {"--find-links": "-f"}
_UNRESOLVED = re.compile(r"://|[${]")
# setup.py, lock files and tox: read by the stacked step (#2076), open here
_LATER = {"setup.py", "pipfile", "pipfile.lock", "uv.lock", "poetry.lock", "tox.ini", "tox.toml"}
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
        read.open |= posixpath.basename(path.casefold()) in _LATER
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
        """A URL, a variable, a path outside the tree, or more than 256 includes is open. A
        ``-c`` constraints file installs nothing, so a resolved one adds no names."""
        path = posixpath.normpath(posixpath.join(here, ref))
        if not ref or _UNRESOLVED.search(ref) or path not in self.files or len(self.seen) > 255:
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
    """A string where a list belongs would otherwise read as one name per character."""
    if isinstance(value, kind):
        return value
    raise TypeError(f"{kind} expected, not {type(value).__name__}")


def _requirements(read: _Read, text: str, here: str) -> None:
    """pip lines. A URL, VCS or archive line is open. A line with no name (``${PKG}``) raises, so
    the file is open."""
    for line in (line.strip() for line in text.splitlines()):
        if line.startswith("-"):
            _options(read, line.split(), here)
        elif _LOCAL.match(line) or _ARCHIVE.match(line):
            read.local(line, here)
        elif line and not line.startswith(("-", "#")):
            read.deps.add(_req(line))


def _options(read: _Read, words: list[str], here: str) -> None:
    """One pip option line. As pip does, the first ``-r`` is followed, else the first ``-c``;
    ``-e`` is a path. An option ``_OPTIONS`` does not list is open: pip also expands an
    abbreviation (``--requirem``)."""
    found = dict[str, str]()
    while words and not words[0].startswith("#"):
        word = words.pop(0)
        name, _, value = word.partition("=") if word[:2] == "--" else (word[:2], "", word[2:])
        name = _LONG.get(name, name)
        if not value and _OPTIONS.get(name) and words:
            value = words.pop(0)
        read.open |= name not in _OPTIONS
        found.setdefault(name, value)
    if "-e" in found:
        read.local(found["-e"], here)
    if (flag := "-r" if "-r" in found else "-c") in found:
        read.include(flag, found[flag], here)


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


_READERS = {"pyproject.toml": _pyproject, "setup.cfg": _setup_cfg}
