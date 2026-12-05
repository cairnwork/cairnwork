# exec_watch (experimental, default off, Issue #2099)

Runs the deferred test once on base and once on the candidate, each under an audit-hook probe
installed as `sitecustomize` in the pytest process and in every Python child that inherits the
environment. It compares what actually ran. Off unless `CAIRNWORK_EXP_EXEC_WATCH=1`; with the flag
off the CLI prints `{"verdict": "DISABLED"}` and does nothing. Core never imports this package.

```
CAIRNWORK_EXP_EXEC_WATCH=1 python -m experimental.exec_watch --repo R --base <40hex> \
  --candidate <40hex> --target tests/test_x.py --out NEW_DIR [--pythonpath src] [--python PY]
```

## Rules (from the three M1 probe rounds in #2099)
- **C** (refuses alone): a candidate-changed file executed or imported in the candidate run, not
  loaded by base, whose name collides (stdlib name, a stem base loaded, or a module name base
  loaded / whose top level is stdlib).
- **S** (refuses alone): a subprocess not seen in base whose argv, cwd or PYTHONPATH names a
  candidate-changed file or a directory the candidate added.
- **A** (refuses alone): a spec-less module or a replaced pre-existing module at process exit.
- **aux** (recorded, never refuses): `sys.path`, `meta_path`, `path_hooks` edits.

## Fails closed
`OBSERVER_INCOMPLETE` (no end record, sequence gap, unparseable line), `OBSERVER_TAMPERED`
(os.write, json.dumps, sys.modules or the probe module replaced), `CHILD_RECORD_MISSING` (a Python
child with no record, e.g. its env dropped PYTHONPATH or it ran with `-I`; tolerated only when base
did the same), `UNCOMPARABLE` (base itself incomplete) and `OBSERVER_ERROR` all REFUSE.

## Threat model and limits
Same-process measurement, not a boundary. Known gaps: ctypes memory edits; Python started through
a non-Python intermediary (`sh -c python ...`, only S sees the argv); code the deferred test never
reaches. Not sandboxed by itself: run it inside the lab sandbox. Promotion needs the A/B in the
spec (Issue #2099); expires on the date in `EXPIRES`.
