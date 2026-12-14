"""Repeatable wall-clock benchmark of Cairnwork's main user-facing paths (PERF-PLAN.md).

Run from the repository root after ``uv sync --locked``::

    uv run python bench/bench_perf.py                 # every case, 5 runs each
    uv run python bench/bench_perf.py --runs 7 --only verify,help
    uv run python bench/bench_perf.py --suite         # also the full pytest suite (-n 8), once

Each case runs ``--runs`` times and reports the median, min and max wall seconds. The fixture is
the same seeded project ``cairnwork demo`` uses (a one-line bug, a test that catches it, the fix
as the candidate), built once per invocation; setup (git fixture, private venv, keys) is not
timed. The host line records the load average and free memory before and after, because the
numbers are only comparable between runs on the same host under a similar load.

This is a measuring tool only: it calls the same public entry points a user runs and changes
nothing in the product.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BIN = Path(sys.executable).parent
SCRIPTS = ("cairnwork", "cairnwork-route", "cairnwork-issues", "cairnwork-verify")
SCRIPTS += ("cairnwork-attest",)


def host() -> dict:
    free = ""
    if shutil.which("memory_pressure"):
        out = subprocess.run(["memory_pressure"], capture_output=True, text=True).stdout
        free = out.strip().splitlines()[-1] if out.strip() else ""
    head = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True,
                          text=True).stdout.strip()  # fmt: skip
    return {"node": platform.node(), "machine": platform.machine(), "cpus": os.cpu_count(),
            "python": platform.python_version(), "load": os.getloadavg(), "memory": free,
            "head": head, "time": time.strftime("%Y-%m-%dT%H:%M:%S%z")}  # fmt: skip


def timed(fn, runs: int) -> dict:
    samples = []
    for _ in range(runs):
        start = time.perf_counter()
        fn()
        samples.append(time.perf_counter() - start)
    return {"median": round(statistics.median(samples), 4), "min": round(min(samples), 4),
            "max": round(max(samples), 4), "runs": runs}  # fmt: skip


def run(argv: list[str], *, stdin: str = "", ok=(0,)) -> str:
    done = subprocess.run(argv, input=stdin, capture_output=True, text=True, check=False)
    if done.returncode not in ok:
        raise SystemExit(f"bench: {argv[:3]} exited {done.returncode}: {done.stderr[-800:]}")
    return done.stdout


class Fixture:
    """The demo project, its private venv, and a fresh state directory per verify."""

    def __init__(self, work: Path) -> None:
        from cairnwork_quickstart import cli

        self.cli, self.work = cli, work
        self.repo, self.shas = cli._build_fixture(work / "fixture")
        self.python = cli._build_venv(work / "venv")
        self.count = 0

    def state(self) -> Path:
        self.count += 1
        return self.cli._demo_state(self.work / f"state{self.count}", self.python)

    def verify(self, state: Path | None = None) -> dict:
        result = self.cli._verify(state or self.state(), self.repo, self.shas)
        if not (result.get("verified") and result.get("core_status") == "VERIFIED"):
            raise SystemExit(f"bench: the demo candidate was not VERIFIED: {result.get('reason')}")
        return result

    def request(self) -> str:
        return json.dumps({
            "idempotency_key": "bench-1", "card_hash": "card-bench-1", "title": "fix total",
            "instructions": "total([]) must be 0", "repo": str(self.repo),
            "base_commit": self.shas["base"], "allowed_files": ["src/calc.py"],
            "verifiers": [["pytest", ["python3", "-m", "pytest", "-q", "tests/test_calc.py"]]],
        })  # fmt: skip


def case_help(fx: Fixture, runs: int) -> dict:
    out = {}
    for name in SCRIPTS:
        out[f"help:{name}"] = timed(lambda n=name: run([str(BIN / n), "--help"]), runs)
    return out


def case_verify(fx: Fixture, runs: int) -> dict:
    fx.verify()  # warm the page cache and bytecode once, untimed
    return {"verify:in-process": timed(fx.verify, runs)}


def case_route(fx: Fixture, runs: int) -> dict:
    state, route = fx.state(), str(BIN / "cairnwork-route")
    fx.verify(state)  # a state that has seen one real attempt
    check = [route, "--state", str(state), "check"]
    return {
        "route:check": timed(lambda: run(check, stdin=fx.request()), runs),
        "route:in-flight": timed(lambda: run([route, "--state", str(state), "in-flight"]), runs),
    }


def case_attest(fx: Fixture, runs: int) -> dict:
    state = fx.state()
    result = fx.verify(state)
    attest = str(BIN / "cairnwork-attest")
    keys = run([attest, "keygen", "--state", str(state)])
    pem = fx.work / "pub.pem"
    pem.write_text("-----BEGIN PUBLIC KEY-----" + keys.split("-----BEGIN PUBLIC KEY-----")[1])
    bundle = fx.work / "bundle.json"
    statement = [attest, "statement", "--state", str(state), "--task-id", result["task_id"],
                 "--attempt-id", result["attempt_id"], "--candidate", result["candidate_commit"],
                 "--out", str(bundle), "--sign"]  # fmt: skip

    def sign() -> None:
        bundle.unlink(missing_ok=True)
        run(statement)

    out = {"attest:statement-sign": timed(sign, runs)}
    verify = [attest, "verify", str(bundle), "--public-key", str(pem), "--repo", str(fx.repo),
              "--candidate", result["candidate_commit"]]  # fmt: skip
    out["attest:verify"] = timed(lambda: run(verify, ok=(0, 1)), runs)
    return out


def case_demo(fx: Fixture, runs: int) -> dict:
    return {"demo:end-to-end": timed(lambda: run([str(BIN / "cairnwork"), "demo"]), runs)}


def case_pytest_subset(fx: Fixture, runs: int) -> dict:
    argv = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-x",
            "tests/attest", "tests/test_route.py"]  # fmt: skip
    return {"pytest:subset": timed(lambda: run(argv), runs)}


CASES = {"help": case_help, "verify": case_verify, "route": case_route, "attest": case_attest,
         "demo": case_demo, "pytest": case_pytest_subset}  # fmt: skip


def suite() -> dict:
    env = {**os.environ, "CAIRNWORK_REQUIRE_SANDBOX": "1"}
    argv = [sys.executable, "-m", "pytest", "-q", "-n", "8", "-p", "no:cacheprovider",
            "-m", "not verifier_account"]  # fmt: skip
    start = time.perf_counter()
    done = subprocess.run(argv, cwd=ROOT, env=env, capture_output=True, text=True, check=False)
    tail = done.stdout.strip().splitlines()[-1:] or [""]
    return {"pytest:full-n8": {"seconds": round(time.perf_counter() - start, 1),
                               "rc": done.returncode, "summary": tail[0]}}  # fmt: skip


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--only", default=",".join(CASES))
    parser.add_argument("--suite", action="store_true", help="also the full suite, once")
    parser.add_argument("--out", default="", help="write the JSON report here too")
    args = parser.parse_args(argv)
    report: dict = {"host_before": host(), "results": {}}
    work = Path(tempfile.mkdtemp(prefix="cairnwork-bench.")).resolve()
    try:
        fx = Fixture(work)
        for name in args.only.split(","):
            report["results"].update(CASES[name](fx, args.runs))
            print(f"done {name}", file=sys.stderr)
        if args.suite:
            report["results"].update(suite())
    finally:
        shutil.rmtree(work, ignore_errors=True)
    report["host_after"] = host()
    text = json.dumps(report, indent=2)
    print(text)
    if args.out:
        Path(args.out).write_text(text + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
