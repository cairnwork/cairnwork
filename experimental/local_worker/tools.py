"""Tool layer of the local worker arm (#88): every tool call runs as _cairnwork_worker.

The agent loop (agent.py) may run as the Owner, but it must
never read the checkout itself: the only text it may hand the model is ``ToolCall.output``, which is
what the wrapper ``local-worker-tool`` printed while running as the worker account under its own
Seatbelt profile (knowledge addendum 2026-10-23 §0a item 1). This module therefore opens exactly one
file itself, the append-only call log.

Each call is logged as one JSON line carrying the per-turn fields of the episode corpus spec
(EPISODE_CORPUS_SPEC_ZH §4: action_type, tool_args, exit_code, stdout_bytes, stdout_truncated,
error_category, duration_ms); the loop adds the token counts with ``ToolCall.as_turn``.
"""

from __future__ import annotations

import hashlib
import json
import os
import pwd
import secrets
import signal
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path

from cairnwork.safe_kill import safe_killpg
from experimental.local_worker.toolcall import REFUSED_EXIT as REFUSED_EXIT  # re-exported
from experimental.local_worker.toolcall import ToolCall as ToolCall
from experimental.local_worker.toolcall import _clip
from experimental.local_worker.toolcall import error_category as error_category
from experimental.local_worker.write_scope import wrapper_args

WORKER_USER = "_cairnwork_worker"
INSTALLED_WRAPPER = Path("/Users/Shared/cairnwork-worker/local-bin/local-worker-tool")
SUDO = "/usr/bin/sudo"
TERM_GRACE_SECONDS = 5.0  # after SIGTERM, and again after SIGKILL, before giving up on a wait
KILL_GRACE_SECONDS = 2 * TERM_GRACE_SECONDS  # how long a timed-out call can outlive its timeout
SWEEP_TIMEOUT_SECONDS = 10.0  # the sweep after a pytest run or a timed-out tool call
TOOL_ACTIONS = ("list", "read", "write", "search", "search-probe", "pytest", "pytest-ro")
TEST_ACTIONS = ("pytest", "pytest-ro")  # pytest-ro: nothing in the checkout writable (PAUSE)
# The only actions that start while ``read_only_until_plan``: none can write the checkout.
READ_ONLY_WINDOW_ACTIONS = ("list", "read", "search", "search-probe", "pytest-ro", "sweep")
READ_ONLY_WINDOW_ACTIONS += ("status", "numstat", "tracked", "digest", "check")
START_MARKER = "LOCAL_WORKER_STARTED"  # first line the wrapper prints on stderr: "<marker> <nonce>"
DEFAULT_MAX_OUTPUT_BYTES = 20_000
DEFAULT_TIMEOUT_SECONDS = 300.0
CAPTURE_LIMIT = 8 * 1024 * 1024  # per stream; output goes to a temp file, never unbounded memory

# (exit code or None on timeout, stdout, stderr). A stream longer than CAPTURE_LIMIT is a capped
# capture (subprocess_invoker returns head + marker + tail, always more than CAPTURE_LIMIT bytes;
# a stream it read whole is at most CAPTURE_LIMIT): ToolCall.capture_complete is then False.
Invoked = tuple[int | None, bytes, bytes]
Invoker = Callable[[list[str], bytes | None, float], Invoked]


class WorkerIsolationError(RuntimeError):
    """sudo could not start the wrapper as the worker: fail closed, never fall back to the Owner."""


class PrePlanReadOnly(WorkerIsolationError):
    """PAUSE's read-only window (#476 AC8 a): an action that may write the checkout was asked for
    before the plan arrived. Nothing started."""


class ToolDeadline(TimeoutError):
    """Not enough time before ``WorkerTools.deadline`` to start a wrapper call and wait it out
    (its timeout, the kill grace and, for a tool action, the sweep after it): nothing started."""


def _nonce_args(nonce: str | None) -> list[str]:
    return ["--start-nonce", nonce] if nonce else []


def sudo_argv(
    wrapper: Path, action: str, run_root: str, args: Sequence[str], nonce: str | None = None
) -> list[str]:
    head = [SUDO, "-n", "-u", WORKER_USER, str(wrapper)]
    return [*head, *_nonce_args(nonce), action, run_root, *args]


def direct_argv(
    wrapper: Path, action: str, run_root: str, args: Sequence[str], nonce: str | None = None
) -> list[str]:
    """Owner runs the wrapper itself: Seatbelt only, no uid layer (tests, pre-install canary)."""
    return ["/bin/sh", str(wrapper), *_nonce_args(nonce), action, run_root, *args]


