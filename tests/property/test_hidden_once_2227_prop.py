"""#2227 as two properties. Deleted classes that had a test of one name in one file share one
look for a hidden copy of it, and each gets that look's answer, never the answer for another
file or name. A file that names a frame's ``f_locals``, like its ``f_globals``, can write its
namespace, so ``object`` as a base there is not taken to be the builtin."""

from __future__ import annotations

import ast

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
import pytest
from hypothesis import example, given
from hypothesis import strategies as st

from cairnwork import p2p_classify_child
from cairnwork.deferred_nodes import test_functions as derive

FILES = ("t.py", "u.py")
NAMES = ("test_x", "test_y")
PAIR = st.tuples(st.sampled_from(FILES), st.sampled_from(NAMES))  # (file, test name)
_BASES = "class TestA:\n    def test_a(self):\n        pass\nclass TestB(object):\n    pass\n"
USES = (
    "{}\n",
    "f.{}\n",
    "f.{}['x'] = TestA\n",
    "getattr(f, '{}')\n",
    "from h import {} as g\n",
    "import {}.x as g\n",
)


def _class(owner: str, names) -> str:
    return f"class {owner}:\n" + "".join(f"    def {n}(self):\n        pass\n" for n in names)


def _payload(deleted):
    """One class per entry of ``deleted`` goes; ``TestKeep`` keeps every name in each file."""
    base, new, gone, kept = {}, {}, {}, []
    for path in sorted({path for path, _ in deleted}):
        new[path] = base[path] = _class("TestKeep", NAMES)
        kept += [f"{path}::TestKeep::{name}" for name in NAMES]
    for i, (path, name) in enumerate(deleted):
        base[path] += _class(f"TestGone{i}", [name])
        gone[f"{path}::TestGone{i}::{name}"] = (path, name)
    payload = {
        "base_ids": [*gone, *kept],
        "test_ids": kept,
        "edited": list(base),
        "exposed": [],
        "changed_test_files": list(base),
        "sources": {"base": base, "test": new},
    }
    return payload, gone


@given(st.lists(PAIR, min_size=1, max_size=6), st.sets(PAIR))
@example([("t.py", "test_x")] * 3, set())  # one look, three removals
@example([("t.py", "test_x")] * 2, {("t.py", "test_x")})  # the shared answer drops both
@example([("t.py", "test_x"), ("u.py", "test_x")] * 2, {("u.py", "test_x")})  # per file
@example([("t.py", "test_x"), ("t.py", "test_y")] * 2, {("t.py", "test_y")})  # per name
def test_one_look_per_file_and_name_answers_every_deleted_class(deleted, found):
    payload, gone = _payload(deleted)
    asked = []

    def hidden(tree, base, name, path, test_ids, base_ids):
        asked.append((path, name))
        return (path, name) in found  # a chosen answer, to see which ids receive it

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(p2p_classify_child, "_hidden", hidden)
        got = p2p_classify_child.classify_payload(payload)

    assert sorted(asked) == sorted(set(deleted)), f"looked {asked} for {sorted(set(deleted))}"
    assert got["dropped"] == sorted(n for n, pair in gone.items() if pair in found)
    assert got["removed"] == sorted(n for n, pair in gone.items() if pair not in found)


@given(st.sampled_from(("f_globals", "f_locals")), st.sampled_from(USES))
@example("f_locals", "f.{}['x'] = TestA\n")
@example("f_globals", "f.{}['x'] = TestA\n")
def test_naming_a_frame_namespace_keeps_object_unknown(attr, use):
    ids = set(derive(ast.parse(use.format(attr) + _BASES))[0])

    assert "TestB::test_a" in ids, f"{use.format(attr)!r}: object was taken to be the builtin"
