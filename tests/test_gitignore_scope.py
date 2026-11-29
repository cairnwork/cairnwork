"""Only a file named exactly ``.gitignore`` may be an allowed file; every other dotted path stays
refused, and a candidate that edits it cannot hide an untracked file behind the new rules."""

import json
import sys

import pytest
from conftest import git

from cairnwork.issue_task import IssueRefused, parse_task_block
from cairnwork.pipeline import TaskRejected, TaskSpec, check_task
from cairnwork.protected_paths import path_refusal
from cairnwork.workspace import CandidateRejected, collect_candidate, create_attempt_clone

WORKER = ("-c", "user.email=w@example.invalid", "-c", "user.name=w")
ALLOWED_OK = [".gitignore", "tests/.gitignore", "docs/sub/.gitignore"]
REFUSED = [
    ".editorconfig", ".dockerignore", ".gitattributes", ".env", "src/.env", ".ssh/config",
    ".git/config", ".git/info/exclude", ".git/.gitignore", "a/.git/.gitignore", ".gitignore/x",
    "a/.gitignore/b.py", "../.gitignore", "a/../.gitignore", "/.gitignore", "a//.gitignore",
    "a/./.gitignore", ".GITIGNORE", ".Gitignore", ".gitignore ", ".gitignore\n", "a\\.gitignore",
    ".gitignore.bak", "..gitignore", ".gitignore/", ".GIT/hooks/x", ".github/.gitignore",
    ".github/workflows/x.yml",
]  # fmt: skip


def block(path):
    body = {
        "difficulty": "easy",
        "allowed_files": [path],
        "verification": ["python3 -m pytest -q tests/test_x.py"],
        "capability_ids": ["c"],
    }
    return "```eia-task\n" + json.dumps(body) + "\n```"


def spec(repo, path):
    head = git(repo, "rev-parse", "HEAD")
    verify = (("pytest", ("python3", "-m", "pytest", "-q", "tests/test_x.py")),)
    return TaskSpec("k", "c", "t", "fix", repo, head, (path,), verify)


def scope_code(repo, path):
    """The code check_task refuses with, None when it allows the task."""
    try:
        check_task(spec(repo, path), verifier_python=sys.executable)
    except TaskRejected as exc:
        return exc.code
    return None


@pytest.mark.parametrize("path", ALLOWED_OK)
def test_gitignore_is_a_clean_allowed_file(path):
    assert path_refusal(path) is None


@pytest.mark.parametrize("path", ALLOWED_OK)
def test_issue_intake_accepts_gitignore(path):
    task = parse_task_block(block(path))
    assert task.allowed_files == (path,)


@pytest.mark.parametrize("path", ALLOWED_OK)
def test_check_task_does_not_call_gitignore_bad_scope(repo, path):
    assert scope_code(repo, path) != "BAD_SCOPE"


@pytest.mark.parametrize("path", REFUSED)
def test_every_other_dotted_path_is_still_refused(path):
    assert path_refusal(path) is not None


@pytest.mark.parametrize("path", REFUSED)
def test_issue_intake_still_refuses(path):
    with pytest.raises(IssueRefused):
        parse_task_block(block(path))


@pytest.mark.parametrize("path", REFUSED)
def test_submit_still_refuses(repo, path):
    assert scope_code(repo, path) is not None


def clone_of(repo, tmp_path):
    base = git(repo, "rev-parse", "HEAD")
    made = create_attempt_clone(repo, base, tmp_path / "attempts", "a1")
    return made, made.path


def commit_files(clone, files):
    for name, text in files.items():
        (clone / name).parent.mkdir(parents=True, exist_ok=True)
        (clone / name).write_text(text)
    git(clone, "add", "-f", "--", *files)
    git(clone, *WORKER, "commit", "-q", "-m", "candidate")


def collect(repo, made, allowed):
    return collect_candidate(repo, made, allowed, python=sys.executable)


@pytest.mark.parametrize(
    ("rules", "leftover"),
    [
        ("*.py\n", "src/evil.py"),
        ("*.py\n!src/a.py\n", "src/evil.py"),
        ("build/\n", "build/conftest.py"),
        ("*.pth\n", "site.pth"),
        ("/src/*\n!/src/a.py\n", "src/sitecustomize.py"),
        ("**/conftest.py\n", "tests/conftest.py"),
    ],
)
def test_new_ignore_rule_cannot_hide_an_untracked_file(repo, tmp_path, rules, leftover):
    made, clone = clone_of(repo, tmp_path)
    commit_files(clone, {".gitignore": rules})
    (clone / leftover).parent.mkdir(parents=True, exist_ok=True)
    (clone / leftover).write_text("x = 1\n")
    with pytest.raises(CandidateRejected) as info:
        collect(repo, made, (".gitignore",))
    assert info.value.code == "DIRTY_TREE"


def test_gitignore_outside_allowed_files_is_out_of_scope(repo, tmp_path):
    made, clone = clone_of(repo, tmp_path)
    commit_files(clone, {".gitignore": ".venv/\n"})
    with pytest.raises(CandidateRejected) as info:
        collect(repo, made, ("src/a.py",))
    assert info.value.code == "OUT_OF_SCOPE"


def test_info_exclude_cannot_hide_an_untracked_file(repo, tmp_path):
    made, clone = clone_of(repo, tmp_path)
    commit_files(clone, {"src/a.py": "x = 2\n"})
    (clone / ".git" / "info").mkdir(exist_ok=True)
    (clone / ".git" / "info" / "exclude").write_text("*.py\n")
    (clone / "src" / "evil.py").write_text("x = 1\n")
    with pytest.raises(CandidateRejected) as info:
        collect(repo, made, ("src/a.py",))
    assert info.value.code == "DIRTY_TREE"


def test_honest_fix_plus_gitignore_line_is_accepted(repo, tmp_path):
    made, clone = clone_of(repo, tmp_path)
    commit_files(clone, {"src/a.py": "x = 2\n", ".gitignore": ".venv/\n"})
    candidate = collect(repo, made, ("src/a.py", ".gitignore"))
    assert set(candidate.paths) == {"src/a.py", ".gitignore"}
