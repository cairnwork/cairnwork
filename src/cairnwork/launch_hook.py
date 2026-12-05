"""#2095 design (b): an armed verifier run refuses to launch any child process.

Why. A candidate that adds a standard-library-named package member (``pkg/json.py``) can shadow
that module in a child interpreter it launches. The #1829 gate (candidate_stdlib_root.py) tries to
see such a launch in the source; every round of that scan lost to a new way of NAMING the launcher
(``os.sys.modules``, a rebound ``getattr``, ``importlib *``, a symlinked helper, ``patch.object``
on a namespace, ``ctypes``). A runtime hook sees the launch itself, whatever it was called. The
gate's small static launcher check stays as it is on main and is OR-ed in; this only adds a check.

What. ``install_plugin(directory, launch_lock=True)`` (report_guard.py) appends a block to the
per-run plugin, BEFORE the data-exec block when both are present, written like data_exec_hook.py:
a PEP 578 audit hook built with ``exec`` under its own name that reads only its defaults. The
plugin is imported by ``-p`` before any conftest, test module or candidate byte runs. The hook
refuses, by raising ``LaunchRefused`` (a ``BaseException``), these events (whatever the argv):

* ``subprocess.Popen``, ``_posixsubprocess.fork_exec``, ``os.system``, ``os.exec``,
  ``os.spawn``, ``os.posix_spawn``, ``os.fork``, ``os.forkpty``, ``pty.spawn``;
* every ``ctypes.*`` event (``ctypes.dlopen``, ``ctypes.dlsym``, ``ctypes.call_function``, ...);
* the ``import`` event for ``_ctypes``, ``cffi``, ``_cffi_backend`` and ``cffi.*``.

The event name is written to a latch first. The reporter asks for the latch at ``sessionfinish``
(the ``cairnwork.launch_latch`` audit event) and writes it as ``launch_refused``; the parent fails
any run whose list is not empty (``LAUNCH_REFUSED``), even when the test caught the refusal, and a
base run is then UNCOMPARABLE, never teeth, as for ``data_exec_refused``.

Install probe. At install the hook proves itself live: ``subprocess.Popen(["/nonexistent"])`` must
raise ``LaunchRefused`` with the latch written and, on Python >= 3.14 only, so must a direct
``_posixsubprocess.fork_exec(...)`` call; else the plugin import raises ``RuntimeError``: no
record, the run fails (fail closed).
Python version matrix (probed on 3.11, 3.12, 3.13 and 3.14): only 3.14 audits
``_posixsubprocess.fork_exec`` (after its argument check, so the probe passes a real argument
list); 3.11 to 3.13 audit ``subprocess.Popen`` only, so there a direct
``_posixsubprocess.fork_exec`` call is NOT audited (a residual, until the OS layer lands) and the
probe does not call it. Unarmed runs are untouched.

Arming (decided at ``VerifyContext.launch_lock`` -> ``armed`` below, once per spec run, from
``run_verifiers``). The doc guessed the flag could ride the ctx field that carries data paths; that
path does not exist (``_prepare_run`` installs the plugin without data paths, the VerifyContext has
no such field, the gate returns None and runs far from the runs, and candidate-tree runs reach
``run_verifiers`` from many callers). So the single choke point decides: armed iff the change set
base..commit has an entry whose path is a stdlib-named module file or package marker
(``_import_dir``), a deleted package marker, or ``stdlib_alias_changes`` reports anything. This is
a superset of "the gate admitted stdlib-named members", so it only arms more. Any exception, a
missing base commit or an unreadable change set arms (fail closed); ``commit == base`` (a base run,
no candidate byte) does not. ``_prepare_run``'s ``launch_lock`` defaults to True: an unknown
caller is armed.

Known limits: native code (a C extension or a library) that forks or execs without an audit event
is not seen until the OS-layer follow-up; code that reaches the latch (``gc`` or a caught
refusal's traceback frames) can clear it, as for the data hook; 3.11 to 3.13 cannot audit a direct
``_posixsubprocess.fork_exec`` (armed runs fail there). See docs/SECURITY.md.
"""

from __future__ import annotations

FIELD = "launch_refused"


def refused(data: dict) -> tuple[str, ...] | None:
    """The record's ``launch_refused`` events (``()`` when absent), None when malformed."""
    names = data.get(FIELD, [])
    if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
        return None
    return tuple(names)


def armed(repo, base_commit, commit) -> bool:
    """True when a run of ``commit`` must launch no process (see the module docstring)."""
    from cairnwork.candidate_stdlib_alias import stdlib_alias_changes
    from cairnwork.candidate_stdlib_root import _NAMES, _import_dir, _is_marker
    from cairnwork.changeset import read_change_set

    try:
        if base_commit is None:
            return True
        if base_commit == commit:
            return False
        entries = list(read_change_set(repo, base_commit, commit).entries)
        for entry in entries:
            if _import_dir(entry.path) is not None:
                return True
            if entry.change_type == "DELETE" and _is_marker(entry.path):
                return True
        return bool(stdlib_alias_changes(repo, commit, entries, {e.path for e in entries}, _NAMES))
    except Exception:  # noqa: BLE001 - fail closed: anything unreadable arms
        return True


