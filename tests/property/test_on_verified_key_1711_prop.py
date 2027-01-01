"""#1711 (Refs #1683) as a property. One on-verified run has one public key, that of the signing
key. Whatever happens to the run's key file between steps, a later step judges by that key: it
still accepts the run's own bundle, and never accepts one signed by another key."""

from __future__ import annotations

import base64
import contextlib
import io
import json
import tempfile
from pathlib import Path

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
import pytest
from conftest import git
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st

from cairnwork_attest import checkrun, on_verified
from cairnwork_attest.bundle import parse_bundle
from cairnwork_attest.cli import main
from cairnwork_attest.dsse import _sign_bytes
from cairnwork_attest.keys import public_key_pem
from tests.attest.test_attest_cli import setup_cli_fixture

pytestmark = pytest.mark.usefixtures("production_git_env")  # publish._git inherits os.environ


def _world(top: Path) -> tuple[list[str], Path]:
    """A verified task in a fresh repo with a bare origin: the argv and the bundle path."""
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
    return argv, state / "attestations" / "task-1-a1.bundle.json"


def _tamper(key_file: Path, bundle: Path, forge: bool, key_text: str) -> None:
    attacker = Ed25519PrivateKey.generate()
    if forge:  # the same statement, signed by the attacker
        payload = base64.b64decode(parse_bundle(bundle.read_bytes())["payload"])
        bundle.write_text(json.dumps(_sign_bytes(payload, attacker), sort_keys=True))
    text = public_key_pem(attacker.public_key()) if key_text == "attacker" else key_text
    key_file.write_text(text)


def _run(top: Path, before: str, forge: bool, key_text: str) -> tuple[dict[str, str], str]:
    """Run on-verified, tampering just before step ``before``: the step codes and the posted
    Check Run summary ("" when none was posted)."""
    argv, bundle = _world(top)
    real = getattr(on_verified, before)

    def tampered(args, path, key):
        _tamper(getattr(key, "path", key), path, forge, key_text)
        return real(args, path, key)

    out = io.StringIO()
    posted: list[bytes] = []
    with pytest.MonkeyPatch.context() as patch, contextlib.redirect_stdout(out):
        patch.setattr(on_verified, before, tampered)
        patch.setattr(checkrun, "_default_http", lambda *a: posted.append(a[3]) or (201, b"{}"))
        patch.setenv(checkrun.TOKEN_ENV, "ghs_token")
        main(argv)
    codes = {s["step"]: s["code"] for s in json.loads(out.getvalue())["steps"]}
    return codes, json.loads(posted[0])["output"]["summary"] if posted else ""


@settings(max_examples=8, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(
    st.sampled_from(["_publish_step", "_check_run_step"]),
    st.booleans(),
    st.sampled_from(["attacker", "", "not a key\n"]),
)
@example("_publish_step", True, "attacker")  # the bug: bundle and key file swapped together
@example("_publish_step", False, "attacker")  # the key file alone was re-read
@example("_check_run_step", False, "attacker")
@example("_check_run_step", True, "attacker")
def test_later_steps_judge_by_the_signing_key_not_by_the_key_file(before, forge, key_text):
    with tempfile.TemporaryDirectory() as tmp:
        codes, summary = _run(Path(tmp).resolve(), before, forge, key_text)
    if before == "_publish_step":
        want = "SIGNATURE_INVALID" if forge else "PUBLISHED"
        assert codes["publish"] == want, f"forge={forge} key={key_text!r}: {codes}"
    else:
        verdict = [x for x in summary.splitlines() if x.startswith("- Offline verification: ")]
        assert verdict, f"no check run posted, forge={forge} key={key_text!r}: {codes}"
        verified = verdict[0].startswith("- Offline verification: VERIFIED")
        assert verified is (not forge), f"forge={forge} key={key_text!r}: {verdict[0]}"
