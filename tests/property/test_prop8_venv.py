"""A venv rebuild that fails leaves the working venv as it was (6577bff0).

The real setup scripts run with a stand-in ``uv`` in a throwaway root: no network, no real
interpreter, no verifier account."""

import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
pytestmark = pytest.mark.skipif(shutil.which("zsh") is None, reason="the setup scripts are zsh")

UV = """#!/bin/sh
case "$1 $2" in
"python install") bin="$5/cpython-3.13.0-x/bin"; mkdir -p "$bin"
    printf '#!/bin/sh\\n' > "$bin/python3.13"; chmod 750 "$bin/python3.13" ;;
"python find") exit 1 ;;
"venv "*) for last; do :; done
    [ "$2" != "--clear" ] || rm -rf "$last"
    mkdir -p "$last/bin"; printf '#!/bin/sh\\nexit %s\\n' "${IMPORT_RC:-0}" > "$last/bin/python"
    chmod 750 "$last/bin/python" ;;
"pip install") : > "$REACHED"; exit "${PIP_RC:-0}" ;;
esac
exit 0
"""


@pytest.mark.parametrize("script", ["setup_verifier_python.sh", "setup_target_venv.sh"])
@settings(max_examples=3, deadline=None)
@given(
    code=st.integers(1, 100),
    kept=st.from_regex(r"[a-z]{4,10}", fullmatch=True),
)
def test_a_failed_install_keeps_the_working_venv(script, code, kept):
    # the script must honour the throwaway root, or it would write to the real shared one
    assert "CAIRNWORK_VERIFIER_ROOT" in (SCRIPTS / script).read_text()
    with tempfile.TemporaryDirectory() as temp:
        top = Path(temp).resolve()
        root, shim, clone = top / "root", top / "shim", top / "clone"
        target = script == "setup_target_venv.sh"
        venv = root / "venvs" / "t" if target else root / "venv"
        for path in (venv, shim, clone):
            path.mkdir(parents=True)
        (venv / kept).write_text("old venv\n")
        (clone / "pyproject.toml").write_text('requires-python = ">=3.13"\n')
        (clone / "uv.lock").write_text("")  # the target script asks for one
        (shim / "uv").write_text(UV)
        (shim / "uv").chmod(0o755)
        env = {
            **os.environ,
            "PATH": f"{shim}{os.pathsep}{os.environ['PATH']}",
            "CAIRNWORK_VERIFIER_ROOT": str(root),
            "TMPDIR": temp,
            "PIP_RC": str(code),
            "REACHED": str(top / "reached"),
        }
        args = [str(clone), "t"] if target else []
        done = subprocess.run(
            ["zsh", "-f", str(SCRIPTS / script), *args],
            env=env, capture_output=True, text=True, timeout=60, check=False,
        )  # fmt: skip
        assert (top / "reached").is_file(), done.stderr  # the failure is the install's own
        assert done.returncode != 0, done.stderr
        assert (venv / kept).is_file(), "the working venv was lost by a rebuild that failed"
