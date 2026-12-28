"""A test file this Python cannot parse, but the verifier's Python may: its names are read as
text."""

import collections
import pickle
import time
import tracemalloc

import pytest
from test_candidate_same_bytes import BASE, CAND, _found

from cairnwork.candidate_test_reading import (
    ROUTE_MODULES,
    ROUTE_PARTS,
    ROUTE_WORDS,
    _names_in_text,
)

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
    "after-a-semicolon": "x = 1; import helper\n",
    "after-a-colon": "try: from pkg import helper\n",
    "over-a-backslash": "from pkg import \\\n    helper\n",
    "over-a-backslash-crlf": "import os, \\\r\n    helper\r\n",
    "carriage-returns": "import os\rimport helper\r",
    "bracket-in-a-comment": "from pkg import (\n    calc,  # (old)\n    helper,\n)\n",
    "bracket-not-closed": "from pkg import (\n    calc,\n    helper,\n",
    "no-space": "from.helper import FLAG\n",
    "space-in-the-dots": "from . helper import FLAG\n",
    "by-keyword": "import_module(name='helper')\n",
    "raw-string": "__import__ (r'helper')\n",
    "as-a-value": "f = importlib.import_module\nf('helper')\n",
    "imported-as": "from importlib import import_module as im\nim('helper')\n",
    "by-keyword-second": "import_module(package='x', name='helper')\n",
    "resolver": "import pydoc\npydoc.locate('helper')\n",
    "loader": "import runpy\nrunpy.run_path('./helper.py')\n",
    "in-a-string": "exec('import helper')\n",
    "lazy": "lazy import os, helper as h\n",
    "lazy-from": "if x: lazy from pkg import helper\n",
    "test-loader": "loader.loadTestsFromNames(['helper'])\n",
    "test-runner": "pytest.main(['-phelper'])\n",
    "module-table": "sys.modules['helper']\n",
    "space-before-the-quote": "patch('helper.FLAG ')\n",
    "full-width-route": "\uff45xec('import helper')\n",
    "encoding-after-a-carriage-return": "#\r# coding: utf-7\rimport +AGg-elper\r",
    "pickle-opcode": "pickle.loads(b'chelper\\nFLAG\\n.')\n",
    "form-feed": "from\fhelper\fimport FLAG\n",
    "comment-ends-in-a-backslash": "# see below \\\nimport helper\n",
    "byte-order-mark": "\ufeffimport helper\n",
    "full-width": "import \uff48elper\n",
    "declared-encoding": "# coding: utf-7\nimport +AGg-elper\n",
}
NOT_NAMED = {
    "a-word": "helper = 1\nassert helper\n",
    "a-comment": "import os  # helper\n",
    "a-plain-string": "x = 'helper'\n",
    "another-name": "import helpers\nfrom helper2 import x\n",
    "nothing": "",
    "a-module-word-that-is-not-imported": "trace = bdb = 1\nhelper = 2\n",
    "lazy-is-a-name": "lazy = 1\nhelper = 2\n",
    "lazy-another-name": "lazy import helpers\n",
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


def test_a_name_with_a_character_that_is_no_letter_is_read_whole():
    assert _names_in_text("import a\u00b7b, cafe\u0301\n".encode()) == {"a\u00b7b", "caf\u00e9"}


NO_TEXT = (
    "hex",
    "rot13",
    "rot_13",
    "bz2",
    "zlib",
    "base64",
    "uu",
    "quopri",
    "undefined",
    "no-such",
)


@pytest.mark.parametrize("coding", NO_TEXT)
def test_an_encoding_that_cannot_be_used_leaves_the_utf8_reading(tmp_path, coding):
    """Python 3.14 raises LookupError for some of these where 3.13 raises SyntaxError."""
    (one := tmp_path / "one").mkdir()
    (two := tmp_path / "two").mkdir()
    named, other = (f"# coding: {coding}\nimport {name}\n" + BAD for name in ("helper", "os"))
    assert _found(one, {"tests/test_dyn.py": named}, CAND) == "pkg/helper.py"
    assert _found(two, {"tests/test_dyn.py": other}, CAND) is None


def test_a_byte_that_is_no_utf8_does_not_hide_the_encoding():
    assert "helper" in _names_in_text(b"# \xff coding: utf-7\nimport +AGg-elper\n")


HOSTILE = (
    "from a import (\n", "from a ", "import ", ";import a", "import_module(", "import_module('.",
    "'a.", "'a", "a.", " ", "\f", "#\n", "\u0315\u0334", "\n ", ":from a", "import_module(a ",
    "#(", "\\\n",
)  # fmt: skip
HEADS = ("", "#", "from a import (", "from ", "import a", "'", "import_module(")


def _cost(head, piece, tail, count):
    raw, start = (head + piece * count + tail).encode(), time.process_time()
    _names_in_text(raw)
    return time.process_time() - start


@pytest.mark.parametrize("piece", HOSTILE)
@pytest.mark.parametrize("head", HEADS)
def test_a_text_made_to_be_slow_is_read_in_linear_time(head, piece):
    """CPU time of 4 times the text, at most about 4 times as long: 16 when a match starts over."""
    assert _cost(head, piece, "", 80_000) < max(1.0, 9 * _cost(head, piece, "", 20_000))


def test_bytes_that_are_no_utf8_are_read_too():
    assert _names_in_text(b"import helper\n\xff\xfe") == {"helper"}


def test_the_base_of_these_tests_is_accepted_without_the_test_file(tmp_path):
    assert "helper.py" in BASE and _found(tmp_path, {}, CAND) is None


# Written out here: a word that is lost or changed in the module must turn a test red.
ROUTES = (
    "import_module importlib importorskip __import__ loadTestsFrom imp pydoc pkgutil runpy "
    "resolve code codeop exec execfile eval compile run_module run_path load_module "
    "exec_module main modules dictConfig timeit cProfile profile pdb zipimport pickle _pickle"
).split()
MODULES = ("bdb cloudpickle dill doctest joblib marshal pkg_resources shelve trace").split()


@pytest.mark.parametrize("route", ROUTES)
def test_a_route_makes_every_word_count(route):
    assert "helper" in _names_in_text(f"{route}\nx = 'helper'\n".encode())
    assert "helper" not in _names_in_text(f"q{route[1:]}\nx = 'helper'\n".encode())


@pytest.mark.parametrize("module", MODULES)
def test_a_route_module_counts_when_it_is_imported(module):
    for line in (f"import {module}", f"import os, {module} as m", f"from {module} import f"):
        assert "helper" in _names_in_text(f"{line}\nx = 'helper'\n".encode())
    assert "helper" not in _names_in_text(f"{module}\nx = 'helper'\n".encode())


def test_every_route_has_a_case():
    assert {*ROUTE_PARTS, *ROUTE_WORDS} == set(ROUTES) and set(MODULES) == ROUTE_MODULES


@pytest.mark.parametrize("coding", ["latin-1-unix", "Latin_1-dos", "iso-8859-1-mac", "iso-latin-1"])
def test_a_latin_1_spelling_that_only_python_knows(coding):
    assert "caf\u00e9" in _names_in_text(
        f"# coding: {coding}\nimport caf\u00e9\n".encode("latin-1")
    )


@pytest.mark.parametrize("first", [b"", b"#!/usr/bin/python\n"])
def test_an_encoding_far_into_its_line_is_read(first):
    line = b"#" + b"x" * 5000 + b" coding: utf-7\n"
    assert "helper" in _names_in_text(first + line + b"import +AGg-elper\n")


def test_both_lines_that_can_declare_an_encoding_are_used():
    for pair in (("utf-7", "latin-1"), ("latin-1", "utf-7")):
        head = "".join(f"# coding: {name}\n" for name in pair)
        assert "helper" in _names_in_text(f"{head}import +AGg-elper\n".encode())


def test_a_route_module_takes_no_name_away():
    text = "from caf\u00c3\u00a9import trace\n"  # no space: read as one word, and as a name
    assert {"caf\u00c3\u00a9", "trace"} <= _names_in_text(text.encode())


@pytest.mark.parametrize("protocol", range(6))
def test_a_name_in_a_pickle_is_read_in_every_protocol(protocol):
    cls, many = collections.OrderedDict, [str(n) * 9 for n in range(99)]  # 99: a memo of letters
    for value in (
        cls,
        (None, cls),
        [1, cls],
        [[], cls, 2],
        {"a": cls},
        {5: (True, cls)},
        [many, cls],
    ):
        data = pickle.dumps(value, protocol)
        assert "collections" in _names_in_text(f"pickle.loads({data!r})\n".encode()), data


PICKLES = (
    r"(chelper\nf\n",
    r"cos\nsep\n0chelper\nf\n",
    r"\x63helper\nf\n",
    r"(ihelper\nf\n",
    r"Vhelper\nVf\n\x93",
    r"N\012chelper.sub\nf\n",
    r"(lp0\nNachelper\nf\np1\na.",
    r"(Nchelper\nf\np0\ntp1\n.",
    r"\x80\x02Nchelper\nf\nq\x00\x86q\x01.",
    r"(lp0\nI01\nachelper\nf\np1\na.",
    r"(lp0\n(tachelper\nf\np1\na.",
    r"K\x01schelper\nK\n",
    r"cos\ngetcwd\n(tRchelper\nf\n.",
    r"(lchelper\nf\n.",
    r"(dchelper\nf\n.",
    r"\143helper\nf\n.",
    r"KiKVqcchelper\nf\n.",  # three letters of arguments that could be the opcode
    *(rf"\x80\x04\x8c\{short}helper\x8c\x01f\x93." for short in "abfnrtv"),  # as a length
)


@pytest.mark.parametrize("stream", PICKLES)
def test_a_name_behind_other_opcodes_of_a_pickle_is_read(stream):
    assert "helper" in _names_in_text(f"pickle.loads(b'{stream}')\n".encode())


def test_a_pickle_on_real_lines_is_read():
    assert "helper" in _names_in_text(b"pickle.loads(b'''chelper\nf\n.''')\n")


@pytest.mark.parametrize(
    "line",
    ["trace = 1", "# import trace", "x = 'import trace'", "import tracemalloc", "import dis"],
)
def test_what_is_no_import_of_a_route_module(line):
    assert "helper" not in _names_in_text(f"{line}\ny = helper\n".encode())


@pytest.mark.parametrize("piece", ["c.", "i.", "V.", "0c.", "2c.", "c.a.", "\u00e9.c.", ".c", "c"])
@pytest.mark.parametrize("head", ["exec(", "import trace\nx=", "pickle.loads(b'"])
def test_a_text_made_like_a_pickle_is_read_in_linear_time(head, piece):
    """The space matters: a run that ends in a line end matches at once."""
    assert _cost(head, piece, " \n", 80_000) < max(1.0, 9 * _cost(head, piece, " \n", 20_000))


def test_a_quoted_route_module_is_not_an_import():
    assert "helper" not in _names_in_text(b"x = 'opentelemetry.trace'\ny = helper\n")


def test_many_short_words_take_little_memory():
    """A list with an entry for each word took 33 times the text, and gigabytes for a large file."""
    raw = b"exec(\n" + b"a " * 200_000
    tracemalloc.start()
    try:
        _names_in_text(raw)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert peak < 12 * len(raw)
