"""The documentation-only verdict is read from the commit under test (review of #1953).

The pull request's merge commit is checked out, so its own diff against the first parent is the
file list: it cannot drift from what the shards would test. Each case builds a real repository,
makes a real merge commit and runs the classifier in it, the way the workflow does.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "ci" / "docs_only.py"
GIT_ENV = {
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.invalid",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.invalid",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_SYSTEM": os.devnull,
    "PATH": os.environ.get("PATH", ""),
}


def git(repo: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", *args], cwd=repo, env=GIT_ENV, capture_output=True, text=True, check=True
    )
    return done.stdout.strip()


def write(repo: Path, name: str, text: str = "x\n") -> None:
    path = repo / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


BASE = {
    "README.md": "r\n",
    "docs/a.md": "a\n",
    "docs/old.md": "o\n",
    "src/a.py": "a = 1\n",
    "scripts/x.py": "x = 1\n",
    "notes.txt": "n\n",
}


def make_pr(tmp_path: Path, change) -> Path:
    """A repository whose HEAD is the merge commit of a branch that `change(repo)` edited."""
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    for name, text in BASE.items():
        write(repo, name, text)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "base")
    git(repo, "checkout", "-q", "-b", "pr")
    change(repo)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "pr")
    git(repo, "checkout", "-q", "main")
    # main moves on, so the merge commit is a real merge and HEAD^1 is the base
    write(repo, "unrelated/other.bin", "m\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "main moves")
    git(repo, "merge", "-q", "--no-ff", "-m", "merge", "pr")
    return repo


def verdict(repo: Path, **env: str) -> str:
    out = repo.parent / "out"
    out.write_text("", encoding="utf-8")
    base = {
        "EVENT": "pull_request",
        "GITHUB_SHA": git(repo, "rev-parse", "HEAD"),
        "GITHUB_OUTPUT": str(out),
        "PATH": GIT_ENV["PATH"],
    }
    base.update(env)
    subprocess.run(
        [sys.executable, "-I", str(SCRIPT), "classify"],
        cwd=repo,
        env=base,
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )
    return out.read_text(encoding="utf-8").strip()


def edit(*ops):
    def change(repo: Path) -> None:
        for op in ops:
            op(repo)

    return change


def put(name: str, text: str = "new\n"):
    return lambda repo: write(repo, name, text)


def rm(name: str):
    return lambda repo: git(repo, "rm", "-q", name)


def mv(old: str, new: str):
    def move(repo: Path) -> None:
        (repo / new).parent.mkdir(parents=True, exist_ok=True)
        git(repo, "mv", old, new)

    return move


def symlink(name: str):
    def link(repo: Path) -> None:
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).symlink_to("../src/a.py")

    return link


def gitlink(name: str):
    def link(repo: Path) -> None:
        inner = repo / name
        inner.mkdir(parents=True)
        git(inner, "init", "-q", "-b", "main")
        write(inner, "f.txt")
        git(inner, "add", "-A")
        git(inner, "commit", "-q", "-m", "inner")

    return link


MUST_RUN = [
    ("code and docs", edit(put("src/cairnwork/x.py"), put("docs/a.md", "changed\n"))),
    ("src markdown", edit(put("src/x.md"))),
    ("scripts text", edit(put("scripts/readme.txt"))),
    ("workflow markdown", edit(put(".github/workflows/a.md"))),
    ("nexus-core markdown", edit(put(".nexus-core/x.md"))),
    ("AGENTS", edit(put("AGENTS.md"))),
    ("rename src to docs", edit(mv("src/a.py", "docs/a-moved.md"))),
    ("delete src file", edit(rm("scripts/x.py"))),
    ("colon name", edit(put("docs/::error::x.md"))),
    ("python in docs mixed with code", edit(put("a.py"), put("docs/b.md"))),
    ("symlink in docs", edit(symlink("docs/link.md"))),
    ("gitlink in docs", edit(gitlink("docs/sub.md"))),
]
MUST_PASS = [
    ("readme", edit(put("README.md", "changed\n"))),
    ("nested docs and text", edit(put("docs/a/b.md"), put("notes.txt", "changed\n"))),
    ("docs rename", edit(mv("docs/old.md", "docs/new.md"))),
    ("docs picture", edit(put("docs/img/a.png"))),
    ("docs delete", edit(rm("docs/a.md"))),
]


@pytest.mark.parametrize("change", [c for _, c in MUST_RUN], ids=[n for n, _ in MUST_RUN])
def test_these_commits_run_the_macos_shards(tmp_path: Path, change) -> None:
    assert verdict(make_pr(tmp_path, change)) == "docs_only=false"


@pytest.mark.parametrize("change", [c for _, c in MUST_PASS], ids=[n for n, _ in MUST_PASS])
def test_these_commits_skip_the_macos_shards(tmp_path: Path, change) -> None:
    assert verdict(make_pr(tmp_path, change)) == "docs_only=true"


def test_a_run_for_another_commit_than_the_checkout_runs_everything(tmp_path: Path) -> None:
    repo = make_pr(tmp_path, edit(put("README.md", "changed\n")))
    assert verdict(repo) == "docs_only=true"
    assert verdict(repo, GITHUB_SHA="b" * 40) == "docs_only=false"
    assert verdict(repo, GITHUB_SHA="") == "docs_only=false"
    assert verdict(repo, GITHUB_SHA=git(repo, "rev-parse", "HEAD^1")) == "docs_only=false"


def test_a_checkout_that_is_not_a_merge_commit_runs_everything(tmp_path: Path) -> None:
    repo = make_pr(tmp_path, edit(put("README.md", "changed\n")))
    git(repo, "checkout", "-q", "--detach", "pr")
    assert verdict(repo) == "docs_only=false"


@pytest.mark.parametrize("event", ["push", "schedule", "workflow_dispatch", ""])
def test_only_a_pull_request_is_ever_documentation_only(tmp_path: Path, event: str) -> None:
    repo = make_pr(tmp_path, edit(put("README.md", "changed\n")))
    assert verdict(repo, EVENT=event) == "docs_only=false"


def test_a_directory_that_is_not_a_repository_runs_everything(tmp_path: Path) -> None:
    out = tmp_path / "out"
    out.write_text("", encoding="utf-8")
    subprocess.run(
        [sys.executable, "-I", str(SCRIPT), "classify"],
        cwd=tmp_path,
        env={
            "EVENT": "pull_request",
            "GITHUB_SHA": "a" * 40,
            "GITHUB_OUTPUT": str(out),
            "PATH": GIT_ENV["PATH"],
            "GIT_CEILING_DIRECTORIES": str(tmp_path.parent),
        },
        capture_output=True,
        timeout=60,
        check=True,
    )
    assert out.read_text(encoding="utf-8").strip() == "docs_only=false"
