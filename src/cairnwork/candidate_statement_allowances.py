"""Per-statement allowances applied to the word scan of candidate statements (#1941, #2006).

Each narrow allowance (docstring prose, importlib.metadata version, pickle serialization, ...)
removes one statement from the word scan without widening any other. Moved out of
candidate_statements.py to keep that file under the core size cap; no behaviour change.
"""

from __future__ import annotations

import ast
from collections.abc import Callable
from dataclasses import replace
from typing import Any

from cairnwork import candidate_pickle_serialization as _pickle
from cairnwork.candidate_env_mutation import (
    allowed_environment_statement,
    safe_environment_mutation,
)
from cairnwork.candidate_import_version import has_version_import, inert_text, version_import


def path_sensitive_file(tree: ast.AST, hit: Callable[[ast.AST], bool]) -> bool:
    """Whether the file holds a narrow allowance that makes sys.path statements conflict."""
    version_present = safe_environment_mutation(tree) or has_version_import(tree, hit)
    return _pickle.mark_serializer_file(tree) or version_present


def statement_scan_hit(
    own: ast.AST,
    words: Any,
    docs_read: bool,
    hit: Callable[[ast.AST, Any], bool],
    module: ast.AST | None = None,
) -> bool:
    """The word scan of one statement after every narrow allowance."""
    if any(
        isinstance(part, ast.Attribute) and part.attr == "delenv" for part in ast.walk(own)
    ) and not allowed_environment_statement(own, module):
        return True
    scan_words = (
        words.without(b"setenv", b"delenv", b"putenv", b"unsetenv")
        if allowed_environment_statement(own, module)
        else words
    )
    scan_hit = (docs_read or not inert_text(own)) and hit(own, scan_words)  # prose (#1941)
    scan_hit = scan_hit and not version_import(own, lambda n: hit(n, words))  # G5 (R8)
    if _pickle.allowed_serialization_statement(own, module):  # N6 (#2006)
        scan_words = replace(
            words.without(b"pickle", b"marshal"),
            exact=words.exact - {"pickle", "marshal"},
        )
        scan_hit = (docs_read or not inert_text(own)) and hit(own, scan_words)
    return scan_hit
