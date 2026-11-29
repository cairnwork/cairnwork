"""Decide whether a pull request changes documentation only, and gate the macOS aggregate.

A pull request whose every changed file is a plain document skips the two macOS shards; the
required check ``test-macos`` still runs and passes through ``gate`` below. The rule fails
closed: anything unclear (no list, wrong count, odd name, not a pull request) means "not
documentation only", so the shards run. File names are data: nothing here evaluates them, and
the only name ever printed is escaped so a ``::`` or ``##[`` line cannot become a workflow command.

    docs_only.py classify FILES_JSON   env: PR_CHANGED_FILES, FETCH_RC, EVENT; writes GITHUB_OUTPUT
    docs_only.py gate                  env: DOCS_ONLY, SHARD_RESULT; exit 0 = pass, 1 = fail
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import PurePosixPath
from typing import Any

# Top-level paths that are never "documentation", whatever their extension (compared lowercase,
# so a case-insensitive checkout cannot turn SRC/x.md into src/x.md behind our back).
GUARDED_DIRS = ("src", "scripts", ".github", "experimental", "tests")
GUARDED_FILES = ("agents.md", "muse_proto.md")
# The GitHub API lists at most 3000 files of a pull request; a full list cannot be told apart.
API_FILE_CAP = 3000


def is_docs_path(path: object) -> bool:
    """True only for a plain, well-formed repository path that is documentation."""
    if not isinstance(path, str) or not path or path != path.strip():
        return False
    if any(ord(c) < 32 or ord(c) == 127 for c in path) or "\\" in path or path.startswith("/"):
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


def parse_pages(text: str) -> list[Any] | None:
    """`gh api --paginate` prints one JSON array per page back to back; join them."""
    decoder, pos, out = json.JSONDecoder(), 0, []
    text = text.strip()
    if not text:
        return None
    try:
        while pos < len(text):
            page, end = decoder.raw_decode(text, pos)
            if not isinstance(page, list):
                return None
            out.extend(page)
            pos = end
            while pos < len(text) and text[pos] in " \t\r\n":
                pos += 1
    except ValueError:
        return None
    return out


def _paths(entry: Any) -> list[Any]:
    """Every path an entry touches; a rename or copy also has the old one."""
    if not isinstance(entry, dict):
        return [None]
    found = [entry.get("filename")]
    if "previous_filename" in entry:
        found.append(entry["previous_filename"])
    return found


def docs_only(files: list[Any] | None, expected_count: int | None) -> bool:
    if not files or expected_count is None or len(files) != expected_count:
        return False
    if len(files) >= API_FILE_CAP:
        return False
    return all(is_docs_path(p) for entry in files for p in _paths(entry))


def first_offender(files: list[Any]) -> str:
    for entry in files:
        for path in _paths(entry):
            if not is_docs_path(path):
                # ascii() escapes newlines; the quotes keep a "::" off the start of the line
                return ascii(path)
    return "(none)"


def classify(files_path: str, env: dict[str, str]) -> bool:
    if env.get("EVENT") != "pull_request" or env.get("FETCH_RC") != "0":
        print("not documentation only: not a pull request, or the file list was not fetched")
        return False
    try:
        count: int | None = int(env.get("PR_CHANGED_FILES", ""))
        with open(files_path, encoding="utf-8") as handle:
            files = parse_pages(handle.read())
    except (OSError, ValueError):
        print("not documentation only: no usable file list")
        return False
    if not docs_only(files, count):
        print(f"not documentation only; deciding file: {first_offender(files or [])}")
        return False
    print(f"documentation only: {len(files or [])} file(s)")
    return True


def gate(docs: str, shard_result: str) -> bool:
    """The required aggregate passes in exactly two cases; everything else is red."""
    if docs == "true" and shard_result == "skipped":
        return True
    return shard_result == "success"


def main(argv: list[str]) -> int:
    if len(argv) == 3 and argv[1] == "classify":
        result = classify(argv[2], dict(os.environ))
        out = os.environ.get("GITHUB_OUTPUT")
        if out:
            with open(out, "a", encoding="utf-8") as handle:
                handle.write(f"docs_only={'true' if result else 'false'}\n")
        return 0
    if len(argv) == 2 and argv[1] == "gate":
        docs, shard = os.environ.get("DOCS_ONLY", ""), os.environ.get("SHARD_RESULT", "")
        ok = gate(docs, shard)
        print(f"docs_only={ascii(docs)} shard_result={ascii(shard)} -> {'pass' if ok else 'FAIL'}")
        return 0 if ok else 1
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
