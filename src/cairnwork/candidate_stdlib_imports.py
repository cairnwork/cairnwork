"""Source imports and program launches that make package members shadow top-level modules."""

from __future__ import annotations

import ast
import posixpath
import re
from collections.abc import Iterable

from cairnwork.candidate_shadow import _parse_imports, _read_source_blobs, _source_batches
from cairnwork.git_read_cap import read_git_bytes
from cairnwork.test_commit_paths import _keys


def imports_and_launchers(repo, commits: Iterable[str | None]) -> tuple[set[str], bool]:
    """Read imports and process-launch calls from candidate and test trees; unreadable is unsafe."""
    sources: dict[str, str] = {}
    for commit in filter(None, commits):
        raw = read_git_bytes(repo, "ls-tree", "-r", "-z", commit)
        for item in raw.split(b"\0"):
            if item:
                header, path = item.split(b"\t", 1)
                name = path.decode("utf-8", "surrogateescape")
                if name.casefold().endswith(".py"):
                    sources[name] = header.split(b" ")[2].decode("ascii")
    imported: set[str] = set()
    launchers = False
    for batch in _source_batches(repo, list(dict.fromkeys(sources.values()))):
        for oid, raw in _read_source_blobs(repo, batch).items():
            path = next((name for name, value in sources.items() if value == oid), "<source>")
            try:
                imported.update(
                    key
                    for name in _parse_imports(raw, path)
                    for part in name.split(".")
                    for key in _keys(part)
                )
                launchers |= _has_program_launcher(ast.parse(raw, filename=path))
            except (SyntaxError, ValueError, UnicodeError, MemoryError, RecursionError):
                return {"*"}, True
    return imported, launchers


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
            command = arg.value.strip().split(None, 1)[0].strip("'\";")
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
        command = arg.value.strip().split(None, 1)[0].strip("'\";")
        return _is_python(command)
    return True


def _is_python(command: str) -> bool:
    name = posixpath.basename(command).casefold()
    return bool(re.fullmatch(r"python(?:\d+(?:\.\d+)*)?", name))
