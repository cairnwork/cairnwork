"""Accepted runtime-source refusal trade-offs, exercised at the recorder/judge seam."""

from pathlib import Path

from test_runtime_source import run_case


def test_known_tradeoff_honest_helper_only_reached_through_stdlib_name_is_refused(
    tmp_path: Path,
) -> None:
    """Known trade-off: a true fmt fix reached only through colorsys is over-blocked."""
    base = {
        "conftest.py": "",
        "pytest.ini": "[pytest]\npythonpath = lib\n",
        "lib/colorsys.py": "from fmt import render\n",
        "lib/fmt.py": "def render():\n    return 1\n",
    }
    hidden = {
        "tests/test_regression.py": (
            "from colorsys import render\n\ndef test_r():\n    assert render() == 2\n"
        )
    }
    found = run_case(tmp_path, (base, {"lib/fmt.py": "def render():\n    return 2\n"}, hidden))
    assert found.refuse == ("lib/fmt.py",)
