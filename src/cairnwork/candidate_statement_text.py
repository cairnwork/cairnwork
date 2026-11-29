"""String and docstring handling for ``candidate_statements`` (#1954): which strings in a
statement name no import machinery, so that a substring machinery word in them is no hit."""

from __future__ import annotations

import ast
import copy
import re


def has_word(text: str, words: tuple[bytes, ...]) -> bool:
    raw = text.encode("utf-8", "surrogatepass")
    return any(word in raw for word in words)


_CODE_CHARS = frozenset("()[]{}=;:\n\r\t'\"\\`")
_IMPORT_STMT = re.compile(r"\b(?:import|from)\s")


def _is_str(node: ast.AST) -> bool:
    return isinstance(node, ast.Constant) and isinstance(node.value, (str, bytes))


def _prose(text: str) -> bool:
    """Words with blanks between them: no code punctuation and no import statement."""
    return (
        any(c.isspace() for c in text)
        and not _CODE_CHARS & set(text)
        and not _IMPORT_STMT.search(text)
    )


def bare_strings(node: ast.AST) -> set[int]:
    """Ids of strings that are statements of their own (docstrings): they name nothing."""
    return {
        id(sub.value) for sub in ast.walk(node) if isinstance(sub, ast.Expr) and _is_str(sub.value)
    }


def _operand_strings(node: ast.AST) -> set[int]:
    """Ids of comparison operands (also inside a tuple, list or set) and assigned values."""
    found: set[int] = set()
    for sub in ast.walk(node):
        if isinstance(sub, ast.Compare):
            for operand in (sub.left, *sub.comparators):
                parts = operand.elts if isinstance(operand, (ast.Tuple, ast.List, ast.Set)) else []
                found.update(id(part) for part in (operand, *parts))
        elif isinstance(sub, (ast.Assign, ast.AnnAssign)) and sub.value is not None:
            found.add(id(sub.value))
    return found


def _own_dict_reads(node: ast.AST, own: frozenset[str]) -> set[int]:
    """Ids of ``self.__dict__`` / ``cls.__dict__`` loads that are not the receiver of an
    attribute, call or subscript (``dict(self.__dict__)``, not ``self.__dict__.update(x)``)."""
    reads = {
        id(sub)
        for sub in ast.walk(node)
        if isinstance(sub, ast.Attribute)
        and sub.attr == "__dict__"
        and isinstance(sub.ctx, ast.Load)
        and isinstance(sub.value, ast.Name)
        and sub.value.id in own
    }
    for sub in ast.walk(node):
        if isinstance(sub, (ast.Attribute, ast.Subscript)):
            reads.discard(id(sub.value))
    return reads


def sub_hit(node: ast.AST, sub: tuple[bytes, ...], own: frozenset[str]) -> bool:
    """A substring word in the code, once strings that name nothing are blanked (#1954)."""
    strong = tuple(w for w in sub if b"." in w or b" " in w)
    docs, operands = bare_strings(node), _operand_strings(node)
    reads = _own_dict_reads(node, own)
    copied = copy.deepcopy(node)
    for old, new in zip(ast.walk(node), ast.walk(copied), strict=True):
        if isinstance(old, ast.Constant) and isinstance(new, ast.Constant):
            value = old.value
            if not isinstance(value, (str, bytes)):
                continue
            text = value if isinstance(value, str) else value.decode("latin-1")
            raw = text.encode("utf-8", "surrogatepass")
            if id(old) in docs or (
                not any(w in raw for w in strong) and (id(old) in operands or _prose(text))
            ):
                new.value = type(value)()
        elif isinstance(new, ast.Attribute) and id(old) in reads:
            new.attr = "state"
    return has_word(ast.unparse(copied), sub)
