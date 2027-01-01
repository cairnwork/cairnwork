"""#1674 (#458) as a property. Publishing puts on the note only bytes it checked: on-verified
publishes a bundle rewritten after its statement step only if that very content still verifies,
and a plain publish pushes the bytes of its one guarded read, whatever the file becomes after."""

from __future__ import annotations

import base64
import contextlib
import io
import json
import os
import subprocess
import tempfile
from pathlib import Path
from unittest import mock

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
import pytest
from conftest import git
from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st

from cairnwork_attest import on_verified
from cairnwork_attest.bundle import MAX_BUNDLE_BYTES
from cairnwork_attest.cli import main
from cairnwork_attest.publish import publish_bundle
from tests.attest.test_attest_cli import setup_cli_fixture

pytestmark = pytest.mark.usefixtures("production_git_env")  # publish._git inherits os.environ


def _world(top: Path) -> tuple[list[str], Path, Path, str]:
    """A verified task in a fresh repo with a bare origin: argv, bundle, origin, candidate."""
    repo, state, bare = top / "repo", top / "state", top / "bare.git"
    (repo / "src").mkdir(parents=True)
    git(repo, "init", "-q", "-b", "main", "--template=")
    git(repo, "config", "user.email", "test@example.invalid")
    git(repo, "config", "user.name", "test")
    (repo / "src" / "a.py").write_text("x = 1\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "base")
    candidate = setup_cli_fixture(state, repo)
    main(["keygen", "--state", str(state)])
    git(top, "clone", "-q", "--bare", str(repo), str(bare))
    git(repo, "remote", "add", "origin", str(bare))
    argv = ["on-verified", "--state", str(state), "--task-id", "task-1", "--attempt-id", "a1"]
    argv += ["--candidate", candidate, "--repo", str(repo), "--repo-slug", "octo/repo"]
    return argv, state / "attestations" / "task-1-a1.bundle.json", bare, candidate


def _rewritten(raw: bytes, how: str, at: int) -> bytes:
    """``forged``: one signature character changed, the statement as it was. ``reformatted``:
    other bytes, the same envelope, so still validly signed."""
    envelope = json.loads(raw)
    if how == "forged":
        sig = envelope["signatures"][0]["sig"]
        raw_sig = bytearray(base64.b64decode(sig))
        raw_sig[at % len(raw_sig)] ^= 1
        envelope["signatures"][0]["sig"] = base64.b64encode(raw_sig).decode()
    return json.dumps(envelope, indent=1 + at % 3).encode()


def _note(bare: Path, candidate: str) -> bytes | None:
    command = ["git", "-C", str(bare), "notes", "--ref=refs/notes/cairnwork", "show", candidate]
    proc = subprocess.run(command, capture_output=True, check=False)
    return proc.stdout if proc.returncode == 0 else None


@settings(max_examples=8, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(st.sampled_from(["forged", "reformatted"]), st.integers(0, 63))
@example("forged", 0)  # the bug: a swapped, unverified bundle was published
@example("reformatted", 0)
def test_a_bundle_rewritten_before_publish_is_published_only_if_it_verifies(how, at):
    with tempfile.TemporaryDirectory() as tmp:
        argv, bundle, bare, candidate = _world(Path(tmp).resolve())
        real, written = on_verified._statement_step, []

        def statement_then_rewrite(*args):
            step = real(*args)
            written.append(_rewritten(bundle.read_bytes(), how, at))
            bundle.write_bytes(written[0])
            return step

        out = io.StringIO()
        with (
            contextlib.redirect_stdout(out),
            mock.patch.object(on_verified, "_statement_step", statement_then_rewrite),
        ):
            main([*argv, "--no-check-run"])
        note = _note(bare, candidate)
    codes = {s["step"]: s["code"] for s in json.loads(out.getvalue())["steps"]}
    if how == "forged":
        assert note is None, f"an unverified bundle was published: {codes}"
        assert codes["publish"] == "SIGNATURE_INVALID", f"{codes}"
    else:
        assert codes["publish"] == "PUBLISHED" and note == written[0], f"{codes}"


@contextlib.contextmanager
def _rewrite_after_first_read(path: Path, new: bytes):
    """Replace ``path``'s content as soon as the first descriptor opened on it is closed."""
    real_open, real_close = os.open, os.close
    watched: list[int] = []
    done: list[bool] = []

    def opened(target, *args, **kwargs):
        fd = real_open(target, *args, **kwargs)
        if not done and os.fspath(target) == str(path):
            watched.append(fd)
        return fd

    def closed(fd):
        real_close(fd)
        if fd in watched and not done:
            done.append(True)
            path.write_bytes(new)

    with mock.patch.object(os, "open", opened), mock.patch.object(os, "close", closed):
        yield done


@settings(max_examples=6)
@given(st.sampled_from(["reformatted", "oversized"]), st.integers(0, 63))
@example("oversized", 0)  # the bug: the second, unguarded read had no size cap
@example("reformatted", 0)  # the bug: the second read's bytes were published
def test_a_plain_publish_pushes_the_bytes_of_its_one_guarded_read(how, at):
    with tempfile.TemporaryDirectory() as tmp:
        argv, bundle, bare, candidate = _world(Path(tmp).resolve())
        with contextlib.redirect_stdout(io.StringIO()):
            main([*argv, "--no-check-run"])
        first = bundle.read_bytes()
        repo = Path(argv[argv.index("--repo") + 1])
        git(bare, "update-ref", "-d", "refs/notes/cairnwork")
        git(repo, "update-ref", "-d", "refs/notes/cairnwork")
        if how == "oversized":
            new = first + b" " * MAX_BUNDLE_BYTES
        else:
            new = _rewritten(first, how, at)
        with _rewrite_after_first_read(bundle, new) as done:
            result = publish_bundle(bundle, repo, candidate)
        note = _note(bare, candidate)
    assert done, "the bundle was never opened"
    assert result.code == "PUBLISHED" and note == first, (
        f"{how}: {result.code}, note of {None if note is None else len(note)} bytes,"
        f" checked {len(first)}"
    )
