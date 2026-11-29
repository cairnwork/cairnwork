"""File writers reached without a direct call: from-import, value use, getattr, dynamic load.

Complements ``candidate_alias_writes`` (#1718, #1750, #1485, #1349, #1350, #1310). A per-file
syntactic check is a hurdle, not the boundary (the sandbox is), so every rule here only ever adds
a refusal and is cheap enough not to refuse ordinary code. ``subprocess`` writers (``cp``) are a
documented residual left to the sandbox (docs/SECURITY.md). Kept free of imports from
``candidate_alias_writes`` so the two modules do not form a cycle.
"""

from __future__ import annotations

import ast
from collections.abc import Sequence

from cairnwork.candidate_alias_dynamic import has_dynamic_entry, name_in_text_position

AMBIGUOUS = "\0ambiguous_module"
LEGACY_PREFIX = "\0legacy_module_alias:"
STAR_OS = "\0star_os"
LOADER_PREFIX = "\0loader:"
IMPORTED_PREFIX = "\0imported:"
STAR_PREFIX = "\0star_writer:"
PATH_CLASS_PREFIX = "\0pathlib_class:"
BENIGN_PREFIX = "\0benign_ref:"
_READ_MODES = frozenset({"r", "rb", "rt", "rU"})
PATH_INSTANCE_PREFIX = "\0pathlib_instance:"
PATH_CLASSES = frozenset({"Path", "PurePath", "PosixPath", "WindowsPath"})

WRITER_ATTRS = frozenset(
    {
        "write_text",
        "write_bytes",
        "copyfile",
        "copy",
        "copy2",
        "copytree",
        "move",
        "rename",
        "replace",
        "symlink",
        "link",
        "extract",
        "extractall",
        "touch",
        "FileIO",
        "NamedTemporaryFile",
        "copyfileobj",
    }  # fmt: skip
)
# Constructors and openers that write depending on arguments: refused as a value.
OPENER_ATTRS = frozenset({"GzipFile", "BZ2File", "LZMAFile", "ZipFile", "fdopen"})
OPEN_MODULES = frozenset(
    {"os", "shelve", "dbm", AMBIGUOUS}
    | {"io", "builtins", "codecs", "gzip", "bz2", "lzma", "tarfile"}
)
FROM_MODULES = frozenset({"shutil", "os", "tempfile"})
_LOADERS = frozenset({"import_module", "__import__"})
_WRITER_MODULES = frozenset(
    {"os", "io", "builtins", "gzip", "bz2", "lzma", "codecs", "tarfile", "shelve", "dbm"}
    | {"zipfile", "shutil", "tempfile", "pathlib"}
)


def imported_writer_names(tree: ast.Module) -> frozenset[str]:
    """Names a ``from`` import binds to a file writer (``from shutil import copy``), plus marks
    for ``from os import *`` and for an imported module loader (``import_module as im``)."""
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name if alias.asname else alias.name.split(".")[0]
                if root in _WRITER_MODULES:
                    names.add(IMPORTED_PREFIX + (alias.asname or root))
        if not isinstance(node, ast.ImportFrom) or node.level != 0:
            continue
        for alias in node.names:
            bound = alias.asname or alias.name
            if alias.name == "*" and node.module == "os":
                names.add(STAR_OS)
                names.update(STAR_PREFIX + attr for attr in WRITER_ATTRS - {"FileIO"})
            elif alias.name == "*" and node.module in FROM_MODULES:
                names.update(STAR_PREFIX + attr for attr in WRITER_ATTRS - {"FileIO"})
            elif node.module in FROM_MODULES and alias.name in WRITER_ATTRS - {"FileIO"}:
                names.add(bound)
            elif node.module == "pathlib" and alias.name in PATH_CLASSES:
                names.add(PATH_CLASS_PREFIX + bound)
            elif alias.name in _LOADERS and node.module in {"importlib", "builtins"}:
                names.add(LOADER_PREFIX + bound)
    _follow_path_class_aliases(tree, names)
    _follow_path_instances(tree, names)
    names.update(_benign_references(tree))
    return frozenset(names)


def _position(node: ast.AST) -> str:
    return f"{getattr(node, 'lineno', 0)}:{getattr(node, 'col_offset', 0)}"


def _reads_only(call: ast.Call, name: str) -> bool:
    """``r('f', 'r')``: a call of the bound name with an explicit literal read mode."""
    mode = call.args[1] if len(call.args) > 1 else None
    return (
        isinstance(call.func, ast.Name)
        and call.func.id == name
        and not call.keywords
        and not any(isinstance(a, ast.Starred) for a in call.args)
        and isinstance(mode, ast.Constant)
        and mode.value in _READ_MODES
    )


