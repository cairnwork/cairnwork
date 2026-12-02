"""Round 9 floor probes for the whole-file pickle-dump exemption."""

from __future__ import annotations

import pytest
from test_candidate_narrow_1941_g5 import _cand, verdict

_ATTACKS = [
    'io.open("z", "w")',
    'pty.spawn(["sh"])',
    "import ctypes\nctypes.CDLL(None)",
    'import pydoc\npydoc.locate("os.system")',
    'import webbrowser\nwebbrowser.open("file:///tmp")',
    'import glob\nglob.glob("*")',
    'import codecs\ncodecs.open("x", "w")',
    "pickle.dumps(o)",
    'import pty\npty.spawn(["sh"])',
    "import multiprocessing\nmultiprocessing.Process(target=print).start()",
    'eval("1")',
    'getattr(os, "system")',
    "__builtins__",
]


@pytest.mark.parametrize("probe", _ATTACKS)
def test_round9_pickle_dump_file_rejects_floor_probes(probe: str) -> None:
    source = (
        'import os\nimport stat\nimport pickle; f=open("x.pkl","wb"); pickle.dump(o,f)\n' + probe
    )
    assert verdict(_cand(source, "\n")).startswith("REFUSED")


@pytest.mark.parametrize(
    "source",
    [
        'import pickle, os\nf = open(os.path.join(tmp, "x.pkl"), "wb")\npickle.dump(o, f)',
        'import pickle\nfrom pathlib import Path\nf = open("x.pkl", "wb")\npickle.dump(o, f)',
        "import pickle, io\npickle.dump(o, io.BytesIO())",
        'import pickle, os\nf = open("x.pkl", "wb")\npickle.dump(o, f)\nos.putenv("TZ", "UTC")',
    ],
    ids=["os-path-join", "path-import", "io-bytes-buffer", "safe-os-putenv"],
)
def test_round9_honest_pickle_dump_shapes_remain_accepted(source: str) -> None:
    assert verdict(_cand(source, "\n", include_signal=False)).startswith("ACCEPTED")
