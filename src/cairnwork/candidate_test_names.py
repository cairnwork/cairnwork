"""Names a test run can import, read from the tree and nothing else (#2045).

Sources: test files, ``conftest.py``, doctests (``.py`` docstrings and ``test*.txt``), ``-p`` in
pytest ``addopts``, literal ``pytest_plugins`` and ``pytest11`` entry points, plus whatever
modules those reach by import. A name built at run time, a plugin list that is not a literal or a
config that cannot be read means the run may reach any name (``dynamic``)."""

from __future__ import annotations

import ast
import configparser
import doctest
import posixpath
import re
import shlex
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from cairnwork.candidate_shadow import (
    _IMPORT_CALLS,
    _call_name,
    _indirect_import,
    _is_test_file,
    _module_name,
    _parse_top_level_imports,
    _read_source_blobs,
    _source_batches,
)
from cairnwork.test_commit_paths import _keys

_INI = frozenset({"pytest.ini", "tox.ini", "setup.cfg", ".pytest.ini"})
_CONFIG = _INI | {
    "pyproject.toml",
    "setup.py",
    "entry_points.txt",
    "pytest.toml",
    ".pytest.toml",
    "noxfile.py",
}
_ENTRY = re.compile(r"=\s*([\w.]+)")
_WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_CTX = re.compile(r"import|-m\b|-p\b|patch|exec|eval|main|run|call|Popen", re.IGNORECASE)
_ENV = re.compile(r"PYTEST_ADDOPTS|PYTEST_PLUGINS")
_DASH_P = re.compile(r"""(?:^|[\s,'"\[(])-p\s*['"]?\s*,?\s*['"]?([A-Za-z_][\w.]*)""")
_GLOB = re.compile(r"doctest[-_]glob", re.IGNORECASE)
_ARG_PREV = frozenset({"-k", "-m", "-o", "-p", "-c", "--ignore", "--deselect", "-W", "--maxfail"})
_TEXT_CAP = 1 << 20


@dataclass
class TestNames:
    named: set[str] = field(default_factory=set)
    strict: set[str] = field(default_factory=set)  # plugin names: an installed module can be one
    dynamic: bool = False
    test_dirs: set[str] = field(default_factory=set)
    doc_glob: bool = False  # a doctest glob is set: any text file may be a doctest
    doc_encoding: bool = False


def builds_import_name(tree: ast.AST) -> bool:
    """An import call whose module name is not a string literal, or an import function taken as a
    value (the shapes ``find_shadow_file`` fails closed on for test files)."""
    called = {id(n.func) for n in ast.walk(tree) if isinstance(n, ast.Call)}
    for node in ast.walk(tree):
        if _indirect_import(node, called):
            return True
        if isinstance(node, ast.Call) and _call_name(node.func) in _IMPORT_CALLS:
            first = node.args[0] if node.args else None
            if not (isinstance(first, ast.Constant) and isinstance(first.value, str)):
                return True
    return False


def test_reachable_names(repo: Path, trees: list[dict[str, str]]) -> TestNames:
    """Collect the names from the given trees (candidate, and the test commit when it differs)."""
    items = {(p, o) for tree in trees for p, o in tree.items()}
    wanted = [(p, o) for p, o in sorted(items) if _wanted(p)]
    blobs: dict[str, bytes] = {}
    for batch in _source_batches(repo, sorted({o for _, o in wanted})):
        blobs.update(_read_source_blobs(repo, batch))
    out = TestNames()
    _read_configs(wanted, blobs, out)
    if out.doc_glob:  # the glob can name any file: read them all (size-capped like the rest)
        extra = [(p, o) for p, o in sorted(items) if not _wanted(p) and o not in blobs]
        for batch in _source_batches(repo, sorted({o for _, o in extra})):
            blobs.update(_read_source_blobs(repo, batch))
        wanted += [(p, o) for p, o in extra if o in blobs]
    files: dict[str, list[tuple[bytes, ast.AST | None]]] = {}
    for path, oid in wanted:
        if path.casefold().endswith(".py") and oid in blobs:
            files.setdefault(path, []).append((blobs[oid], _parse(blobs[oid], path, out)))
    _collect(files, wanted, blobs, out)
    return out


