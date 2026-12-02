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
    if module is not None and _receiver_rebound(module, expected, receiver):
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


def _receiver_rebound(module: ast.AST, name: str, receiver: ast.Name) -> bool:
    """Reject receiver names with any binding except a plain pytest fixture argument."""
    fixture_arg: ast.arg | None = None
    if name == "monkeypatch":
        owners = [
            n
            for n in ast.walk(module)
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and receiver in ast.walk(n)
        ]
        owner = min(owners, key=lambda n: sum(1 for _ in ast.walk(n)), default=None)
        if owner is None:
            return True
        if any(not _pytest_mark_decorator(decorator) for decorator in owner.decorator_list):
            return True
        positional = [*owner.args.posonlyargs, *owner.args.args]
        if receiver.id not in {arg.arg for arg in positional}:
            return True
        index = next(i for i, arg in enumerate(positional) if arg.arg == receiver.id)
        defaults_start = len(positional) - len(owner.args.defaults)
        if index >= defaults_start:
            return True
        fixture_arg = positional[index]
    for part in ast.walk(module):
        if isinstance(part, ast.Delete) and any(
            isinstance(target, ast.Name) and target.id == name for target in part.targets
        ):
            return True
        if (
            isinstance(part, ast.Name)
            and part.id == name
            and isinstance(part.ctx, (ast.Store, ast.Del))
        ):
            return True
        if isinstance(part, (ast.Global, ast.Nonlocal)) and name in part.names:
            return True
        if isinstance(part, ast.Import) and any(
            alias.asname == name or alias.name.split(".")[0] == name for alias in part.names
        ):
            if name == "os" and any(
                alias.name == "os" and alias.asname is None for alias in part.names
            ):
                continue
            return True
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
            if part is not fixture_arg:
                return True
        if isinstance(part, ast.ExceptHandler) and part.name == name:
            return True
        if isinstance(part, (ast.MatchAs, ast.MatchStar)) and part.name == name:
            return True
        if isinstance(part, ast.MatchMapping) and part.rest == name:
            return True
    return False


def _pytest_mark_decorator(node: ast.expr) -> bool:
    target = node.func if isinstance(node, ast.Call) else node
    valid = (
        isinstance(target, ast.Attribute)
        and isinstance(target.value, ast.Attribute)
        and target.value.attr == "mark"
        and isinstance(target.value.value, ast.Name)
        and target.value.value.id == "pytest"
    )
    if not valid:
        return False
    return not any(
        getattr(part, field, None) == "monkeypatch"
        for part in ast.walk(node)
        for field in ("id", "attr", "arg")
    ) and not any(
        isinstance(part, ast.Constant) and part.value == "monkeypatch" for part in ast.walk(node)
    )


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