def _captured(fh) -> bytes:
    """The whole capture file if it has at most CAPTURE_LIMIT bytes, else its head and tail
    around a marker (more than CAPTURE_LIMIT bytes in all: that length says it was capped)."""
    size = os.fstat(fh.fileno()).st_size
    fh.seek(0)
    if size <= CAPTURE_LIMIT:
        return fh.read()
    half = CAPTURE_LIMIT // 2
    head = fh.read(half)
    fh.seek(size - half)
    return head + f"\n[... {size - 2 * half} bytes not captured ...]\n".encode() + fh.read(half)


def _signal(proc: subprocess.Popen, kill: bool) -> None:
    try:
        proc.kill() if kill else proc.terminate()
    except (PermissionError, ProcessLookupError):
        pass  # setuid sudo may refuse the Owner's signal; the caller sweeps the run instead


def _kill_group(proc: subprocess.Popen) -> None:
    try:
        safe_killpg(proc.pid, signal.SIGKILL)
    except (PermissionError, ProcessLookupError):
        pass  # gone already, or setuid sudo refuses the Owner's signal (the caller sweeps the run)


def subprocess_invoker(env: dict[str, str] | None = None) -> Invoker:
    """Run argv with stdout/stderr in temp files (bounded memory, and no hang on a grandchild
    that keeps a pipe open). On timeout: signal, wait briefly, and report exit code None."""

    def invoke(argv: list[str], stdin: bytes | None, timeout: float) -> Invoked:
        with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
            proc = subprocess.Popen(  # noqa: S603 - argv is built here from fixed parts
                argv,
                stdin=subprocess.PIPE,
                stdout=out,
                stderr=err,
                env=env,
                cwd="/",
                start_new_session=True,
            )
            rc: int | None
            try:
                proc.communicate(stdin or b"", timeout=timeout)
                rc = proc.returncode
            except subprocess.TimeoutExpired:
                rc = None
                _signal(proc, kill=False)
                try:
                    proc.wait(timeout=TERM_GRACE_SECONDS)
                except subprocess.TimeoutExpired:
                    _signal(proc, kill=True)
                    try:
                        proc.wait(timeout=TERM_GRACE_SECONDS)  # reap it: no zombie per timeout
                    except subprocess.TimeoutExpired:
                        pass  # a refused signal; the sweep that follows kills the worker side
            finally:  # every exit (also an interrupt): the child's group must not outlive the call
                _kill_group(proc)
            return rc, _captured(out), _captured(err)

    return invoke


