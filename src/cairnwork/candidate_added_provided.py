"""#2045 D4: import names the tree declares as requirements, from one commit's git objects only
(never the gate host's installed packages, AC5)."""

from __future__ import annotations

import ast
import configparser
import json
import re
import tomllib
from dataclasses import dataclass

from cairnwork.git_read_cap import read_git_bytes

RENAMES = {"yaml": "pyyaml", "pil": "pillow", "sklearn": "scikit-learn", "attr": "attrs"}
RENAMES |= {"bs4": "beautifulsoup4", "jwt": "pyjwt"}
_REQ = re.compile(r"\s*([A-Za-z0-9][A-Za-z0-9._-]*)")


@dataclass(frozen=True)
class Provided:
    declared: frozenset[str]
    open: bool


def provided_names(repo, commit: str) -> Provided:
    """Declared requirements as import names (PEP 503, ``-`` and ``_`` alike), minus the
    project's own name; a dependency file that cannot be parsed makes the result ``open``."""
    deps, own, is_open = set[str](), set[str](), False
    for path, oid in _files(repo, commit).items():
        leaf = path.rsplit("/", 1)[-1]
        requirements = leaf.startswith("requirements") or "requirements/" in path
        reader = _READERS.get(leaf) or (_requirements if requirements else None)
        if reader is not None and (leaf.endswith(".txt") or not requirements):
            try:
                reader(_text(repo, oid), deps, own)
            except (ValueError, TypeError, AttributeError, KeyError, SyntaxError):
                is_open = True  # configparser and tomllib errors are ValueError subclasses
    dists = {_norm(d) for d in deps if d} - {_norm(o) for o in own if isinstance(o, str)}
    declared = {d.replace("-", "_") for d in dists}
    return Provided(frozenset(declared | {n for n, d in RENAMES.items() if d in dists}), is_open)


def _files(repo, commit: str) -> dict[str, str]:
    """Regular files only: a link or a submodule entry has no source to read here."""
    found = {}
    for item in read_git_bytes(repo, "ls-tree", "-r", "-z", commit).split(b"\0"):
        if item:
            header, path = item.split(b"\t", 1)
            mode, _, oid = header.decode("ascii").split(" ")
            if mode in {"100644", "100755"}:
                found[path.decode("utf-8", "surrogateescape")] = oid
    return found


def _text(repo, oid: str) -> str:
    return read_git_bytes(repo, "cat-file", "blob", oid).decode("utf-8", "replace")


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).casefold()


def _req(spec: object) -> str:
    match = _REQ.match(spec) if isinstance(spec, str) else None
    return match.group(1) if match else ""


def _requirements(text: str, deps: set[str], own: set[str]) -> None:
    deps.update(_req(x) for x in text.splitlines() if not x.lstrip().startswith(("-", "#", "{")))


def _pyproject(text: str, deps: set[str], own: set[str]) -> None:
    doc = tomllib.loads(text)
    project, poetry = doc.get("project", {}), doc.get("tool", {}).get("poetry", {})
    own.update((project.get("name", ""), poetry.get("name", "")))
    lists = [project.get("dependencies", []), *project.get("optional-dependencies", {}).values()]
    deps.update(_req(spec) for specs in lists for spec in specs)
    deps.update(_req(s) for specs in doc.get("dependency-groups", {}).values() for s in specs)
    tables = [poetry.get("dependencies", {}), poetry.get("dev-dependencies", {})]
    tables += [group.get("dependencies", {}) for group in poetry.get("group", {}).values()]
    deps.update(name for table in tables for name in table if name.casefold() != "python")
    _tox(doc.get("tool", {}).get("tox", {}), deps, own)


def _tox(tox: dict, deps: set[str], own: set[str]) -> None:
    """tox.toml or ``[tool.tox]``: native ``deps`` lists, or a ``legacy_tox_ini`` string."""
    if isinstance(tox.get("legacy_tox_ini"), str):
        _ini(tox["legacy_tox_ini"], deps, own)
    envs = [tox.get("env_run_base", {}), *tox.get("env", {}).values()]
    _requirements("\n".join(spec for env in envs for spec in env.get("deps", [])), deps, own)


def _ini(text: str, deps: set[str], own: set[str]) -> None:
    """setup.cfg ``install_requires`` / ``extras_require`` and tox.ini ``deps``."""
    parser = configparser.RawConfigParser(strict=False, interpolation=None)
    parser.read_string(text)
    own.add(parser.get("metadata", "name", fallback=""))
    values = [parser.get("options", "install_requires", fallback="")]
    if parser.has_section("options.extras_require"):
        values += [value for _, value in parser.items("options.extras_require")]
    values += [parser.get(s, "deps", fallback="") for s in parser.sections() if "testenv" in s]
    _requirements("\n".join(values), deps, own)


def _setup_py(text: str, deps: set[str], own: set[str]) -> None:
    """Literal requirement keywords only; ``literal_eval`` raises ValueError on a computed one."""
    for node in ast.walk(ast.parse(text)):
        for kw in node.keywords if isinstance(node, ast.Call) else ():
            if kw.arg == "name" and isinstance(kw.value, ast.Constant):
                own.add(kw.value.value)
            elif kw.arg in {"install_requires", "extras_require", "tests_require"}:
                value = ast.literal_eval(kw.value)
                lists = value.values() if isinstance(value, dict) else [value]
                deps.update(_req(spec) for specs in lists for spec in specs)


def _locks(text: str, deps: set[str], own: set[str]) -> None:
    """Pipfile tables, uv.lock / poetry.lock packages and Pipfile.lock sections."""
    doc = json.loads(text) if text.lstrip().startswith("{") else tomllib.loads(text)
    deps.update(_req(package["name"]) for package in doc.get("package", []))
    tables = ("packages", "dev-packages", "default", "develop")
    deps.update(name for key in tables for name in doc.get(key, {}))


def _tox_toml(text: str, deps: set[str], own: set[str]) -> None:
    _tox(tomllib.loads(text), deps, own)


_READERS = {"pyproject.toml": _pyproject, "setup.cfg": _ini, "tox.ini": _ini, "setup.py": _setup_py}
_READERS |= {"tox.toml": _tox_toml}
_READERS |= dict.fromkeys(("Pipfile", "Pipfile.lock", "uv.lock", "poetry.lock"), _locks)
