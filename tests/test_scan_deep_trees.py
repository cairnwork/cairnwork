"""A directory tree too deep to walk (Python 3.11 raises RecursionError there) is "cannot see":
the clean-up names it and goes on. And what ``_drop_files`` may delete, and what not."""

import errno
import os
import shutil
from types import SimpleNamespace
from typing import Any

import pytest

from cairnwork import verify_cleanup
from cairnwork.verifier_account import VerifierAccountError

ATTEMPT = "a" + "0" * 16
DEEP, OTHER = f"{ATTEMPT}-v-v0.work", f"{ATTEMPT}-v-v1.work"


def _too_deep(monkeypatch, *names):
    """The walkers named here fail for the DEEP directory, after its first level."""

    def guard(real, walks):
        def walk(top, *args, **kwargs):
            deep = DEEP in str(top) or (top == "." and DEEP in _fd_path(kwargs["dir_fd"]))
            if not walks and deep:
                raise RecursionError("maximum recursion depth exceeded")
            return (
                _first_then_fail(real(top, *args, **kwargs)) if deep else real(top, *args, **kwargs)
            )

        return walk

    for name in names:
        module = shutil if name == "rmtree" else os
        monkeypatch.setattr(module, name, guard(getattr(module, name), name != "rmtree"))


def _first_then_fail(entries):
    yield next(iter(entries))
    raise RecursionError("maximum recursion depth exceeded")


def _fd_path(fd):
    wanted = os.fstat(fd)
    return next((p for p in _KNOWN if os.path.samestat(os.stat(p), wanted)), "")


_KNOWN: list[str] = []


def _trees(root, monkeypatch):
    monkeypatch.setattr(f"{__name__}._KNOWN", [str(root / DEEP), str(root / OTHER)])
    for name in (DEEP, OTHER):
        (root / name / "d" / "e").mkdir(parents=True)
        (root / name / "test_top.py").write_text("x")
        (root / name / "d" / "test_low.py").write_text("x")


def _refuses(root) -> Any:
    def remove(path):
        raise VerifierAccountError("x")

    return SimpleNamespace(run_root=root, user="", remove=remove)


@pytest.mark.parametrize("walkers", [("fwalk",), ("walk",), ("fwalk", "walk")])
def test_under_the_account_root_a_deep_tree_is_named_and_the_others_still_go(
    tmp_path, monkeypatch, walkers
):
    _trees(tmp_path, monkeypatch)
    _too_deep(monkeypatch, *walkers)
    assert verify_cleanup._remove_account_leftovers(_refuses(tmp_path), ATTEMPT, False) == [DEEP]
    assert (tmp_path / DEEP / "d" / "e").is_dir() and (tmp_path / OTHER / "d" / "e").is_dir()
    assert not list((tmp_path / OTHER).rglob("*.py"))


@pytest.mark.parametrize("walkers", [("fwalk",), ("walk",), ("fwalk", "walk")])
def test_under_the_state_root_too(tmp_path, monkeypatch, walkers):
    _trees(tmp_path, monkeypatch)
    _too_deep(monkeypatch, *walkers)
    assert verify_cleanup.strip_run_dirs(tmp_path, ATTEMPT) == [DEEP]
    assert not (tmp_path / DEEP / "test_top.py").exists()  # what it could see still goes
    assert not list((tmp_path / OTHER).rglob("*.py"))


def test_processes_gone_and_a_deep_tree_stays_is_a_leftover(tmp_path, monkeypatch):
    _trees(tmp_path, monkeypatch)
    _too_deep(monkeypatch, "rmtree")
    intake = SimpleNamespace(verifier_account=lambda: _refuses(tmp_path))
    assert verify_cleanup.clear_account(intake, ATTEMPT) == [DEEP]
    assert not (tmp_path / OTHER).exists()


def test_one_file_that_does_not_go_does_not_keep_the_others(tmp_path, monkeypatch):
    top, real = tmp_path / "top", os.unlink
    (top / "d").mkdir(parents=True)
    for path in (top / "a", top / "b", top / "d" / "c"):
        path.write_text("x")

    def unlink(path, *args, **kwargs):
        if os.fspath(path) == "a":
            raise PermissionError(errno.EPERM, "x")
        return real(path, *args, **kwargs)

    monkeypatch.setattr(os, "unlink", unlink)
    verify_cleanup._drop_files(tmp_path, top)
    assert sorted(p.name for p in top.rglob("*")) == ["a", "d"]


def test_a_link_is_deleted_and_never_followed(tmp_path):
    root, outside = tmp_path / "root", tmp_path / "outside"
    (outside / "run").mkdir(parents=True)
    (outside / "run" / "kept").write_text("x")
    (root / "top").mkdir(parents=True)
    (root / "top" / "in").symlink_to(outside)
    (root / "link").symlink_to(outside)
    (root / "way").symlink_to(outside)
    for top in ("top", "link", "way/run"):  # a link below, at the top, and on the way
        verify_cleanup._drop_files(root, root / top)
    assert (outside / "run" / "kept").exists() and (root / "way").is_symlink()
    assert not (root / "link").is_symlink() and not (root / "top" / "in").is_symlink()


@pytest.mark.parametrize("top", [".", "../outside"])
def test_only_what_is_strictly_inside_the_root(tmp_path, top):
    for name in ("root", "outside"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "kept").write_text("x")
    verify_cleanup._drop_files(tmp_path / "root", tmp_path / "root" / top)
    assert (tmp_path / "root" / "kept").exists() and (tmp_path / "outside" / "kept").exists()
