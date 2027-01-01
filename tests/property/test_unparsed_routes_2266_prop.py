"""#2266: in a test file read as text, a name stays visible behind the added ways to import it.

Three halves: a route that the file names, a name in a pickle stream, a declared encoding.
"""

from __future__ import annotations

from hypothesis import example, given
from hypothesis import strategies as st

from cairnwork.candidate_test_reading import _names_in_text

# Prefixed so that a name is never a route word; short so that it cannot contain one.
TAIL = st.text("abcdefghijklmnopqrstuvwxyz", min_size=1, max_size=6)
MODULES = "bdb trace doctest shelve marshal pkg_resources dill cloudpickle joblib".split()
FORMS = ("import {}", "import os, {} as m", "from {} import f")
ROUTES = [f.format(m) for m in MODULES for f in FORMS] + [
    "_pickle.loads(b)",
    "logging.config.dictConfig(c)",
]


@given(st.sampled_from(ROUTES), TAIL)
@example("import trace", "helper")
@example("logging.config.dictConfig(c)", "helper")
def test_an_added_route_makes_every_word_count(route: str, tail: str) -> None:
    """An import of a route module, or a use of an added route word, reads a plain string's word."""
    name = f"zq{tail}"
    assert name in _names_in_text(f"{route}\nx = '{name}'\n".encode())


# Other opcodes and arguments in one run with the name; c, i and V could each open the name.
OTHER = st.text("KqNI", max_size=3)


@given(
    st.lists(st.tuples(OTHER, st.sampled_from("ciV")), max_size=5),
    OTHER,
    st.sampled_from("ciV"),
    TAIL,
)
@example([], "N", "c", "helper")
@example([("K", "i"), ("K", "V"), ("q", "c")], "", "c", "helper")
@example([("K", "i"), ("K", "V"), ("q", "c"), ("", "c")], "", "c", "helper")
def test_a_name_behind_opcodes_of_a_pickle_is_read(
    before: list[tuple[str, str]], gap: str, opcode: str, tail: str
) -> None:
    """A name that ends its line is read when its opcode is among the first four of c, i and V, and
    is missed behind four of them."""
    name = f"zq{tail}"
    stream = "".join(a + b for a, b in before) + gap + opcode + name
    found = _names_in_text(f"pickle.loads(b'{stream}\\nf\\n.')\n".encode())
    assert (name in found) == (len(before) < 4)


LATIN_1 = ("latin-1-unix", "Latin_1-dos", "iso-8859-1-mac", "iso-latin-1", "latin-1")
FIRST = ("", "#!/usr/bin/python\n")


@given(st.sampled_from(LATIN_1), st.sampled_from(FIRST), st.integers(0, 6000), TAIL)
@example("latin-1-unix", "", 0, "helper")
@example("latin-1", "", 5000, "helper")
def test_a_latin_1_name_is_read_however_and_wherever_declared(
    coding: str, first: str, pad: int, tail: str
) -> None:
    """Python's latin-1 spellings, on line 1 or 2 and also past 4096 bytes, decode the name."""
    name = f"caf\u00e9{tail}"
    text = f"{first}#{' ' * pad} coding: {coding}\nimport {name}\n"
    assert name in _names_in_text(text.encode("latin-1"))


@given(st.permutations(("utf-7", "latin-1")), TAIL)
@example(["utf-7", "latin-1"], "elper")
@example(["latin-1", "utf-7"], "elper")
def test_each_of_the_two_declaring_lines_is_used(codings: list[str], tail: str) -> None:
    """With two declarations, the utf-7 one is applied whether it stands first or second."""
    head = "".join(f"# coding: {coding}\n" for coding in codings)
    assert f"h{tail}" in _names_in_text(f"{head}import +AGg-{tail}\n".encode())