def _wanted(path: str) -> bool:
    leaf = path.rsplit("/", 1)[-1].casefold()
    text_doc = leaf.endswith((".txt", ".rst", ".md"))  # --doctest-glob can name any text file
    return leaf.endswith(".py") or leaf in _CONFIG or text_doc


def _parse(raw: bytes, path: str, out: TestNames) -> ast.AST | None:
    try:
        return ast.parse(raw, filename=path)
    except (SyntaxError, ValueError, UnicodeError, MemoryError, RecursionError):
        out.dynamic = out.dynamic or _pytest_loads(path)
        return None


def _pytest_loads(path: str) -> bool:
    """Only a file pytest itself collects or loads can hide an import; a broken data fixture
    elsewhere cannot run (main #1065 keeps it from refusing a fix)."""
    leaf = path.rsplit("/", 1)[-1]
    return leaf.startswith("test_") or leaf.endswith("_test.py") or leaf == "conftest.py"


def _is_test_source(path: str, tree: ast.AST | None) -> bool:
    if _is_test_file(path):
        return True
    return tree is not None and any(
        (isinstance(n, ast.FunctionDef) and n.name.startswith("test"))
        or (isinstance(n, ast.ClassDef) and n.name.startswith("Test"))
        or (
            isinstance(n, ast.Import)
            and any(a.name.split(".")[0] in ("pytest", "unittest") for a in n.names)
        )
        or (
            isinstance(n, ast.ImportFrom)
            and (n.module or "").split(".")[0] in ("pytest", "unittest")
        )
        for n in ast.walk(tree)
    )


def _collect(files, wanted, blobs, out: TestNames) -> None:
    providers: dict[str, set[str]] = {}
    for path in files:
        parts = path.split("/")[:-1]
        if (module := _module_name(path)) is not None:
            parts.append(module)
        for part in parts:
            for key in _keys(part):
                providers.setdefault(key, set()).add(path)
    seen: set[str] = set()
    pending: list[str] = []

    def push(paths) -> None:
        for path in paths:
            if path not in seen:
                seen.add(path)
                pending.append(path)

    for path, versions in files.items():
        if any(_is_test_source(path, tree) for _, tree in versions):
            push([path])
            out.test_dirs.add(path.rpartition("/")[0])
    for path, oid in wanted:
        if (
            not path.casefold().endswith(".py")
            and oid in blobs
            and path.rsplit("/", 1)[-1] not in _CONFIG
        ):
            _doc_text(_decode_doc(blobs[oid], out), out)
    for versions in files.values():  # a doctest in any module may run (--doctest-modules)
        for _, tree in versions:
            for node in ast.walk(tree) if tree is not None else ():
                if isinstance(
                    node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef
                ):
                    _doc_text(ast.get_docstring(node, clean=False) or "", out)
    for key in list(out.named):  # config plugins and text doctests: reach what they import
        push(providers.get(key, ()))
    while pending:
        path = pending.pop()
        for raw, tree in files[path]:
            for name in _file_names(raw, tree, path, out):
                for key in _keys(name):
                    out.named.add(key)
                    push(providers.get(key, ()))


def _file_names(raw: bytes, tree: ast.AST | None, path: str, out: TestNames) -> set[str]:
    if tree is None:
        out.dynamic = out.dynamic or _pytest_loads(path)
        return set()
    names: set[str] = set()
    try:
        names |= _parse_top_level_imports(raw, path)
    except (SyntaxError, ValueError, UnicodeError, MemoryError, RecursionError):
        out.dynamic = True
    out.dynamic = out.dynamic or builds_import_name(tree)
    names |= _string_tokens(tree, out)
    plugins = _plugin_names(tree, out)
    out.strict.update(k for n in plugins for k in _keys(n))
    names |= plugins
    return names


