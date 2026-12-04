"""Names a test file hands over as strings (#2045): identifiers inside string constants, joined
strings, f-strings and bytes, and whether a string built at run time reaches an import."""

from __future__ import annotations

import ast
import re

_WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_CTX = re.compile(
    r"(?<![A-Za-z0-9])(?:import|patch|exec|eval|main|run|call|Popen)(?![A-Za-z0-9])|-[mp]\b",
    re.IGNORECASE,
)
_TEXT_CAP = 1 << 20


def package_prefix(node: ast.AST | None) -> bool:
    """``f"pkg.{x}"`` or ``"pkg." + x``: only a submodule of the literal package ``pkg``, which a
    changed module shadows by being ``pkg`` itself (its first word is counted as a name)."""
    if isinstance(node, ast.JoinedStr) and node.values:
        node = node.values[0]
    elif isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        node = node.left
    return (
        isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and re.match(r"[A-Za-z_]\w*\.", node.value) is not None
    )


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


def string_tokens(tree: ast.AST, out) -> set[str]:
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
            if any(
                (r := _text_of(i)) is not None and r[1] and not package_prefix(i) for i in items
            ):
                if _CTX.search(ast.unparse(node)[:4000]):
                    out.dynamic = True
    return names
