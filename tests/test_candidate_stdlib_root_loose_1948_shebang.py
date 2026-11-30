"""#1977 Codex round: a first-line ``#!`` is not a comment, it is read by the kernel and ``env``.

``#!/usr/bin/env -S PYTHONPATH=pkg python3`` in an untouched ``tools/run.py`` sets the import
path of every direct run, so an added ``pkg/csv.py`` shadows the standard library. Main refuses
that file; comment stripping must not turn it into a pass. Only a ``#`` that is no shebang
(line 2 and later, or a first line that is not ``#!``) is comment text."""

import pytest

from cairnwork.candidate_path_write import writes_import_path
from cairnwork.sys_path_scan import scan_sys_path_blob
from tests.test_candidate_stdlib_root_1829 import _gate
from tests.test_candidate_stdlib_root_loose_1948 import _case

ENV_S = "#!/usr/bin/env -S PYTHONPATH=pkg python3"
SHEBANG_BLOCKED = [
    pytest.param(ENV_S + "\n", id="env-s-alone"),
    pytest.param(ENV_S + "\nX = 1\n", id="env-s-with-body"),
    pytest.param("#! /usr/bin/env -S PYTHONPATH=pkg python3\nX = 1\n", id="space-after-bang"),
    pytest.param(ENV_S + "  # trailing\nX = 1\n", id="env-s-trailing-comment"),
    pytest.param("#!PYTHONPATH=pkg\nX = 1\n", id="bare-bang"),
    pytest.param(ENV_S + "\r\nX = 1\r\n", id="crlf"),
    pytest.param(ENV_S + "\n# uses subprocess\nX = 1\n", id="env-s-then-comment"),
]
# the ``#`` is no shebang here: still comment text, released like every other comment
LATER_LINE_COMMENT = [
    pytest.param("X = 1\n" + ENV_S + "\n", id="line-2"),
    pytest.param("\n" + ENV_S + "\n", id="line-2-after-blank"),
    pytest.param("#!/usr/bin/env python3\n# PYTHONPATH=pkg\nX = 1\n", id="line-2-after-shebang"),
    pytest.param("X = 1  " + ENV_S + "\n", id="line-1-after-code"),
    pytest.param("    " + ENV_S + "\n", id="line-1-indented"),
]


@pytest.mark.parametrize("source", SHEBANG_BLOCKED)
def test_first_line_shebang_is_judged_as_on_main(source):
    assert scan_sys_path_blob(source.encode()) is not False  # main refuses it
    assert writes_import_path(source.encode())


@pytest.mark.parametrize("kind", ["ADD", "MODIFY"])
@pytest.mark.parametrize("source", SHEBANG_BLOCKED)
def test_untouched_shebang_signal_refuses_stdlib_named_file(tmp_path, kind, source):
    base, cand = _case(kind, "csv", {"tools/run.py": source})
    assert "CANDIDATE_SYS_PATH_MUTATION" in _gate(tmp_path, base, cand)


@pytest.mark.parametrize("source", LATER_LINE_COMMENT)
def test_later_line_hash_is_still_a_comment(source):
    assert not writes_import_path(source.encode())


@pytest.mark.parametrize("kind", ["ADD", "MODIFY"])
@pytest.mark.parametrize("source", LATER_LINE_COMMENT)
def test_later_line_hash_is_released_by_the_gate(tmp_path, kind, source):
    base, cand = _case(kind, "csv", {"tools/run.py": source})
    assert _gate(tmp_path, base, cand) == ""
