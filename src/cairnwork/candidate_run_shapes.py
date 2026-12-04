"""#2045 shared shape check, part 3: pytest runs (a consumer calls ``module_pytest_runs``;
``[None]`` means unseen). ``argv_pytest_args`` reads a command's words; #2074 calls it too."""

from __future__ import annotations  # noqa: I001

import ast
import re
import shlex

from cairnwork.candidate_call_shapes import _EXECS, _RUNNERS, _getattr, _text
from cairnwork.candidate_call_shapes import plain, qualname, through_rebound

_SHELLS = frozenset({"os.system", "os.popen", "subprocess.getoutput", "subprocess.getstatusoutput"})
_SHELLS |= {"asyncio.create_subprocess_shell"}
_PYTEST_WORD = re.compile(r"(py\.test|pytest)(-?\d[\d.]*)?(-script\.py|\.exe|\.bat|\.cmd)?", re.I)
_PYTEST_MODULE = re.compile(r"(py\.test|_?pytest(\..*)?)", re.I)
_HINT = re.compile(r"py\.?test", re.I)
_DYNAMIC = re.compile(  # python -c code that imports, decodes or starts a program
    r"__import__|importlib|runpy|exec\(|eval\(|compile\(|fromhex|b64decode|system\(|subprocess"
    r"|Popen|spawn|\.run\("
)
_SHELL_NAMES = frozenset({"sh", "bash", "zsh", "dash", "ksh", "fish", "csh", "tcsh"})
_CLUSTER = re.compile(r"-[a-z]*c[a-z]*")  # sh -c, bash -lc
_PYTHON = re.compile(r"(python|pypy)[\d.]*t?(\.exe)?")
_INLINE = re.compile(
    r"\S*py\.?test\S*\s|python\S*\s.*py\.?test", re.I
)  # a command line in one word
_GLUED, _OP = re.compile(r"[;|&()<>$`\n]"), re.compile(r"[;|&<>]+")
_WRAPPERS = frozenset(  # commands that take a whole command line as one word
    "su ssh timeout exec time env nice nohup poetry uv coverage sh bash sudo watch docker flock "
    "script pipenv hatch xvfb-run".split()
)
_VALUE_OPTS = frozenset({"--check-hash-based-pycs"})  # long python options taking a value
_ENV_INPUT = re.compile(r"(PYTHONPATH|PYTEST_\w+)=|--env-file|-C$")  # env that feeds pytest
_OBSCURE = re.compile(r"[*?\[$`{\\]")  # a glob or expansion can spell pytest
_LOOP = frozenset({"subprocess_exec", "subprocess_shell"})  # asyncio loop methods
_PYOPT = re.compile(r"-([BdEhiIOPqsSuvVxbR]*)([mcWX])(.*)")  # -m pytest, -mpytest, -Impytest, -IW x
_MAINS = frozenset(
    {
        "pytest.main",
        "pytest.cmdline.main",
        "_pytest.config.main",
        "py.test.cmdline.main",
        "_pytest.config._prepareconfig",
        "_pytest.config.get_config",
    }
)
_CONSOLE = frozenset({"pytest.console_main", "_pytest.config.console_main"})
_ENTRY_POINTS = _MAINS | _CONSOLE
_RUN_MODULES = frozenset({"pytest", "_pytest", "runpy", "subprocess", "os", "asyncio"})


def command_argv(node: ast.Call, aliases: dict[str, str]) -> list[str | None] | None:
    """Words of the command a subprocess / ``session.run`` / ``os.system`` / ``os.exec*`` /
    ``os.spawn*`` / asyncio call really runs: text for a constant word, None for any other;
    ``[None]`` when the command cannot be seen at all or is reached through a rebound name.
    None when the call runs no command. A string without ``shell=True`` is one word."""
    argv = _command_argv(node, plain(aliases))
    return [None] if argv is not None and through_rebound(node.func, aliases) else argv


