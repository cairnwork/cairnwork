"""String and docstring handling for ``candidate_statements`` (#1954): which strings in a
statement name no import machinery, so that a substring machinery word in them is no hit."""

from __future__ import annotations

import ast
import copy
import re
import textwrap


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


def _runnable(text: str, words: tuple[bytes, ...] = ()) -> bool:
    """Whether the text, or one of its lines, once backticks and end punctuation are taken off,
    parses as Python (``not executable``, ``executable.x``, ``x or executable``): a consumer in
    another file may ``eval``, ``exec`` or ``compile`` a ``__doc__`` or a module string, and a
    valid expression runs. Only text that does not parse (real prose) may be blanked (#1978).
    With ``words``, a line counts only if it holds one of them."""
    for part in (textwrap.dedent(text), *text.splitlines()):
        if words and not has_word(part, words):
            continue
        bare = textwrap.dedent(part).strip()
        plain = bare.replace("`", "")
        for variant in (bare, plain, plain.strip(".,;:!?'\" ")):
            if not variant:
                continue
            try:
                ast.parse(variant)
            except (SyntaxError, ValueError):
                continue
            except (RecursionError, MemoryError):
                pass
            return True
    return False


def bare_strings(node: ast.AST) -> set[int]:
    """Ids of strings that are statements of their own (docstrings): they name nothing."""
    return {
        id(sub.value) for sub in ast.walk(node) if isinstance(sub, ast.Expr) and _is_str(sub.value)
    }


def prose_docstrings(node: ast.AST) -> set[int]:
    """Ids of docstrings that are one line of plain prose: only these may hold a whole word
    (``"we compile and eval the rules"``). A doctest example (``>>> exec(1)`` has code
    punctuation), a multi-line docstring or a code-like line is hot as on main, since a doctest
    run or a ``__doc__`` read runs it."""
    return {
        id(sub.value)
        for sub in ast.walk(node)
        if isinstance(sub, ast.Expr)
        and isinstance(sub.value, ast.Constant)
        and isinstance(sub.value.value, str)
        and _prose(sub.value.value.strip())
        and not _runnable(sub.value.value)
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


_MACHINERY_NAMES = (
    "patch", "import", "reload", "spec_from", "makepyfile", "exec", "eval", "compile",
    "getattr", "setattr", "delattr", "vars", "globals", "locals", "breakpoint",
    "locate", "get_field", "formatter", "resolve", "getsource", "get_docstring", "render_doc",
    "__file__",
)  # fmt: skip
# Hot words that only reach a child process; a string holding any other word stays hot (#1978).
_PROSE_WORDS = frozenset({b"executable", b"setenv"})
_DOC_NAMES = ("__doc__", "getdoc")
# Methods that receive a compared or tested operand: a custom one runs code on the "prose" string.
_COMPARE_METHODS = frozenset(
    {"__eq__", "__ne__", "__lt__", "__le__", "__gt__", "__ge__"}
    | {"__contains__", "__iter__", "__getitem__"}
)


def file_gate(tree: ast.Module) -> tuple[bool, bool]:
    """(strings, docs): whether strings that name nothing, and docstrings, may be blanked.
    The whole file goes back to main's string rules when any name in it could patch, load,
    run or look up machinery (``mock.patch``, ``patch.dict``, ``import_module``, ``reload``,
    ``spec_from_file_location``, ``__import__``, ``makepyfile``, exec, compile, getattr ...),
    and docstrings stay when the file reads a ``__doc__`` (the text may be used as data).
    A file that defines, assigns or names a comparison or containment method (``__eq__``,
    ``__contains__`` ...) is also back on main's rules: the method runs on the compared string."""
    methods = any(
        (
            isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name in _COMPARE_METHODS
        )
        or (isinstance(node, ast.Attribute) and node.attr in _COMPARE_METHODS)
        or (isinstance(node, ast.Name) and node.id in _COMPARE_METHODS)
        or (isinstance(node, ast.Constant) and node.value in _COMPARE_METHODS)
        for node in ast.walk(tree)
    )
    names = [
        name.lower()
        for node in ast.walk(tree)
        for name in (
            [node.id]
            if isinstance(node, ast.Name)
            else [node.attr]
            if isinstance(node, ast.Attribute)
            else [alias.name for alias in node.names]
            if isinstance(node, (ast.Import, ast.ImportFrom))
            else []
        )
    ]
    strings = not methods and not any(word in name for name in names for word in _MACHINERY_NAMES)
    return strings, strings and not any(name in _DOC_NAMES for name in names)


def sub_hit(node: ast.AST, sub: tuple[bytes, ...], strings: bool, docs: bool) -> bool:
    """A substring word in the code, once strings that name nothing are blanked (#1954); main's
    plain scan when ``strings`` is off. ``docs`` says docstrings may be blanked. A string that
    holds any word but the few prose-able ones (``_PROSE_WORDS``) is never blanked: a name
    (``meta_path``, ``runpy``, ``__dict__``) in a string can be resolved at run time."""
    if not strings:
        return has_word(ast.unparse(node), sub)
    keep = tuple(w for w in sub if w not in _PROSE_WORDS)
    bare, operands, args = bare_strings(node), _operand_strings(node), _call_arg_strings(node)
    copied = copy.deepcopy(node)
    for old, new in zip(ast.walk(node), ast.walk(copied), strict=True):
        if isinstance(old, ast.Constant) and isinstance(new, ast.Constant):
            value = old.value
            if not isinstance(value, (str, bytes)):
                continue
            text = value if isinstance(value, str) else value.decode("latin-1")
            raw = text.encode("utf-8", "surrogatepass")
            if (
                has_word(text, sub)
                and not any(w in raw for w in keep)
                and not _runnable(text, sub)
                and (
                    (id(old) in bare and docs)
                    or (
                        id(old) not in args
                        and not (_DOTTED.search(text) and has_word(text, sub))
                        and not (id(old) in operands and _IMPORT_STMT.search(text))
                        and (id(old) in operands or _prose(text))
                    )
                )
            ):
                new.value = type(value)()
    return has_word(ast.unparse(copied), sub)
