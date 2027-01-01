"""A copy of a test file, byte for byte, at another path does not hide what the test file reads."""

import subprocess

import pytest

from cairnwork import candidate_shadow
from cairnwork.candidate_shadow import find_shadow_file
from cairnwork.candidate_test_reading import UNREADABLE

BASE = {"helper.py": "FLAG = 0\n", "pkg/__init__.py": "", "pkg/calc.py": "A = 1\n"}
CAND = {"pkg/helper.py": "FLAG = 1\n"}
READERS = {  # how a test file names the module, other than by a plain import
    "patch": "from unittest.mock import patch\n\n\n"
    '@patch("helper.FLAG", 1)\ndef test_a():\n    pass\n',
    "dynamic": "import importlib\n\nNAME = 'hel' + 'per'\n\n\n"
    "def test_a():\n    importlib.import_module(NAME)\n",
    "plain": "import helper\n\n\ndef test_a():\n    assert helper\n",
}
COPIES = ["a_copy.py", "pkg/a_copy.py", "zz/copy.py", "tests/test_zz.py"]


def _commit(repo, files):
    for name, text in files.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    ident = ("-c", "user.name=t", "-c", "user.email=t@t")
    for args in (("add", "-A"), ("commit", "-qm", "x"), ("rev-parse", "HEAD")):
        done = subprocess.run(  # noqa: S603 - fixed argv
            ["git", "-C", str(repo), *ident, *args],  # noqa: S607
            check=True,
            capture_output=True,
            text=True,
        )
    return done.stdout.strip()


def _found(repo, test_file, candidate, kinds=None, test_commit=None):
    subprocess.run(["git", "init", "-q", str(repo)], check=True)  # noqa: S603, S607
    base = _commit(repo, {**BASE, **test_file})
    head = _commit(repo, candidate)
    tests = _commit(repo, test_commit) if test_commit else None
    changed = {**dict.fromkeys(candidate, "ADD"), **(kinds or {})}
    return find_shadow_file(repo, head, tests, changed=changed, base_commit=base)


@pytest.mark.parametrize("copy", [None, *COPIES])
@pytest.mark.parametrize("reader", READERS)
def test_a_copy_of_the_test_file_does_not_hide_what_it_reads(tmp_path, reader, copy):
    text = READERS[reader]
    extra = {} if copy is None else {copy: text}
    found = _found(tmp_path, {"tests/test_dyn.py": text}, {**CAND, **extra})
    # a dynamic import may read any nested file, so the nested copy itself is named first
    first = copy if reader == "dynamic" and copy == "pkg/a_copy.py" else "pkg/helper.py"
    assert found == first


@pytest.mark.parametrize("copy", [None, *COPIES])
@pytest.mark.parametrize(
    ("named", "added"),
    [("Helper", "helper"), ("helper", "HELPER"), ("cafe\u0301", "caf\u00e9")],
    ids=["upper-in-test", "upper-in-path", "unicode-form"],
)
def test_a_name_that_differs_only_in_case_or_unicode_form_counts(tmp_path, named, added, copy):
    text = READERS["patch"].replace("helper", named)
    extra = {} if copy is None else {copy: text}
    path = f"pkg/{added}.py"
    found = _found(tmp_path, {"tests/test_dyn.py": text}, {path: "FLAG = 1\n", **extra})
    assert found == path


@pytest.mark.parametrize("copy", [None, "a_copy.py"])
def test_a_module_no_test_reads_is_still_accepted(tmp_path, copy):
    text = "def test_a():\n    pass\n"
    extra = {} if copy is None else {copy: text}
    assert _found(tmp_path, {"tests/test_dyn.py": text}, {**CAND, **extra}) is None


@pytest.mark.parametrize("in_base", [False, True])
@pytest.mark.parametrize("copy", ["a.py", "pkg/zz.py", "zz/c.py"])
def test_a_copy_does_not_hide_a_test_file_of_the_test_commit(tmp_path, copy, in_base):
    text = READERS["patch"]
    base, cand = ({copy: text}, CAND) if in_base else ({}, {**CAND, copy: text})
    assert _found(tmp_path, base, cand, test_commit={"tests/test_h.py": text}) == "pkg/helper.py"


@pytest.mark.parametrize("name", ["test_r.py", "lib/x_test.py", "pkg/tests/t.py", "conftest.py"])
def test_every_kind_of_test_file_counts(tmp_path, name):
    text = READERS["patch"]
    assert _found(tmp_path, {name: text, "a.py": text}, CAND) == "pkg/helper.py"


# too deep to parse on Python 3.11 to 3.13; the test below forces the errors on every version
DEEP = "import helper\n\n\ndef unused():\n    exec('x" + ".a" * 20000 + "')\n\n\n"
DEEP += "def test_a():\n    assert helper\n"


HEX = "0x" + "f" * 5000  # parses, but Python refuses to print it in decimal


def _unread(call):
    return f"import helper\n\n\ndef unused(x):\n    {call}\n\n\ndef test_a():\n    assert helper\n"


