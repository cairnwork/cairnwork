"""#1997: a sandboxed ``mimetypes.init()`` must not die on the system MIME database.

The stdlib opens /etc/apache2/mime.types when it exists and does not catch PermissionError, so
any package that calls ``mimetypes.init()`` at import failed collection under the profile. The
allowance is two literal paths to one public system file; other /etc files stay denied.
"""

import sys
from pathlib import Path

import pytest
from conftest import commit_change

from cairnwork.verifiers import parse_verifier, run_verifiers
from cairnwork.verify_context import VerifyContext
from cairnwork_sandbox import seatbelt

mac_only = pytest.mark.skipif(sys.platform != "darwin", reason="needs macOS sandbox-exec")
BLOCKED_ETC = "/private/etc/services"


def _verify(repo, tmp_path, code):
    head = commit_change(repo, {"tests/test_m.py": code})
    spec = parse_verifier("pytest", ["python3", "-m", "pytest", "tests/test_m.py"])
    runs = run_verifiers(
        VerifyContext(repo, tmp_path / "runs", python=sys.executable), head, (spec,), "r1"
    )
    return runs[0]


def test_only_the_mime_types_literals_are_added():
    profile = seatbelt.build_profile((), (), home=Path("/nonexistent-home"))
    for path in seatbelt.MIME_TYPES_FILES:
        assert f'(literal "{path}")' in profile.text
    assert '(subpath "/private/etc")' not in profile.text
    assert '(subpath "/etc")' not in profile.text


@mac_only
@pytest.mark.sandbox
def test_mimetypes_init_works_in_the_sandbox(repo, tmp_path):
    code = (
        "import subprocess, sys\n"
        "def test_init():\n"
        "    done = subprocess.run([sys.executable, '-I', '-S', '-c',\n"
        "                           'import mimetypes; mimetypes.init()'],\n"
        "                          capture_output=True, text=True)\n"
        "    assert done.returncode == 0, done.stderr\n"
    )
    result = _verify(repo, tmp_path, code)
    assert result.observation.passed, result.log_path.read_text()


@mac_only
@pytest.mark.sandbox
def test_other_etc_files_stay_unreadable(repo, tmp_path):
    code = (
        "import pytest\n"
        "def test_denied():\n"
        "    with pytest.raises(PermissionError):\n"
        f"        open({BLOCKED_ETC!r}, 'rb').read()\n"
    )
    result = _verify(repo, tmp_path, code)
    assert result.observation.passed, result.log_path.read_text()
