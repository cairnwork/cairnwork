"""Narrow safe environment mutation recognition for candidate statement scans."""

from __future__ import annotations

import ast
import re

_MUTATORS = frozenset({"setenv", "delenv", "putenv", "unsetenv"})
_SAFE_EXACT_KEYS = frozenset(
    {
        "TZ",
        "LANG",
        "LANGUAGE",
        "COLUMNS",
        "LINES",
        "NO_COLOR",
        "FORCE_COLOR",
        "CLICOLOR",
        "CLICOLOR_FORCE",
        "TERM",
        "CI",
        "USER",
        "LOGNAME",
    }
)


def safe_environment_mutation(node: ast.AST) -> bool:
    """Whether every setenv/putenv/unsetenv call here names a literal non-import key."""
    if isinstance(node, ast.Module):
        return any(safe_environment_mutation(statement) for statement in node.body)
    if not isinstance(node, ast.Expr) or not isinstance(node.value, ast.Call):
        return False
    call = node.value
    if not isinstance(call.func, ast.Attribute) or call.func.attr not in _MUTATORS:
        return False
    receiver = call.func.value
    method = call.func.attr
    expected = "monkeypatch" if method in {"setenv", "delenv"} else "os"
    if not isinstance(receiver, ast.Name) or receiver.id != expected:
        return False
    if any(isinstance(arg, ast.Starred) for arg in call.args):
        return False
    if call.keywords and not (
        method == "delenv"
        and len(call.keywords) == 1
        and call.keywords[0].arg == "raising"
        and isinstance(call.keywords[0].value, ast.Constant)
        and isinstance(call.keywords[0].value.value, bool)
    ):
        return False
    if not call.args or not isinstance(call.args[0], ast.Constant):
        return False
    key = call.args[0].value
    return isinstance(key, str) and not _import_related(key)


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
    return upper not in _SAFE_EXACT_KEYS and not upper.startswith("LC_")
