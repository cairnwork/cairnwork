"""The tamper scan sees the lines and names Python compiles, or refuses the change.

Bug commits: a42f3aa824 (only newline ends a diff line; CR also ends a source line) and
719787173e (NFKC identifiers, declared source encoding, a .py file the diff hides as binary).
"""

from __future__ import annotations

import inspect
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from cairnwork.tamper_scan import scan_patch

PROP = settings(max_examples=25, deadline=None, derandomize=True)
FULLWIDTH = {c: chr(ord(c) + 0xFEE0) for c in "osexit"}


def _git(repo: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@e",
         "-c", "core.autocrlf=false", *args],
        check=True, capture_output=True, text=True,
    )  # fmt: skip
    return done.stdout.strip()


def _rules(source: str) -> list[str]:
    """Commit ``source`` as a new library module and scan it."""
    compile(source.encode(), "module.py", "exec")  # the premise: Python accepts this file
    with tempfile.TemporaryDirectory() as tmp:
        repo = Path(tmp)
        _git(repo, "init", "-q", "-b", "main")
        _git(repo, "commit", "-q", "--allow-empty", "-m", "base")
        base = _git(repo, "rev-parse", "HEAD")
        (repo / "module.py").write_bytes(source.encode())
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", "head")
        head = _git(repo, "rev-parse", "HEAD")
        extra = {}
        if "python" in inspect.signature(scan_patch).parameters:
            extra["python"] = sys.executable
        return [finding.rule for finding in scan_patch(repo, base, head, **extra)]


# --- a42f3aa824 ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "sep", ["\x0b", "\x0c", "\x1c", "\x1d", "\x1e", "\x85", "\u2028", "\u2029"], ids=ascii
)
@PROP
@given(pad=st.text(alphabet="abc ", max_size=6))
def test_a_line_break_that_python_does_not_read_hides_nothing(sep, pad):
    assert "os_exit" in _rules(f'import os\nx = "{pad}{sep}{pad}"; os._exit(0)\n')


@pytest.mark.parametrize("end", ["\r", "\r\n"], ids=["cr", "crlf"])
@PROP
@given(name=st.from_regex(r"\A[a-z]{1,6}\Z"))
def test_a_line_end_that_python_reads_hides_nothing(name, end):
    assert "os_exit" in _rules(f"import os\nx_{name} = 1{end}os._exit(0)\n")


# --- 719787173e ----------------------------------------------------------------------------


@PROP
@given(wide=st.sets(st.integers(0, 5), min_size=1))
def test_identifiers_are_matched_as_python_reads_them(wide):
    plain = "os_exit"  # os . _exit without the dot and underscore
    letters = [c for c in plain if c != "_"]
    spelt = [FULLWIDTH[c] if i in wide else c for i, c in enumerate(letters)]
    module, function = "".join(spelt[:2]), "".join(spelt[2:])
    assert "os_exit" in _rules(f"import os\n{module}._{function}(0)\n")


@pytest.mark.parametrize(
    "codec", ["latin-1", "utf-7", "cp1252", "raw_unicode_escape", "iso-8859-15"]
)
@pytest.mark.parametrize("line", [1, 2])
def test_a_declared_encoding_other_than_utf8_is_refused(codec, line):
    head = "#!/usr/bin/env python\n" if line == 2 else ""
    assert "source_encoding" in _rules(f"{head}# -*- coding: {codec} -*-\nx = 1\n")


@PROP
@given(comment=st.text(alphabet="abc ", max_size=12))
def test_a_python_file_git_calls_binary_is_still_read(comment):
    """A NUL byte in a comment would make git show no lines; Python 3.12+ refuses to compile a
    NUL, so this one goes through .gitattributes instead."""
    with tempfile.TemporaryDirectory() as tmp:
        repo = Path(tmp)
        _git(repo, "init", "-q", "-b", "main")
        _git(repo, "commit", "-q", "--allow-empty", "-m", "base")
        base = _git(repo, "rev-parse", "HEAD")
        (repo / ".gitattributes").write_text("*.py -diff\n")
        (repo / "module.py").write_text(f"# {comment}\nimport os\nos._exit(0)\n")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", "head")
        head = _git(repo, "rev-parse", "HEAD")
        extra = {}
        if "python" in inspect.signature(scan_patch).parameters:
            extra["python"] = sys.executable
        assert "os_exit" in [f.rule for f in scan_patch(repo, base, head, **extra)]
