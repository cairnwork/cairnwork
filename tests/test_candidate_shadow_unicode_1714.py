"""NFC and NFD names must collide in candidate shadow checks (#1714)."""

from collections import Counter

import pytest
from conftest import commit_change

from cairnwork import candidate_shadow


@pytest.mark.parametrize(
    ("candidate_name", "importer", "should_match"),
    [
        ("cafe\u0301", "import café\n", True),
        ("café", "import cafe\u0301\n", True),
        ("cafe", "import café\n", False),
        ("Ａ", "import A\n", False),
        ("①", "importlib.import_module('1')\n", False),
    ],
)
def test_import_name_comparison_uses_casefold_and_nfc(repo, candidate_name, importer, should_match):
    path = f"sub/{candidate_name}.py"
    commit_change(repo, {path: "VALUE = 1\n"})
    module = candidate_shadow._module_name(path)
    imported = candidate_shadow._parse_imports(importer.encode(), "app.py")

    result = candidate_shadow._is_shadow(
        path,
        {path: "ADD"},
        set(),
        {name.casefold() for name in imported},
        Counter({module: 1}),
        set(),
        {},
        {},
    )

    assert result is should_match