def _decode_doc(raw: bytes, out: TestNames) -> str:
    """Text of a doctest file: UTF-16 when it says so (BOM or NUL bytes), else UTF-8."""
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff") or b"\x00" in raw[:512]:
        try:
            return raw.decode("utf-16")
        except UnicodeError:
            out.dynamic = out.dynamic or out.doc_encoding
    return raw.decode("utf-8", "replace")


def _text_of(node: ast.AST) -> tuple[str, bool] | None:
    """The text a string expression builds and whether part of it is only known at run time."""
    if isinstance(node, ast.Constant):
        if isinstance(node.value, str):
            return node.value[:_TEXT_CAP], False
        if isinstance(node.value, bytes):
            return node.value[:_TEXT_CAP].decode("latin-1"), False
        return None
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = _text_of(node.left), _text_of(node.right)
        if left is None and right is None:
            return None
        lt, rt = left or ("\0", True), right or ("\0", True)
        return lt[0] + rt[0], lt[1] or rt[1]
    if isinstance(node, ast.JoinedStr):
        text, opaque = "", False
        for part in node.values:
            piece = _text_of(part.value if isinstance(part, ast.FormattedValue) else part)
            if piece is None:
                text, opaque = text + "\0", True
            else:
                text, opaque = text + piece[0], opaque or piece[1]
        return text, opaque
    return None


def _string_tokens(tree: ast.AST, out: TestNames) -> set[str]:
    """Identifiers inside string constants, joined strings, f-strings and bytes: a name a test
    hands to a subprocess (``-m x``), ``pytest.main(['-p', 'x'])`` or ``mock.patch('x.f')`` is
    reached by import too. A string built from run-time parts inside such a call may name any
    module (dynamic)."""
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant | ast.BinOp | ast.JoinedStr):
            if (res := _text_of(node)) is not None:
                names.update(_WORD.findall(res[0]))
        elif isinstance(node, ast.Call):
            args = [*node.args, *(k.value for k in node.keywords)]
            items = [
                e for a in args for e in (a.elts if isinstance(a, ast.List | ast.Tuple) else [a])
            ]
            if any((r := _text_of(i)) is not None and r[1] for i in items):
                if _CTX.search(ast.unparse(node)[:4000]):
                    out.dynamic = True
    return names


def _doc_text(text: str, out: TestNames, record: bool = True) -> set[str]:
    names: set[str] = set()
    try:
        examples = doctest.DocTestParser().get_examples(text)
    except ValueError:
        out.dynamic = True
        return names
    for example in examples:
        try:
            names |= _parse_top_level_imports(example.source.encode(), "<doctest>")
            parsed = ast.parse(example.source)
            out.dynamic = out.dynamic or builds_import_name(parsed)
            names |= _string_tokens(parsed, out)
        except (SyntaxError, ValueError, UnicodeError, MemoryError, RecursionError):
            out.dynamic = True
    if record:
        for name in names:
            out.named.update(_keys(name))
    return names


def _plugin_names(tree: ast.AST, out: TestNames) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(tree):
        targets = node.targets if isinstance(node, ast.Assign) else [getattr(node, "target", None)]
        if not any(isinstance(t, ast.Name) and t.id == "pytest_plugins" for t in targets):
            continue
        value = getattr(node, "value", None)
        items = value.elts if isinstance(value, ast.List | ast.Tuple | ast.Set) else [value]
        for item in items:
            if isinstance(item, ast.Constant) and isinstance(item.value, str):
                names.add(item.value.split(".")[0])
            else:
                out.dynamic = True
    return names