def _command_argv(node: ast.Call, aliases: dict[str, str]) -> list[str | None] | None:
    name = qualname(node.func, aliases) or ""
    if launcher := _EXECS.fullmatch(name):
        return _launched(launcher[1], launcher[2], node.args, aliases)
    if isinstance(f := node.func, ast.Attribute) and f.attr in _LOOP:  # (factory, *argv)
        if len(node.args) > 1 and _unseen_head(node.args[1], aliases):
            return [None]
        words = [_text(a) for a in node.args[1:]]
        return _split(words, f.attr.endswith("shell")) if words else [None]
    if name not in _RUNNERS | _SHELLS | {"pty.spawn"}:
        return None
    if any(k.arg is None for k in node.keywords):
        return [None]  # **opts may carry args, shell or executable
    kw = {k.arg: k.value for k in node.keywords}
    shell = name in _SHELLS or any(
        k.arg == "shell" and not (isinstance(k.value, ast.Constant) and not k.value.value)
        for k in node.keywords
    )
    first = node.args[0] if node.args else kw.get("args")
    if name.startswith("session.") or name == "asyncio.create_subprocess_exec":
        words = list(node.args)
        if not words or isinstance(words[0], ast.Starred):
            return [None]
    elif isinstance(first, ast.List | ast.Tuple):
        words = list(first.elts)
    elif first is not None and _text(first) is not None:
        words = [first]
    else:
        return [None]
    texts = [_text(w) for w in words]
    exe = kw.get("executable")
    if exe is not None and not shell and not (isinstance(exe, ast.Constant) and exe.value is None):
        if _text(exe) is None:
            return [None]
        texts[:1] = [_text(exe)]
    if words and _unseen_head(words[0], aliases):
        return [None]  # the program is not a constant: it may be pytest
    argv = _split(texts, shell)
    if not shell and (_inline(texts) or any(t and _INLINE.match(t.strip()) for t in texts[1:])):
        return [None]  # env -S 'pytest ..', su -c 'cd d && pytest ..': a command line in one word
    if shell and argv_pytest_args(argv) is None and any(t and _obscure(t) for t in texts):
        return [None]  # a shell string that names pytest somewhere we could not split out
    return argv


def _unseen_head(word: ast.expr, aliases: dict[str, str]) -> bool:
    """A program word that is not a constant (``sys.executable`` aside): unknown, so unseen."""
    return _text(word) is None and qualname(word, aliases) != "sys.executable"


def _launched(
    kind: str, form: str, args: list[ast.expr], aliases: dict[str, str]
) -> list[str | None]:
    skip = 1 if kind == "spawn" else 0  # spawn*: the mode comes first
    if any(isinstance(a, ast.Starred) for a in args) or len(args) < skip + 2:
        return [None]
    path, rest = args[skip], args[skip + 1 :]
    if _unseen_head(path, aliases):
        return [None]
    if form.startswith("l"):  # execl* / spawnl*: one argument per word, the env last for *e
        words = rest[1:-1] if form.endswith("e") else rest[1:]
    elif isinstance(rest[0], ast.List | ast.Tuple):
        words = rest[0].elts[1:]
    else:
        return [None]
    return [_text(w) for w in [path, *words]]


def _split(words: list[str | None], shell: bool) -> list[str | None]:
    if not shell:
        return words
    try:
        parts = [part for w in words for part in ([None] if w is None else shlex.split(w))]
    except ValueError:
        return [None]
    glued = any(p and _GLUED.search(p) and not _OP.fullmatch(p) for p in parts)
    return [None] if glued and any(p and _HINT.search(p) for p in parts) else parts


def _inline(words: list[str | None]) -> bool:
    """A word with spaces after a wrapper command is read again as a command line: unseen when it
    runs or may run pytest, or cannot be split."""
    for i, w in enumerate(words):
        if i and w and re.search(r"\s", w) and any(_base(x) in _WRAPPERS for x in words[:i]):
            try:
                parts: list[str | None] = list(shlex.split(w))
            except ValueError:
                return True
            if argv_pytest_args(parts) is not None or _obscure(w) or _inline(parts):
                return True
    return False


def _base(word: str | None) -> str:
    return (word or "").rsplit("/", 1)[-1]


def _obscure(text: str) -> bool:
    """A shell text that names pytest, or could spell it (quotes, glob, expansion)."""
    try:
        parts = shlex.split(text)
    except ValueError:
        return True
    return bool(_OBSCURE.search(text)) or any(_HINT.search(p) for p in (text, *parts))


def _python(rest: list[str | None]) -> list[str | None] | None:
    """What ``python <rest>`` hands pytest: its arguments, ``[None]`` (unseen), None (no run)."""
    skip = False
    for j, w in enumerate(rest):
        opt = _PYOPT.fullmatch(w or "")
        if skip or (opt and opt[2] in "WX") or (w and w.startswith("-") and not opt):
            skip = not skip and (w in _VALUE_OPTS or bool(opt and opt[2] in "WX" and not opt[3]))
            continue
        if not opt:
            return None
        value = opt[3] or (rest[j + 1] if j + 1 < len(rest) else None)
        if opt[2] == "c":
            return (
                [None] if value is None or _HINT.search(value) or _DYNAMIC.search(value) else None
            )
        if value is None:
            return [None]
        if _PYTEST_MODULE.fullmatch(value):
            return rest[j + (1 if opt[3] else 2) :]
        # -m <other> -c CODE: the code after it is unseen
        return [None] if any(_is_c_option(w) for w in rest[j + 1 :]) else None
    return None


def _is_c_option(word: str | None) -> bool:
    opt = _PYOPT.fullmatch(word or "")
    return opt is not None and opt[2] == "c"


