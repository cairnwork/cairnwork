"""INV-B01..B05: how a pytest node id splits into file and name (node_file.locate and friends).

Implicit rule: every consumer (verdict_record._owns, node_ids.without_case, unmatched_note) assumes
the split is lossless and that a pytest-produced id splits back into the pieces it was built from,
even when a directory name or a case id holds ``::``, ``.py::`` or brackets.
"""

from __future__ import annotations

from _invb_common import pick
from hypothesis import given
from hypothesis import strategies as st

from cairnwork.node_file import file_part, locate, name_part
from cairnwork.node_ids import without_case

_DIR_CHARS = "ab_-.:[]x"
_DIR = st.one_of(
    st.text(alphabet=_DIR_CHARS, min_size=1, max_size=6).filter(lambda s: s not in (".", "..")),
    st.sampled_from(["d.py::A", "q.py::", "w.py::x", "m.py::T::f", "k[a.py::b"]),
)
_STEM = st.text(alphabet="ab_:.x[]", min_size=1, max_size=5)
_IDENT = st.from_regex(r"[A-Za-z_][A-Za-z0-9_]{0,5}", fullmatch=True)
_CASE = st.one_of(
    st.text(alphabet="ab0-_.:[]/ ", min_size=0, max_size=8),
    st.sampled_from(["x.py::y", "a.py::T::f[b]", "/d.py::Z"]),
)
_FRAGMENT = st.sampled_from(["", ".py::", "a.py", "::", "[", "]", ".py", "/"])
_RAW = st.lists(st.one_of(_FRAGMENT, st.text(alphabet="ab_[]:./", max_size=3)), max_size=8).map(
    "".join
)


@st.composite
def pytest_ids(draw):
    """(path, name, case, nodeid) as pytest builds them: dir/file.py::Class::func[case]."""
    path = "/".join([*draw(st.lists(_DIR, max_size=3)), draw(_STEM) + ".py"])
    name = "::".join(draw(st.lists(_IDENT, min_size=1, max_size=2)))
    case = draw(st.one_of(st.just(""), _CASE.map(lambda c: f"[{c}]")))
    return path, name, case, f"{path}::{name}{case}"


@pick()
@given(_RAW)
def test_invb01_split_is_lossless_for_any_text(raw):
    """locate/file_part/name_part never lose or invent characters (the pieces rejoin to the id)."""
    located = locate(raw)
    if located is None:
        assert "::" not in raw
        assert file_part(raw) == raw
        assert name_part(raw) == ""
    else:
        path, name = located
        assert path + "::" + name == raw
        assert (file_part(raw), name_part(raw)) == (path, name)


@pick()
@given(pytest_ids())
def test_invb02_pytest_built_ids_split_back_into_their_parts(parts):
    """A pytest-shaped id splits back into the file and the name it was built from."""
    path, name, case, nodeid = parts
    assert locate(nodeid) == (path, name + case)


@pick()
@given(pytest_ids())
def test_invb03_without_case_drops_exactly_the_case_id(parts):
    path, name, _case, nodeid = parts
    assert without_case(nodeid) == f"{path}::{name}"


@pick()
@given(_RAW)
def test_invb04_without_case_is_idempotent_and_a_prefix(raw):
    once = without_case(raw)
    assert without_case(once) == once
    assert raw.startswith(once)


_GRAMMAR_PATH = st.from_regex(
    r"[A-Za-z0-9_][A-Za-z0-9_\-]{0,4}(/[A-Za-z0-9_\-]{1,4}){0,2}\.py", fullmatch=True
)


@pick()
@given(_GRAMMAR_PATH, _IDENT, _CASE)
def test_invb05_a_grammar_valid_target_has_its_file_as_file_part(path, name, case):
    """Targets that pass issue_task.test_target (no ``::`` or brackets in the path) name their file:
    the bare file, file::node and file::node[case] all have file_part == path, so _owns compares
    the recorded file with the same string the grammar accepted."""
    case = case.replace("[", "").replace("]", "")
    assert file_part(path) == path
    assert file_part(f"{path}::{name}") == path
    assert file_part(f"{path}::{name}[{case}]") == path
