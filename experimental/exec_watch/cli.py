"""python -m experimental.exec_watch --repo R --base SHA --candidate SHA --target T --out DIR

Does nothing unless CAIRNWORK_EXP_EXEC_WATCH=1. With the flag on, any observer failure is a
REFUSE, never a PASS.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from experimental.exec_watch.runner import Job, observe

FLAG = "CAIRNWORK_EXP_EXEC_WATCH"


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m experimental.exec_watch")
    parser.add_argument("--repo", required=True, type=Path)
    parser.add_argument("--base", required=True)
    parser.add_argument("--candidate", required=True)
    parser.add_argument("--target", required=True)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--pythonpath", action="append", default=[])
    parser.add_argument("--python", default=sys.executable)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if os.environ.get(FLAG) != "1":
        print(json.dumps({"verdict": "DISABLED"}))
        return 0
    args.out.mkdir(mode=0o700)
    out = args.out.resolve()
    job = Job(args.repo.resolve(), args.base, args.candidate, args.target,
              tuple(args.pythonpath), args.python)  # fmt: skip
    try:
        row = observe(job, out)
    except Exception as exc:  # noqa: BLE001 - fail closed on any observer error
        row = {"verdict": "REFUSE", "reasons": ["OBSERVER_ERROR"], "detail": str(exc)[:500]}
    (out / "exec_watch.json").write_text(json.dumps(row, sort_keys=True) + "\n")
    print(json.dumps(row, sort_keys=True))
    return 0
