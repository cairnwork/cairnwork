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
_DOTTED = re.compile(r"\w\.\w")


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


def _call_arg_strings(node: ast.AST) -> set[int]:
    """Ids of strings anywhere inside a call's arguments: a string handed to a call may be a
    name or code for it (``getattr(sys, "modules")``), however prose-like it reads."""
    found: set[int] = set()
    for sub in ast.walk(node):
        if isinstance(sub, ast.Call):
            for arg in (*sub.args, *(kw.value for kw in sub.keywords)):
                found.update(id(part) for part in ast.walk(arg) if _is_str(part))
    return found


def _bare_calls(tree: ast.Module) -> tuple[set[int], set[str]]:
    """Ids of ``f()`` / ``x.f()`` callee nodes that pass nothing, and every name a function
    could be reached by anywhere else (any other reference, or a string equal to the name)."""
    quiet = {
        id(node.func)
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and not node.args and not node.keywords
    }
    loose: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and id(node) not in quiet:
            loose.add(node.id)
        elif isinstance(node, ast.Attribute) and id(node) not in quiet:
            loose.add(node.attr)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            loose.add(node.value)
    return quiet, loose


def _scope_nodes(func: ast.AST):
    """The nodes of a function body without those of nested defs, lambdas and classes."""
    stack = list(getattr(func, "body", []))
    while stack:
        node = stack.pop()
        yield node
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
            stack.extend(ast.iter_child_nodes(node))


def _copied_loads(tree: ast.Module) -> set[int]:
    """Ids of attributes that are the one argument of ``dict(...)`` / ``list(...)``, when the
    file never rebinds either name."""
    rebound = {
        name
        for node in ast.walk(tree)
        for name in (
            [node.arg]
            if isinstance(node, ast.arg)
            else [node.id]
            if isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Load)
            else [node.name]
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
            else [(a.asname or a.name).split(".")[0] for a in node.names]
            if isinstance(node, (ast.Import, ast.ImportFrom))
            else []
        )
    }
    return {
        id(call.args[0])
        for call in ast.walk(tree)
        if isinstance(call, ast.Call)
        and isinstance(call.func, ast.Name)
        and call.func.id in ("dict", "list")
        and call.func.id not in rebound
        and len(call.args) == 1
        and not call.keywords
    }


def own_dict_loads(tree: ast.Module, own: frozenset[str]) -> frozenset[int]:
    """Ids of ``self.__dict__`` / ``cls.__dict__`` loads that are the only argument of a
    ``dict(...)`` / ``list(...)`` copy, in a method that is only ever called as ``x.f()`` with
    nothing passed: its ``self`` cannot be ``sys`` or any other module. A def outside a class,
    a staticmethod, a method also reached by reference, by string or with arguments, a nested
    def, and a read kept in a name or handed on are all left alone (they stay hits)."""
    _, loose = _bare_calls(tree)
    copied = _copied_loads(tree)
    found: set[int] = set()
    for cls in ast.walk(tree):
        if not isinstance(cls, ast.ClassDef):
            continue
        for func in cls.body:
            if not isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            first = [*func.args.posonlyargs, *func.args.args][:1]
            decorated = any(
                not (isinstance(deco, ast.Name) and deco.id == "classmethod")
                for deco in func.decorator_list
            )
            if not first or first[0].arg not in own or func.name in loose or decorated:
                continue
            for sub in _scope_nodes(func):
                if (
                    isinstance(sub, ast.Attribute)
                    and sub.attr == "__dict__"
                    and isinstance(sub.ctx, ast.Load)
                    and isinstance(sub.value, ast.Name)
                    and sub.value.id == first[0].arg
                    and id(sub) in copied
                ):
                    found.add(id(sub))
    return frozenset(found)


def _own_dict_reads(node: ast.AST, loads: frozenset[int]) -> set[int]:
    """The vetted loads inside ``node`` that are not the receiver of an attribute, call or
    subscript (``dict(self.__dict__)``, not ``self.__dict__.update(x)``)."""
    reads = {id(sub) for sub in ast.walk(node) if id(sub) in loads}
    for sub in ast.walk(node):
        if isinstance(sub, (ast.Attribute, ast.Subscript)):
            reads.discard(id(sub.value))
    return reads


def sub_hit(node: ast.AST, sub: tuple[bytes, ...], own: frozenset[int]) -> bool:
    """A substring word in the code, once strings that name nothing are blanked (#1954)."""
    strong = tuple(w for w in sub if b"." in w or b" " in w)
    docs, operands, args = bare_strings(node), _operand_strings(node), _call_arg_strings(node)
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
                id(old) not in args
                and not any(w in raw for w in strong)
                and not (_DOTTED.search(text) and has_word(text, sub))
                and not (id(old) in operands and _IMPORT_STMT.search(text))
                and (id(old) in operands or _prose(text))
            ):
                new.value = type(value)()
        elif isinstance(new, ast.Attribute) and id(old) in reads:
            new.attr = "state"
    return has_word(ast.unparse(copied), sub)