def argv_pytest_args(words: list[str | None]) -> list[str | None] | None:
    """Arguments pytest gets when ``words`` (a command's argv) run it, else None. ``[None]`` when
    pytest may be run but cannot be read: ``sh -c`` / ``python -c`` code that names pytest (or
    is not text). Reads ``pytest``, ``py.test``, ``pytest-3``, ``pytest.exe``, and ``python``
    with ``-m pytest`` (also ``-mpytest``, ``-Impytest``, ``pytest.__main__``, ``_pytest``).
    This is the one reader of a command's words; the tox reader (#2074) calls it too."""
    for i, word in enumerate(words):
        base = _base(word).removeprefix("-")  # tox: ``-pytest`` ignores the exit code
        rest = words[i + 1 :]
        if i and any(_ENV_INPUT.match(w or "") for w in words[:i]):
            # env PYTHONPATH=v pytest: the input the roots reader needs is unseen
            return [None] if argv_pytest_args(words[i:]) is not None else None
        if _PYTEST_WORD.fullmatch(base):
            return rest
        if base in _SHELL_NAMES:
            script = next(
                (rest[j + 1 :][:1] for j, w in enumerate(rest) if _CLUSTER.match(w or "")), None
            )
            if script is not None:
                return [None] if not script or script[0] is None or _obscure(script[0]) else None
        elif (word is None or _PYTHON.fullmatch(base)) and (found := _python(rest)) is not None:
            return found
    return None


def pytest_args(node: ast.Call, aliases: dict[str, str]) -> list[str | None] | None:
    """Arguments a call really passes to pytest (``[None]``: unseen), None when it runs none.
    Reads ``pytest.main`` / ``pytest.cmdline.main`` / ``_pytest.config.main`` (no args, ``*`` or
    ``**``: unseen), ``console_main`` and ``runpy.run_*`` (unseen), a launched command (see
    :func:`argv_pytest_args`), ``getattr(pytest, name)(..)`` (unseen) and any of these through a
    rebound name (unseen)."""
    args = _pytest_args(node, plain(aliases))
    return [None] if args is not None and through_rebound(node.func, aliases) else args


def _pytest_args(node: ast.Call, aliases: dict[str, str]) -> list[str | None] | None:
    func = node.func
    name = qualname(func, aliases) or ""
    if isinstance(func, ast.Call) and isinstance(func.func, ast.Name) and func.func.id == "getattr":
        base = (qualname(func.args[0], aliases) or "").split(".")[0] if func.args else ""
        if not _getattr(func) and base in _RUN_MODULES:
            return [None]
    if name in _CONSOLE:
        return [None]
    if name.startswith("runpy.run_"):
        text = _text(node.args[0]) if node.args else None
        return None if text is not None and not _HINT.search(text) else [None]
    if name in _MAINS:
        keys = {k.arg for k in node.keywords}
        if None in keys or any(isinstance(a, ast.Starred) for a in node.args):
            return [None]
        given = [*node.args[:1], *(k.value for k in node.keywords if k.arg == "args")]
        if not given:
            return [None]  # pytest reads sys.argv
        out = (
            [_text(e) for e in given[0].elts]
            if isinstance(given[0], ast.List | ast.Tuple)
            else _split([_text(given[0])], True)
        )
        return [*out, None] if len(node.args) > 1 or "plugins" in keys else out
    argv = _command_argv(node, aliases)
    return argv if argv is None or argv == [None] else argv_pytest_args(argv)


def _session_names(module: ast.AST) -> dict[str, str]:
    """Each function's first parameter, read as a nox session (``self`` / ``cls`` excepted)."""
    funcs = (f for f in ast.walk(module) if isinstance(f, ast.FunctionDef | ast.AsyncFunctionDef))
    first = (f.args.args[0].arg for f in funcs if f.args.args)
    return {name: "session" for name in first if name not in {"self", "cls"}}


def _entry(name: str) -> bool:
    """A pytest entry point or a runner: taking it as a value hides the call."""
    return name in _ENTRY_POINTS | _RUNNERS | _SHELLS or bool(_EXECS.fullmatch(name))


def module_pytest_runs(module: ast.AST, aliases: dict[str, str]) -> list[list[str | None]]:
    """The arguments of every pytest run ``module`` makes (see :func:`pytest_args`), plus one
    unseen run for each pytest entry point or runner taken instead of called (``m = pytest.main``,
    ``partial(subprocess.run, ..)``).
    This is the single call a consumer should use; treat a ``None`` argument as unseen.
    The first parameter of each function is read as a nox session (``def s(s): s.run(..)``),
    except ``self`` / ``cls``; an import with the same name wins."""
    aliases = {**_session_names(module), **aliases}
    calls = (n for n in ast.walk(module) if isinstance(n, ast.Call))
    runs = [args for n in calls if (args := pytest_args(n, aliases)) is not None]
    parents = {c: p for p in ast.walk(module) for c in ast.iter_child_nodes(p)}
    names = (n for n in ast.walk(module) if isinstance(n, ast.Name | ast.Attribute))
    taken = [n for n in names if _entry(qualname(n, plain(aliases)) or "")]
    called = {n for n in taken if isinstance(c := parents.get(n), ast.Call) and c.func is n}
    return runs + [[None] for n in taken if n not in called]
