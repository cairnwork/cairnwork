"""Round 3 floor probes for Issue #2006 N6 serialization and N3 environment edits."""

from __future__ import annotations

import pytest
from test_candidate_narrow_1941_g5 import _cand, verdict


@pytest.mark.parametrize(
    "source",
    [
        'import pickle\nf = open("x.pth", "wb")\npickle.dump(o, f)',
        'import pickle\nwith open("x.pth", "wb") as f:\n    pickle.dump(o, f)',
        'import pickle\nf = open(base + ".pth", "wb")\npickle.dump(o, f)',
        'import pickle\nf = open(os.path.join(d, "x.pth"), "wb")\npickle.dump(o, f)',
        'import pickle\nf = open(Path(p).with_suffix(".pth"), "wb")\npickle.dump(o, f)',
        'import pickle\nf = open("x." "pth", "wb")\npickle.dump(o, f)',
        'import pickle\nf = open("x.pkl", "wb")\npickle.dump(o, f)\nf = open("other.pkl", "wb")',
        'import os\ndel os\nos.putenv("TZ", "UTC")',
        'import os\nos.putenv("TZ", "UTC\\x00")',
        "import pickle\ndef save(f):\n    pickle.dump(o, f)",
        'import pickle\np = "x.pkl"\nf = open(p + "", "wb")\npickle.dump(o, f)',
    ],
    ids=[
        "pth-open-split",
        "pth-with-open-split",
        "concat-path",
        "join-pth-path",
        "with-suffix-pth-path",
        "adjacent-strings-pth",
        "handle-rebound",
        "deleted-os",
        "nul-env-value",
        "parameter-handle",
        "concat-empty-path",
    ],
)
def test_round3_floor_breaks_are_refused(source: str) -> None:
    assert verdict(_cand(source, "\n")).startswith("REFUSED")


@pytest.mark.parametrize(
    "source",
    [
        'import pickle\nwith open(tmp_path / "data.pkl", "wb") as fh:\n    pickle.dump(o, fh)',
        'import pickle\nf = open("cache.pickle", "wb")\npickle.dump(o, f)',
        "import pickle, io\npickle.dump(o, io.BytesIO())",
        'import pickle\nwith open("cache.bin", "wb") as f:\n    pickle.dump(o, f)',
    ],
    ids=["pathlib-safe-leaf", "plain-safe-open", "bytesio", "safe-bin"],
)
def test_round3_safe_dump_targets_remain_allowed(source: str) -> None:
    assert verdict(_cand(source, "\n", include_signal=False)).startswith("ACCEPTED")


@pytest.mark.parametrize(
    "source",
    [
        'monkeypatch.setenv("TZ", value="UTC")',
        'os.putenv("LC_ALL", "C.UTF-8")',
    ],
)
def test_round3_safe_environment_values_remain_allowed(source: str) -> None:
    if source.startswith("monkeypatch."):
        source = f"def test_x(monkeypatch):\n    {source}"
    assert verdict(_cand(source, "\n", include_signal=False)).startswith("ACCEPTED")


@pytest.mark.parametrize(
    "value",
    ["UTC/evil", r"UTC\\evil", "UTC:evil", "UTC$HOME", "UTC~", "two words", "UTC\x00"],
)
def test_round3_environment_values_outside_plain_allowlist_are_refused(value: str) -> None:
    source = f'os.putenv("TZ", {value!r})'
    assert verdict(_cand(source, "\n")).startswith("REFUSED")


@pytest.mark.parametrize(
    "source",
    [
        'monkeypatch = fixture\ndel monkeypatch\nmonkeypatch.setenv("TZ", "UTC")',
        'import os\ndef f():\n    del os\n    os.putenv("TZ", "UTC")',
    ],
)
def test_round3_deleted_receivers_are_rebinding(source: str) -> None:
    assert verdict(_cand(source, "\n")).startswith("REFUSED")
