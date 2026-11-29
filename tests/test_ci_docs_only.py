"""A documentation-only pull request skips the macOS shards; every doubt runs them.

Must-run inputs are the dangerous ones (a code file dressed as a document, an odd name, an empty
or unreadable list); must-skip inputs are plain documents. The aggregate gate is pinned as a table
of every shard result against both verdicts, and the workflow wiring is pinned as text.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from scripts.ci import docs_only as d

ROOT = Path(__file__).resolve().parent.parent
CI = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")


def f(name: str, **extra: str) -> dict[str, str]:
    return {"filename": name, "status": "modified", **extra}


MUST_RUN = [
    [f("src/x.md")],
    [f("scripts/readme.txt")],
    [f(".github/workflows/a.md")],
    [f("AGENTS.md")],
    [f("MUSE_PROTO.md")],
    [f("agents.md")],
    [f("SRC/x.md")],
    [f("tests/notes.md")],
    [f("experimental/x/README.md")],
    [f("docs/a.md"), f("src/b.py")],
    [f("README.md"), f("pyproject.toml")],
    [f("a.py")],
    [],
    [f("docs/a\nsrc/b.md")],
    [f("docs/a\rb.md")],
    [f("::error::x.md")],
    [f("docs/::notice::x.md")],
    [f("##[error]x.md")],
    [f("../x.md")],
    [f("docs/../src/x.md")],
    [f("/etc/x.md")],
    [f("docs\\a.md")],
    [f("docs//a.md")],
    [f(" docs/a.md")],
    [f("")],
    [f("docs/a.md", status="renamed", previous_filename="src/a.md")],
    [f("src/a.md", status="renamed", previous_filename="docs/a.md")],
    [f("docs/a.md", status="renamed", previous_filename="")],
    [f("src/a.py", status="removed")],
    [{"status": "modified"}],
    [{"filename": 5}],
    ["docs/a.md"],
    [None],
]
MUST_SKIP = [
    [f("README.md")],
    [f("docs/a/b.md")],
    [f("notes.txt")],
    [f("docs/img/a.png")],
    [f("README.md"), f("docs/a/b.md"), f("notes.txt")],
    [f("docs/b.md", status="renamed", previous_filename="docs/a.md")],
    [f("Docs/Guide.MD")],
    [f("pkg/src/readme.md")],
]


@pytest.mark.parametrize("files", MUST_RUN)
def test_these_run_the_macos_shards(files: list) -> None:
    assert d.docs_only(files, len(files)) is False


@pytest.mark.parametrize("files", MUST_SKIP)
def test_these_skip_the_macos_shards(files: list) -> None:
    assert d.docs_only(files, len(files)) is True


def test_a_wrong_or_missing_count_or_a_full_api_page_runs_everything() -> None:
    files = [f("README.md")]
    assert d.docs_only(files, 2) is False
    assert d.docs_only(files, 0) is False
    assert d.docs_only(files, None) is False
    many = [f(f"docs/{i}.md") for i in range(d.API_FILE_CAP)]
    assert d.docs_only(many, len(many)) is False
    assert d.docs_only(None, 1) is False


def test_paginated_output_is_joined_and_garbage_is_refused() -> None:
    two_pages = json.dumps([f("a.md")]) + json.dumps([f("b.md")]) + "\n"
    assert d.parse_pages(two_pages) == [f("a.md"), f("b.md")]
    for bad in ("", "  \n", "not json", '{"message": "Not Found"}', '[{"a": 1}] trailing', "[1]x"):
        assert d.parse_pages(bad) is None


def run_classify(tmp_path: Path, text: str, **env: str) -> tuple[str, str]:
    files = tmp_path / "files.json"
    files.write_text(text, encoding="utf-8")
    out = tmp_path / "out"
    base = {"EVENT": "pull_request", "FETCH_RC": "0", "GITHUB_OUTPUT": str(out)}
    proc = subprocess.run(
        [sys.executable, "-I", str(ROOT / "scripts/ci/docs_only.py"), "classify", str(files)],
        env={**base, **env},
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )
    return out.read_text(encoding="utf-8").strip(), proc.stdout


def test_classify_end_to_end_writes_the_output(tmp_path: Path) -> None:
    text = json.dumps([f("README.md"), f("docs/a.md")])
    assert run_classify(tmp_path, text, PR_CHANGED_FILES="2")[0] == "docs_only=true"


@pytest.mark.parametrize(
    "env",
    [
        {"PR_CHANGED_FILES": "2", "EVENT": "push"},
        {"PR_CHANGED_FILES": "2", "EVENT": "schedule"},
        {"PR_CHANGED_FILES": "2", "EVENT": "workflow_dispatch"},
        {"PR_CHANGED_FILES": "2", "EVENT": ""},
        {"PR_CHANGED_FILES": "2", "FETCH_RC": "1"},
        {"PR_CHANGED_FILES": "2", "FETCH_RC": ""},
        {"PR_CHANGED_FILES": "3"},
        {"PR_CHANGED_FILES": ""},
        {"PR_CHANGED_FILES": "two"},
    ],
)
def test_classify_runs_everything_when_the_list_or_event_is_doubtful(
    tmp_path: Path, env: dict[str, str]
) -> None:
    text = json.dumps([f("README.md"), f("docs/a.md")])
    assert run_classify(tmp_path, text, **env)[0] == "docs_only=false"


def test_classify_with_a_missing_or_garbled_list_runs_everything(tmp_path: Path) -> None:
    assert run_classify(tmp_path, "oops", PR_CHANGED_FILES="1")[0] == "docs_only=false"
    out = tmp_path / "out2"
    proc = subprocess.run(
        [sys.executable, "-I", str(ROOT / "scripts/ci/docs_only.py"), "classify", "/no/such/file"],
        env={"EVENT": "pull_request", "FETCH_RC": "0", "PR_CHANGED_FILES": "1"}
        | {"GITHUB_OUTPUT": str(out)},
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )
    assert out.read_text(encoding="utf-8").strip() == "docs_only=false", proc.stdout


@pytest.mark.parametrize("name", ["::error::x", "##[error]x", "a\n::error::boom", "\r::warning::x"])
def test_a_hostile_file_name_cannot_start_a_workflow_command_line(
    tmp_path: Path, name: str
) -> None:
    text = json.dumps([f("README.md"), f(name)])
    result, printed = run_classify(tmp_path, text, PR_CHANGED_FILES="2")
    assert result == "docs_only=false"
    for line in printed.splitlines():
        assert not line.lstrip().startswith(("::", "##["))
    assert "\r" not in printed and printed.count("\n") == 1


# Every shard result against both verdicts. The aggregate is green in exactly two cases.
GATE_TABLE = [
    ("true", "success", True),
    ("true", "failure", False),
    ("true", "cancelled", False),
    ("true", "skipped", True),
    ("false", "success", True),
    ("false", "failure", False),
    ("false", "cancelled", False),
    ("false", "skipped", False),
    # a docs-only job that failed or never ran leaves the output empty: same as "false"
    ("", "success", True),
    ("", "failure", False),
    ("", "cancelled", False),
    ("", "skipped", False),
    ("true", "", False),
    ("true", "unexpected", False),
]


@pytest.mark.parametrize("docs,shard,expected", GATE_TABLE)
def test_the_aggregate_gate_table(docs: str, shard: str, expected: bool) -> None:
    assert d.gate(docs, shard) is expected
    proc = subprocess.run(
        [sys.executable, "-I", str(ROOT / "scripts/ci/docs_only.py"), "gate"],
        env={"DOCS_ONLY": docs, "SHARD_RESULT": shard},
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == (0 if expected else 1)


def job(name: str) -> str:
    start = CI.index(f"\n  {name}:\n")
    nxt = CI.find("\n  # ", start + 1)
    nxt2 = CI.find("\n  test-", start + 1)
    ends = [i for i in (nxt, nxt2) if i != -1]
    return CI[start : min(ends)] if ends else CI[start:]


def test_the_workflow_wiring_is_pinned() -> None:
    docs = job("docs-only")
    assert "if: github.event_name == 'pull_request'" in docs
    assert "pull-requests: read" in docs and "persist-credentials: false" in docs
    assert "${{ github.event.pull_request.changed_files }}" in docs
    # nothing PR-controlled is interpolated into a shell body: values come through env
    assert "${{" not in next(x for x in docs.splitlines() if "gh api" in x)
    assert 'classify "$RUNNER_TEMP/pr-files.json"' in docs
    shard = job("test-macos-shard")
    assert "needs: docs-only" in shard
    assert "!cancelled() && needs.docs-only.outputs.docs_only != 'true'" in shard
    agg = job("test-macos")
    assert "needs: [docs-only, test-macos-shard]" in agg
    assert "if: ${{ always() &&" in agg
    assert "run: python3 -I scripts/ci/docs_only.py gate" in agg
    assert "needs.docs-only.outputs.docs_only" in agg
    assert "needs.test-macos-shard.result" in agg
    assert 'test "$RESULT" = success' not in CI
