"""route.py and verify_cli.py bind engine names on first use (src/cairnwork/lazy_names.py)."""

import ast
import json
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

import cairnwork.lazy_names as lazy_names
from cairnwork import route, verify_cli

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src" / "cairnwork"
MODULES = {"route": route, "verify_cli": verify_cli}
# (path under tests/, lazy name) pairs that patch a home module but never run route/verify_cli
# in-process, so no first _load() can capture the patched object.
ALLOWED = {
    ("test_pause_failures.py", "Dispatch"),  # pause flow only; route is never imported or called
    ("test_pause_failures_real.py", "Dispatch"),  # same: experimental.pause, no route call
    ("test_pause_failures_local.py", "Dispatch"),  # same: pause flow + local_worker, no route
    ("test_issue_settle_ledger.py", "GitHub"),  # issue_runner API only, route never called
    ("test_notary_older_callers.py", "GitHub"),  # route runs in a subprocess here
    ("test_post_verified.py", "GitHub"),  # issue_runner API only, route never called
    ("property/inv_recover_run.py", "check_task"),  # drives pipeline directly, no route
    ("property/_inv2_sm_common.py", "check_task"),  # same: pipeline state machine, no route
}


def _tree(name: str) -> ast.Module:
    return ast.parse((SRC / f"{name}.py").read_text())


def _classify(body: list[ast.stmt]) -> tuple[dict[str, str], dict[str, str]]:
    """(name -> home module, module name -> module) for the import statements in ``body``."""
    seen_names: dict[str, str] = {}
    seen_modules: dict[str, str] = {}
    for node in body:
        if isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if node.module == "cairnwork" and node.level == 0 and "." not in alias.name:
                    seen_modules[alias.asname or alias.name] = f"cairnwork.{alias.name}"
                else:
                    seen_names[alias.asname or alias.name] = str(node.module)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                seen_modules[alias.asname or alias.name] = alias.name
    return seen_names, seen_modules


def _imports_fn(tree: ast.Module) -> ast.FunctionDef:
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == "_imports":
            return node
    raise AssertionError("no module-level _imports()")


def _bind_call(tree: ast.Module) -> ast.Call:
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "bind"
        ):
            return node
    raise AssertionError("no lazy_names.bind(...) call")


def _bind_maps(tree: ast.Module) -> tuple[dict[str, str], dict[str, str]]:
    return _classify(_imports_fn(tree).body)


def _type_checking(tree: ast.Module) -> ast.If:
    for node in tree.body:
        if isinstance(node, ast.If) and ast.unparse(node.test) == "TYPE_CHECKING":
            return node
    raise AssertionError("no TYPE_CHECKING block")


def _is_bind(node: ast.stmt) -> bool:
    return isinstance(node, ast.Assign) and "lazy_names.bind" in ast.unparse(node.value)


@pytest.mark.parametrize("name", MODULES)
def test_type_checking_imports_equal_imports_function_and_bind_names(name: str) -> None:
    tree = _tree(name)
    for node in _type_checking(tree).body:
        if not isinstance(node, ast.Import | ast.ImportFrom):
            raise AssertionError(f"unexpected statement under TYPE_CHECKING: {ast.unparse(node)}")
    names, modules = _bind_maps(tree)
    assert _classify(_type_checking(tree).body) == (names, modules)
    returned = [
        n
        for n in _imports_fn(tree).body
        if isinstance(n, ast.Return) and isinstance(n.value, ast.Dict)
    ]
    assert len(returned) == 1
    ret = returned[0].value
    assert isinstance(ret, ast.Dict)
    keys = [ast.literal_eval(k) for k in ret.keys if k is not None]
    values = [ast.unparse(v) for v in ret.values]
    assert keys == values  # each name maps to the local of the same name
    assert set(keys) == set(names) | set(modules)
    assert len(keys) == len(set(keys))
    bound = ast.literal_eval(_bind_call(tree).args[1])
    assert isinstance(bound, tuple)
    assert set(bound) == set(keys)
    assert len(bound) == len(set(bound))


