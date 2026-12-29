"""#2226 (#2215) as three properties, one per wrongful refusal. A builtin ``object`` base, or an
imported base of a nested class, adds no test of an earlier class. A deleted class is removed
although surviving classes keep a same-named test. An ordinary argument or word after a
placeholder leaves it a placeholder. Beside each, the listed risky inputs keep the strict answer."""

from __future__ import annotations

import ast

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
from hypothesis import example, given
from hypothesis import strategies as st

from cairnwork import p2p_classify_child
from cairnwork.deferred_nodes import test_functions as derive
from experimental.pause.secrets_scan import Scanner

NAME = st.from_regex(r"test_[a-z]{1,6}", fullmatch=True)
WRITES = (  # each may make ``object`` something else, ({0}: the earlier class)
    "object = {0}\n",
    "from helpers import *\n",
    "globals()['object'] = {0}\n",
    "import t\nt.object = {0}\n",
    "import t\nt.put(object={0})\n",
    "exec('object = {0}')\n",
)


def _class(owner: str, name: str, bases: str = "", pad: str = "", kind: str = "def") -> str:
    head = f"{owner}({bases})" if bases else owner
    return f"{pad}class {head}:\n{pad}    {kind} {name}(self):\n{pad}        pass\n"


@given(NAME, NAME, st.sampled_from(("object", "Mixin")), st.booleans(), st.sampled_from(WRITES))
@example("test_a", "test_b", "object", False, WRITES[0])
@example("test_a", "test_b", "Mixin", True, WRITES[0])  # the nested imported base
def test_a_known_external_base_adds_no_earlier_test(first, second, base, nested, write):
    head = "from helpers import Mixin\n" + _class("TestA", first)
    if nested:
        tail, own = "class TestO:\n" + _class("TestB", second, base, "    "), "TestO::TestB"
    else:
        tail, own = _class("TestB", second, base), "TestB"

    got = set(derive(ast.parse(head + tail))[0])

    assert got == {f"TestA::{first}", f"{own}::{second}"}, head + tail
    bind = write if base == "object" else "Mixin = {0}\n"
    rebound = head + bind.format("TestA") + tail
    assert f"{own}::{first}" in derive(ast.parse(rebound))[0], rebound


LEFTOVERS = (  # the deleted test is still bound or named: not provably removed
    "class Helper:\n    def {0}(self):\n        pass\n",
    "if False:\n    class TestGone:\n        def {0}(self):\n            pass\n",
    "TestGone = make('{0}')\n",
    "# {0}\n",
)


@given(
    NAME,
    st.integers(1, 3),
    st.sampled_from(("def", "async def")),
    st.sampled_from(("\n", "\r\n")),
    st.sampled_from(LEFTOVERS),
)
@example("test_x", 1, "def", "\n", LEFTOVERS[0])
def test_a_surviving_namesake_does_not_hold_a_deleted_class(name, survivors, kind, eol, left):
    kept = "".join(_class(f"TestKeep{i}", name, kind=kind) for i in range(survivors))
    gone = f"t.py::TestGone::{name}"
    ids = [f"t.py::TestKeep{i}::{name}" for i in range(survivors)]

    def classify(new: str):
        payload = {
            "base_ids": [gone, *ids],
            "test_ids": ids,
            "edited": ["t.py"],
            "exposed": [],
            "changed_test_files": ["t.py"],
            "sources": {
                "base": {"t.py": _class("TestGone", name, kind=kind) + kept},
                "test": {"t.py": new.replace("\n", eol)},
            },
        }
        return p2p_classify_child.classify_payload(payload)

    assert classify(kept) == {"removed": [gone], "dropped": []}, kept
    still = kept + left.format(name)
    assert classify(still) == {"removed": [], "dropped": [gone]}, still


HEADS = ("cookie = <cookie>", "SESSION=${SESSION}", "--auth $AUTH", "Set auth=<token>")
ORDINARY = ("-v", "--dry-run", "https://example.com/api/v1", "./run.sh", "before", "running.")
RISKY = ("hunter2hunter2", "--verbose=1", "'correcthorse'", "password", "|| echo", "+ extra")


@given(
    st.sampled_from(HEADS),
    st.lists(st.sampled_from(ORDINARY), min_size=1, max_size=4),
    st.sampled_from(RISKY),
)
@example("cookie = <cookie>", ["https://example.com/api/v1"], "hunter2hunter2")
def test_only_ordinary_words_keep_a_placeholder_exempt(head, words, risky):
    plain = f"{head} {' '.join(words)}"

    assert not Scanner().scan(plain), plain
    assert Scanner().scan(f"{plain} {risky}"), f"{plain} {risky}"
