"""A copy of a file, byte for byte, at another path never turns a refusal into an acceptance."""

import subprocess

import pytest

from cairnwork.candidate_shadow import find_shadow_file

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


def _found(repo, test_file, candidate):
    subprocess.run(["git", "init", "-q", str(repo)], check=True)  # noqa: S603, S607
    base = _commit(repo, {**BASE, **test_file})
    head = _commit(repo, candidate)
    return find_shadow_file(repo, head, changed=dict.fromkeys(candidate, "ADD"), base_commit=base)


@pytest.mark.parametrize("copy", [None, *COPIES])
@pytest.mark.parametrize("reader", READERS)
def test_a_copy_of_the_test_file_does_not_hide_what_it_reads(tmp_path, reader, copy):
    text = READERS[reader]
    extra = {} if copy is None else {copy: text}
    found = _found(tmp_path, {"tests/test_dyn.py": text}, {**CAND, **extra})
    # a dynamic import may read any nested file, so the nested copy itself is named first
    first = copy if reader == "dynamic" and copy == "pkg/a_copy.py" else "pkg/helper.py"
    assert found == first


@pytest.mark.parametrize("copy", [None, "a_copy.py"])
def test_a_module_no_test_reads_is_still_accepted(tmp_path, copy):
    text = "def test_a():\n    pass\n"
    extra = {} if copy is None else {copy: text}
    assert _found(tmp_path, {"tests/test_dyn.py": text}, {**CAND, **extra}) is None
