"""Copied in as ``sitecustomize`` for every Python process of an exec_watch run.

It only records; it never blocks. Everything it needs is captured in closures at start-up, and at
exit it reports whether any of those were replaced, so a candidate that patches the observer is
reported (and refused by the parent) instead of silently going dark.
"""

import atexit
import json
import os
import sys

# multiprocessing swaps the child's main module in on purpose; that is not a candidate signal.
MAINS = ("__main__", "__mp_main__")


def _recorder(fd, state):
    write, dumps = os.write, json.dumps

    def rec(row):
        row = {"pid": state["pid"], "seq": state["seq"], **row}
        state["seq"] += 1
        try:
            write(fd, (dumps(row, separators=(",", ":")) + "\n").encode())
        except Exception:  # noqa: BLE001, S110 - the parent treats a gap as incomplete
            pass

    return rec


def _text(value):
    return os.fsdecode(value) if isinstance(value, (str, bytes)) else str(value)


def _spawner(rec, interpreter):
    def spawn(exe, argv, cwd, env):
        if isinstance(argv, (str, bytes)):
            argv = [argv]
        args = [_text(a)[:2000] for a in list(argv or ())[:64]]
        first = _text(exe) if isinstance(exe, (str, bytes)) else (args[0] if args else "")
        py = os.path.basename(first).startswith("python")
        py = py or os.path.realpath(first) == interpreter
        pp = None
        if env is not None:
            for key, value in dict(env).items():
                if _text(key) == "PYTHONPATH":
                    pp = _text(value)
        cwd = _text(cwd) if isinstance(cwd, (str, bytes)) else None
        rec({"k": "spawn", "exe": first, "argv": args, "cwd": cwd, "pp": pp,
             "env": env is not None, "py": py})  # fmt: skip

    return spawn


def _hook(rec, prefix, spawn, seen):
    def hook(event, args):
        try:
            if event == "exec":
                name = getattr(args[0], "co_filename", "")
                if isinstance(name, str) and name.startswith(prefix) and name not in seen:
                    seen.add(name)
                    rec({"k": "exec", "f": name})
            elif event == "subprocess.Popen":
                spawn(args[0], args[1], args[2], args[3])
            elif event in ("os.posix_spawn", "os.exec"):
                spawn(args[0], args[1], None, args[2])
            elif event == "os.system":
                spawn("/bin/sh", ["sh", "-c", args[0]], None, None)
        except Exception:  # noqa: BLE001, S110 - an audit hook must never raise into the run
            pass

    return hook


def _tamper_check(me):
    write, dumps, modules = os.write, json.dumps, sys.modules
    funcs = dict(vars(me)) if me is not None else {}

    def tampered():
        out = [n for n, ok in (("os.write", os.write is write), ("json.dumps", json.dumps is dumps),
               ("sys.modules", sys.modules is modules)) if not ok]  # fmt: skip
        if me is not None and (
            modules.get(me.__name__) is not me
            or any(vars(me).get(k) is not v for k, v in funcs.items() if callable(v))
        ):
            out.append("observer module")
        return out

    return tampered


def _ender(rec, state, prefix, tampered):
    modules, start = sys.modules, dict(sys.modules)
    path0, items0 = sys.path, list(sys.path)
    meta0, hooks0 = len(sys.meta_path), len(sys.path_hooks)

    def end():
        specless, replaced = [], []
        for name, module in list(modules.items()):
            try:
                origin = getattr(module, "__file__", None)
                if isinstance(origin, str) and origin.startswith(prefix):
                    rec({"k": "mod", "n": name, "f": origin})
                if getattr(module, "__spec__", 1) is None and name not in (*MAINS, "builtins"):
                    specless.append(name)
                if name in start and start[name] is not module and name not in MAINS:
                    replaced.append(name)
            except Exception:  # noqa: BLE001 - a hostile module object is itself a signal
                specless.append(name)
        aux = []
        if sys.path is not path0:
            aux.append("sys.path object replaced")
        elif list(sys.path) != items0:
            aux.append("sys.path changed")
        if len(sys.meta_path) != meta0 or len(sys.path_hooks) != hooks0:
            aux.append("meta_path or path_hooks changed")
        rec({"k": "end", "n": state["seq"] + 1, "specless": specless, "replaced": replaced,
             "tampered": tampered(), "aux": aux})  # fmt: skip

    return end


def _install():
    log, root = os.environ.get("CW_EXEC_WATCH_LOG"), os.environ.get("CW_EXEC_WATCH_ROOT")
    if not log or not root:
        return
    prefix = root.rstrip("/") + "/"
    state = {"pid": os.getpid(), "seq": 0}
    seen = set()
    rec = _recorder(os.open(log, os.O_WRONLY | os.O_APPEND), state)
    getpid, getppid, orig = os.getpid, os.getppid, sys.orig_argv

    def hello(forked):
        argv = [str(a)[:2000] for a in orig[:64]]
        rec({"k": "hello", "ppid": getppid(), "argv": argv, "forked": forked})

    def after_fork():
        state["pid"], state["seq"] = getpid(), 0
        seen.clear()
        hello(True)

    hello(False)
    tampered = _tamper_check(sys.modules.get(__name__))
    os.register_at_fork(after_in_child=after_fork)
    atexit.register(_ender(rec, state, prefix, tampered))
    sys.addaudithook(_hook(rec, prefix, _spawner(rec, os.path.realpath(sys.executable)), seen))


_install()