def _loads(node: ast.AST, lazy: set[str]) -> list[int]:
    return sorted(
        n.lineno
        for n in ast.walk(node)
        if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load) and n.id in lazy
    )


@pytest.mark.parametrize("name", MODULES)
def test_every_reader_calls_load_first(name: str) -> None:
    tree = _tree(name)
    names, modules = _bind_maps(tree)
    lazy = set(names) | set(modules)
    for func in ast.walk(tree):
        if not isinstance(func, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        if func.name == "_imports":  # the loader's importer: it defines the names, not reads them
            continue
        reads: list[int] = []
        calls: list[int] = []
        for stmt in func.body:
            reads += _loads(stmt, lazy)
            calls += [
                n.lineno
                for n in ast.walk(stmt)
                if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "_load"
            ]
        if reads:
            assert calls and min(calls) <= min(reads), (
                f"{name}.{func.name}: first read of a lazy name at line {min(reads)}, "
                f"_load() at {min(calls) if calls else None}"
            )


@pytest.mark.parametrize("name", MODULES)
def test_no_module_level_read_of_a_lazy_name(name: str) -> None:
    tree = _tree(name)
    names, modules = _bind_maps(tree)
    lazy = set(names) | set(modules)
    guard = _type_checking(tree)

    def scan(stmts: list[ast.stmt]) -> list[int]:
        found: list[int] = []
        for stmt in stmts:
            if stmt is guard or _is_bind(stmt):
                continue
            if isinstance(stmt, ast.FunctionDef | ast.AsyncFunctionDef):  # only definition time
                for part in [*stmt.decorator_list, *stmt.args.defaults, *stmt.args.kw_defaults]:
                    found += _loads(part, lazy) if part is not None else []
            elif isinstance(stmt, ast.ClassDef):
                for part in [*stmt.decorator_list, *stmt.bases]:
                    found += _loads(part, lazy)
                found += scan(stmt.body)
            else:
                found += _loads(stmt, lazy)
        return found

    assert scan(tree.body) == []


_HELP = """
import contextlib, io, json, sys
{pre}
from cairnwork import {mod}
buf = io.StringIO()
with contextlib.redirect_stdout(buf):
    try:
        {mod}.main(["--help"])
    except SystemExit:
        pass
print(json.dumps(sorted(m for m in {homes!r} if m in sys.modules)))
print(buf.getvalue())
"""


@pytest.mark.parametrize("name", MODULES)
def test_help_imports_no_engine_and_prints_the_same_text(name: str) -> None:
    names, modules = _bind_maps(_tree(name))
    homes = sorted(set(names.values()) | set(modules.values()))

    def run(pre: str) -> list[str]:
        code = _HELP.format(pre=pre, mod=name, homes=homes)
        done = subprocess.run(
            [sys.executable, "-I", "-c", code],
            capture_output=True, text=True, timeout=120, check=False, cwd=ROOT,
        )  # fmt: skip
        assert done.returncode == 0, done.stderr
        return done.stdout.split("\n", 1)

    lazy_run = run("")
    eager_run = run("import " + ", ".join(homes))
    assert json.loads(lazy_run[0]) == []  # no home module of any bound name is imported
    assert json.loads(eager_run[0]) == homes
    assert "usage:" in lazy_run[1]
    assert lazy_run[1] == eager_run[1]


def _namespace() -> dict[str, Any]:
    return {"__name__": "fake_lazy"}


def _os_path_importer() -> dict[str, Any]:
    import posixpath
    from os.path import join, sep

    return {"sep": sep, "join": join, "posixpath": posixpath}


_OS_PATH_NAMES = ("sep", "join", "posixpath")


def test_bind_keeps_a_name_already_in_the_namespace() -> None:
    ns = _namespace()
    ns["sep"] = "mine"
    _, load = lazy_names.bind(ns, _OS_PATH_NAMES, _os_path_importer)
    load()
    assert ns["sep"] == "mine"
    assert ns["posixpath"].__name__ == "posixpath"


def test_bind_names_load_through_getattr() -> None:
    ns = _namespace()
    getattr_, _ = lazy_names.bind(ns, _OS_PATH_NAMES, _os_path_importer)
    assert getattr_("join") is ns["join"]


def test_bind_unknown_name_is_attribute_error_without_loading() -> None:
    calls: list[int] = []

    def importer() -> dict[str, Any]:
        calls.append(1)
        return _os_path_importer()

    getattr_, _ = lazy_names.bind(_namespace(), _OS_PATH_NAMES, importer)
    with pytest.raises(AttributeError):
        getattr_("nope")
    assert calls == []


def test_bind_missing_home_attribute_is_import_error() -> None:
    def importer() -> dict[str, Any]:
        from os.path import no_such_name  # type: ignore[attr-defined]

        return {"no_such_name": no_such_name}

    _, load = lazy_names.bind(_namespace(), ("no_such_name",), importer)
    with pytest.raises(ImportError):
        load()


def test_bind_importer_and_names_that_disagree_is_runtime_error() -> None:
    _, load = lazy_names.bind(_namespace(), ("sep", "extra"), _os_path_importer)
    with pytest.raises(RuntimeError):
        load()


def test_lazy_names_source_has_no_dynamic_import() -> None:
    source = (SRC / "lazy_names.py").read_text()
    assert "import_module" not in source
    assert "__import__" not in source


def test_a_module_attribute_patch_wins_over_load(monkeypatch: pytest.MonkeyPatch) -> None:
    fake: Any = object()
    monkeypatch.setattr(route, "check_task", fake, raising=False)
    route._load()
    assert route.check_task is fake


def _lazy_homes() -> dict[str, set[str]]:
    homes: dict[str, set[str]] = {}
    for name in MODULES:
        names, modules = _bind_maps(_tree(name))
        for bound, home in (names | modules).items():
            homes.setdefault(bound, set()).add(home)
    return homes


def _aliases(tree: ast.Module) -> dict[str, str]:
    out: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                out[a.asname or a.name.split(".")[0]] = a.name if a.asname else a.name.split(".")[0]
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            for a in node.names:
                out[a.asname or a.name] = f"{node.module}.{a.name}"
    return out


def _patches(tree: ast.Module, aliases: dict[str, str]) -> Iterator[tuple[int, str, str, str]]:
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        fname = getattr(func, "attr", getattr(func, "id", ""))
        first = node.args[0] if node.args else None
        if (
            fname in ("setattr", "patch")
            and isinstance(first, ast.Constant)
            and isinstance(first.value, str)
            and "." in first.value
        ):
            mod, _, attr = first.value.rpartition(".")
            yield node.lineno, mod, mod, attr
        elif fname in ("setattr", "object") and len(node.args) >= 2:
            name = node.args[1]
            if isinstance(name, ast.Constant) and isinstance(name.value, str):
                target = ast.unparse(node.args[0])
                head, _, rest = target.partition(".")
                resolved = ".".join(filter(None, [aliases.get(head, head), rest]))
                yield node.lineno, target, resolved, name.value


def test_no_test_patches_a_home_module_attribute_a_lazy_module_binds() -> None:
    homes = _lazy_homes()
    offenders: list[str] = []
    for path in sorted((ROOT / "tests").rglob("*.py")):
        rel = path.relative_to(ROOT / "tests").as_posix()
        tree = ast.parse(path.read_text())
        for lineno, target, resolved, attr in _patches(tree, _aliases(tree)):
            hit = any(
                h in (resolved, target) or h.rsplit(".", 1)[-1] == target.rsplit(".", 1)[-1]
                for h in homes.get(attr, ())
            )
            if hit and (rel, attr) not in ALLOWED:
                offenders.append(f"{rel}:{lineno} patch({target}, {attr!r})")
    assert offenders == []
