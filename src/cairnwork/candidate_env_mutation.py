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


def safe_environment_mutation(node: ast.AST, module: ast.AST | None = None) -> bool:
    """Whether this statement is safe, or a module contains at least one safe statement."""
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
    if module is not None and _receiver_rebound(module, expected):
        return False
    if any(isinstance(arg, ast.Starred) for arg in call.args):
        return False
    allowed_keywords = {"value"} if method in {"setenv", "putenv"} else set()
    if method == "delenv":
        allowed_keywords = {"raising"}
    if any(keyword.arg not in allowed_keywords for keyword in call.keywords):
        return False
    if (
        method == "delenv"
        and call.keywords
        and not (
            len(call.keywords) == 1
            and isinstance(call.keywords[0].value, ast.Constant)
            and isinstance(call.keywords[0].value.value, bool)
        )
    ):
        return False
    if not call.args or not isinstance(call.args[0], ast.Constant):
        return False
    key = call.args[0].value
    if not isinstance(key, str) or _import_related(key):
        return False
    if method not in {"delenv", "unsetenv"}:
        value = (
            call.args[1]
            if len(call.args) > 1
            else next((kw.value for kw in call.keywords if kw.arg == "value"), None)
        )
        if not isinstance(value, ast.Constant) or not isinstance(value.value, str):
            return False
        if not re.fullmatch(r"[A-Za-z0-9_.,+@=-]*", value.value):
            return False
    return True


def _receiver_rebound(module: ast.AST, name: str) -> bool:
    """Whether a module binding can replace the receiver used by an allowance."""
    for part in ast.walk(module):
        if isinstance(part, ast.Delete) and any(
            isinstance(target, ast.Name) and target.id == name for target in part.targets
        ):
            return True
        if isinstance(part, ast.Name) and part.id == name and isinstance(part.ctx, ast.Store):
            return True
        if isinstance(part, (ast.Global, ast.Nonlocal)) and name in part.names:
            return True
        if isinstance(part, ast.Import) and any(alias.asname == name for alias in part.names):
            return True
        if (
            isinstance(part, ast.Import)
            and name == "os"
            and any(alias.name == "os" and alias.asname is None for alias in part.names)
        ):
            continue
        if isinstance(part, ast.ImportFrom) and any(
            alias.asname == name or (alias.asname is None and alias.name == name)
            for alias in part.names
        ):
            return True
        if (
            isinstance(part, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
            and part.name == name
        ):
            return True
        if isinstance(part, ast.arg) and part.arg == name:
            if name != "monkeypatch":
                return True
            # pytest's monkeypatch fixture parameter is the one intentional local binding.
            owner = next(
                (
                    parent
                    for parent in ast.walk(module)
                    if isinstance(parent, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and part in ast.walk(parent.args)
                ),
                None,
            )
            if owner is None:
                return True
    return False


def allowed_environment_statement(node: ast.AST, module: ast.AST | None = None) -> bool:
    """The allowance for the word scan: safe calls, and no other mutator word anywhere."""
    if not safe_environment_mutation(node, module):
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