def _benign_references(tree: ast.AST) -> set[str]:
    """``orig = Path.write_text`` that nothing uses, and ``r = io.open`` only ever called with a
    literal read mode: a bare reference that cannot write. Judged over the whole module, keyed by
    the position of the attribute. Any other use of the name keeps the value refusal."""
    if has_dynamic_entry(tree):
        return set()  # a string can name the binding: no exemption anywhere in the module
    nodes = list(ast.walk(tree))
    marks: set[str] = set()
    for node in nodes:
        if not (
            isinstance(node, ast.Assign)
            and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
            and isinstance(node.value, ast.Attribute)
            and node.value.attr in WRITER_ATTRS | {"open"}
        ):
            continue
        name = node.targets[0].id
        mode_ids = frozenset(
            id(n.args[1]) for n in nodes if isinstance(n, ast.Call) and _reads_only(n, name)
        )
        if name_in_text_position(tree, name, mode_ids):
            continue
        stores = [n for n in nodes if isinstance(n, ast.Name) and n.id == name]
        if sum(isinstance(n.ctx, ast.Store) for n in stores) != 1:
            continue
        loads = {id(n) for n in stores if isinstance(n.ctx, ast.Load)}
        calls = [n for n in nodes if isinstance(n, ast.Call) and _reads_only(n, name)]
        if not loads or (node.value.attr == "open" and loads == {id(c.func) for c in calls}):
            marks.add(BENIGN_PREFIX + _position(node.value))
    return marks


def _is_path_class_value(node: ast.AST, names: set[str]) -> bool:
    if isinstance(node, ast.Name):
        return PATH_CLASS_PREFIX + node.id in names
    return (
        isinstance(node, ast.Attribute)
        and node.attr in PATH_CLASSES
        and isinstance(node.value, ast.Name)
        and IMPORTED_PREFIX + node.value.id in names
    )


def _follow_path_class_aliases(tree: ast.AST, names: set[str]) -> None:
    """``A = Path``, ``B = A``, ``A = pathlib.Path``: the new name is the class too."""
    while True:
        before = len(names)
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and _is_path_class_value(node.value, names):
                names.update(
                    PATH_CLASS_PREFIX + t.id for t in node.targets if isinstance(t, ast.Name)
                )
            elif (
                isinstance(node, ast.AnnAssign)
                and isinstance(node.target, ast.Name)
                and node.value is not None
                and _is_path_class_value(node.value, names)
            ):
                names.add(PATH_CLASS_PREFIX + node.target.id)
        if len(names) == before:
            return


def _is_path_instance_value(node: ast.AST, names: set[str]) -> bool:
    """``Path('x')``, ``p / 'y'``, ``q`` where ``q`` already holds a Path instance."""
    if isinstance(node, ast.Call):
        return _is_path_class_value(node.func, names)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
        return _is_path_instance_value(node.left, names)
    return isinstance(node, ast.Name) and PATH_INSTANCE_PREFIX + node.id in names


def _follow_path_instances(tree: ast.AST, names: set[str]) -> None:
    """A name that is ever bound to a Path instance counts as one at every use (fail closed:
    one Path binding among several is enough), so ``w = p.open; w('w')`` is seen as a write."""
    while True:
        before = len(names)
        for node in ast.walk(tree):
            targets: Sequence[ast.expr]
            if isinstance(node, ast.Assign):
                targets, value = node.targets, node.value
            elif isinstance(node, ast.AnnAssign) and node.value is not None:
                targets, value = [node.target], node.value
            elif isinstance(node, ast.NamedExpr):
                targets, value = [node.target], node.value
            else:
                continue
            if _is_path_instance_value(value, names):
                names.update(
                    PATH_INSTANCE_PREFIX + t.id for t in targets if isinstance(t, ast.Name)
                )
        if len(names) == before:
            return


def _resolved(name: str, modules: dict[str, str]) -> str | None:
    value = modules.get(name)
    return None if value is None else value.removeprefix(LEGACY_PREFIX)


def _module_name(node: ast.AST, modules: dict[str, str], names: frozenset[str]) -> bool:
    """An imported module name, rebound or not: a name bound by import is judged as a module."""
    return isinstance(node, ast.Name) and (node.id in modules or IMPORTED_PREFIX + node.id in names)


def _path_class(node: ast.AST, modules: dict[str, str], names: frozenset[str]) -> bool:
    """``Path``, ``pathlib.Path`` or an instance ``Path('x')``: its methods are file writers."""
    if isinstance(node, ast.Call):
        return _path_class(node.func, modules, names)
    if isinstance(node, ast.Name):
        return PATH_CLASS_PREFIX + node.id in names or PATH_INSTANCE_PREFIX + node.id in names
    return (
        isinstance(node, ast.Attribute)
        and node.attr in PATH_CLASSES
        and _module_name(node.value, modules, names)
    )


def _is_loader(func: ast.AST, names: frozenset[str]) -> bool:
    if isinstance(func, ast.Attribute):
        return func.attr in _LOADERS
    return isinstance(func, ast.Name) and (func.id in _LOADERS or LOADER_PREFIX + func.id in names)


