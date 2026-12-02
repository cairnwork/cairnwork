"""Issue #2006 N3 round two: refuse shadowed receivers and unsafe values."""

from __future__ import annotations

import pytest
from test_candidate_narrow_1941_g5 import _cand, verdict


@pytest.mark.parametrize(
    "stmt",
    [
        'import pickle\npickle.dump(o, open("tests/evil.pth", "wb"))',
        'import marshal\nmarshal.dump(c, open("colorsys.py", "wb"))',
        'import pickle\npickle.dump(o, "x.pth")',
        'os = helper\nos.putenv("TZ", "UTC")',
        'monkeypatch = helper\nmonkeypatch.setenv("TZ", "UTC")',
        'import shutil as os\nos.putenv("TZ", "UTC")',
        'os.putenv("TZ", open("/etc/passwd").read())',
        'os.putenv("TZ", os.environ["PYTHONPATH"])',
        'os.putenv("TZ", ":/tmp/x")',
        'def test_x(monkeypatch):\n    monkeypatch.setenv("LANG", f"{x}")',
    ],
)
def test_n3_round2_must_block(stmt: str) -> None:
    assert verdict(_cand(stmt, "\n")).startswith("REFUSED")


@pytest.mark.parametrize(
    "stmt",
    [
        'def test_x(monkeypatch):\n    monkeypatch.setenv("TZ", "UTC")',
        'os.putenv("LC_ALL", "C")',
        "import pickle\npickle.dumps(o)",
    ],
)
def test_n3_round2_must_pass(stmt: str) -> None:
    assert verdict(_cand(stmt, "\n", include_signal=False)) == "ACCEPTED"


def test_n3_round2_unknown_pickle_handle_is_refused() -> None:
    assert verdict(_cand("import pickle\npickle.dump(o, fh)", "\n")).startswith("REFUSED")
