"""Fail-closed side-effect checks used with the narrow serializer allowance."""

from __future__ import annotations

import ast

from cairnwork import candidate_pickle_serialization as _pickle
from cairnwork.candidate_env_mutation import allowed_environment_statement

_PURE_BUILTINS = frozenset(
    "len str int float bool tuple list dict set frozenset isinstance range "
    "enumerate zip min max sorted abs repr".split()
)
_PURE_METHODS = frozenset(
    "capitalize casefold center count endswith expandtabs find index isalnum isalpha isascii "
    "isdecimal isdigit islower isnumeric isspace istitle isupper join ljust lower lstrip "
    "partition removeprefix removesuffix replace rfind rindex rjust rpartition rsplit rstrip "
    "split splitlines startswith strip swapcase title upper zfill".split()
)
_WRITE_METHODS = frozenset(
    "write_text write_bytes copy copyfile copy2 move replace rename remove unlink mkdir rmdir "
    "makedirs removedirs symlink link truncate writelines".split()
)


def has_side_effect_surface(tree: ast.AST) -> bool:
    """Whether the complete source falls outside the auditable pure subset."""
    return not _audited_file_is_pure(tree)


def _audited_file_is_pure(tree: ast.AST) -> bool:
    """Fail closed unless every import and call has a statically local pure meaning."""
    nodes = list(ast.walk(tree))
    _pickle.mark_serializer_file(tree)
    authorized = _authorized_nodes(tree)
    if any(getattr(node, "decorator_list", []) for node in nodes):
        return False
    if any(
        isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and any(
            isinstance(part, ast.Call)
            for default in [*node.args.defaults, *node.args.kw_defaults]
            if default is not None
            for part in ast.walk(default)
        )
        for node in nodes
    ):
        return False
    if any(isinstance(node, ast.ClassDef) and node.keywords for node in nodes):
        return False
    literal_names = _literal_bindings(nodes)
    return not any(
        isinstance(node, ast.Call)
        and id(node) not in authorized
        and not _safe_call(node, literal_names, tree)
        for node in nodes
    )


def _authorized_nodes(tree: ast.AST) -> set[int]:
    """Reuse the existing statement level serializer and environment allowlists."""
    authorized: set[int] = set()
    statements = (node for node in ast.walk(tree) if isinstance(node, ast.stmt))
    for statement in statements:
        if _pickle.allowed_serialization_statement(statement, tree):
            authorized.update(
                id(part)
                for part in ast.walk(statement)
                if isinstance(part, (ast.Import, ast.ImportFrom))
                or _allowed_serialization_call(part, statement, tree)
            )
        elif allowed_environment_statement(statement, tree):
            authorized.update(
                id(part.value)
                for part in ast.walk(statement)
                if isinstance(part, ast.Expr) and isinstance(part.value, ast.Call)
            )
    return authorized


def _allowed_serialization_call(part: ast.AST, statement: ast.stmt, tree: ast.AST) -> bool:
    if not isinstance(part, ast.Call):
        return False
    if _pickle.has_serializer_call(ast.Expression(part)):
        return True
    if _pickle._is_bytes_io(part):
        return True
    if _pickle._valid_open(part, tree) and _pickle._safe_binding_statement(statement, tree):
        return True
    for candidate in ast.walk(statement):
        if not isinstance(candidate, ast.Call) or not _pickle._valid_open(candidate, tree):
            continue
        path = candidate.args[0]
        if part in ast.walk(path) and _pickle._path_leaf(path) is not None:
            return True
    return False


def _future_import(node: ast.AST) -> bool:
    return isinstance(node, ast.ImportFrom) and node.module == "__future__"


def _literal_bindings(nodes: list[ast.AST]) -> set[str]:
    names: set[str] = set()
    for node in nodes:
        if isinstance(node, ast.Assign) and _is_literal(node.value):
            names.update(target.id for target in node.targets if isinstance(target, ast.Name))
        elif isinstance(node, ast.AnnAssign) and _is_literal(node.value):
            if isinstance(node.target, ast.Name):
                names.add(node.target.id)
    return names


def _is_literal(node: ast.AST | None) -> bool:
    return isinstance(node, ast.Constant) and isinstance(node.value, (str, bytes))


def _safe_call(node: ast.Call, literal_names: set[str], tree: ast.AST) -> bool:
    func = node.func
    if isinstance(func, ast.Name):
        if _name_defined_in_call_scope(node, func.id, tree):
            return True
        return func.id in _PURE_BUILTINS and not node.keywords
    if (
        isinstance(func, ast.Attribute)
        and func.attr in _PURE_METHODS
        and func.attr not in _WRITE_METHODS
        and not node.keywords
    ):
        return True
    if (
        isinstance(func, ast.Attribute)
        and func.attr == "close"
        and isinstance(func.value, ast.Name)
        and not node.args
        and not node.keywords
    ):
        return any(
            isinstance(part, ast.Call)
            and isinstance(part.func, ast.Attribute)
            and part.func.attr == "dump"
            and _pickle._safe_dump_target(part, part, tree)
            and isinstance(dump_file := _pickle._dump_file_argument(part), ast.Name)
            and dump_file.id == func.value.id
            for part in ast.walk(tree)
        )
    return False


