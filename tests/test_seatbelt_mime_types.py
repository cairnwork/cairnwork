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
        VerifyContext(repo, tmp_path / "runs", python=sys.executable, base_commit=head),
        head,
        (spec,),
        "r1",
    )
    return runs[0]


def test_only_the_mime_types_literals_are_added():
    profile = seatbelt.build_profile((), (), home=Path("/nonexistent-home"))
    assert seatbelt.MIME_TYPES_FILES == ("/private/etc/apache2/mime.types",)
    assert '(literal "/private/etc/apache2/mime.types")' in profile.text
    assert '"/etc/' not in profile.text
    assert '(subpath "/private/etc' not in profile.text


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
@pytest.mark.parametrize("spelling", ["/etc/apache2/mime.types", "/private/etc/apache2/mime.types"])
def test_mime_types_is_readable_in_both_spellings(repo, tmp_path, spelling):
    code = f"def test_read():\n    assert open({spelling!r}, 'rb').read(1)\n"
    result = _verify(repo, tmp_path, code)
    assert result.observation.passed, result.log_path.read_text()


_LINK = (
    "import os\n"
    "def _link(tmp_path, target):\n"
    "    d = tmp_path / 'm'; d.mkdir()\n"
    "    os.symlink(target, d / 'mime.types')\n"
    "    return str(d / 'mime.types')\n"
)
_DENIED = {
    "httpd.conf": "'/private/etc/apache2/httpd.conf'",
    "magic": "'/private/etc/apache2/magic'",
    "private-services": "'/private/etc/services'",
    "etc-services": "'/etc/services'",
    "listdir-apache2": "None",
    "link-to-services": "_link(tmp_path, '/private/etc/services')",
    "link-to-httpd-conf": "_link(tmp_path, '/private/etc/apache2/httpd.conf')",
}


@mac_only
@pytest.mark.sandbox
@pytest.mark.parametrize("case", sorted(_DENIED))
def test_apache2_siblings_and_planted_symlinks_stay_unreadable(repo, tmp_path, case):
    body = (
        "os.listdir('/private/etc/apache2')"
        if case == "listdir-apache2"
        else f"open({_DENIED[case]}, 'rb').read()"
    )
    code = (
        _LINK + "import pytest\n"
        "def test_denied(tmp_path):\n"
        "    with pytest.raises(PermissionError):\n"
        f"        {body}\n"
    )
    result = _verify(repo, tmp_path, code)
    assert result.observation.passed, result.log_path.read_text()
