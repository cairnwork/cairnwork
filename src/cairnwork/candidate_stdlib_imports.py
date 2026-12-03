"""Source imports and program launches that make package members shadow top-level modules."""

from __future__ import annotations

import ast
import configparser
import posixpath
import re
import tomllib
from collections.abc import Iterable

from cairnwork.candidate_path_write import writes_import_path
from cairnwork.candidate_shadow import _read_source_blobs, _source_batches
from cairnwork.git_read_cap import read_git_bytes
from cairnwork.gitcmd import GitCommandError
from cairnwork.pytest_config_files import _CANDIDATES
from cairnwork.test_commit_paths import _keys

_CONFIGS = frozenset(name for name, _, _ in _CANDIDATES)
_CONFTEST_DOCTEST = re.compile(
    rb"doctest[-_]?modules|doctest[-_]?glob|DoctestModule|DoctestTextfile|_pytest\.doctest"
    rb"|pytest_collect_file|pytest_collect_directory|pytest_pycollect_makemodule",
    re.IGNORECASE,
)


def imports_and_launchers(repo, commits: Iterable[str | None]) -> tuple[dict[str, set[str]], bool]:
    """Read imports and process-launch calls from candidate and test trees; unreadable is unsafe."""
    sources: dict[str, tuple[str, bool]] = {}
    commit_list = list(dict.fromkeys(filter(None, commits)))
    for index, commit in enumerate(commit_list):
        raw = read_git_bytes(repo, "ls-tree", "-r", "-z", commit)
        is_test_commit = index > 0
        for item in raw.split(b"\0"):
            if item:
                header, path = item.split(b"\t", 1)
                name = path.decode("utf-8", "surrogateescape")
                if name.casefold().endswith(".py"):
                    oid = header.split(b" ")[2].decode("ascii")
                    if not is_test_commit or name not in sources or sources[name][0] != oid:
                        sources[name] = (oid, is_test_commit)
    imported: dict[str, set[str]] = {}
    launchers = False
    for batch in _source_batches(repo, list(dict.fromkeys(oid for oid, _ in sources.values()))):
        for oid, raw in _read_source_blobs(repo, batch).items():
            for path, (source_oid, is_test) in sources.items():
                if source_oid != oid:
                    continue
                try:
                    tree = ast.parse(raw, filename=path)
                    names = set()
                    for node in ast.walk(tree):
                        if isinstance(node, ast.Import):
                            names.update(alias.name.split(".", 1)[0] for alias in node.names)
                        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                            names.add(node.module.split(".", 1)[0])
                    imported[path] = {key for name in names for key in _keys(name)}
                    launchers |= _has_program_launcher(tree)
                    if is_test:
                        launchers |= writes_import_path(raw)
                except (SyntaxError, ValueError, UnicodeError, MemoryError, RecursionError):
                    return {"*": {"*"}}, True
    return imported, launchers


def pytest_unknown_launcher(repo, commit: str, paths: dict[str, str]) -> bool:
    """Custom pytest collection can execute source formats this scanner cannot parse."""
    defaults = {"test_*.py", "*_test.py"}
    for path in sorted(paths):
        leaf = path.rsplit("/", 1)[-1].casefold()
        if leaf not in _CONFIGS:
            continue
        try:
            text = read_git_bytes(repo, "cat-file", "blob", f"{commit}:{path}").decode("utf-8")
            options = (
                _toml_pytest_options(text) if leaf.endswith(".toml") else _ini_pytest_options(text)
            )
        except (
            GitCommandError,
            OSError,
            UnicodeError,
            ValueError,
            configparser.Error,
            tomllib.TOMLDecodeError,
        ):
            return True
        for table in options:
            patterns = table.get("python_files", "test_*.py *_test.py")
            if isinstance(patterns, list):
                patterns = " ".join(patterns)
            if not isinstance(patterns, str) or set(patterns.split()) != defaults:
                return True
            addopts = table.get("addopts", "")
            if _has_doctest_addopts(addopts):
                return True
            if table.get("doctest_glob"):
                return True
    return False


def _has_doctest_addopts(addopts: object) -> bool:
    """Recognize doctest flags in pytest's string and TOML-list addopts forms."""
    if isinstance(addopts, list):
        if not all(isinstance(option, str) for option in addopts):
            return True
        addopts = " ".join(addopts)
    elif not isinstance(addopts, str):
        return bool(addopts)
    return bool(re.search(r"--doctest-(?:glob|modules)(?![\w-])|\bdoctest_glob\s*=", addopts))


def _toml_pytest_options(text: str) -> list[dict]:
    doc = tomllib.loads(text)
    tool = doc.get("tool", {})
    if not isinstance(tool, dict):
        return [{}]
    pytest = tool.get("pytest", {})
    if not isinstance(pytest, dict):
        return [{}]
    return [
        table
        for table in (doc.get("pytest", {}), pytest, pytest.get("ini_options", {}))
        if isinstance(table, dict)
    ]


def _ini_pytest_options(text: str) -> list[dict]:
    parser = configparser.RawConfigParser()
    parser.read_string(text)
    return [
        dict(parser.items(section))
        for section in ("pytest", "tool:pytest")
        if parser.has_section(section)
    ]


def _has_program_launcher(tree: ast.AST) -> bool:
    """Recognize Python launches; unrelated programs cannot expose a Python import root."""
    launchers = {
        "subprocess": {"run", "call", "check_call", "check_output", "Popen"},
        "os": {
            "system",
            "popen",
            "posix_spawn",
            "posix_spawnp",
            "execv",
            "execve",
            "execvp",
            "execvpe",
            "execl",
            "execle",
            "execlp",
            "execlpe",
        },
        "runpy": {"run_module", "run_path"},
    }
    aliases: dict[str, tuple[str, str | None]] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                module = alias.name.split(".", 1)[0]
                if module in launchers:
                    aliases[alias.asname or module] = (module, None)
        elif isinstance(node, ast.ImportFrom) and node.module in launchers:
            for alias in node.names:
                if alias.name in launchers[node.module]:
                    aliases[alias.asname or alias.name] = (node.module, alias.name)
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        if isinstance(node.func, ast.Name):
            if node.func.id in aliases:
                module, function = aliases[node.func.id]
                if module == "runpy" or _call_launches_python(node, module, function):
                    return True
        elif isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name):
            module = aliases.get(node.func.value.id)
            if module and module[1] is None and node.func.attr in launchers[module[0]]:
                if module[0] == "runpy" or _call_launches_python(node, *module):
                    return True
    return False


def _call_launches_python(call: ast.Call, module: str, function: str | None) -> bool:
    """Explicit non-Python executables are irrelevant; unknown commands fail closed."""
    if module == "os" and function in {"system", "popen"}:
        arg = call.args[0] if call.args else None
        if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
            words = arg.value.strip().split(None, 1)
            if not words:
                return True
            command = words[0].strip("'\";")
            return _is_python(command)
        return True
    arg = call.args[0] if call.args else None
    if isinstance(arg, (ast.List, ast.Tuple)) and arg.elts:
        first = arg.elts[0]
        if isinstance(first, ast.Constant) and isinstance(first.value, str):
            # Any Python launch may put a package directory on sys.path
            # (script dir, cwd for -m/-c), so it stays fail-closed.
            return _is_python(first.value)
        return True
    if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
        words = arg.value.strip().split(None, 1)
        if not words:
            return True
        command = words[0].strip("'\";")
        return _is_python(command)
    return True


def _is_python(command: str) -> bool:
    name = posixpath.basename(command).casefold()
    return bool(re.fullmatch(r"python(?:\d+(?:\.\d+)*)?", name))
