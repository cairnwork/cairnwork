"""#2113 redesign: the doctest lock, a runtime check of what the static doctest gate promises.

The static doctest gate (candidate_doctest_signal.py, candidate_doctest_names.py) refuses a
stdlib-named member when the tree may launch a doctest or start-up code. Spelling rules for the
launch keep losing to the next spelling, so a candidate run where that gate is in scope (the change
adds or modifies a stdlib-named member, ``doctest_lock_armed``) also carries this lock. The static
pass then means: no doctest launches and no start-up code appears. The lock watches exactly those
events and latches a refusal; a bypass of the static rules still has to produce one of them to do
harm. ``install_plugin(directory, doctest_lock=True)`` (report_guard.py) appends ``plugin_source``
after the plugin's own text; an unarmed run gets ``""`` and is byte for byte what it was.

The block is written like data_exec_hook.py: functions built with ``exec`` under their own name,
reading only their defaults (bound at install, before any candidate code runs, with the doctest
classes and ``os.path.realpath`` captured then), a latch list kept in those defaults, and the
refusal stamped into the record at ``_Reporter.pytest_sessionfinish`` (field
``doctest_lock_refused``). Three events, all observed on pytest 9.1 / CPython 3.12:

* E1 compile lock. The PEP 578 ``compile`` audit event fires for every doctest example, with the
  file name ``<doctest NAME[N]>``. A compile of such a name refuses (and raises ``DoctestLock``, a
  ``BaseException``) unless it happens inside the call phase of an approved item: a DoctestItem of
  a ``DoctestTextfile`` that is not a ``.py`` file and lies inside ``realpath(rootpath)`` (in-tree
  text files are judged by content statically). This catches ``doctest.testmod()`` and
  ``run_docstring_examples`` from test code and doctests run in setup or teardown.
* E2 collector lock. ``pytest_collectstart`` of any ``DoctestModule`` (``--doctest-modules`` however
  it was switched on) latches, and so does a ``DoctestTextfile`` that is a ``.py`` file or resolves
  outside the root (a directory link that escapes the tree, a non-default ``doctest_glob``).
* E3 registration lock. From ``pytest_collection`` (tryfirst) on, any ``pytest_plugin_registered``
  latches. The static gate refuses any conftest, so nothing registers a plugin during collection
  except test-module ``pytest_plugins`` (however the name is bound), a conftest reached through an
  escaping directory link or ``pluginmanager.register()`` from candidate code. The hook is
  historic: its replays when this plugin registers happen before the arming and do not count.

A latched run is never a pass: the parent reads the names as ``Verdict.data_refused`` (prefix
``PREFIX``) and the reason is ``DOCTEST_LOCK_REFUSED``.

Known limits: code that reaches the block's function defaults or latch (through ``gc`` or a
refusal's traceback frames) can tamper, as with the bytecode and data-exec hooks (docs/SECURITY.md,
F1); runtime code that rewrites doctest internals before running examples is the generic "test
code runs candidate code" class (F2); base runs and collect-only runs are not armed (F3).
"""

from __future__ import annotations

FIELD = "doctest_lock_refused"
PREFIX = "doctest-lock: "


def refused(data: dict) -> tuple[str, ...] | None:
    """The record's ``doctest_lock_refused`` events (``()`` when absent), None when malformed."""
    names = data.get(FIELD, [])
    if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
        return None
    return tuple(names)


def plugin_source(armed: bool) -> str:
    """The block appended to the per-run plugin; ``""`` for an unarmed run."""
    return _BLOCK if armed else ""


