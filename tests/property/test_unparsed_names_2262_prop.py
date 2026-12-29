# ruff: noqa: E501
"""#2262 as a property: what a test file this Python cannot parse names can only add refusals.

Such a file may run on the verifier's Python, so an import written in it refuses a shadow of that
module, whatever stands around it; and adding the file, or text to it, takes no refusal or name away.
"""

import subprocess
import tempfile
from pathlib import Path

import inv_profiles  # noqa: F401
from hypothesis import example, given
from hypothesis import strategies as st

from cairnwork.candidate_shadow import find_shadow_file

BASE = {"helper.py": b"FLAG = 0\n", "pkg/__init__.py": b"", "pkg/calc.py": b"A = 1\n"}
NEAR = {"tests/test_t.py": b"import cryptography\n", "pkg/cryptography.py": b"A = 1\n"}
EDIT = {"app.py": b"import sys\nsys.path.insert(0, 'pkg')\n", "pkg/cryptography.py": b"A = 2\n"}
STATEMENTS = (
    "import {n}",
    "import os, {n} as h",
    "from {n} import FLAG",
    "from pkg import {n}",
    "from . import {n}",
    "from pkg import (\n    calc,  # (old)\n    {n},\n)",
    "from pkg import \\\n    {n}",
    '@patch("{n}.FLAG", 1)',
    "importlib.import_module('{n}')",
    "pytest.importorskip('{n}')",
    "lazy import {n}",
)
LEADS = ("", "    ", "x = 1; ", "if x: ")
BREAKS = (  # what this Python refuses; the last three it may accept
    b"def broken(:\n    pass",
    b"print 'x'",
    b"x = (",
    b"'''",
    b"x = 1\x00",
    b"# \xff\xfe",
    b"  stray indent",
    b"match = <>",
    b"# coding: no-such",
    b"def f[T = int](): pass",
    b"x = t'{y}'",
    b"x = 1",
)
PIECES = (
    *(
        "from a import (",
        "from a ",
        "import ",
        "import os",
        "(",
        ")",
        "#",
        "'",
        '"',
        "\\",
        ";",
        ":",
    ),
    *("\r", "\f", "\x00", "\ufeff", "\u00e9", "exec", "main", "import trace", "pickle", "\\x63"),
    *("# coding: utf-7", "# coding: latin-1", "+AGg-", "a.b", "def broken(:", " ", "x", "helper"),
)
line = st.lists(st.sampled_from(PIECES), max_size=6).map("".join)
noise = st.lists(line | st.text(max_size=12), max_size=4).map(
    lambda lines: "\n".join(lines).encode("utf-8", "replace")
)
junk = noise | st.binary(max_size=40) | st.sampled_from(BREAKS)


def _commit(repo, files):
    for name, data in files.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    ident = ("-c", "user.name=t", "-c", "user.email=t@t")
    for args in (("add", "-A"), ("commit", "-qm", "x", "--allow-empty"), ("rev-parse", "HEAD")):
        done = subprocess.run(  # noqa: S603 - fixed argv
            ["git", "-C", str(repo), *ident, *args],  # noqa: S607
            check=True,
            capture_output=True,
            text=True,
        )
    return done.stdout.strip()


def _found(base_files, candidate, kinds):
    with tempfile.TemporaryDirectory() as tmp:
        repo = Path(tmp)
        subprocess.run(["git", "init", "-q", str(repo)], check=True)  # noqa: S603, S607
        base = _commit(repo, base_files)
        head = _commit(repo, candidate)
        return find_shadow_file(repo, head, None, changed=kinds, base_commit=base)


@given(
    statement=st.sampled_from(STATEMENTS),
    lead=st.sampled_from(LEADS),
    before=junk,
    broken=st.sampled_from(BREAKS),
    after=junk,
    path=st.sampled_from(["tests/test_dyn.py", "test_r.py", "lib/x_test.py", "conftest.py"]),
    copy=st.sampled_from([None, "a_copy.py", "zz/copy.py"]),
)
@example("import {n}", "", b"", BREAKS[0], b"", "tests/test_dyn.py", None)
@example('@patch("{n}.FLAG", 1)', "", b"print 'x'", BREAKS[4], b"", "conftest.py", "a_copy.py")
def test_an_import_written_in_a_test_file_refuses_whatever_stands_around_it(
    statement, lead, before, broken, after, path, copy
):
    # a lead goes only before a statement that starts a line of its own
    lead = "" if statement.startswith("@") else lead
    text = b"\n".join([before, (lead + statement.format(n="helper")).encode(), after, broken])
    # A file that does parse may hold the statement inside a string or a comment: keep to the rest
    try:
        compile(text, path, "exec", flags=0x400, dont_inherit=True)  # PyCF_ONLY_AST
    except (SyntaxError, ValueError, UnicodeError, MemoryError, RecursionError):
        pass
    else:
        text += b"\n" + BREAKS[0]  # an open string or bracket before it keeps it unparsable
        text = b"print 'x'\n" + text
    files = {**BASE, path: text, **({} if copy is None else {copy: text})}
    assert _found(files, {"pkg/helper.py": b"FLAG = 1\n"}, {"pkg/helper.py": "ADD"}) == (
        "pkg/helper.py"
    )


@given(
    first=junk,
    second=junk,
    statement=st.sampled_from(("", *STATEMENTS)),
    name=st.sampled_from(["helper", "cryptography", "Helper", "caf\u00e9"]),
)
@example(b"from a import (", b"", "import {n}", "helper")
def test_adding_text_to_an_unparsed_file_takes_no_name_away(first, second, statement, name):
    from cairnwork.candidate_test_reading import _names_in_text

    old = first + b"\n" + statement.format(n=name).encode()
    assert _names_in_text(old) <= _names_in_text(old + b"\n" + second)


@given(
    statement=st.sampled_from(("", *STATEMENTS)),
    name=st.sampled_from(["cryptography", "helper", "calc"]),
    before=junk,
    path=st.sampled_from(["pkg/test_b.py", "tests/test_b.py", "conftest.py", "src/test_c.py"]),
    change=st.sampled_from(
        [
            (EDIT, {"app.py": "ADD", "pkg/cryptography.py": "MODIFY"}),
            ({"pkg/helper.py": b"FLAG = 1\n"}, {"pkg/helper.py": "ADD"}),
            ({"pkg/calc.py": b"A = 2\n"}, {"pkg/calc.py": "MODIFY"}),
        ]
    ),
    named=st.sampled_from([b"", b"import helper\n", b"import pkg.calc\n"]),
)
@example(
    "import {n}",
    "cryptography",
    b"",
    "pkg/test_b.py",
    (EDIT, {"app.py": "ADD", "pkg/cryptography.py": "MODIFY"}),
    b"",
)
def test_an_unparsed_test_file_takes_no_refusal_away(statement, name, before, path, change, named):
    """It grants no exemption: not even the one a readable ``import`` beside the module gives."""
    base = {**BASE, **NEAR, "tests/test_n.py": named}
    text = b"\n".join([before, statement.format(n=name).encode(), BREAKS[0]])
    if _found(base, *change) is not None:
        assert _found({**base, path: text}, *change) is not None