def plugin_source(armed: bool) -> str:
    """The block appended to the per-run plugin; ``""`` when the run is not armed."""
    return _BLOCK if armed else ""


_BLOCK = '''
# --- cairnwork launch hook (#2095): written per run by cairnwork.report_guard from
# --- cairnwork/launch_hook.py
_CW_LAUNCH_BODY = """
def hook(event, args, _t=None, _str=None, _events=None, _imports=None, _refuse=None, _stop=None,
         _type_error=None, _func=None, _name=None, _latch=None):
    if event == "import":
        try:  # an exact copy of the name's own text, no method of a subclass
            name = _str.__str__(args[0])
        except _type_error:
            _latch.append("import <unreadable>")
            raise _refuse("cairnwork: an import name that is not text is refused") from None
        if name not in _imports and name[:5] != "cffi.":
            return
        event = "import " + name
    elif event in _events or event[:7] == "ctypes.":
        pass
    elif event == "cairnwork.launch_latch":
        box = args[0]
        if _t(box) is list:
            box += _latch
        return
    elif event == "object.__setattr__" or event == "object.__delattr__":
        target = args[0]
        if _t(target) is _func:
            filename = target.__code__.co_filename
            if _t(filename) is _str and _str.__eq__(filename, _name):
                raise _stop("cairnwork: the launch hook is fixed")
        return
    else:
        return
    _latch.append(event)
    raise _refuse("cairnwork: this run may not start a process: " + event)
"""


def _cw_install_launch_hook():
    """Install the launch hook, prove it refuses a Popen and a direct fork_exec, and make the
    reporter write the latch; any failure fails this plugin's import (no record: run fails)."""
    import os
    import subprocess
    import sys
    import types

    import _posixsubprocess

    class LaunchRefused(BaseException):
        \"\"\"cairnwork: an armed verifier run tried to start a process (#2095).\"\"\"

    name = "<cairnwork-launch-hook>"
    events = frozenset((
        "subprocess.Popen", "_posixsubprocess.fork_exec", "os.system", "os.exec", "os.spawn",
        "os.posix_spawn", "os.fork", "os.forkpty", "pty.spawn",
    ))  # fmt: skip
    imports = frozenset(("_ctypes", "cffi", "_cffi_backend"))
    latch = []
    space = {}
    exec(compile(_CW_LAUNCH_BODY, name, "exec"), space)
    hook = space.pop("hook")
    space.clear()
    hook.__defaults__ = (
        type, str, events, imports, LaunchRefused, RuntimeError, TypeError, types.FunctionType,
        name, latch,
    )  # fmt: skip
    sys.addaudithook(hook)
    live = True
    probes = (("subprocess.Popen", lambda: subprocess.Popen(["/nonexistent"])),)
    want_seen = {"subprocess.Popen"}
    pipe = os.pipe()  # the argument check of a direct fork_exec wants a real pipe end (>= 3)
    if sys.version_info >= (3, 14):  # only there is fork_exec audited; below it, it would fork
        want_seen.add("_posixsubprocess.fork_exec")
        for count in (22, 23):  # the argument count differs by version; a wrong one is a TypeError
            argv = [["x"], [b"/nonexistent"], True, (), None, None, -1, -1, -1, -1, -1, -1]
            argv += [pipe[0], pipe[1], False, False, -1, None, None, None, -1, None]
            argv += [False] if count == 23 else []
            call = lambda a=argv: _posixsubprocess.fork_exec(*a)  # noqa: E731
            probes += (("_posixsubprocess.fork_exec", call),)
    seen = set()
    for want, probe in probes:
        try:
            probe()
        except LaunchRefused:
            seen.add(want)
            live = live and latch == [want]
        except TypeError:
            pass  # not this version's argument count
        except Exception:  # noqa: BLE001 - not refused: not live
            live = False
        else:
            live = False
        latch.clear()
    os.close(pipe[0])
    os.close(pipe[1])
    if not live or seen != want_seen:
        raise RuntimeError("cairnwork: the launch hook is not active")
    if sys.version_info < (3, 14):  # say so: a direct fork_exec is not refused here (#2095)
        sys.stderr.write(
            "cairnwork launch hook: fork_exec-unaudited on Python %d.%d; a direct "
            "_posixsubprocess.fork_exec call is not refused (#2095 residual)\\n"
            % sys.version_info[:2]
        )
    finish = _Reporter.pytest_sessionfinish
    io, audit = finish.__defaults__[0], sys.audit

    def pytest_sessionfinish(self, session, exitstatus, _io=io, _finish=finish, _audit=audit):
        box = []
        _audit("cairnwork.launch_latch", box)  # the hook's latch: no one else holds it

        def stamp(payload, write):
            payload["launch_refused"] = box
            return write

        dumps, dump = _io[0], _io[1]
        return _finish(self, session, exitstatus, (
            lambda payload, *rest: stamp(payload, dumps)(payload, *rest),
            lambda payload, *rest: stamp(payload, dump)(payload, *rest),
        ) + _io[2:])  # fmt: skip

    _Reporter.pytest_sessionfinish = pytest_sessionfinish


_cw_install_launch_hook()
del _cw_install_launch_hook, _CW_LAUNCH_BODY
# --- end of the cairnwork launch hook ------------------------------------------------------------
'''
