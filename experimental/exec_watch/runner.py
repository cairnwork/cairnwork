"""Check out base and candidate, run the deferred test once in each under the probe."""

from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from cairnwork.gitcmd import CLONE_ISOLATED, OID, run_git
from experimental.exec_watch import probe_site
from experimental.exec_watch.judge import Run, decide, parse

ENV_KEEP = ("PATH", "LANG", "LC_ALL", "HOME", "TMPDIR")


@dataclass(frozen=True)
class Job:
    repo: Path
    base: str
    candidate: str
    target: str
    pythonpath: tuple[str, ...]
    python: str
    timeout: float = 300


def _safe_rel(rel: str) -> str:
    path = PurePosixPath(rel)
    if path.is_absolute() or ".." in path.parts or not path.parts or rel.startswith("-"):
        raise ValueError(f"not a safe relative path: {rel!r}")
    return path.as_posix()


def _checkout(job: Job, sha: str, dest: Path) -> Path:
    run_git(dest.parent, *CLONE_ISOLATED, "--", str(job.repo), str(dest), isolate_config=True)
    run_git(dest, "checkout", "-q", "--detach", sha, "--", isolate_config=True)
    return dest.resolve()


def _added_dirs(cand: Path, base: Path, job: Job) -> set[str]:
    added = run_git(cand, "diff", "--name-only", "--no-renames", "--diff-filter=A", "-z",
                    job.base, job.candidate, "--")  # fmt: skip
    dirs = set()
    for name in filter(None, added.split("\0")):
        for parent in PurePosixPath(name).parents:
            if parent.parts and not (base / parent).exists():
                dirs.add(parent.as_posix())
    return dirs


def run_side(job: Job, checkout: Path, hook: Path, log: Path) -> Run:
    log.write_text("")
    env = {key: os.environ[key] for key in ENV_KEEP if key in os.environ}
    roots = [
        str(hook),
        *(str(checkout / (p if p == "." else _safe_rel(p))) for p in job.pythonpath),
    ]
    env.update(
        PYTHONPATH=os.pathsep.join(roots),
        PYTHONDONTWRITEBYTECODE="1",
        CW_EXEC_WATCH_LOG=str(log),
        CW_EXEC_WATCH_ROOT=str(checkout),
    )
    argv = [job.python, "-P", "-m", "pytest", "-q", "-p", "no:cacheprovider",
            "--rootdir", str(checkout), "--", job.target]  # fmt: skip
    proc = subprocess.Popen(  # noqa: S603 - fixed argv, no shell
        argv, cwd=checkout, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    )
    try:
        proc.wait(timeout=job.timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()
    lines = log.read_text(errors="replace").splitlines()
    return parse(lines, str(checkout), proc.pid, (os.path.realpath(checkout),))


def observe(job: Job, out: Path) -> dict:
    if not OID.fullmatch(job.base) or not OID.fullmatch(job.candidate):
        raise ValueError("base and candidate must be 40-hex ids")
    target = _safe_rel(job.target.split("::", 1)[0])
    hook = out / "hook"
    hook.mkdir()
    shutil.copyfile(probe_site.__file__, hook / "sitecustomize.py")
    base = _checkout(job, job.base, out / "base")
    cand = _checkout(job, job.candidate, out / "cand")
    changed_text = run_git(cand, "diff", "--name-only", "--no-renames", "-z",
                           job.base, job.candidate, "--")  # fmt: skip
    changed = set(filter(None, changed_text.split("\0")))
    added_dirs = _added_dirs(cand, base, job)
    (base / target).parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(cand / target, base / target)  # the deferred test runs on both sides
    base_run = run_side(job, base, hook, out / "base.log")
    cand_run = run_side(job, cand, hook, out / "cand.log")
    return decide(base_run, cand_run, changed, added_dirs)
