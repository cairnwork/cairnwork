"""#2033: a verifier run's ``string.Formatter`` does not traverse ``_``-names or live objects.

The claim. Every formatter route to a function's ``__globals__`` found so far (#2036, #2117) ends
the same way: ``string.Formatter.get_field`` walks ``"0._" + "_globals__"`` with ``getattr`` and
hands the object to candidate code (a ``format_field`` hook bound on a subclass, a metaclass,
``make_dataclass``, ``starmap``, a match capture, ``copy`` state, an instance patch, a keyword
call, ``super().get_field``, ``_vformat``, ``logging._str_formatter``). Binding shapes are
unbounded; the traversal has one stdlib home. So ``GUARD_SOURCE`` is appended to every per-run
plugin (report_guard.install_plugin), which pytest imports with ``-p`` before any candidate code.
It replaces ``string.Formatter.get_field`` with a re-implementation of the stdlib function, the
same except that an attribute part whose name starts with ``_`` raises ``FormatterFieldRefused`` (a
``BaseException``: a plain ``except Exception`` does not catch it), and so does any traversal step,
attribute or index, whose object or result is exactly a module, frame, traceback, generator,
coroutine, async generator or code object (``{0.sys.path}`` on ``os``, ``{0.gi_frame.f_globals}``,
``{0.tb_frame.f_globals}``, ``{0[sys]}``: plain names that reach ``sys`` without an ``_``). The
claim: no stdlib-formatter traversal through ``_``-names or through
module/frame/traceback/generator/coroutine/code objects, and no step that yields a module's
namespace dict (a plain-named wrapper property such as pytest's
``ExceptionInfo.traceback[0].frame.f_globals`` hands out ``globals()`` without touching a refused
type). The type test is ``issubclass`` against the types taken at install, or any of them on the
object's type's ``__base__`` chain (read with ``type``'s own descriptor), because a metaclass can
drop ``ModuleType`` from what ``issubclass`` reads by overriding ``mro()`` but cannot change the
layout base. A dict is a module namespace when it has a ``__builtins__`` key (any namespace code
ran in) or both ``__name__`` and ``__spec__`` (set by ``ModuleType`` itself, so a module dropped
from ``sys.modules`` or never registered still counts), or when it is by identity some module's
``__dict__`` in a snapshot of ``sys.modules`` (read with ``ModuleType``'s own descriptor); a dict
holding a refused object or a namespace as a value (``sys.modules``, most ``globals()``) is refused
as a step too, since the hook could index it with a plain subscript. Dicts are scanned through
``dict.copy`` snapshots, so another thread changing them does not break formatting. The original
function is not kept anywhere, so there is nothing to patch back.

How it is written (the bytecode hook's rules, bytecode_hook.py): a plain function built with
``exec`` under its own file name, no closure, no defaults and the stdlib signature (an extra
argument is a ``TypeError``, as in the stdlib); the name check uses an exact copy of the part's
text taken by ``str``'s own slot. Its helpers (``getattr``, ``type``, ``issubclass``, the C splitter
``_string.formatter_field_name_split``, the refusal class, the type tuple, the type check) live in
the function's private builtins mapping, not in its defaults: a caller's extra arguments can
override defaults, and ``__defaults__`` is readable, which would hand out a working ``getattr``
under a name no static rule refuses. The mapping is reachable only through
``__globals__``/``__builtins__`` or frame attributes, which the static dynamic-access rules
(sys_path_names.DYNAMIC_ATTRS) refuse. A PEP 578 audit hook refuses replacing the function's
``__code__``/``__defaults__`` (``object.__setattr__``/``__delattr__`` on a function with the
guard's file name) and executing ``string``'s own source again (``importlib.reload``, dropping it
from ``sys.modules`` and re-importing, loading it from any spelling of its path: the file name is
compared after ``os.path.realpath``), which would build a fresh,
unguarded ``Formatter``. At install the guard proves itself live (``"{0._x}"``, ``"{0.path}"`` on
``sys`` and ``"{0[m]}"`` holding ``sys`` refused, ``"{0.real}"`` formatted), else the plugin import
fails and the run has no record.

Honest cost: ``string.Formatter``-based formatting raises in a verifier run when a field has an
``_``-leading attribute (``Formatter().format("{0._x}", o)``) or steps through a module, frame,
traceback, generator, coroutine or code object (``Formatter().format("{0.pi}", math)``,
``"{0[m].x}"`` with a module in a mapping) or yields a module's ``__dict__`` (``"{0[g]}"`` with
``globals()`` or ``{"m": math}`` in a mapping) or a mapping keyed like one (``__builtins__``, or
``__name__`` with ``__spec__``); ``logging``'s ``{``-style validation does not
traverse; ``str.format`` and ``format_map`` (C, they return text only) are untouched. Base runs
get the guard too: a base relying on that fails its base run.

Residuals (not claimed): candidate code that traverses by itself (its own ``get_field`` override or
a replacement of ``Formatter.get_field``: ``type.__setattr__`` raises no audit event, so the class
attribute is not frozen) must call ``getattr``/``attrgetter``/``__getattribute__``/``vars``, left
to the static DYNAMIC_NAMES/DYNAMIC_ATTRS rules; ``string``'s source compiled under another name
(``compile``/``exec``, also static); ctypes or native code; the bytecode hook's residuals.
"""

from __future__ import annotations

