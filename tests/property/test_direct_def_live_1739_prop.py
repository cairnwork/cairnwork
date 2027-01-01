"""#1739 (Refs #1440) as a property. A deleted direct test def is ``removed`` only when its code
cannot still be live: a def the test commit added or changed, and that import-time code reaches,
keeps it ``dropped``; and a test function held by a class of another module is still reported
by the collect-only fact, under the file the function comes from."""

from __future__ import annotations

import itertools
from types import ModuleType, SimpleNamespace

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
from hypothesis import example, given
from hypothesis import strategies as st

from cairnwork.p2p_classify_child import classify_payload
from cairnwork.report_guard_exposed import EXPOSED_SOURCE

PATH = "tests/test_m.py"
NAMES = st.sampled_from(["new_body", "helper", "_hidden", "work2"])
# how the module body, while it is imported, gets at the function called {0}
USES = st.sampled_from(
    [
        "{0}()",
        "@{0}\ndef marked(): pass",
        "def consume(f={0}): pass",
        "class Helper:\n    value = {0}()",
        "if {0}():\n    pass",
        "globals()['{0}']()",
        "getattr(object, '{0}', None)",
    ]
)


def _classify(base: str, test: str, in_class: bool) -> dict:
    node = f"{PATH}::TestA::test_x" if in_class else f"{PATH}::test_x"
    return classify_payload(
        {
            "base_ids": [node],
            "test_ids": [],
            "edited": [PATH],
            "changed_test_files": [PATH],
            "exposed": [],
            "sources": {"base": {PATH: base}, "test": {PATH: test}},
        }
    )


def _sources(in_class: bool, helpers: str, added: str) -> tuple[str, str]:
    """Base with ``test_x``; the test commit deletes it, keeps ``helpers`` and adds ``added``."""
    old = "class TestA:\n    def test_x(self):\n        assert True\n"
    new = "class TestA:\n    pass\n"
    if not in_class:
        old, new = "def test_x():\n    assert True\n", "def test_keep():\n    pass\n"
    return helpers + old, helpers + new + added


@given(NAMES, USES, st.integers(0, 3), st.booleans(), st.booleans())
@example("new_body", "{0}()", 0, False, True)  # the bug: the new body ran, yet "removed"
@example("new_body", "@{0}\ndef marked(): pass", 0, False, False)
@example("helper", "{0}()", 2, True, True)  # through unchanged helpers, to a changed def
@example("new_body", "globals()['{0}']()", 0, False, True)
def test_a_changed_def_reached_at_import_keeps_the_deletion_dropped(
    name, use, depth, edited, in_class
):
    chain = [f"link{i}" for i in range(depth)] + [name]
    helpers = "".join(f"def {a}():\n    return {b}()\n" for a, b in itertools.pairwise(chain))
    base_helpers = helpers + (f"def {name}():\n    return 1\n" if edited else "")
    base, _ = _sources(in_class, base_helpers, "")
    added = f"def {name}():\n    return 2\n" + use.format(chain[0]) + "\n"
    _, test = _sources(in_class, helpers, added)

    got = _classify(base, test, in_class)

    assert got["removed"] == [] and len(got["dropped"]) == 1, f"{got}\n{test}"


@given(NAMES, st.booleans())
@example("helper", True)
def test_a_def_that_import_does_not_reach_or_change_leaves_the_removal(name, in_class):
    same = f"def {name}():\n    return 1\n"
    unused = (
        _sources(in_class, "", "")[0],
        _sources(in_class, "", f"{same}def test_new():\n    assert {name}()\n")[1],
    )
    unchanged = (
        _sources(in_class, same, "")[0],
        _sources(in_class, same, f"{name}()\n")[1],
    )
    for base, test in (unused, unchanged):
        got = _classify(base, test, in_class)
        assert got["dropped"] == [] and len(got["removed"]) == 1, f"{got}\n{test}"


# ways a class attribute can hold the function ``f``
WRAPS = st.sampled_from(
    [
        "f",
        "staticmethod(f)",
        "classmethod(f)",
        "functools.partial(f)",
        "types.MethodType(f, object())",
        "staticmethod(functools.partial(f))",
    ]
)
_SERIAL = itertools.count()


def _exposed(holder: str) -> tuple[str, list[str]]:
    """The collect-only fact for one module that nothing was collected from."""
    serial = next(_SERIAL)
    module = ModuleType(f"prop1739_mod_{serial}")
    path = f"tests/test_prop1739_{serial}.py"
    source = "import functools\nimport types\ndef f(*args): pass\n" + holder
    exec(compile(source, path, "exec"), module.__dict__)
    plugin: dict = {}
    exec(EXPOSED_SOURCE, plugin)
    plugin["_COLLECTORS"].append(SimpleNamespace(_obj=module, nodeid=path))
    config = SimpleNamespace(option=SimpleNamespace(collectonly=True), getini=lambda _key: ["test"])
    found = plugin["_exposed_uncollected"](SimpleNamespace(config=config, items=[]))
    assert found is not None, holder
    return path, [node for node in found if node.startswith(path + "::")]


@given(WRAPS, st.sampled_from(["test_orphan", "test_x", "testY"]), st.booleans())
@example("f", "test_orphan", False)  # the bug: the foreign class was skipped altogether
@example("functools.partial(f)", "test_x", True)
def test_a_test_callable_of_a_foreign_class_is_reported_by_its_own_file(wrap, name, by_setattr):
    body = f"H = type('H', (), {{'__module__': 'foreign', {name!r}: {wrap}}})\n"
    if by_setattr:
        body = f"H = type('H', (), {{'__module__': 'foreign'}})\nsetattr(H, {name!r}, {wrap})\n"

    path, found = _exposed(body)

    assert found == [f"{path}::H::{name}"], f"{body!r}: {found}"
