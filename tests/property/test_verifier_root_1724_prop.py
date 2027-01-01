"""#1724 (Refs #1382) as a property. An account-mode state gets a verifier account only when its
root is a real directory, owned by the operator, that neither group nor other can write: anyone
else who could write it could plant the lock, queue and policy files the owner then trusts.
And a config switch is a JSON bool: a truthy string never turns a mode on."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from unittest import mock

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
from hypothesis import example, given
from hypothesis import strategies as st

from cairnwork import intake as intake_mod
from cairnwork.intake import Intake
from cairnwork.intake_config import DEFAULT_CONFIG
from cairnwork.intake_request import IntakeRefused
from cairnwork.verifier_account import VerifierAccount

BOOL_KEYS = sorted(key for key, value in DEFAULT_CONFIG.items() if isinstance(value, bool))
NOT_BOOLS = st.one_of(
    st.none(),
    st.integers(),
    st.text(max_size=5),
    st.lists(st.booleans(), max_size=2),
    st.dictionaries(st.text(max_size=3), st.booleans(), max_size=2),
)


def _state(top: Path, config: dict[str, object]) -> Intake:
    state = top / "state"
    state.mkdir(mode=0o700)
    (state / "config.json").write_text(json.dumps(config))
    return Intake(state)


def _root(top: Path, kind: str, mode: int) -> Path:
    real = top / "real"
    if kind == "file":
        real.write_text("x")
    else:
        real.mkdir()
    real.chmod(mode)
    if kind != "link":
        return real
    link = top / "link"
    link.symlink_to(real)
    return link


@given(st.sampled_from(["dir", "file", "link"]), st.integers(0, 0o077), st.booleans())
@example("dir", 0o070, False)  # the bug: a group-writable root was used
@example("dir", 0o007, False)  # and an other-writable one
@example("dir", 0o050, True)  # and another user's
@example("link", 0o050, False)
@example("file", 0o000, False)
@example("dir", 0o050, False)  # the usual root is still accepted
def test_only_a_root_that_the_operator_alone_can_write_is_used(kind, low, foreign):
    with tempfile.TemporaryDirectory() as tmp:
        top = Path(tmp).resolve()
        account = VerifierAccount(user="someone", root=_root(top, kind, 0o700 | low))
        intake = _state(top, {"verifier_account": True})
        uid = os.getuid() + (1 if foreign else 0)
        with (
            mock.patch.object(intake_mod, "VerifierAccount", lambda: account),
            mock.patch.object(os, "getuid", lambda: uid),
        ):
            try:
                got = intake.verifier_account()
            except IntakeRefused as exc:
                got = exc.code
    trusted = kind == "dir" and not foreign and not low & 0o022
    want = account if trusted else "BAD_VERIFIER_ACCOUNT"
    assert got == want, f"{kind} mode {0o700 | low:o} foreign={foreign}: {got!r}"


@given(st.sampled_from(BOOL_KEYS), NOT_BOOLS)
@example("verifier_account", "false")  # the bug: a truthy string switched the mode on
@example("require_base_on_main", "false")  # already refused before; stays refused
@example("verifier_account", 0)
def test_a_config_switch_that_is_not_a_json_bool_is_refused(key, value):
    with tempfile.TemporaryDirectory() as tmp:
        intake = _state(Path(tmp), {key: value})
        try:
            got = f"loaded {intake.config()[key]!r}"
        except IntakeRefused as exc:
            got = exc.code
    assert got == "BAD_CONFIG", f"{key}={value!r}: {got}"