NAME = "<cairnwork-formatter-guard>"  # the guard's co_filename: how its audit hook knows it
MESSAGE = "cairnwork: string.Formatter does not read _-prefixed attributes in a verifier run"

GUARD_SOURCE = '''
# --- cairnwork formatter guard (#2033): written by cairnwork.report_guard from
# --- cairnwork/formatter_guard.py
_CW_GUARD_BODY = """
def get_field(self, field_name, args, kwargs):
    first, rest = _cw_split(field_name)
    obj = self.get_value(first, args, kwargs)
    for is_attr, i in rest:
        _cw_check(obj)
        if is_attr:
            name = "".__class__.__str__(i)
            if name[:1] == "_":
                raise _cw_refuse("cairnwork: string.Formatter does not read _-prefixed attributes"
                              " in a verifier run")
            obj = getattr(obj, name)
        else:
            obj = obj[i]
        _cw_check(obj)
    return obj, first


def _cw_check(obj):
    t = _cw_type(obj)
    bad = _cw_issub(t, _cw_bad) or _cw_layout_bad(t)
    if bad or (t is _cw_dict and (_cw_namespace(obj) or _cw_holds_module(obj))):
        raise _cw_refuse("cairnwork: string.Formatter does not traverse module, frame,"
                      " traceback, generator, coroutine or code objects in a verifier run")


def _cw_layout_bad(t):
    while t is not None:
        for bad in _cw_bad:
            if t is bad:
                return True
        t = _cw_base(t)
    return False


def _cw_holds_module(d):
    for v in _cw_values(_cw_copy(d)):
        t = _cw_type(v)
        if _cw_issub(t, _cw_bad) or _cw_layout_bad(t) or (t is _cw_dict and _cw_namespace(v)):
            return True
    return False


def _cw_namespace(d):
    if _cw_has(d, "__builtins__") or (_cw_has(d, "__name__") and _cw_has(d, "__spec__")):
        return True
    for m in _cw_values(_cw_copy(_cw_modules)):
        try:
            if _cw_mdict(m) is d:
                return True
        except TypeError:
            pass
    return False


def hook(event, args, _t=None, _str=None, _func=None, _code=None, _name=None, _file=None,
         _stop=None, _real=None):
    if event == "object.__setattr__" or event == "object.__delattr__":
        target = args[0]
        if _t(target) is _func:
            filename = target.__code__.co_filename
            if _t(filename) is _str and _str.__eq__(filename, _name):
                raise _stop("cairnwork: the formatter guard is fixed")
    elif event == "exec":
        code = args[0]
        if _t(code) is _code:
            filename = code.co_filename
            if _t(filename) is not _str or (_str.endswith(filename, "string.py")
                                           and _str.__eq__(_real(filename), _file)):
                raise _stop("cairnwork: the string module is not executed again in a verifier run")
"""


def _cw_install_formatter_guard():
    """Replace string.Formatter.get_field, then prove it is live; any failure fails the import."""
    import _string
    import os.path
    import string
    import sys
    import types

    class FormatterFieldRefused(BaseException):
        """cairnwork: string.Formatter read an _-prefixed attribute in a verifier run (#2033)."""

    name = "<cairnwork-formatter-guard>"
    bad = (types.ModuleType, types.FrameType, types.TracebackType, types.GeneratorType,
           types.CoroutineType, types.AsyncGeneratorType, types.CodeType)  # fmt: skip
    private = {"getattr": getattr, "_cw_split": _string.formatter_field_name_split,
               "_cw_refuse": FormatterFieldRefused, "_cw_type": type, "_cw_bad": bad,
               "_cw_issub": issubclass, "_cw_dict": dict, "_cw_copy": dict.copy,
               "_cw_has": dict.__contains__, "_cw_values": dict.values,
               "_cw_modules": sys.modules, "TypeError": TypeError,
               "_cw_base": type.__dict__["__base__"].__get__,
               "_cw_mdict": types.ModuleType.__dict__["__dict__"].__get__}  # fmt: skip
    space = {"__builtins__": private}
    exec(compile(_CW_GUARD_BODY, name, "exec"), space)
    get_field, hook = space.pop("get_field"), space.pop("hook")
    for helper in ("_cw_check", "_cw_layout_bad", "_cw_namespace", "_cw_holds_module"):
        private[helper] = space.pop(helper)  # space keeps only the builtins
    get_field.__qualname__ = "Formatter.get_field"
    get_field.__module__ = "string"
    hook.__defaults__ = (
        type, str, types.FunctionType, types.CodeType, name, os.path.realpath(string.__file__),
        RuntimeError, os.path.realpath,
    )  # fmt: skip
    string.Formatter.get_field = get_field
    sys.addaudithook(hook)
    live = string.Formatter().format("{0.real}", 1) == "1"
    probes = (("{0._x}", object()), ("{0.path}", sys), ("{0[m]}", {"m": sys}),
              ("{0[g]}", {"g": vars(sys)}),
              ("{0[u]}", {"u": vars(types.ModuleType("u"))}))  # fmt: skip
    for probe, value in probes:
        try:
            string.Formatter().format(probe, value)
            live = False
        except FormatterFieldRefused:
            pass
    if not live:
        raise RuntimeError("cairnwork: the formatter guard is not active")


_cw_install_formatter_guard()
del _cw_install_formatter_guard, _CW_GUARD_BODY
# --- end of the cairnwork formatter guard --------------------------------------------------------
'''
