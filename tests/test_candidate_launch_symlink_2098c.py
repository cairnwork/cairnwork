"""#2095 residual: a ``.py`` symlink whose target is not another scanned ``.py`` file is unread
source; the scan flags it (fail closed)."""

import pytest

from cairnwork.candidate_stdlib_imports import _link_to_source


@pytest.mark.parametrize(
    "path, target, ok",
    (
        ("tests/x.py", b"../src/y.py", True),
        ("tests/x.py", b"y.py", True),
        ("tests/x.py", b"data.txt", False),
        ("tests/x.py", b"/etc/passwd", False),
        ("tests/x.py", b"../../outside.py", False),
        ("tests/x.py", b"\xff\xfe", False),
    ),
)
def test_link_target_must_be_a_scanned_source(path, target, ok):
    sources = {"src/y.py": ("o", False, False), "tests/y.py": ("o", False, False)}
    assert _link_to_source(path, target, sources) is ok
