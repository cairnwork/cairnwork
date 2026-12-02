"""Issue #2006 N3 floor cases: reject forms outside the narrow allowance."""

from __future__ import annotations

import pytest
from test_candidate_narrow_1941_g5 import _cand, verdict


@pytest.mark.parametrize(
    "key",
    [
        "_PYTHON_SYSCONFIGDATA_NAME",
        "_PYTHONOTHER",
        "__PYVENV_LAUNCHER__",
        "PYENV_ROOT",
        "SETUPTOOLS_USE_DISTUTILS",
        "PYTEST_CURRENT_TEST",
        "PYTEST_X",
        "PIPENV_ACTIVE",
        "TMPDIR",
        "TMP",
        "TEMP",
    ],
)
def test_n3_floor_refuses_additional_import_sensitive_keys(key: str) -> None:
    assert verdict(_cand(f'os.putenv("{key}", "x")', "\n")).startswith("REFUSED")


@pytest.mark.parametrize(
    "stmt",
    [
        'pytest.MonkeyPatch().setenv("TZ", "UTC")',
        'with pytest.MonkeyPatch.context() as m:\n    m.setenv("TZ", "UTC")',
        'other.setenv("TZ", "UTC")',
        'other.delenv("TZ")',
        'pytest.MonkeyPatch().delenv("TZ")',
        'os.setenv("TZ", "UTC")',
        'monkeypatch.putenv("TZ", "UTC")',
        'my_os.putenv("TZ", "UTC")',
    ],
)
def test_n3_floor_refuses_other_receivers(stmt: str) -> None:
    assert verdict(_cand(stmt, "\n")).startswith("REFUSED")


@pytest.mark.parametrize(
    "stmt",
    [
        'f = lambda: monkeypatch.setenv("TZ", "UTC")',
        'def f(value=monkeypatch.setenv("TZ", "UTC")): pass',
        '[monkeypatch.setenv("TZ", "UTC") for _ in values]',
        '@decorate(monkeypatch.setenv("TZ", "UTC"))\ndef f(): pass',
        'f(monkeypatch.setenv("TZ", "UTC"))',
        '(monkeypatch.setenv("TZ", "UTC"),)',
    ],
)
def test_n3_floor_refuses_nested_environment_calls(stmt: str) -> None:
    assert verdict(_cand(stmt, "\n")).startswith("REFUSED")


_EXACT_UNSAFE_KEYS = (
    "MPLBACKEND",
    "BASH_ENV",
    "ENV",
    "NODE_OPTIONS",
    "NODE_PATH",
    "PERL5LIB",
    "PERL5OPT",
    "PERLLIB",
    "RUBYOPT",
    "RUBYLIB",
    "JAVA_TOOL_OPTIONS",
    "_JAVA_OPTIONS",
    "JDK_JAVA_OPTIONS",
    "CLASSPATH",
    "GCONV_PATH",
    "MALLOC_CONF",
    "SHELL",
    "EDITOR",
    "PAGER",
    "BROWSER",
    "IFS",
    "PS4",
    "PROMPT_COMMAND",
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
    "REQUESTS_CA_BUNDLE",
    "CURL_CA_BUNDLE",
    "PKG_CONFIG_PATH",
    "CC",
    "CXX",
    "CFLAGS",
    "LDFLAGS",
    "CPPFLAGS",
)


@pytest.mark.parametrize("key", _EXACT_UNSAFE_KEYS)
@pytest.mark.parametrize("method", ["os.putenv", "monkeypatch.setenv"])
def test_n3_floor_refuses_exact_code_loading_keys(key: str, method: str) -> None:
    assert verdict(_cand(f'{method}("{key}", "x")', "\n")).startswith("REFUSED")


_PREFIX_UNSAFE_KEYS = (
    "GIT_CONFIG",
    "LD_AUDIT",
    "NODE_DEBUG",
    "NPM_CONFIG",
    "PERL5DB",
    "RUBYOPT_X",
    "JAVA_HOME",
    "MPLCONFIG",
    "MATPLOTLIBRC",
    "IPYTHONDIR",
    "JUPYTER_PATH",
    "PYGAME_HIDE_SUPPORT_PROMPT",
    "QT_PLUGIN_PATH",
    "GTK_MODULES",
    "GI_TYPELIB_PATH",
    "OPENSSL_CONF",
    "SSL_CERT",
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "ALL_PROXY_EXTRA",
    "NO_PROXY_EXTRA",
)


@pytest.mark.parametrize("key", _PREFIX_UNSAFE_KEYS)
@pytest.mark.parametrize("method", ["os.putenv", "monkeypatch.setenv"])
def test_n3_floor_refuses_code_loading_prefixes(key: str, method: str) -> None:
    assert verdict(_cand(f'{method}("{key}", "x")', "\n")).startswith("REFUSED")


_SUFFIX_UNSAFE_KEYS = (
    "CUSTOM_PATH",
    "CUSTOMPATH",
    "CUSTOM_OPTIONS",
    "CUSTOM_OPTS",
    "CUSTOM_OPT",
    "CUSTOM_LIB",
    "CUSTOMLIB",
    "CUSTOM_LIBS",
    "CUSTOM_PLUGINS",
    "CUSTOM_PLUGIN",
    "CUSTOM_BACKEND",
    "CUSTOM_HOME",
    "CUSTOM_DIR",
    "CUSTOM_DIRS",
    "CUSTOM_PRELOAD",
    "CUSTOM_HOOK",
    "CUSTOM_HOOKS",
    "CUSTOM_CONFIG",
    "CUSTOM_CONF",
    "CUSTOMRC",
    "CUSTOM_STARTUP",
    "CUSTOM_SITE",
)


@pytest.mark.parametrize("key", _SUFFIX_UNSAFE_KEYS)
@pytest.mark.parametrize("method", ["os.putenv", "monkeypatch.setenv"])
def test_n3_floor_refuses_code_loading_suffixes(key: str, method: str) -> None:
    assert verdict(_cand(f'{method}("{key}", "x")', "\n")).startswith("REFUSED")


_SAFE_ENVIRONMENT_KEYS = (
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
)


@pytest.mark.parametrize("key", _SAFE_ENVIRONMENT_KEYS)
@pytest.mark.parametrize(
    ("method", "args"),
    [
        ("os.putenv", ', "x"'),
        ("monkeypatch.setenv", ', "x"'),
        ("monkeypatch.delenv", ", raising=False"),
    ],
)
def test_n3_floor_accepts_allowlisted_environment_keys(key: str, method: str, args: str) -> None:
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
def test_n3_floor_refuses_recently_missed_and_unknown_keys(key: str) -> None:
    assert verdict(_cand(f'os.putenv("{key}", "x")', "\n")).startswith("REFUSED")