UNREAD = {
    "deep": DEEP,
    "main": _unread(f"x[{HEX}].main()"),
    "literal": _unread(f"({HEX}).main()"),
    "vformat": _unread(f"x[{HEX}].vformat()"),
    "nested": _unread(f"exec('x[{HEX}].main()')"),
}


@pytest.mark.parametrize("copy", [None, "a_copy.py", "zz/copy.py"])
@pytest.mark.parametrize("kind", UNREAD)
def test_a_test_file_that_cannot_be_read_in_full_refuses(tmp_path, kind, copy):
    files = {"tests/test_dyn.py": UNREAD[kind], **({} if copy is None else {copy: UNREAD[kind]})}
    assert _found(tmp_path, files, CAND) == "pkg/helper.py"


def test_the_same_when_the_test_file_is_only_in_the_test_commit(tmp_path):
    text = UNREAD["main"]
    tests = {"tests/test_h.py": text}
    assert _found(tmp_path, {"a.py": text}, CAND, test_commit=tests) == "pkg/helper.py"


@pytest.mark.parametrize("error", UNREADABLE)
@pytest.mark.parametrize("copy", [None, "a_copy.py"])
def test_a_failing_reader_refuses(tmp_path, monkeypatch, copy, error):
    def fail(*_):
        raise UnicodeDecodeError("utf-8", b"", 0, 1, "x") if error is UnicodeError else error("x")

    monkeypatch.setattr(candidate_shadow, "recognised_test_imports", fail)
    text = "def test_a():\n    pass\n"
    files = {"tests/test_dyn.py": text, **({} if copy is None else {copy: text})}
    assert _found(tmp_path, files, CAND) == "pkg/helper.py"


@pytest.mark.parametrize("copy", [None, "a_copy.py"])
@pytest.mark.parametrize("kind", ["deep", "main"])
def test_a_plain_edit_next_to_an_unreadable_test_file_is_accepted(tmp_path, kind, copy):
    files = {"tests/test_dyn.py": UNREAD[kind], "src/calc2.py": "B = 1\n"}
    files |= {} if copy is None else {copy: UNREAD[kind]}
    edit = {"src/calc2.py": "B = 2\n"}
    assert _found(tmp_path, files, edit, {"src/calc2.py": "MODIFY"}) is None


@pytest.mark.parametrize("copy", ["a.py", "pkg/zz.py"])
def test_names_found_only_by_the_second_reading_grant_nothing(tmp_path, copy):
    """The names a test file gives also count as "the package is imported", which exempts an edit
    of a member. What was refused before because a copy hid them stays refused."""
    text = "def patch(name):\n    return name\n\n\ndef test_a():\n    patch('pkg.calc')\n"
    base = {"calc.py": "A = 1\n", "pkg/other.py": "from . import calc\n", "tests/test_m.py": text}
    edit, kinds = {"pkg/calc.py": "A = 2\n"}, {"pkg/calc.py": "MODIFY"}
    (one := tmp_path / "one").mkdir()
    (two := tmp_path / "two").mkdir()
    assert _found(one, base, edit, kinds) is None
    assert _found(two, {**base, copy: text}, edit, kinds) == "pkg/calc.py"


def test_a_test_file_only_in_the_candidate_commit_counts(tmp_path):
    text = READERS["patch"]
    cand, later = {**CAND, "a.py": text, "tests/test_n.py": text}, {"tests/test_n.py": "A = 1\n"}
    assert _found(tmp_path, {}, cand, test_commit=later) == "pkg/helper.py"


def test_a_long_literal_alone_does_not_refuse(tmp_path):
    text = f"import os\n\nBIG = {HEX}\n\n\ndef test_a():\n    assert os\n"
    assert _found(tmp_path, {"tests/test_dyn.py": text}, CAND) is None


NEAR = {"tests/test_t.py": "import cryptography\n", "pkg/cryptography.py": "A = 1\n"}
EDIT = {"app.py": "import sys\nsys.path.insert(0, 'pkg')\n", "pkg/cryptography.py": "A = 2\n"}
KINDS = {"app.py": "ADD", "pkg/cryptography.py": "MODIFY"}


@pytest.mark.parametrize("kind", ["main", "literal", "vformat", "nested"])
def test_an_unreadable_test_file_grants_no_exemption(tmp_path, kind):
    files = {**NEAR, "pkg/test_b.py": UNREAD[kind].replace("helper", "cryptography")}
    assert _found(tmp_path, files, EDIT, KINDS) == "pkg/cryptography.py"


@pytest.mark.parametrize("text", ["", "N = 'x'\nexec(N)\n"])
def test_a_readable_test_file_still_grants_the_exemption(tmp_path, text):
    files = {**NEAR, "pkg/test_b.py": f"import cryptography\n{text}"}
    assert _found(tmp_path, files, EDIT, KINDS) is None


@pytest.mark.parametrize("kind", ["main", "literal", "vformat", "nested"])
def test_a_changed_unreadable_test_file_stops_the_check(tmp_path, kind):
    with pytest.raises(ValueError, match="could not be parsed"):
        _found(tmp_path, {}, {"test_n.py": UNREAD[kind]})
