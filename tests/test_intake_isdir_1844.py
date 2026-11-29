"""#1844: an unreadable mirror or state dir is refused with its reason, not "does not exist"."""

import json
from pathlib import Path

import pytest
from test_intake import intake, payload, repo  # noqa: F401 - fixtures
from test_unreadable_family_1882 import deny  # noqa: F401 - fixture

from cairnwork.intake import Intake, IntakeRefused
from cairnwork.verify_candidate import _source


def _mirror(intake, mirror: Path) -> None:  # noqa: F811
    (intake.state / "config.json").write_text(json.dumps({"mirror": str(mirror)}))


def test_in_flight_of_an_unreadable_state_dir_says_it_cannot_look(tmp_path, deny):  # noqa: F811
    state = tmp_path / "state"
    state.mkdir()
    deny("state")
    with pytest.raises(IntakeRefused, match=r"BAD_STATE.*cannot look for the state directory"):
        Intake(state).in_flight()


def test_in_flight_of_an_absent_state_dir_still_says_it_does_not_exist(tmp_path):
    with pytest.raises(IntakeRefused, match=r"BAD_STATE.*state directory .* does not exist"):
        Intake(tmp_path / "missing").in_flight()


def test_submit_with_an_unreadable_mirror_says_it_cannot_look(intake, repo, tmp_path, deny):  # noqa: F811
    mirror = tmp_path / "mirror"
    mirror.mkdir()
    _mirror(intake, mirror)
    deny("mirror")
    with pytest.raises(IntakeRefused, match=r"BAD_CONFIG.*cannot look for the mirror"):
        intake.submit(payload(repo))


def test_submit_with_an_absent_mirror_still_says_it_does_not_exist(intake, repo, tmp_path):  # noqa: F811
    _mirror(intake, tmp_path / "gone")
    with pytest.raises(IntakeRefused, match=r"BAD_CONFIG.*mirror .* does not exist"):
        intake.submit(payload(repo))


def test_verify_source_with_an_unreadable_mirror_says_it_cannot_look(intake, repo, tmp_path, deny):  # noqa: F811
    mirror = tmp_path / "mirror"
    mirror.mkdir()
    _mirror(intake, mirror)
    deny("mirror")
    with pytest.raises(IntakeRefused, match=r"BAD_CONFIG.*cannot look for the mirror"):
        _source(intake, repo)


def test_verify_source_with_an_absent_mirror_still_says_it_does_not_exist(intake, repo, tmp_path):  # noqa: F811
    _mirror(intake, tmp_path / "gone")
    with pytest.raises(IntakeRefused, match=r"BAD_CONFIG.*mirror .* does not exist"):
        _source(intake, repo)


def test_an_oserror_without_a_reason_is_still_named(tmp_path, monkeypatch):
    import errno

    from cairnwork import intake as intake_module

    def boom(path):
        raise OSError(errno.EIO, None)

    monkeypatch.setattr(intake_module.present, "is_dir", boom)
    with pytest.raises(IntakeRefused, match=r"BAD_STATE.*cannot look for the state directory"):
        Intake(tmp_path).in_flight()


def test_the_path_and_the_reason_in_a_refusal_are_shown_not_raw(tmp_path, monkeypatch):
    from cairnwork import intake as intake_module

    def reason_only(path):
        raise OSError(5, "bad\n::error::reason")

    odd = tmp_path / "x\n::error::path"
    monkeypatch.setattr(intake_module.present, "is_dir", reason_only)
    with pytest.raises(IntakeRefused) as reason:
        intake_module.require_dir(tmp_path / "plain", "BAD_CONFIG", "mirror")
    assert "\n" not in reason.value.detail and "\\x0a" in reason.value.detail  # the reason alone
    monkeypatch.undo()
    monkeypatch.setattr(
        intake_module.present, "is_dir", lambda p: (_ for _ in ()).throw(OSError(5, "io"))
    )
    with pytest.raises(IntakeRefused) as path_unreadable:
        intake_module.require_dir(odd, "BAD_CONFIG", "mirror")
    assert "\n" not in path_unreadable.value.detail  # the path alone, unreadable
    monkeypatch.undo()
    with pytest.raises(IntakeRefused) as absent:
        intake_module.require_dir(tmp_path / "gone\n::error::path", "BAD_CONFIG", "mirror")
    assert "\n" not in absent.value.detail  # the path alone, absent
