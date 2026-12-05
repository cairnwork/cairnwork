"""#1792 Option A: why a collect-only run gave no record, as one word from a fixed set.

The word is kept on the verifier side only: a log field and one line in a file the verifier
writes. Nothing here reaches the author, and nothing here decides a verdict. The word is chosen
from the reasons the readers return (collect_reader, deferred_collected), never from a candidate's
output: the argv listing after ``collect-survivors``, a return code and any other text are dropped.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import uuid
from pathlib import Path

OTHER = "collect-other"
REASON_WORDS = frozenset({
    "collect-not-run", "collect-forged", "collect-timeout", "collect-survivors",
    "collect-mutated", "collect-over-cap", "collect-not-recorded", "collect-unfinished",
    "collect-ran-tests", "collect-error-outside-a-target", "collected-outside-the-targets",
    "collect-rc", "collect-fault", "collect-no-record", OTHER,
})  # fmt: skip
_RC = re.compile(r"collect-rc--?[0-9]+")
_SURVIVORS = "collect-survivors"
RECORD_NAME = "collect-reasons.jsonl"
_MAX_FILES = 999_999  # keeps a line short whatever count is passed
_FLAGS = os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW


def reason_word(why: str) -> str:
    """The fixed word for ``why``; anything not in the set is ``collect-other``."""
    if why == _SURVIVORS or why.startswith(_SURVIVORS + " (argv:"):
        return _SURVIVORS
    if _RC.fullmatch(why):
        return "collect-rc"
    return why if why in REASON_WORDS else OTHER


def record(ctx, why: str, files: int) -> str:
    """Return the word for ``why`` and append it, with the file count, beside the run root. A
    fault writing it is ignored: the record never changes the refusal it describes."""
    word = reason_word(why)
    root = getattr(ctx, "run_root", None)
    if root is not None:
        with contextlib.suppress(Exception):  # a lost record leaves the verdict alone
            row = {
                "word": word,
                "files": min(int(files), _MAX_FILES),
                "attempt": uuid.uuid4().hex[:12],
            }
            fd = os.open(Path(root).parent / RECORD_NAME, _FLAGS, 0o600)  # never follows a symlink
            try:
                os.write(fd, (json.dumps(row) + "\n").encode())
            finally:
                os.close(fd)
    return word
