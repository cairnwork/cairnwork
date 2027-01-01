"""#1783 (Refs #1779) as a property. vars, globals, locals, exec, eval, compile, breakpoint,
marshal and pickle are words, not substrings: a name or string that only contains one inside a
longer word does not make a changed statement reach machinery, and one that holds it as a word
still does, in every place a name can stand. ``re.compile`` is read as honest only while ``re``
is the plainly imported module."""

from __future__ import annotations

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
from hypothesis import example, given
from hypothesis import strategies as st

from cairnwork.candidate_statements import machinery_changed
from cairnwork.candidate_sys_path import (
    _MACHINERY_WORDS,
    _REACH_WORDS,
    DYNAMIC_ACCESS_DENYLIST,
)

# each word, with a longer word that contains it
LOOKALIKES = {
    "vars": "varsity", "globals": "globalsx", "locals": "localsx", "exec": "executor",
    "eval": "evaluate", "compile": "compiled", "breakpoint": "breakpoints",
    "marshal": "marshalled", "pickle": "pickled",
}  # fmt: skip
WORDS = st.sampled_from(sorted(LOOKALIKES))
# how the word sits in an identifier: alone, a snake_case part, a camelCase part
NAMES = st.sampled_from([lambda w: w, lambda w: f"{w}_x", lambda w: f"my{w.title()}"])
SHAPES = st.sampled_from(
    ["x = {0}", "x = obj.{0}", "def {0}():\n    pass", "def f({0}):\n    pass", "import {0}"]
)
STRINGS = st.sampled_from(["{0}", "a.{0}", "{0}:loads", "json,{0}", "json;{0}"])


def _hot(source: str) -> bool:
    data = source.encode()
    return machinery_changed(None, data, _MACHINERY_WORDS, _REACH_WORDS, DYNAMIC_ACCESS_DENYLIST)


@given(WORDS, NAMES, SHAPES)
@example("eval", lambda w: w, "x = {0}")
@example("exec", lambda w: w, "x = obj.{0}")  # any receiver
@example("compile", lambda w: f"{w}_x", "def {0}():\n    pass")
def test_a_name_hits_on_the_whole_word_only(word, name, shape):
    real, lookalike = shape.format(name(word)), shape.format(name(LOOKALIKES[word]))
    assert _hot(real), f"not seen: {real!r}"
    # the bug: evaluate, executor, compiled... were refused as eval, exec, compile
    assert not _hot(lookalike), f"a longer word was taken for {word!r}: {lookalike!r}"


@given(WORDS, STRINGS)
@example("marshal", "{0}:loads")
@example("eval", "{0}")
def test_a_string_hits_on_a_whole_component_only(word, template):
    real = f"x = {template.format(word)!r}"
    lookalike = f"x = {template.format(LOOKALIKES[word])!r}"
    assert _hot(real), f"not seen: {real!r}"
    assert not _hot(lookalike), f"a longer word was taken for {word!r}: {lookalike!r}"


@given(st.sampled_from(["re", "regex"]), st.sampled_from(["", "rx"]))
@example("re", "")  # the bug: every re.compile() was refused as compile()
def test_compile_is_honest_only_on_the_plainly_imported_module(module, alias):
    bound = alias or module
    head = f"import {module}" + (f" as {alias}" if alias else "")
    call = f"X = {bound}.compile('a')"
    assert not _hot(f"{head}\n{call}\n"), f"{head}; {call}"
    for other in (call, f"{head}\n{bound} = obj\n{call}", f"{head}\n{bound}.compile = obj"):
        assert _hot(other + "\n"), f"trusted: {other!r}"
