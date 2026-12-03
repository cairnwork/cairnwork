"""Temporary Git fixture repos must not survive their test, even on unexpected errors."""

from __future__ import annotations

import tempfile

import pytest
import test_candidate_locals_marker_1941 as locals_marker
import test_candidate_shadow_sh_1948 as shadow
import test_candidate_shadow_sh_alias_1948 as shadow_alias
import test_candidate_sys_path_family_1941 as sys_path
import test_candidate_sys_path_star_exports_1966 as star


def _star_case():
    star.test_reviewed_multifile_star_export_family_is_refused(
        star._MULTI_FILE_BLOCKS["absolute star"]
    )


CASES = [
    (locals_marker, locals_marker.test_a_clean_edit_in_this_harness_is_accepted),
    (
        sys_path,
        lambda: sys_path.test_one_line_fix_is_accepted_in_all_four_combinations(False, False),
    ),
    (shadow, lambda: shadow.test_whole_gate_accepts_modified_stdlib_named_package_member("queue")),
    (shadow_alias, shadow_alias.test_candidate_sibling_write_is_not_exempt),
    (star, _star_case),
]


@pytest.mark.parametrize("module,run_case", CASES, ids=[m.__name__ for m, _ in CASES])
def test_fixture_repo_removed_after_normal_completion(module, run_case, tmp_path, monkeypatch):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    run_case()
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("module,run_case", CASES, ids=[m.__name__ for m, _ in CASES])
def test_fixture_repo_removed_when_git_setup_raises(module, run_case, tmp_path, monkeypatch):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    original_git = module._git
    created = []

    def git_then_fail(repo, *args):
        original_git(repo, *args)
        assert (repo / ".git").is_dir()
        created.append(repo)
        raise RuntimeError("fixture setup interrupted")

    monkeypatch.setattr(module, "_git", git_then_fail)
    with pytest.raises(RuntimeError, match="fixture setup interrupted"):
        run_case()
    assert len(created) == 1
    assert not created[0].exists()
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("module,run_case", CASES, ids=[m.__name__ for m, _ in CASES])
def test_fixture_repo_removed_when_gate_raises(module, run_case, tmp_path, monkeypatch):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    created = []

    def interrupted_gate(repo, *args, **kwargs):
        assert (repo / ".git").is_dir()
        created.append(repo)
        raise RuntimeError("fixture consumer interrupted")

    monkeypatch.setattr(module, "refuse_new_sys_path_mutation", interrupted_gate)
    with pytest.raises(RuntimeError, match="fixture consumer interrupted"):
        run_case()
    assert len(created) == 1
    assert not created[0].exists()
    assert list(tmp_path.iterdir()) == []