def _loads_writer_module(call: ast.Call, names: frozenset[str]) -> bool:
    """``importlib.import_module('shutil')``, ``__import__(name)``: the module is not a plain
    import, so the call detector never learns which writers it hands out."""
    if not _is_loader(call.func, names) or not call.args:
        return False
    first = call.args[0]
    if isinstance(first, ast.Constant) and isinstance(first.value, str):
        return first.value.split(".")[0] in _WRITER_MODULES
    return True


def _reflects_module(call: ast.Call, modules: dict[str, str], names: frozenset[str]) -> bool:
    """``getattr(shutil, 'copy')``, ``setattr(gzip, 'open', f)``, ``vars(gzip)``."""
    func = call.func
    if not isinstance(func, ast.Name) or not call.args:
        return False
    target = call.args[0]
    on_module = (
        _module_name(target, modules, names)
        or _path_class(target, modules, names)
        or (isinstance(target, ast.Call) and _loads_writer_module(target, names))
    )
    if not on_module:
        return False
    if func.id in {"setattr", "delattr", "vars"}:
        return True
    if func.id in {"getattr", "hasattr"} and len(call.args) > 1:
        attr = call.args[1]
        if not (isinstance(attr, ast.Constant) and isinstance(attr.value, str)):
            return True
        return attr.value in WRITER_ATTRS | OPENER_ATTRS | {"open"}
    return False


def _writer_value(node: ast.AST, modules: dict[str, str], names: frozenset[str]) -> bool:
    """A writer named but not called here: it is passed, returned, stored or decorated."""
    if isinstance(node, ast.Name):
        return isinstance(node.ctx, ast.Load) and node.id in names
    if not isinstance(node, ast.Attribute) or not isinstance(node.ctx, ast.Load):
        return False
    if BENIGN_PREFIX + _position(node) in names:
        return False
    if node.attr in _LOADERS or (
        node.attr == "__dict__" and _module_name(node.value, modules, names)
    ):
        return True
    if not _module_name(node.value, modules, names):
        # An unknown object's ``open`` method is not evidence of a file write. Path receivers
        # are tracked by _path_class; known opener modules are handled below.
        return node.attr in WRITER_ATTRS or (
            node.attr == "open" and _path_class(node.value, modules, names)
        )
    assert isinstance(node.value, ast.Name)
    module = _resolved(node.value.id, modules) or AMBIGUOUS
    if node.attr in WRITER_ATTRS | OPENER_ATTRS:
        return True
    return node.attr == "open" and module in OPEN_MODULES


def _patches_through_modules_table(target: ast.AST) -> bool:
    """``sys.modules['gzip'].open = f``: a writer attribute replaced on a looked-up module."""
    return (
        isinstance(target, ast.Attribute)
        and target.attr in WRITER_ATTRS | OPENER_ATTRS | {"open"}
        and isinstance(target.value, ast.Subscript)
        and isinstance(target.value.value, ast.Attribute)
        and target.value.value.attr == "modules"
    )


def _names_a_writer(call: ast.Call) -> bool:
    """A writer name as a string argument: ``getattr(x, 'write_text')``,
    ``attrgetter('write_text')``, ``methodcaller('touch')``, ``partial(getattr, p, 'open')``.
    The name alone is enough."""
    args = [*call.args, *(kw.value for kw in call.keywords)]
    return any(
        isinstance(arg, ast.Constant) and arg.value in WRITER_ATTRS | {"open"} for arg in args
    )


def has_indirect_writer(
    node: ast.AST, modules: dict[str, str], names: frozenset[str], writers: frozenset[str]
) -> bool:
    """Whether the statement reaches a file writer in a way a direct-call check cannot follow."""
    names = names | writers
    called = {id(part.func) for part in ast.walk(node) if isinstance(part, ast.Call)}
    star_os = STAR_OS in writers
    for part in ast.walk(node):
        if isinstance(part, ast.Name) and isinstance(part.ctx, ast.Load):
            if STAR_PREFIX + part.id in names:
                return True  # ``from shutil import *`` binds writers without naming them
        if isinstance(part, ast.Call):
            if _loads_writer_module(part, names) or _reflects_module(part, modules, names):
                return True
            if _names_a_writer(part):
                return True
            if star_os and isinstance(part.func, ast.Name) and part.func.id == "open":
                return True  # ``from os import *`` rebinds ``open`` to ``os.open`` (flags)
        elif id(part) not in called and _writer_value(part, modules, names):
            return True
        elif isinstance(part, ast.Assign | ast.AugAssign | ast.AnnAssign):
            targets = part.targets if isinstance(part, ast.Assign) else [part.target]
            if any(_patches_through_modules_table(t) for t in targets):
                return True
    return False