class WorkerTools:
    """list_dir / read_file / write_file / edit_file / run_tests / status / digest / numstat /
    tracked, as the worker.

    ``mode="worker"`` (the only mode an experiment may use) goes through ``sudo -n -u
    _cairnwork_worker`` and the installed wrapper. ``mode="direct"`` runs a wrapper copy as the
    Owner; it exists for tests and for the Seatbelt half of the canary before installation.
    """

    def __init__(
        self,
        run_root: Path,
        log_path: Path,
        *,
        mode: str = "worker",
        wrapper: Path = INSTALLED_WRAPPER,
        invoker: Invoker | None = None,
        max_output_bytes: int = DEFAULT_MAX_OUTPUT_BYTES,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    ) -> None:
        if mode not in ("worker", "direct"):
            raise ValueError(f"unknown mode {mode!r}")
        self.run_root = str(run_root)
        self.log_path = log_path
        self.mode = mode
        self.wrapper = wrapper
        self.invoker = invoker or subprocess_invoker()
        self.max_output_bytes = max_output_bytes
        self.timeout_seconds = timeout_seconds
        self.identity = WORKER_USER if mode == "worker" else pwd.getpwuid(os.getuid()).pw_name
        self.turn_index = 0
        # Absolute end (on ``clock``) for every wrapper call, the waits after a timeout and the
        # sweep included; None: each call just gets timeout_seconds (canary, tests).
        self.deadline: float | None = None
        self.clock: Callable[[], float] = time.monotonic
        self.calls_started = 0  # wrapper processes started: a tool may have changed the tree
        self.last_complete = True  # whether the last wrapper call's output was captured whole
        self.write_scope: tuple[str, ...] | None = None  # writes only here (write_scope.py)
        self.read_only_until_plan = False  # PAUSE sets it (#476): READ_ONLY_WINDOW_ACTIONS only
        self._window_lock = threading.Lock()  # the window's check and calls_started, together

    def enter_read_only_if_unused(self) -> bool:
        """PAUSE (#476): enter the read-only window only if no wrapper call has started yet, in
        one step with the check _invoke makes before it starts one. False: a call started."""
        with self._window_lock:
            if self.calls_started:
                return False
            self.read_only_until_plan = True
            return True

    # -- the actions -------------------------------------------------------------------------
    def list_dir(self, path: str = ".") -> ToolCall:
        return self._call("list_dir", "list", [path], {"path": path})

    def read_file(self, path: str, start: int | None = None, end: int | None = None) -> ToolCall:
        """The whole file, as the worker; a range (logged) is sliced by reading.page."""
        args = {"path": path, "start_line": start, "end_line": end}
        return self._call(
            "read_file", "read", [path], {k: v for k, v in args.items() if v is not None}
        )

    def write_file(self, path: str, content: str) -> ToolCall:
        args = {"path": path, "content": content}
        argv = [path, *wrapper_args(self.write_scope)]
        return self._call("write_file", "write", argv, args, stdin=content.encode())

    def search(self, pattern: str, path: str = ".", regex: bool = False) -> ToolCall:
        """Matching lines (grep -rnI) under ``path``, read-only, as the worker."""
        args = {"pattern": pattern, "path": path, "regex": regex}
        mode = "regex" if regex else "fixed"
        return self._call("search", "search", [mode, pattern, path], args)

    def search_probe(self) -> ToolCall:
        """The canary's check that search's profile denies writes (wrapper action search-probe)."""
        return self._call("search_probe", "search-probe", [], {})

    def run_tests(self, pytest_args: Sequence[str], read_only: bool = False) -> ToolCall:
        """``read_only``: the wrapper's pytest-ro, whose profile denies every checkout write."""
        args = list(pytest_args)
        action = "pytest-ro" if read_only else "pytest"
        return self._call("run_test", action, args, {"pytest_args": args})

    def edit_file(self, path: str, target: str, replacement: str) -> ToolCall:
        """Replace the single exact occurrence of ``target``; the text comes from a worker read."""
        tool_args = {"path": path, "target": target, "replacement": replacement}
        started = time.monotonic()
        budget_end = self.clock() + self.timeout_seconds  # one timeout for the read and the write
        rc, out, err = self._invoke("read", [path], None)
        if rc != 0:
            call = self._log("edit_file", tool_args, rc, out + err, started)
            self._after("read", rc)
            return call
        if not self.last_complete:  # a capped read is not the file: never write it back
            note = f"edit_file: {path} is too large to edit; nothing written\n"
            return self._log("edit_file", tool_args, 1, note.encode(), started)
        try:
            text = out.decode("utf-8")
        except UnicodeDecodeError:
            note = f"edit_file: {path} is not UTF-8 text; nothing written\n"
            return self._log("edit_file", tool_args, 1, note.encode(), started)
        count = text.count(target) if target else 0
        if count != 1:
            note = f"edit_file: target occurs {count} times in {path}; nothing written\n"
            return self._log("edit_file", tool_args, 1, note.encode(), started)
        new = text.replace(target, replacement, 1).encode()
        left = budget_end - self.clock()
        if left <= 0:
            return self._log("edit_file", tool_args, None, b"edit_file: no time left\n", started)
        rc, out, err = self._invoke("write", [path, *wrapper_args(self.write_scope)], new, cap=left)
        call = self._log("edit_file", tool_args, rc, out + err, started)
        self._after("write", rc)
        return call

    def sweep(self) -> ToolCall:
        return self._call("sweep", "sweep", [], {})

    def status(self) -> ToolCall:
        """Fixed ``git status --porcelain=v2 --branch -z -uall`` of the checkout, then its empty
        directories, FIFOs and sockets (gitstate.parse_status), as the worker."""
        return self._call("status", "status", [], {})

    def tracked(self) -> ToolCall:
        """Fixed ``git ls-tree -r -t -z --name-only HEAD``: the base's paths, as the worker."""
        return self._call("tracked", "tracked", [], {})

    def digest(self) -> ToolCall:
        """Mode and blob id of every path that differs from HEAD, untracked and ignored files
        included (gitstate.parse_digest), as the worker; only with a start allow-list (#261)."""
        return self._call("digest", "digest", [], {})

    def numstat(self) -> ToolCall:
        """``PATCH <added> <removed> <binary_files_changed>`` against HEAD, untracked and ignored
        files included, counted from the ``--text -U0`` patch (gitstate.parse_numstat)."""
        return self._call("numstat", "numstat", [], {})

    # -- plumbing ----------------------------------------------------------------------------
    def _argv(self, action: str, args: Sequence[str], nonce: str | None = None) -> list[str]:
        build = sudo_argv if self.mode == "worker" else direct_argv
        return build(self.wrapper, action, self.run_root, args, nonce)

    def _timeout(self, action: str, cap: float | None) -> float:
        """The timeout of the next wrapper call: at most timeout_seconds and ``cap``, and short
        enough that the call, its kill grace and (for a tool action) the sweep after it with its
        own grace all end by ``deadline``. Raises ToolDeadline when that leaves nothing."""
        timeout = min(self.timeout_seconds, cap if cap is not None else self.timeout_seconds)
        if self.deadline is None:
            return timeout
        left = self.deadline - self.clock() - KILL_GRACE_SECONDS
        if action in TOOL_ACTIONS:
            left -= SWEEP_TIMEOUT_SECONDS + KILL_GRACE_SECONDS
        if left <= 0 or timeout <= 0:
            raise ToolDeadline(f"no time left before the deadline for {action}")
        return min(timeout, left)

    def _invoke(
        self, action: str, args: Sequence[str], stdin: bytes | None, cap: float | None = None
    ) -> Invoked:
        # The wrapper prints "<START_MARKER> <nonce>" as the first thing on stderr. Whether it
        # started is decided by that line alone, never by the exit code or by text such as
        # "sudo:" in the output: a test the model wrote may exit 126/127 or print anything.
        timeout = self._timeout(action, cap)
        nonce = secrets.token_hex(8)
        argv = self._argv(action, args, nonce)
        with self._window_lock:
            if self.read_only_until_plan and action not in READ_ONLY_WINDOW_ACTIONS:
                raise PrePlanReadOnly(f"{action} may write the checkout before the plan arrives")
            self.calls_started += 1
        rc, out, err = self.invoker(argv, stdin, timeout)
        self.last_complete = len(out) <= CAPTURE_LIMIT and len(err) <= CAPTURE_LIMIT
        marker = f"{START_MARKER} {nonce}\n".encode()
        if not err.startswith(marker):
            # No rule, missing binary, refused sudo: the wrapper never ran. Fail closed.
            detail = err[:4096].decode("utf-8", errors="replace").strip()
            if action != "sweep":
                self._sweep_quietly()  # a run that did start may have left processes behind
            raise WorkerIsolationError(f"wrapper did not start (exit {rc}): {detail}")
        return rc, out, err[len(marker) :]

    def _sweep_quietly(self) -> None:
        try:
            self._call("sweep", "sweep", [], {}, cap=SWEEP_TIMEOUT_SECONDS)
        except (WorkerIsolationError, ToolDeadline):
            pass  # the loop's cleanup sweeps again

    # precheck.py also calls this for the "check" query (git diff --check of the staged tree).
    def _call(
        self,
        action_type: str,
        action: str,
        args: Sequence[str],
        tool_args: dict,
        stdin: bytes | None = None,
        cap: float | None = None,
    ) -> ToolCall:
        started = time.monotonic()
        rc, out, err = self._invoke(action, args, stdin, cap)
        call = self._log(action_type, tool_args, rc, out + err, started, self.last_complete)
        self._after(action, rc)
        return call

    def _after(self, action: str, rc: int | None) -> None:
        # Test code can leave processes behind (and a timed-out command certainly may): sweep
        # after every pytest run and every timeout. The sweep finds a process by its run tag or
        # its cwd; one that cleared its environment and left the run root survives it and can go
        # on changing the checkout (wrapper: sweep_pids). It cannot falsify what status and
        # numstat report: they write only in <run_root>/q, which its profile can neither read nor
        # write (Claude review of #239, NB1), so they report the tree as it is when they run.
        # The time for this sweep was kept free when the tool call's timeout was chosen.
        if action in TOOL_ACTIONS and (action in TEST_ACTIONS or rc is None):
            self._call("sweep", "sweep", [], {}, cap=SWEEP_TIMEOUT_SECONDS)

    def _log(
        self,
        action_type: str,
        tool_args: dict,
        rc: int | None,
        raw: bytes,
        started: float,
        complete: bool = True,
    ) -> ToolCall:
        output, truncated = _clip(raw, self.max_output_bytes)
        call = ToolCall(
            turn_index=self.turn_index,
            action_type=action_type,
            tool_args=tool_args,
            exit_code=rc,
            output=output,
            stdout_bytes=len(raw),
            stdout_truncated=truncated,
            error_category=error_category(action_type, rc, raw),
            duration_ms=round((time.monotonic() - started) * 1000, 3),
            output_sha256=hashlib.sha256(raw).hexdigest(),
            exec_identity=self.identity,
            isolation="sudo+seatbelt" if self.mode == "worker" else "seatbelt-only",
            started_at=datetime.now(UTC).isoformat(),
            raw=raw,
            capture_complete=complete,
        )
        self.turn_index += 1
        line = json.dumps(call.record(), ensure_ascii=False, sort_keys=True) + "\n"
        with self.log_path.open("a", encoding="utf-8") as log:  # the one file this module opens
            log.write(line)
            log.flush()
            os.fsync(log.fileno())
        return call
