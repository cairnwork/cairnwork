"""Narrow safe environment mutation recognition for candidate statement scans."""

from __future__ import annotations

import ast
import re

_MUTATORS = frozenset({"setenv", "putenv", "unsetenv"})
_IMPORT_PREFIXES = (
    "PYTHON",
    "DYLD_",
    "PIP_",
    "UV_",
    "CONDA_",
    "COV_CORE_",
    "COVERAGE_",
    "LD_",
    "XDG_",
)
_IMPORT_KEYS = frozenset(
    {
        "VIRTUAL_ENV",
        "PATH",
        "LD_PRELOAD",
        "LD_LIBRARY_PATH",
        "PYTEST_ADDOPTS",
        "PYTEST_PLUGINS",
        "SITECUSTOMIZE",
        "HOME",
        "USERPROFILE",
        "APPDATA",
    }
)


def safe_environment_mutation(node: ast.AST) -> bool:
    """Whether every setenv/putenv/unsetenv call here names a literal non-import key."""
    calls = [part for part in ast.walk(node) if isinstance(part, ast.Call)]
    mutators = [
        part
        for part in ast.walk(node)
        if isinstance(part, ast.Attribute) and part.attr in _MUTATORS
    ]
    if not mutators:
        return False
    safe_calls: set[int] = set()
    for call in calls:
        if not isinstance(call.func, ast.Attribute) or call.func.attr not in _MUTATORS:
            continue
        if call.keywords or any(isinstance(arg, ast.Starred) for arg in call.args):
            return False
        if not call.args or not isinstance(call.args[0], ast.Constant):
            return False
        key = call.args[0].value
        if not isinstance(key, str) or _import_related(key):
            return False
        safe_calls.add(id(call.func))
    return all(id(attribute) in safe_calls for attribute in mutators)


def allowed_environment_statement(node: ast.AST) -> bool:
    """The allowance for the word scan: safe calls, and no other mutator word anywhere."""
    if not safe_environment_mutation(node):
        return False
    exempt = {
        id(call.func)
        for call in ast.walk(node)
        if isinstance(call, ast.Call)
        and isinstance(call.func, ast.Attribute)
        and call.func.attr in _MUTATORS
    }
    for part in ast.walk(node):
        if id(part) in exempt:
            continue
        for text in _names(part):
            if any(word in text.lower() for word in _MUTATORS):
                return False
    return True


def _names(part: ast.AST) -> list[str]:
    """Every identifier or string/bytes constant carried directly by one node."""
    out: list[str] = []
    for field in ("id", "attr", "arg", "name", "asname"):
        value = getattr(part, field, None)
        if isinstance(value, str):
            out.append(value)
    if isinstance(part, ast.Constant) and isinstance(part.value, (str, bytes)):
        out.append(part.value if isinstance(part.value, str) else part.value.decode("latin-1"))
    return out


_PLAIN_KEY = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")


def _import_related(key: str) -> bool:
    if not _PLAIN_KEY.match(key):
        return True  # empty, spaces, NUL, "=" or non-ASCII: not a plain name, keep refusing
    upper = key.upper()
    return upper in _IMPORT_KEYS or upper.startswith(_IMPORT_PREFIXES)
