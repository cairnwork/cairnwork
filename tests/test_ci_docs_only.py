"""A documentation-only pull request skips the macOS shards; every doubt runs them.

Must-run inputs are the dangerous ones (a code file dressed as a document, an odd name, a link, an
empty or unreadable list); must-skip inputs are plain documents. The aggregate gate is pinned as a
table of every shard result against both verdicts, and the workflow wiring is pinned as text. The
verdict being read from the commit under test is pinned in test_ci_docs_only_commit.py.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from scripts.ci import docs_only as d

ROOT = Path(__file__).resolve().parent.parent
CI = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")

Entry = tuple[str, str, str, str]


def e(path: str, status: str = "M", old: str = "100644", new: str = "100644") -> Entry:
    return (old, new, status, path)


MUST_RUN_PATHS = [
    "src/x.md",
    "scripts/readme.txt",
    ".github/workflows/a.md",
    ".nexus-core/x.md",
    "AGENTS.md",
    "MUSE_PROTO.md",
    "agents.md",
    "SRC/x.md",
    ".GitHub/x.md",
    "tests/notes.md",
    "experimental/x/README.md",
    "a.py",
    "pyproject.toml",
    "::error::x.md",
    "docs/::notice::x.md",
    "##[error]x.md",
    "docs/a\nsrc/b.md",
    "docs/a\rb.md",
    "docs/a\x85b.md",
    "docs/a\x00b.md",
    "../x.md",
    "docs/../src/x.md",
    "./src/x.md",
    "/etc/x.md",
    "docs\\a.md",
    "docs//a.md",
    " docs/a.md",
    "docs/a.md ",
    "",
    "docs/",
]
MUST_SKIP_PATHS = [
    "README.md",
    "docs/a/b.md",
    "notes.txt",
    "docs/img/a.png",
    "Docs/Guide.MD",
    "pkg/src/readme.md",
]


@pytest.mark.parametrize("path", MUST_RUN_PATHS)
def test_these_paths_run_the_macos_shards(path: str) -> None:
    assert d.docs_only([e(path)]) is False
    assert d.docs_only([e("README.md"), e(path)]) is False


@pytest.mark.parametrize("path", MUST_SKIP_PATHS)
def test_these_paths_skip_the_macos_shards(path: str) -> None:
    assert d.docs_only([e(path)]) is True


def test_a_mixed_list_and_an_empty_list_run_everything() -> None:
    assert d.docs_only([e("docs/a.md"), e("src/b.py")]) is False
    assert d.docs_only([]) is False
    assert d.docs_only(None) is False


@pytest.mark.parametrize(
    "entry",
    [
        e("docs/link.md", old="000000", new="120000", status="A"),  # a symlink
        e("docs/sub", old="000000", new="160000", status="A"),  # a submodule
        e("docs/a.md", old="100644", new="120000"),  # a document turned into a link
        e("docs/a.md", status="T"),  # a type change
        e("docs/a.md", status="U"),
        e("docs/a.md", status="R"),
        e("docs/a.md", status="C"),
        e("docs/a.md", status=""),
    ],
)
def test_links_submodules_and_other_statuses_run_everything(entry: Entry) -> None:
    assert d.docs_only([entry]) is False


def test_added_modified_and_deleted_documents_skip() -> None:
    entries = [
        e("docs/a.md", "A", "000000", "100644"),
        e("docs/b.md", "M"),
        e("docs/c.md", "D", "100644", "000000"),
        e("run.txt", "M", "100755", "100755"),
    ]
    assert d.docs_only(entries) is True


def raw(*records: tuple[str, str]) -> bytes:
    return b"".join(f"{meta}\0{path}\0".encode() for meta, path in records)


META = ":100644 100644 " + "a" * 40 + " " + "b" * 40 + " M"


def test_the_raw_diff_is_parsed_and_malformed_text_is_refused() -> None:
    assert d.parse_raw(raw((META, "README.md"), (META, "docs/a b.md"))) == [
        ("100644", "100644", "M", "README.md"),
        ("100644", "100644", "M", "docs/a b.md"),
    ]
    assert d.parse_raw(raw((META, "dir/\nname.md"))) == [("100644", "100644", "M", "dir/\nname.md")]
    for bad in (
        b"",
        b"\0",
        f"{META}\0".encode(),  # a meta with no path
        raw(("not a meta", "a.md")),
        raw((META + " extra", "a.md")),
        raw((META, "a.md")) + b"stray\0",
        raw((META, "bad\xff".encode("latin-1").decode("latin-1")))[:-2] + b"\xff\0",
    ):
        assert d.parse_raw(bad) is None


def test_a_hostile_name_is_printed_escaped_on_one_line() -> None:
    for name in ("::error::x", "##[error]x", "a\n::error::boom", "\r::warning::x", "a\x1b[31m"):
        shown = d.first_offender([e("README.md"), e(name)])
        assert "\n" not in shown and "\r" not in shown and "\x1b" not in shown
        assert not shown.startswith(("::", "##["))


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
    assert d.gate(docs, shard, "success") is expected
    proc = subprocess.run(
        [sys.executable, "-I", str(ROOT / "scripts/ci/docs_only.py"), "gate"],
        env={"DOCS_ONLY": docs, "SHARD_RESULT": shard, "DOCS_RESULT": "success"},
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == (0 if expected else 1)


# A docs-only job that did not finish successfully cannot vouch for "true" (review round 2 of #1953:
# an output written before a later failure must not skip the shards).
@pytest.mark.parametrize("docs_result", ["failure", "cancelled", "skipped", "", "unexpected"])
def test_an_unsuccessful_classifier_job_never_passes_a_skip(docs_result: str) -> None:
    assert d.gate("true", "skipped", docs_result) is False
    assert d.gate("true", "success", docs_result) is True
    proc = subprocess.run(
        [sys.executable, "-I", str(ROOT / "scripts/ci/docs_only.py"), "gate"],
        env={"DOCS_ONLY": "true", "SHARD_RESULT": "skipped", "DOCS_RESULT": docs_result},
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == 1


def job(name: str) -> str:
    start = CI.index(f"\n  {name}:\n")
    ends = [i for i in (CI.find("\n  # ", start + 1), CI.find("\n  test-", start + 1)) if i != -1]
    return CI[start : min(ends)] if ends else CI[start:]


def test_the_workflow_wiring_is_pinned() -> None:
    docs = job("docs-only")
    assert "    if: github.event_name == 'pull_request'\n" in docs
    assert "      docs_only: ${{ steps.classify.outputs.docs_only }}\n" in docs
    assert "          fetch-depth: 2\n          persist-credentials: false\n" in docs
    assert "          EVENT: ${{ github.event_name }}\n" in docs
    assert "        run: python3 -I scripts/ci/docs_only.py classify\n" in docs
    # the list comes from the commit under test, not from the live pull request
    assert "gh api" not in docs and "pull-requests" not in docs and "pulls/" not in docs
    shard = job("test-macos-shard")
    assert "    needs: docs-only\n" in shard
    assert "cancelled() == false && (needs.docs-only.result != 'success' ||" in shard
    assert "needs.docs-only.outputs.docs_only != 'true')" in shard
    agg = job("test-macos")
    assert "    needs: [docs-only, test-macos-shard]\n" in agg
    assert "    if: ${{ always() &&" in agg
    # the exact env lines: a `|| 'true'` default on DOCS_ONLY would fail open in a cancelled run
    assert "          DOCS_ONLY: ${{ needs.docs-only.outputs.docs_only }}\n" in agg
    assert "          SHARD_RESULT: ${{ needs.test-macos-shard.result }}\n" in agg
    assert "          DOCS_RESULT: ${{ needs.docs-only.result }}\n" in agg
    assert "        run: python3 -I scripts/ci/docs_only.py gate\n" in agg
    assert (
        agg.count("${{") == 4
    )  # the if line and the three env lines; nothing else is interpolated
    assert 'test "$RESULT" = success' not in CI