def _read_configs(wanted, blobs, out: TestNames) -> None:
    """Plugins named by addopts and entry points in the configs."""
    for path, oid in wanted:
        leaf = path.rsplit("/", 1)[-1].casefold()
        if leaf not in _CONFIG or oid not in blobs:
            continue
        try:
            text = blobs[oid].decode("utf-8")
            if _GLOB.search(text):
                out.doc_glob = True
                out.doc_encoding = out.doc_encoding or "doctest_encoding" in text.casefold()
            if _ENV.search(text):
                out.dynamic = True  # PYTEST_ADDOPTS / PYTEST_PLUGINS set for the run
            for name in _config_plugins(leaf, text):
                out.named.update(_keys(name.split(".")[0]))
                out.strict.update(_keys(name.split(".")[0]))
        except (
            UnicodeError,
            ValueError,
            configparser.Error,
            tomllib.TOMLDecodeError,
            SyntaxError,
            TypeError,
            AttributeError,
        ):
            out.dynamic = True


def _config_plugins(leaf: str, text: str) -> list[str]:
    found: list[str] = []
    if leaf in ("tox.ini", "noxfile.py"):  # a ``pytest -p name`` command line
        found += [n for n in _DASH_P.findall(text) if n != "no"]
    if leaf == "noxfile.py":
        return found
    if leaf == "setup.py":
        if "pytest11" in text:
            for node in ast.walk(ast.parse(text)):
                if isinstance(node, ast.Constant) and isinstance(node.value, str):
                    found += _ENTRY.findall(node.value)
        return found
    if leaf.endswith(".toml"):
        data = tomllib.loads(text)
        tables = [
            data.get("tool", {}).get("pytest", {}).get("ini_options", {}),
            data.get("tool", {}).get("pytest", {}),  # native table
            data.get("pytest", {}),  # pytest.toml
        ]
        for table in tables:
            found += _addopts_plugins(table.get("addopts", "") if isinstance(table, dict) else "")
        for group in (
            data.get("project", {}).get("entry-points", {}),
            data.get("tool", {}).get("poetry", {}).get("plugins", {}),
        ):
            found += [
                str(v).split(":")[0].strip() for v in dict(group.get("pytest11", {})).values()
            ]
        return found
    parser = configparser.ConfigParser(interpolation=None, strict=False)
    parser.read_string(text)
    for section in ("pytest", "tool:pytest"):
        if parser.has_option(section, "addopts"):
            found += _addopts_plugins(parser.get(section, "addopts"))
    if parser.has_section("pytest11"):
        found += [v.split(":")[0].strip() for _, v in parser.items("pytest11")]
    for section in ("options.entry_points", "entry_points"):
        if parser.has_option(section, "pytest11"):
            found += [m.split(":")[0] for m in _ENTRY.findall(parser.get(section, "pytest11"))]
    return found


def _addopts_plugins(addopts: object) -> list[str]:
    tokens = (
        shlex.split(addopts)
        if isinstance(addopts, str)
        else [str(t) for t in (addopts if isinstance(addopts, list) else [])]
    )
    found: list[str] = []
    for i, tok in enumerate(tokens):
        if (tok.startswith("@") and (i == 0 or tokens[i - 1] not in _ARG_PREV)) or (
            tok.startswith("-c") and not tok.startswith("--")
        ):
            raise ValueError("addopts reads an argument file or another config")
        if tok.split("=")[0] in ("--config-file", "--rootdir"):
            raise ValueError("addopts names another config or rootdir")
        value = tokens[i + 1] if tok == "-p" and i + 1 < len(tokens) else ""
        if tok.startswith("-p") and tok != "-p" and not tok.startswith("--"):
            value = tok[2:]
        if value and not value.startswith("no:"):
            found.append(value)
    return found


def directory_root(directory: str, tree: dict[str, str]) -> str:
    """The directory pytest inserts for a test file in ``directory``: the first one upward with no
    ``__init__.py`` (rootdir/conftest insertion)."""
    while directory and posixpath.join(directory, "__init__.py") in tree:
        directory = directory.rpartition("/")[0]
    return directory
