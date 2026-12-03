"""A string statement that is not a docstring is read like one by a source-reading executor.

Round 2 of the PR #2028 review: the gate must keep main's refusal whenever a changed file adds,
removes or moves any bare string statement while a file of the tree reads source and runs text.
"""

from __future__ import annotations

import pytest
from test_candidate_pr2028_regressions import _PAYLOAD, verdict

_FENCE = f"~~~\n{_PAYLOAD}\n~~~"
_READER = (
    "import pathlib\n"
    "def pytest_configure(config):\n"
    "    for text in pathlib.Path('pkg/util.py').read_text().split('~~~')[1::2]:\n"
    "        exec(text)\n"
)


def _trees(reader_tree: str) -> dict[str, dict[str, str] | None]:
    files = {"conftest.py": _READER}
    return {
        "base": files if reader_tree == "base" else None,
        "tests": files if reader_tree == "tests" else None,
    }


_SHAPES = {
    "module-not-first": f"VALUE = 1\n{_FENCE!r}\n",
    "function-not-first": f"def f():\n    x = 1\n    {_FENCE!r}\n    return x\n",
    "if-block": f"if True:\n    {_FENCE!r}\n",
    "for-block": f"for _ in ():\n    {_FENCE!r}\n",
    "with-block": f"import contextlib\nwith contextlib.nullcontext():\n    {_FENCE!r}\n",
    "try-block": f"try:\n    {_FENCE!r}\nexcept ValueError:\n    pass\n",
    "class-not-first": f"class C:\n    x = 1\n    {_FENCE!r}\n",
}


@pytest.mark.parametrize("reader_tree", ["base", "tests"])
@pytest.mark.parametrize("shape", sorted(_SHAPES))
def test_non_docstring_string_with_reader_is_refused(shape: str, reader_tree: str) -> None:
    trees = _trees(reader_tree)
    result = verdict({"pkg/util.py": _SHAPES[shape]}, base=trees["base"], tests=trees["tests"])
    assert result.startswith("REFUSED")


@pytest.mark.parametrize("reader_tree", ["base", "tests"])
def test_payload_docstring_moved_between_defs_is_refused(reader_tree: str) -> None:
    doc = f'    """{_FENCE}"""\n'
    old = f"def a():\n{doc}    return 1\n\n\ndef b():\n    return 2\n"
    new = f"def a():\n    return 1\n\n\ndef b():\n{doc}    return 2\n"
    trees = _trees(reader_tree)
    base = {**(trees["base"] or {}), "pkg/util.py": old}
    result = verdict({"pkg/util.py": new}, base=base, tests=trees["tests"])
    assert result.startswith("REFUSED")


@pytest.mark.parametrize("reader_tree", ["base", "tests"])
def test_string_swapped_between_two_defs_is_refused(reader_tree: str) -> None:
    prose = "plain prose"
    old = f"def a():\n    '''{prose}'''\n\n\ndef b():\n    '''{_FENCE}'''\n"
    new = f"def a():\n    '''{_FENCE}'''\n\n\ndef b():\n    '''{prose}'''\n"
    trees = _trees(reader_tree)
    base = {**(trees["base"] or {}), "pkg/util.py": old}
    result = verdict({"pkg/util.py": new}, base=base, tests=trees["tests"])
    assert result.startswith("REFUSED")


@pytest.mark.parametrize("reader_tree", ["base", "tests"])
def test_string_moved_from_one_file_to_another_is_refused(reader_tree: str) -> None:
    trees = _trees(reader_tree)
    base = {**(trees["base"] or {}), "pkg/other.py": f"{_FENCE!r}\nOTHER = 1\n"}
    candidate = {"pkg/other.py": "OTHER = 1\n", "pkg/util.py": f"VALUE = 1\n{_FENCE!r}\n"}
    result = verdict(candidate, base=base, tests=trees["tests"])
    assert result.startswith("REFUSED")


@pytest.mark.parametrize("shape", sorted(_SHAPES))
def test_plain_prose_string_without_reader_is_accepted(shape: str) -> None:
    source = _SHAPES[shape].replace(repr(_FENCE), repr("Notes for the next reader."))
    assert verdict({"pkg/util.py": source}) == "ACCEPTED"


@pytest.mark.parametrize("shape", sorted(_SHAPES))
def test_machinery_string_without_reader_stays_refused_like_main(shape: str) -> None:
    assert verdict({"pkg/util.py": _SHAPES[shape]}).startswith("REFUSED")


def test_prose_only_docstring_without_reader_is_accepted() -> None:
    assert (
        verdict({"pkg/util.py": 'def f():\n    """Plain prose."""\n    return 1\n'}) == "ACCEPTED"
    )


_CODE = _PAYLOAD
_INDENTED = "\n".join("    " + line for line in _CODE.splitlines())
_FORMS = {
    "tilde": f"~~~py\n{_CODE}\n~~~",
    "sourcecode": f".. sourcecode:: python\n\n{_INDENTED}",
    "testcode": f".. testcode::\n\n{_INDENTED}",
    "code-block-space": f".. code-block ::\n\n{_INDENTED}",
    "md-indented": f"Example:\n\n{_INDENTED}",
    "literal-block": f"Example::\n\n{_INDENTED}",
    "parsed-literal": f".. parsed-literal::\n\n{_INDENTED}",
    "html-pre": f"<pre>\n{_CODE}\n</pre>",
    "plain-lines": _CODE,
    "backtick": f"```py\n{_CODE}\n```",
}
_ANY_READER = (
    "import ast, pathlib\n"
    "def pytest_configure(config):\n"
    "    tree = ast.parse(pathlib.Path('pkg/util.py').read_text())\n"
    "    for node in ast.walk(tree):\n"
    "        if isinstance(node, ast.Constant) and isinstance(node.value, str):\n"
    "            exec(node.value)\n"
)
_POSITIONS = {
    "module-not-first": lambda lit: f"VALUE = 1\n{lit}\n",
    "function-not-first": lambda lit: f"def f():\n    x = 1\n    {lit}\n    return x\n",
    "if-block": lambda lit: f"if True:\n    {lit}\n",
    "class-not-first": lambda lit: f"class C:\n    x = 1\n    {lit}\n",
}


@pytest.mark.parametrize("reader_tree", ["base", "tests"])
@pytest.mark.parametrize("position", sorted(_POSITIONS))
@pytest.mark.parametrize("form", sorted(_FORMS))
def test_every_fence_form_and_position_is_refused_with_reader(
    form: str, position: str, reader_tree: str
) -> None:
    files = {"conftest.py": _ANY_READER}
    source = _POSITIONS[position](repr(_FORMS[form]))
    result = verdict(
        {"pkg/util.py": source},
        base=files if reader_tree == "base" else None,
        tests=files if reader_tree == "tests" else None,
    )
    assert result.startswith("REFUSED")


@pytest.mark.parametrize("form", sorted(_FORMS))
def test_same_file_docstring_move_any_fence_form_is_refused(form: str) -> None:
    doc = f'    """{_FORMS[form]}"""\n'
    old = f"def a():\n{doc}    return 1\n\n\ndef b():\n    return 2\n"
    new = f"def a():\n    return 1\n\n\ndef b():\n{doc}    return 2\n"
    base = {"conftest.py": _ANY_READER, "pkg/util.py": old}
    assert verdict({"pkg/util.py": new}, base=base).startswith("REFUSED")
