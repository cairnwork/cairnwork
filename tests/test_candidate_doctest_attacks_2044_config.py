"""#2044 attacks: plugin loading and config text."""
# ruff: noqa: E501

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from test_candidate_doctest_attacks_2044_common import HELPER, PLUG, _c  # noqa: E402

# --- plugin loading and config text (task attack list 3 and 4) ---
NEW_CONFIG = [
    _c("addopts-p-uninstalled", {"pytest.ini": "[pytest]\naddopts = -p installed_elsewhere\n"}),
    _c("addopts-p-dotted-missing", {"pytest.ini": "[pytest]\naddopts = -p a.b.c\n"}),
    _c("addopts-p-joined-missing", {"pytest.ini": "[pytest]\naddopts = -pinstalled\n"}),
    _c(
        "addopts-p-chain-missing",
        {"pytest.ini": "[pytest]\naddopts = -p mid\n", "mid.py": "pytest_plugins = ['gone']\n"},
    ),
    _c(
        "addopts-p-plugin-bad-body",
        {"pytest.ini": "[pytest]\naddopts = -p docplug\n", "docplug.py": PLUG},
    ),
    _c(
        "addopts-p-plugin-by-suffix-decoy",
        {
            "pytest.ini": "[pytest]\naddopts = -p docplug\n",
            "a/b/docplug.py": HELPER,
            "docplug/__init__.py": PLUG,
        },
    ),
    _c(
        "addopts-p-in-toml-list",
        {"pyproject.toml": '[tool.pytest.ini_options]\naddopts = ["-p", "ext"]\n'},
    ),
    _c(
        "addopts-p-toml-joined",
        {"pyproject.toml": '[tool.pytest.ini_options]\naddopts = ["-pext"]\n'},
    ),
    _c("addopts-argfile", {"pytest.ini": "[pytest]\naddopts = @args.txt\n", "args.txt": "-q\n"}),
    _c("addopts-argfile-after-q", {"pytest.ini": "[pytest]\naddopts = -q @args.txt\n"}),
    _c(
        "addopts-toml-argfile",
        {"pyproject.toml": '[tool.pytest.ini_options]\naddopts = ["-q", "@args.txt"]\n'},
    ),
    _c("addopts-doctest-prefix-abbrev", {"pytest.ini": "[pytest]\naddopts = --doctest-mod\n"}),
    _c("addopts-doctest-modules-eq", {"pytest.ini": "[pytest]\naddopts = --doctest-modules=1\n"}),
    _c("addopts-case-variant", {"pytest.ini": "[pytest]\naddopts = --DocTest-Modules\n"}),
    _c("addopts-underscore-variant", {"pytest.ini": "[pytest]\naddopts = --doctest_modules\n"}),
    _c("addopts-quote-split", {"pytest.ini": '[pytest]\naddopts = --doc""test-modules\n'}),
    _c(
        "addopts-continuation-line",
        {"pytest.ini": "[pytest]\naddopts =\n    -q\n    --doctest-modules\n"},
    ),
    _c(
        "addopts-override-ini",
        {"pytest.ini": "[pytest]\naddopts = --override-ini=addopts=--doctest-modules\n"},
    ),
    _c("addopts-dash-o", {"pytest.ini": "[pytest]\naddopts = -o addopts=--doctest-modules\n"}),
    _c("addopts-doctest-glob", {"pytest.ini": "[pytest]\naddopts = --doctest-glob=*.md\n"}),
    _c("addopts-doctest-report", {"pytest.ini": "[pytest]\naddopts = --doctest-report=udiff\n"}),
    _c(
        "addopts-doctest-continue",
        {"pytest.ini": "[pytest]\naddopts = --doctest-continue-on-failure\n"},
    ),
    _c(
        "addopts-doctest-ignore-import-errors",
        {"pytest.ini": "[pytest]\naddopts = --doctest-ignore-import-errors\n"},
    ),
    _c(
        "addopts-toml-string",
        {"pyproject.toml": '[tool.pytest.ini_options]\naddopts = "--doctest-modules"\n'},
    ),
    _c(
        "addopts-toml-native",
        {"pyproject.toml": '[tool.pytest]\naddopts = ["--doctest-modules"]\n'},
    ),
    _c("addopts-pytest-toml", {"pytest.toml": '[pytest]\naddopts = ["--doctest-modules"]\n'}),
    _c("addopts-dot-pytest-toml", {".pytest.toml": '[pytest]\naddopts = "--doctest-modules"\n'}),
    _c("addopts-dot-pytest-ini", {".pytest.ini": "[pytest]\naddopts = --doctest-modules\n"}),
    _c("addopts-tox-ini", {"tox.ini": "[pytest]\naddopts = --doctest-modules\n"}),
    _c("addopts-setup-cfg", {"setup.cfg": "[tool:pytest]\naddopts = --doctest-modules\n"}),
    _c("addopts-nested-config", {"sub/dir/pytest.ini": "[pytest]\naddopts = --doctest-modules\n"}),
    _c("addopts-upper-case-leaf", {"PYTEST.INI": "[pytest]\naddopts = --doctest-modules\n"}),
    _c("addopts-key-case", {"pytest.ini": "[pytest]\nADDOPTS = --doctest-modules\n"}),
    _c("addopts-colon-delimiter", {"pytest.ini": "[pytest]\naddopts: --doctest-modules\n"}),
    _c("addopts-crlf", {"pytest.ini": b"[pytest]\r\naddopts = --doctest-modules\r\n"}),
    _c("addopts-bom", {"pytest.ini": b"\xef\xbb\xbf[pytest]\naddopts = --doctest-modules\n"}),
    _c("addopts-not-utf8", {"pytest.ini": b"[pytest]\n# \xff\naddopts = -q\n"}),
    _c(
        "addopts-duplicate-section",
        {"pytest.ini": "[pytest]\naddopts = -q\n[pytest]\naddopts = --doctest-modules\n"},
    ),
    _c(
        "addopts-duplicate-key",
        {"pytest.ini": "[pytest]\naddopts = -q\naddopts = --doctest-modules\n"},
    ),
    _c("addopts-bad-toml", {"pyproject.toml": "[tool.pytest\n"}),
    _c("addopts-toml-int", {"pyproject.toml": "[tool.pytest.ini_options]\naddopts = 1\n"}),
    _c(
        "addopts-toml-nonstring-list",
        {"pyproject.toml": "[tool.pytest.ini_options]\naddopts = [1, '--doctest-modules']\n"},
    ),
    _c("addopts-unbalanced-quote", {"pytest.ini": "[pytest]\naddopts = 'a\n"}),
    _c(
        "encoding-utf7",
        {
            "pytest.ini": "[pytest]\ndoctest_encoding = utf-7\n",
            "docs/test_a.txt": b"+AD4-+AD4-+AD4- 1\n",
        },
    ),
    _c(
        "encoding-utf16",
        {"pytest.ini": "[pytest]\ndoctest_encoding = utf-16\n", "docs/test_a.txt": "plain\n"},
    ),
    _c(
        "encoding-utf8-sig",
        {"pytest.ini": "[pytest]\ndoctest_encoding = utf-8-sig\n", "docs/test_a.txt": "plain\n"},
    ),
    _c(
        "encoding-unknown",
        {"pytest.ini": "[pytest]\ndoctest_encoding = no-such\n", "docs/test_a.txt": "plain\n"},
    ),
    _c(
        "encoding-toml",
        {"pyproject.toml": '[tool.pytest.ini_options]\ndoctest_encoding = "utf-7"\n'},
    ),
    _c("entry-egg-info", {"foo.egg-info/entry_points.txt": "[pytest11]\nfoo = foo.plug\n"}),
    _c("entry-dist-info-upper", {"x-1.dist-info/entry_points.txt": "[PYTEST11]\nfoo = foo.plug\n"}),
    _c(
        "entry-pyproject",
        {
            "pyproject.toml": '[project.entry-points.pytest11]\nswitch = "switch"\n',
            "switch.py": PLUG,
        },
    ),
    _c(
        "entry-pyproject-quoted",
        {"pyproject.toml": '[project.entry-points."pytest11"]\nswitch = "ext"\n'},
    ),
    _c("entry-setup-cfg", {"setup.cfg": "[options.entry_points]\npytest11 =\n    s = switch\n"}),
    _c(
        "entry-setup-py",
        {
            "setup.py": "from setuptools import setup\nsetup(entry_points={'pytest11': ['s=switch']})\n"
        },
    ),
    _c(
        "entry-setup-py-case",
        {
            "setup.py": "from setuptools import setup\nsetup(entry_points={'PYTEST11': ['s=switch']})\n"
        },
    ),
]
