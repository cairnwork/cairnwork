"""Working-directory changes that stay harmless next to a shadow file (#2053 r4): a chdir into
pytest's tmp_path or the test file's own directory. Used by candidate_sys_path.py."""

from __future__ import annotations

import ast

# A chdir into pytest's ``tmp_path`` (a fixture outside the repo) is no redirect to a shadow file
# (#2053 r4). Only that exact form is exempt, and only in a file that binds none of the names it
# depends on and writes no file: a rebound name, a defaulted parameter or a write makes the whole
# file count as before.
_FIXTURE_NAMES = frozenset({"os", "monkeypatch", "tmp_path", "__file__"})
_WRITE_WORDS = frozenset(
    {
        "write", "write_text", "write_bytes", "writelines", "open", "mkdir", "makedirs", "touch",
        "copy", "copy2", "copyfile", "copyfileobj", "copytree", "symlink_to", "hardlink_to",
        "rename", "replace", "NamedTemporaryFile", "TemporaryFile", "SpooledTemporaryFile",
        "mkstemp", "mkdtemp", "dump", "save", "savefig", "link", "symlink", "chmod",
    }
)  # fmt: skip


def fixture_chdir_calls(text: str, dir_clear: bool) -> int:
    """Number of ``os.chdir(tmp_path)`` / ``monkeypatch.chdir(tmp_path)`` calls that the file
    may keep without a redirect signal. Zero when the file cannot be vetted (fail closed)."""
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError, MemoryError, RecursionError):
        return 0
    if _fixture_names_rebound(tree):
        return 0
    return sum(1 for node in ast.walk(tree) if _is_tmp_path_chdir(node, dir_clear))


def _fixture_names_rebound(tree: ast.AST) -> bool:
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id in _FIXTURE_NAMES:
            if not isinstance(node.ctx, ast.Load):
                return True
        elif isinstance(node, (ast.Global, ast.Nonlocal)) and _FIXTURE_NAMES & set(node.names):
            return True
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                bound = (alias.asname or alias.name).split(".")[0]
                if bound in _FIXTURE_NAMES and not (
                    isinstance(node, ast.Import) and bound == "os" and alias.asname is None
                ):
                    return True
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if node.name in _FIXTURE_NAMES:
                return True
        elif isinstance(node, ast.ExceptHandler) and node.name in _FIXTURE_NAMES:
            return True
        elif isinstance(node, ast.arg) and node.arg in ("os", "__file__"):
            return True
        elif isinstance(node, ast.Attribute) and node.attr in _WRITE_WORDS:
            return True
        elif isinstance(node, ast.Name) and node.id in _WRITE_WORDS:
            return True
        elif isinstance(node, ast.arguments):
            params = [*node.posonlyargs, *node.args]
            defaulted = params[len(params) - len(node.defaults) :]
            defaulted += [
                a for a, d in zip(node.kwonlyargs, node.kw_defaults, strict=True) if d is not None
            ]
            if any(a.arg in _FIXTURE_NAMES for a in defaulted):
                return True
    return False


def _is_tmp_path_chdir(node: ast.AST, dir_clear: bool) -> bool:
    if not (isinstance(node, ast.Call) and not node.keywords and len(node.args) == 1):
        return False
    func = node.func
    if not (
        isinstance(func, ast.Attribute)
        and func.attr == "chdir"
        and isinstance(func.value, ast.Name)
        and func.value.id in ("os", "monkeypatch")
    ):
        return False
    arg = node.args[0]
    if isinstance(arg, ast.Name) and arg.id == "tmp_path":
        return True
    return dir_clear and _is_dirname_of_file(arg)


def _is_dirname_of_file(node: ast.AST) -> bool:
    """``os.path.dirname(__file__)``: the directory the file itself sits in."""
    return (
        isinstance(node, ast.Call)
        and not node.keywords
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "dirname"
        and isinstance(node.func.value, ast.Attribute)
        and node.func.value.attr == "path"
        and isinstance(node.func.value.value, ast.Name)
        and node.func.value.value.id == "os"
        and len(node.args) == 1
        and isinstance(node.args[0], ast.Name)
        and node.args[0].id == "__file__"
    )
