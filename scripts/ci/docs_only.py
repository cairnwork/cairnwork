"""Decide whether a pull request changes documentation only, and gate the macOS aggregate.

A pull request whose every changed file is a plain document skips the two macOS shards; the
required check ``test-macos`` still runs and passes through ``gate`` below. The list of changed
files is the diff of the checked-out merge commit against its first parent (the base), so the
verdict is bound to the very commit the shards would test, never to a live pull request listing.
The rule fails closed: anything unclear (not a pull request, a checkout that is not the merge
commit of this run, an unreadable diff, an odd name, a link or submodule) means "not documentation
only", so the shards run. File names are data: nothing here evaluates them or hands them to a
shell, and the only name ever printed is escaped so a ``::`` or ``##[`` line cannot become a
workflow command.

    docs_only.py classify   run in the checkout; env: EVENT, GITHUB_SHA; writes GITHUB_OUTPUT
    docs_only.py gate       env: DOCS_ONLY, DOCS_RESULT, SHARD_RESULT; exit 0 = pass, 1 = fail
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import PurePosixPath

# Top-level paths that are never "documentation", whatever their extension (compared lowercase,
# so a case-insensitive checkout cannot turn SRC/x.md into src/x.md behind our back).
GUARDED_DIRS = ("src", "scripts", ".github", ".nexus-core", "experimental", "tests")
GUARDED_FILES = ("agents.md", "muse_proto.md")
# Only plain files count: a symlink (120000) or a submodule (160000) is not a document.
PLAIN_MODES = ("100644", "100755", "000000")
ALLOWED_STATUS = ("A", "M", "D")
SHA = re.compile(r"[0-9a-f]{40}")
GIT_TIMEOUT = 120


def is_docs_path(path: object) -> bool:
    """True only for a plain, well-formed repository path that is documentation."""
    if not isinstance(path, str) or not path or path != path.strip():
        return False
    # printable only: no control characters, line separators or zero-width characters
    if not path.isprintable() or "\\" in path or path.startswith("/"):
        return False
    # a name that could pass for a workflow command is odd enough to run everything
    if "::" in path or "##[" in path or "//" in path or path.endswith("/"):
        return False
    parts = PurePosixPath(path).parts
    if not parts or any(p in (".", "..") for p in parts):
        return False
    low = path.lower()
    if parts[0].lower() in GUARDED_DIRS or low in GUARDED_FILES:
        return False
    return low.endswith((".md", ".txt")) or parts[0] == "docs"


def parse_raw(raw: bytes) -> list[tuple[str, str, str, str]] | None:
    """`git diff --raw -z --no-renames`: ':old new oldsha newsha S' NUL path NUL, per file.

    Returns (old mode, new mode, status, path) tuples, or None when the text is not that shape.
    """
    try:
        tokens = raw.decode("utf-8").split("\0")
    except UnicodeDecodeError:
        return None
    if tokens and tokens[-1] == "":
        tokens.pop()
    if not tokens or len(tokens) % 2:
        return None
    out = []
    for meta, path in zip(tokens[0::2], tokens[1::2], strict=True):
        fields = meta.split(" ")
        if len(fields) != 5 or not fields[0].startswith(":"):
            return None
        out.append((fields[0][1:], fields[1], fields[4], path))
    return out


def docs_only(entries: list[tuple[str, str, str, str]] | None) -> bool:
    if not entries:
        return False
    for old_mode, new_mode, status, path in entries:
        if status not in ALLOWED_STATUS:
            return False
        if old_mode not in PLAIN_MODES or new_mode not in PLAIN_MODES:
            return False
        if not is_docs_path(path):
            return False
    return True


def first_offender(entries: list[tuple[str, str, str, str]] | None) -> str:
    for old_mode, new_mode, status, path in entries or []:
        if (
            status not in ALLOWED_STATUS
            or old_mode not in PLAIN_MODES
            or new_mode not in PLAIN_MODES
            or not is_docs_path(path)
        ):
            return ascii(path)  # ascii() escapes newlines; the quotes keep "::" off column 0
    return "(none)"


def run_git(*args: str) -> bytes:
    done = subprocess.run(
        ["git", *args],
        capture_output=True,
        timeout=GIT_TIMEOUT,
        check=True,
        stdin=subprocess.DEVNULL,
    )
    return done.stdout


def changed_entries(sha: str) -> list[tuple[str, str, str, str]] | None:
    """The diff of this run's merge commit against its first parent, or None on any doubt."""
    if not SHA.fullmatch(sha):
        return None
    if run_git("rev-parse", "--verify", "HEAD").decode().strip() != sha:
        return None  # the checkout is not the commit this run was started for
    parents = run_git("rev-list", "--parents", "-n", "1", sha).decode().split()
    if len(parents) != 3 or parents[0] != sha:
        return None  # not a merge commit: HEAD^1 would not be the base
    raw = run_git(
        "diff", "--raw", "-z", "--no-renames", "--no-abbrev", "--no-ext-diff", f"{parents[1]}", sha
    )
    return parse_raw(raw)


def classify(env: dict[str, str]) -> bool:
    if env.get("EVENT") != "pull_request":
        print("not documentation only: not a pull request")
        return False
    try:
        entries = changed_entries(env.get("GITHUB_SHA", ""))
    except (OSError, subprocess.SubprocessError, UnicodeDecodeError):
        print("not documentation only: the changed files could not be read")
        return False
    if not docs_only(entries):
        if entries:
            print(f"not documentation only; deciding file: {first_offender(entries)}")
        else:
            print("not documentation only: no usable file list")
        return False
    print(f"documentation only: {len(entries or [])} file(s)")
    return True


def gate(docs: str, shard_result: str, docs_result: str) -> bool:
    """The required aggregate passes in exactly two cases; everything else is red.

    A skip is vouched for only by a docs-only job that finished successfully.
    """
    if docs == "true" and docs_result == "success" and shard_result == "skipped":
        return True
    return shard_result == "success"


def main(argv: list[str]) -> int:
    if len(argv) == 2 and argv[1] == "classify":
        result = classify(dict(os.environ))
        out = os.environ.get("GITHUB_OUTPUT")
        if out:
            with open(out, "a", encoding="utf-8") as handle:
                handle.write(f"docs_only={'true' if result else 'false'}\n")
        return 0
    if len(argv) == 2 and argv[1] == "gate":
        docs, shard = os.environ.get("DOCS_ONLY", ""), os.environ.get("SHARD_RESULT", "")
        docs_result = os.environ.get("DOCS_RESULT", "")
        ok = gate(docs, shard, docs_result)
        print(
            f"docs_only={ascii(docs)} docs_job={ascii(docs_result)} "
            f"shard_result={ascii(shard)} -> {'pass' if ok else 'FAIL'}"
        )
        return 0 if ok else 1
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
