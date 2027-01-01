"""F02 property: writer aliases combined with an import-path edit are refused.

Sources: ab4f193ed4 (#1310 writer aliases / print(file=...) openers) via the public
``cairnwork.candidate_alias.runtime_shadow_added``. The module is absent in older parents
(3bf03eb3da introduced it): that is skipped only under PROP_PARENT_MODE=1.
"""

from __future__ import annotations

import importlib
import os

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

PROP_SETTINGS = settings(max_examples=int(os.environ.get("PROP_MAX_EXAMPLES", "25")), deadline=None)


def _need():
    try:
        return importlib.import_module("cairnwork.candidate_alias").runtime_shadow_added
    except (ImportError, AttributeError):
        if os.environ.get("PROP_PARENT_MODE") == "1":
            pytest.skip("runtime_shadow_added not in this parent")
        raise


_NAME = st.sampled_from(["w", "wr", "op", "f1"])
_DIR = st.sampled_from(["deep", "pkg/sub"])
_WRITERS = [
    "import shutil\n{n} = shutil.copy\n{n}('src.py','{d}/foo.py')",
    "import shutil\n({n} := shutil.copy)\n{n}('src.py','{d}/foo.py')",
    "import shutil\n({n},) = (shutil.copy,)\n{n}('src.py','{d}/foo.py')",
    "import shutil\n{n}: object = shutil.copy\n{n}('src.py','{d}/foo.py')",
    "import gzip\ngzip.open = helper\ngzip.open('{d}/foo.py')",
    "import gzip as {n}\n{n}.open = helper\n{n}.open('{d}/foo.py')",
]
_READERS = [
    "import gzip\nx = gzip.open('f')\n",
    "import io\nbuf = io.BytesIO()\n{n} = buf.write\n{n}(b'x')\n",
    "c.open = handler\nc.open('f')\n",
]


def _wrap(body: str, d: str) -> bytes:
    return f"import sys\n{body}\nsys.path.insert(0, '{d.split('/')[0]}')\n".encode()


@PROP_SETTINGS
@given(st.sampled_from(_WRITERS), _NAME, _DIR)
def test_a_writer_alias_plus_a_path_edit_is_a_runtime_shadow(shape, n, d):
    fn = _need()
    assert fn(None, _wrap(shape.format(n=n, d=d), d)) is True


@PROP_SETTINGS
@given(st.sampled_from(_READERS), _NAME, _DIR)
def test_read_only_openers_with_a_path_edit_are_not_a_shadow(shape, n, d):
    fn = _need()
    assert fn(None, _wrap(shape.format(n=n), d)) is False