_BLOCK = '''
# --- cairnwork doctest lock (#2113): written per run by cairnwork.report_guard from
# --- cairnwork/doctest_lock_hook.py
_CW_LOCK_BODY = """
def audit(event, args, _isinstance=None, _str=None, _startswith=None, _list=None, _type=None,
          _refuse=None, _latch=None, _cur=None, _func=None, _name=None, _stop=None):
    if event == "compile":
        name = args[1]
        if _isinstance(name, _str) and _startswith(name, "<doctest") and _cur[0] is None:
            _latch.append("compile " + _str.__str__(name)[:120])
            raise _refuse("cairnwork: a doctest example is compiled outside an approved item")
    elif event == "cairnwork.doctest_latch":
        box = args[0]
        if _type(box) is _list:
            box += _latch
    elif event == "object.__setattr__" or event == "object.__delattr__":
        target = args[0]
        if _type(target) is _func:
            filename = target.__code__.co_filename
            if _type(filename) is _str and _str.__eq__(filename, _name):
                raise _stop("cairnwork: the doctest lock is fixed")


def inside(node, _realpath=None, _str=None, _isinstance=None, _sep=None):
    path = _realpath(_str(node.path))
    root = _realpath(_str(node.config.rootpath))
    if path.casefold().endswith(".py"):
        return False
    return path.startswith(root + _sep)


def approved(item, _isinstance=None, _item_cls=None, _text_cls=None, _inside=None,
             _Exception=None):
    try:
        return (_isinstance(item, _item_cls) and _isinstance(item.parent, _text_cls)
                and _inside(item.parent))
    except _Exception:
        return False


def call_wrapper(item, _cur=None, _approved=None):
    _cur[0] = item if _approved(item) else None
    try:
        return (yield)
    finally:
        _cur[0] = None


def collectstart(collector, _isinstance=None, _mod_cls=None, _text_cls=None, _inside=None,
                 _latch=None, _Exception=None, _str=None):
    try:
        if _isinstance(collector, _mod_cls):
            _latch.append("collect DoctestModule " + _str(collector.path)[:120])
        elif _isinstance(collector, _text_cls) and not _inside(collector):
            _latch.append("collect doctest file outside the tree " + _str(collector.path)[:120])
    except _Exception:
        _latch.append("collect doctest unreadable")


def collection(_armed=None):
    _armed[0] = True


def registered(plugin, plugin_name, manager, _armed=None, _latch=None, _isinstance=None,
               _str=None):
    if _armed[0]:
        _latch.append("plugin registered during collection: "
                      + (_str.__str__(plugin_name)[:120] if _isinstance(plugin_name, _str) else ""))
"""


def _cw_install_doctest_lock():
    """Install the lock, prove it refuses a stray doctest compile, make the reporter write the
    latch; any failure fails this plugin's import (no record: the run fails)."""
    import os
    import sys
    from _pytest.doctest import DoctestItem, DoctestModule, DoctestTextfile

    class DoctestLock(BaseException):
        """cairnwork: a doctest launched outside what the static gate allows (#2113)."""

    name = "<cairnwork-doctest-lock>"
    latch, cur, armed = [], [None], [False]
    space = {}
    exec(compile(_CW_LOCK_BODY, name, "exec"), space)
    funcs = {key: space.pop(key) for key in (
        "audit", "inside", "approved", "call_wrapper", "collectstart", "collection", "registered",
    )}  # fmt: skip
    space.clear()
    inside, approved = funcs["inside"], funcs["approved"]
    inside.__defaults__ = (os.path.realpath, str, isinstance, os.sep)
    approved.__defaults__ = (isinstance, DoctestItem, DoctestTextfile, inside, Exception)
    funcs["call_wrapper"].__defaults__ = (cur, approved)
    funcs["collectstart"].__defaults__ = (
        isinstance, DoctestModule, DoctestTextfile, inside, latch, Exception, str,
    )  # fmt: skip
    funcs["collection"].__defaults__ = (armed,)
    funcs["registered"].__defaults__ = (armed, latch, isinstance, str)
    hook = funcs["audit"]
    hook.__defaults__ = (
        isinstance, str, str.startswith, list, type, DoctestLock, latch, cur, type(hook), name,
        RuntimeError,
    )  # fmt: skip
    sys.addaudithook(hook)
    live = False
    try:
        compile("0", "<doctest cairnwork-probe[0]>", "eval")
    except DoctestLock:
        live = len(latch) == 1
    latch.clear()
    if not live:
        raise RuntimeError("cairnwork: the doctest lock is not active")
    finish = _Reporter.pytest_sessionfinish
    io, audit = finish.__defaults__[0], sys.audit

    def pytest_sessionfinish(self, session, exitstatus, _io=io, _finish=finish, _audit=audit):
        box = []
        _audit("cairnwork.doctest_latch", box)  # the hook's latch: no one else holds it

        def stamp(payload, write):
            payload["doctest_lock_refused"] = box
            return write

        dumps, dump = _io[0], _io[1]
        return _finish(self, session, exitstatus, (
            lambda payload, *rest: stamp(payload, dumps)(payload, *rest),
            lambda payload, *rest: stamp(payload, dump)(payload, *rest),
        ) + _io[2:])  # fmt: skip

    _Reporter.pytest_sessionfinish = pytest_sessionfinish
    return (
        pytest.hookimpl(wrapper=True)(funcs["call_wrapper"]),
        funcs["collectstart"],
        pytest.hookimpl(tryfirst=True)(funcs["collection"]),
        funcs["registered"],
    )


(
    pytest_runtest_call,
    pytest_collectstart,
    pytest_collection,
    pytest_plugin_registered,
) = _cw_install_doctest_lock()
del _cw_install_doctest_lock, _CW_LOCK_BODY
# --- end of the cairnwork doctest lock -----------------------------------------------------------
'''
