"""F15 — 讀取失敗（unreadable、git 回答不了、is_dir 例外）必須拒絕並給真實原因，不可當空內容。

來源：#2049/#2100 (284e2038a4), #1844/#1949 (02134583ba), #1823/#1843
(f07c65a288), #1045/#1729 (6f216649f0), #1514/#1530 (430475d844)。
"""

import os
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from cairnwork import intake, runtime_source
from cairnwork.intake_request import IntakeRefused

PROP_SETTINGS = settings(max_examples=int(os.environ.get("PROP_MAX_EXAMPLES", "25")), deadline=None)


@PROP_SETTINGS
@given(reason=st.text(alphabet="abcdefghijklmnopqrstuvwxyz0123456789 _-", min_size=1))
def test_require_dir_oserror_refuses_with_the_actual_reason(reason: str) -> None:
    """An unreadable directory probe is not equivalent to a missing or empty directory."""
    path = Path("/virtual/state")

    def unreadable(_path):
        raise PermissionError(13, reason, str(path))

    with mock.patch.object(intake.present, "is_dir", unreadable):
        with pytest.raises(IntakeRefused) as caught:
            intake.require_dir(path, "BAD_STATE", "state directory")

    assert caught.value.code == "BAD_STATE"
    assert reason in caught.value.detail


@PROP_SETTINGS
@given(error=st.sampled_from((OSError, PermissionError, FileNotFoundError, RuntimeError)))
def test_runtime_diff_failure_never_means_no_changed_files(error: type[Exception]) -> None:
    """If git cannot establish the changed-file set, runtime source checking refuses."""

    def unreadable(*_args, **_kwargs):
        raise error("git unavailable")

    with (
        tempfile.TemporaryDirectory() as tmp,
        mock.patch.object(runtime_source, "run_git_bytes", unreadable),
    ):
        task = SimpleNamespace(repo=Path(tmp), base_commit="base")
        refusal = runtime_source.refusal(
            "", [], task, "candidate", (), SimpleNamespace(failure_evidence=[])
        )

    assert refusal
    assert "RUNTIME_RECORD_UNAVAILABLE" in refusal
    assert "git diff failed" in refusal


@pytest.mark.xfail(
    strict=True,
    reason="cairnwork#2123: runtime_source._changed 未驗證 base_commit（src/cairnwork/runtime_source.py:242）",  # noqa: E501
)
@PROP_SETTINGS
@given(
    base=st.one_of(
        st.builds("--output={}".format, st.text(alphabet="abc/._", min_size=1)),
        st.builds("-{}".format, st.text(alphabet="abc -", min_size=1)),
    )
)
def test_runtime_diff_never_lets_a_ref_act_as_a_git_option(base: str) -> None:
    """A base ref that looks like an option is refused or kept positional, never read as a flag."""
    seen: list[tuple[str, ...]] = []

    def recording(_repo, *args, **_kwargs):
        seen.append(args)
        return b""

    with (
        tempfile.TemporaryDirectory() as tmp,
        mock.patch.object(runtime_source, "run_git_bytes", recording),
    ):
        task = SimpleNamespace(repo=Path(tmp), base_commit=base)
        refusal = runtime_source.refusal(
            "", [], task, "candidate", (), SimpleNamespace(failure_evidence=[])
        )

    if refusal:
        assert "RUNTIME_RECORD_UNAVAILABLE" in refusal
        return
    assert seen, "no refusal and no git call: the ref was neither refused nor ever diffed"
    for args in seen:
        revs = args[args.index("-z") + 1 : args.index("--")]  # after cairnwork's own options
        assert revs == (base, "candidate"), args
        assert not any(arg.startswith("-") for arg in revs), args


@PROP_SETTINGS
@given(
    base=st.builds(
        "{} {}\n{}".format, st.text(alphabet="ab", min_size=1), st.just("b"), st.text(alphabet="c")
    )
)
def test_runtime_diff_keeps_a_spaced_ref_one_positional_argument(base: str) -> None:
    """A base ref holding spaces or a newline is refused or passed as one positional argument."""
    seen: list[tuple[str, ...]] = []

    def recording(_repo, *args, **_kwargs):
        seen.append(args)
        return b""

    with (
        tempfile.TemporaryDirectory() as tmp,
        mock.patch.object(runtime_source, "run_git_bytes", recording),
    ):
        task = SimpleNamespace(repo=Path(tmp), base_commit=base)
        refusal = runtime_source.refusal(
            "", [], task, "candidate", (), SimpleNamespace(failure_evidence=[])
        )

    if refusal:
        assert "RUNTIME_RECORD_UNAVAILABLE" in refusal
        return
    assert seen, "no refusal and no git call: the ref was neither refused nor ever diffed"
    for args in seen:
        revs = args[args.index("-z") + 1 : args.index("--")]  # after cairnwork's own options
        assert revs == (base, "candidate"), args