def _name_defined_in_call_scope(call: ast.Call, name: str, tree: ast.AST) -> bool:
    """Only treat a call as local when its own Python scope binds the called name."""
    scopes = [
        tree,
        *(
            part
            for part in ast.walk(tree)
            if isinstance(
                part,
                (
                    ast.FunctionDef,
                    ast.AsyncFunctionDef,
                    ast.ClassDef,
                    ast.Lambda,
                    ast.ListComp,
                    ast.SetComp,
                    ast.DictComp,
                    ast.GeneratorExp,
                ),
            )
        ),
    ]
    containing = [scope for scope in scopes if call in ast.walk(scope)]
    scope = min(containing, key=lambda part: sum(1 for _ in ast.walk(part)))
    bindings, globals_, nonlocals_ = _scope_names(scope)
    if name in globals_:
        return _pickle._module_name_bound(tree, name)
    if name in nonlocals_:
        parent = _parent_scope(tree, scope)
        while parent is not None:
            parent_bindings, parent_globals, parent_nonlocals = _scope_names(parent)
            if name in parent_globals:
                return _pickle._module_name_bound(tree, name)
            if name in parent_bindings and name not in parent_nonlocals:
                return True
            parent = _parent_scope(tree, parent)
        return False
    return name in bindings


def _parent_scope(tree: ast.AST, child: ast.AST) -> ast.AST | None:
    scopes = [
        tree,
        *(
            part
            for part in ast.walk(tree)
            if isinstance(
                part,
                (
                    ast.FunctionDef,
                    ast.AsyncFunctionDef,
                    ast.ClassDef,
                    ast.Lambda,
                    ast.ListComp,
                    ast.SetComp,
                    ast.DictComp,
                    ast.GeneratorExp,
                ),
            )
        ),
    ]
    parents = [scope for scope in scopes if scope is not child and child in ast.walk(scope)]
    return min(parents, key=lambda part: sum(1 for _ in ast.walk(part)), default=None)


def _scope_names(scope: ast.AST) -> tuple[set[str], set[str], set[str]]:
    """Collect local bindings without attributing nested scopes to their parents."""
    bindings: set[str] = set()
    globals_: set[str] = set()
    nonlocals_: set[str] = set()

    class ScopeVisitor(ast.NodeVisitor):
        def _visit_nested(self, part: ast.AST) -> None:
            if part is not scope:
                if isinstance(part, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    bindings.add(part.name)
                return
            self.generic_visit(part)

        def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
            self._visit_nested(node)

        def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
            self._visit_nested(node)

        def visit_ClassDef(self, node: ast.ClassDef) -> None:
            self._visit_nested(node)

        def visit_Lambda(self, node: ast.Lambda) -> None:
            self._visit_nested(node)

        def visit_ListComp(self, node: ast.ListComp) -> None:
            self._visit_nested(node)

        def visit_SetComp(self, node: ast.SetComp) -> None:
            self._visit_nested(node)

        def visit_DictComp(self, node: ast.DictComp) -> None:
            self._visit_nested(node)

        def visit_GeneratorExp(self, node: ast.GeneratorExp) -> None:
            self._visit_nested(node)

        def visit_Global(self, node: ast.Global) -> None:
            globals_.update(node.names)

        def visit_Nonlocal(self, node: ast.Nonlocal) -> None:
            nonlocals_.update(node.names)

        def visit_Name(self, node: ast.Name) -> None:
            if isinstance(node.ctx, (ast.Store, ast.Del)):
                bindings.add(node.id)

        def visit_arg(self, node: ast.arg) -> None:
            bindings.add(node.arg)

        def visit_alias(self, node: ast.alias) -> None:
            bindings.add(node.asname or node.name.split(".")[0])

        def visit_ExceptHandler(self, node: ast.ExceptHandler) -> None:
            if node.name:
                bindings.add(node.name)
            self.generic_visit(node)

        def visit_MatchAs(self, node: ast.MatchAs) -> None:
            if node.name:
                bindings.add(node.name)
            self.generic_visit(node)

        def visit_MatchStar(self, node: ast.MatchStar) -> None:
            if node.name:
                bindings.add(node.name)

        def visit_MatchMapping(self, node: ast.MatchMapping) -> None:
            if node.rest:
                bindings.add(node.rest)
            self.generic_visit(node)

    ScopeVisitor().visit(scope)
    bindings.update(_scope_argument_names(scope))
    return bindings, globals_, nonlocals_


def _scope_argument_names(scope: ast.AST) -> set[str]:
    if not isinstance(scope, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
        return set()
    args = scope.args
    names = {arg.arg for arg in [*args.posonlyargs, *args.args, *args.kwonlyargs]}
    if args.vararg:
        names.add(args.vararg.arg)
    if args.kwarg:
        names.add(args.kwarg.arg)
    return names
