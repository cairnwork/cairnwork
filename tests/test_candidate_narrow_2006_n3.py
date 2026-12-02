"""Issue #2006 N3: allow literal non-import environment edits in candidate statements."""

from __future__ import annotations

import pytest
from test_candidate_narrow_1941_g5 import _cand, verdict


@pytest.mark.parametrize(
    "stmt",
    [
        'monkeypatch.setenv("TZ", "UTC")',
        'monkeypatch.delenv("TZ", raising=False)',
        "monkeypatch.setenv('LANG', 'C')",
        'os.putenv("COLUMNS", "80")',
        'os.unsetenv("NO_COLOR")',
    ],
)
def test_n3_pass_literal_non_import_environment_key(stmt: str) -> None:
    if stmt.startswith("monkeypatch."):
        stmt = f"def test_x(monkeypatch):\n    {stmt}"
    assert verdict(_cand(stmt, "\n", include_signal=False)) == "ACCEPTED"


BLOCKED_KEYS = [
    "PYTHONPATH",
    " PYTHONPATH",
    "PYTHONPATH=x",
    "TZ\\x00PYTHONPATH",
    "",
    "設定",
    "pythonpath",
    "PYTHONHOME",
    "PYTHONSTARTUP",
    "PYTHONUSERBASE",
    "PYTHONSAFEPATH",
    "PYTHONNOUSERSITE",
    "PYTHONPLATLIBDIR",
    "PYTHONEXECUTABLE",
    "VIRTUAL_ENV",
    "PATH",
    "LD_PRELOAD",
    "LD_LIBRARY_PATH",
    "DYLD_INSERT_LIBRARIES",
    "PIP_INDEX_URL",
    "UV_INDEX_URL",
    "CONDA_PREFIX",
    "PYTEST_ADDOPTS",
    "PYTEST_PLUGINS",
    "COV_CORE_SOURCE",
    "COVERAGE_PROCESS_START",
    "LD_AUDIT",
    "SITECUSTOMIZE",
    "HOME",
    "USERPROFILE",
    "APPDATA",
    "XDG_CONFIG_HOME",
]


@pytest.mark.parametrize("key", BLOCKED_KEYS)
def test_n3_block_import_related_literal_key(key: str) -> None:
    assert verdict(_cand(f'os.putenv("{key}", "x")', "\n")).startswith("REFUSED")


def test_n3_pass_non_python_environment_key() -> None:
    assert verdict(_cand('os.putenv("NODE_OPTIONS", "x")', "\n")).startswith("REFUSED")


@pytest.mark.parametrize(
    "key",
    [
        "TZ",
        "LANG",
        "LANGUAGE",
        "COLUMNS",
        "LINES",
        "NO_COLOR",
        "FORCE_COLOR",
        "CLICOLOR",
        "CLICOLOR_FORCE",
        "TERM",
        "CI",
        "USER",
        "LOGNAME",
        "LC_ALL",
        "LC_CTYPE",
        "LC_MESSAGES",
    ],
)
@pytest.mark.parametrize(
    ("method", "args"),
    [
        ("os.putenv", ', "x"'),
        ("monkeypatch.setenv", ', "x"'),
        ("monkeypatch.delenv", ", raising=False"),
    ],
)
def test_n3_pass_allowlisted_environment_keys(key: str, method: str, args: str) -> None:
    stmt = f'{method}("{key}"{args})'
    if method.startswith("monkeypatch."):
        stmt = f"def test_x(monkeypatch):\n    {stmt}"
    assert verdict(_cand(stmt, "\n", include_signal=False)) == "ACCEPTED"


@pytest.mark.parametrize(
    "key",
    [
        "ZDOTDIR",
        "R_PROFILE",
        "LUA_INIT",
        "LESSOPEN",
        "LESSCLOSE",
        "MANPAGER",
        "VISUAL",
        "HOSTALIASES",
        "LOCALDOMAIN",
        "TERMINFO",
        "SSLKEYLOGFILE",
        "FOO",
        "MYAPP_DEBUG",
    ],
)
def test_n3_refuses_unknown_environment_keys(key: str) -> None:
    assert verdict(_cand(f'os.putenv("{key}", "x")', "\n")).startswith("REFUSED")


@pytest.mark.parametrize(
    "stmt",
    [
        "monkeypatch.setenv(k, v)",
        'monkeypatch.setenv(f"PY{x}", d)',
        'monkeypatch.setenv("PYTHON" + "PATH", d)',
        'KEY = "TZ"\nmonkeypatch.setenv(KEY, d)',
        "monkeypatch.setenv(*args)",
        'monkeypatch.setenv(name="PYTHONPATH", value=d)',
        'getattr(monkeypatch, "setenv")("TZ", "x")',
        'monkeypatch.setenv("TZ", "x")\nimport sys\nsys.path.insert(0, "x")',
    ],
)
def test_n3_block_nonliteral_or_other_machinery(stmt: str) -> None:
    assert verdict(_cand(stmt, "\n")).startswith("REFUSED")


PIGGYBACK = [
    '(os.putenv("TZ", "UTC"), putenv("PYTHONPATH", "/tmp"))',
    '(os.putenv("TZ", "UTC"), my_setenv("PYTHONPATH", "/tmp"))',
    'os.putenv("TZ", "putenv")',
    'os.putenv("TZ", "UTC"); environ_setenv("PYTHONPATH", "/tmp")',
    'os.putenv("TZ", "UTC"), f(unsetenv_x=1)',
    'os.putenv("TZ", "UTC"), (lambda putenv_x: 1)',
    'os.putenv("TZ", "UTC"), b"SetEnv"',
    'os.putenv("TZ", "UTC"), os.putenv_hook',
]


@pytest.mark.parametrize("stmt", PIGGYBACK)
def test_n3_block_hot_word_riding_a_legal_call(stmt: str) -> None:
    assert verdict(_cand(stmt, "\n")).startswith("REFUSED")
