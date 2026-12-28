"""A test file this Python cannot parse, but the verifier's Python may: its names are read as
text."""

import pytest
from test_candidate_same_bytes import BASE, CAND, _found

from cairnwork.candidate_test_reading import _names_in_text

BAD = "\n\ndef broken(:\n    pass\n"  # stands in for a syntax of another Python version
NAMED = {
    "import": "import os, helper\n",
    "import-as": "    import helper as h\n",
    "from": "from helper import FLAG\n",
    "from-package": "from pkg import helper\n",
    "from-dot": "from . import helper\n",
    "from-in-brackets": "from pkg import (\n    calc,\n    helper,\n)\n",
    "patch": '@patch("helper.FLAG", 1)\n',
    "import-module": "importlib.import_module('helper')\n",
    "import-module-dot": "importlib.import_module(\n    '.helper', 'pkg')\n",
    "importorskip": "pytest.importorskip('helper')\n",
    "other-case": "import Helper\n",
}
NOT_NAMED = {
    "a-word": "helper = 1\nassert helper\n",
    "a-comment": "import os  # helper\n",
    "a-plain-string": "x = 'helper'\n",
    "another-name": "import helpers\nfrom helper2 import x\n",
    "nothing": "",
}


@pytest.mark.parametrize("copy", [None, "a_copy.py", "zz/copy.py"])
@pytest.mark.parametrize("case", NAMED)
def test_a_name_an_unparsed_test_file_imports_is_refused(tmp_path, case, copy):
    text = NAMED[case] + BAD
    files = {"tests/test_dyn.py": text, **({} if copy is None else {copy: text})}
    assert _found(tmp_path, files, CAND) == "pkg/helper.py"


@pytest.mark.parametrize("case", NOT_NAMED)
def test_an_unparsed_test_file_alone_does_not_refuse(tmp_path, case):
    assert _found(tmp_path, {"tests/test_dyn.py": NOT_NAMED[case] + BAD}, CAND) is None


def test_an_unparsed_file_that_is_no_test_file_counts_for_nothing(tmp_path):
    assert _found(tmp_path, {"tools/data.py": NAMED["import"] + BAD}, CAND) is None


@pytest.mark.parametrize(("text", "found"), [("", None), ("import pkg.calc\n", "pkg/calc.py")])
def test_its_names_can_refuse_an_edit_too(tmp_path, text, found):
    """A member that two places could import: its edit is accepted while nothing names it. That
    these names grant nothing is pinned in test_candidate_same_bytes (the second reading)."""
    base = {"calc.py": "A = 1\n", "tests/test_m.py": text + BAD}
    edit, kinds = {"pkg/calc.py": "A = 2\n"}, {"pkg/calc.py": "MODIFY"}
    assert _found(tmp_path, base, edit, kinds) == found


def test_bytes_that_are_no_utf8_are_read_too():
    assert _names_in_text(b"import helper\n\xff\xfe") == {"helper"}


def test_the_base_of_these_tests_is_accepted_without_the_test_file(tmp_path):
    assert "helper.py" in BASE and _found(tmp_path, {}, CAND) is None
