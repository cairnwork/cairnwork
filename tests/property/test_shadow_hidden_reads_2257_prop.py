"""#2257 property: what a test file reads cannot be hidden from the candidate shadow gate.

The gate parsed each distinct content once, under one of its paths, and dropped every name of a
test file it could not read in full. Invariant: once a test file makes the gate refuse a changed
module, neither (a) the same bytes at other paths nor (b) a statement in that file that parses but
cannot be read turns the refusal into an acceptance.
"""

from __future__ import annotations

import os
import subprocess
import tempfile
from pathlib import Path
from typing import Any, cast

from hypothesis import given, settings
from hypothesis import strategies as st

from cairnwork.candidate_shadow import find_shadow_file

PROP_SETTINGS = settings(max_examples=int(os.environ.get("PROP_MAX_EXAMPLES", "25")), deadline=None)

_HEX = "0x" + "f" * 5000  # parses, but Python refuses to print it in decimal
_UNREAD = [f"x[{_HEX}].main()", f"({_HEX}).main()", f"x[{_HEX}].vformat()"]
_READERS = [
    "import {m}\n\n\ndef test_a():\n    assert {m}\n",
    'from unittest.mock import patch\n\n\n@patch("{m}.FLAG", 1)\ndef test_a():\n    pass\n',
    "import importlib\n\nNAME = '{m}'[:]\n\n\ndef test_a():\n    importlib.import_module(NAME)\n",
]
_MODULE = st.from_regex(r"zq_[a-z]{1,6}", fullmatch=True)
_TEST_PATH = st.sampled_from(
    ["tests/test_dyn.py", "test_r.py", "lib/x_test.py", "pkg/tests/t.py", "conftest.py"]
)
# none of these is a test file; they sort on both sides of the test paths
_COPY = st.sampled_from(["Aa.py", "a_copy.py", "pkg/a_copy.py", "src/dup.py", "zz/copy.py"])


def _commit(repo: Path, files: dict[str, str]) -> str:
    for name, text in files.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    ident = ("-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false")
    for args in (("add", "-A"), ("commit", "-qm", "x", "--allow-empty"), ("rev-parse", "HEAD")):
        done = subprocess.run(  # noqa: S603 - fixed argv
            ["git", "-C", str(repo), *ident, *args],  # noqa: S607
            check=True,
            capture_output=True,
            text=True,
        )
    return done.stdout.strip()


def _found(module: str, tests: dict[str, str], copies: dict[str, str]) -> str | None:
    """The gate's answer when the candidate adds ``pkg/<module>.py``."""
    with tempfile.TemporaryDirectory() as tmp:
        repo = Path(tmp)
        subprocess.run(["git", "init", "-q", tmp], check=True)  # noqa: S603, S607
        base = _commit(repo, {"pkg/__init__.py": "", **tests, **copies})
        added = f"pkg/{module}.py"
        head = _commit(repo, {added: "FLAG = 1\n"})
        return find_shadow_file(repo, head, None, changed={added: "ADD"}, base_commit=base)


@PROP_SETTINGS
@given(_MODULE, st.sampled_from(_READERS), _TEST_PATH, st.lists(_COPY, min_size=1, max_size=2))
def test_copies_of_a_test_file_never_hide_what_it_reads(module, reader, test_path, copies):
    text = reader.format(m=module)
    assert _found(module, {test_path: text}, {}) is not None
    assert _found(module, {test_path: text}, cast(Any, dict.fromkeys(copies, text))) is not None


@PROP_SETTINGS
@given(
    _MODULE,
    st.sampled_from(_READERS),
    _TEST_PATH,
    st.sampled_from(_UNREAD),
    st.lists(_COPY, max_size=2),
)
def test_an_unreadable_statement_never_hides_what_the_file_reads(
    module, reader, test_path, unread, copies
):
    text = reader.format(m=module)
    assert _found(module, {test_path: text}, {}) is not None
    spoiled = f"{text}\n\ndef unused(x):\n    {unread}\n"
    assert _found(module, {test_path: spoiled}, dict.fromkeys(copies, spoiled)) is not None
