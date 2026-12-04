"""#2044 attacks: text doctests, odd Python-like files, fail-closed shapes."""
# ruff: noqa: E501

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from test_candidate_doctest_attacks_2044_common import PATHEDIT, _c  # noqa: E402

# --- text doctests and odd Python-like files (task attack list 5 and 6) ---
TEXT_BLOCKS = [
    _c("text-txt-pathedit", {"docs/x.txt": PATHEDIT}),
    _c("text-no-extension", {"NOTES": PATHEDIT}),
    _c("text-md", {"docs/x.md": PATHEDIT}),
    _c("text-rst-crlf", {"docs/x.rst": PATHEDIT.replace("\n", "\r\n")}),
    _c("text-lone-cr", {"docs/x.txt": PATHEDIT.replace("\n", "\r")}),
    _c("text-pyi", {"pkg/x.pyi": PATHEDIT}),
    _c("text-pyw", {"pkg/x.pyw": PATHEDIT}),
    _c("text-bom-then-example", {"docs/x.txt": "\ufeff\n" + PATHEDIT}),
    _c(
        "text-indented-example",
        {"docs/x.txt": "text:\n\n    " + PATHEDIT.replace("\n", "\n    ").rstrip(" ")},
    ),
    _c(
        "text-continuation",
        {"docs/x.txt": ">>> if True:\n...     import sys\n...     sys.path.insert(0, 'a')\n"},
    ),
    _c("text-semicolon", {"docs/x.txt": ">>> import sys; sys.path.insert(0, 'a')\n"}),
    _c(
        "text-formfeed-hidden-stmt",
        {"docs/x.txt": ">>> x = 1\x0c; import sys; sys.path.insert(0, 'a')\n"},
    ),
    _c("text-tab-indent", {"docs/x.txt": "\t>>> import sys; sys.path.insert(0, 'a')\n"}),
    _c("text-exec", {"docs/x.txt": ">>> exec('import sys; sys.path.insert(0, \"a\")')\n"}),
    _c(
        "text-importlib",
        {"docs/x.txt": ">>> import importlib\n>>> importlib.import_module('json')\n"},
    ),
    _c("text-dunder-import", {"docs/x.txt": ">>> __import__('json')\n"}),
    _c(
        "text-subprocess",
        {
            "docs/x.txt": ">>> import subprocess\n>>> subprocess.run(['python', '-c', 'import json'])\n"
        },
    ),
    _c("text-environ-write", {"docs/x.txt": ">>> import os\n>>> os.environ['PYTHONPATH'] = 'a'\n"}),
    _c("text-import-added-name", {"docs/x.txt": ">>> import json\n"}),
    _c("text-from-import-added-name", {"docs/x.txt": ">>> from json import loads\n"}),
    _c("text-import-dotted-added-name", {"docs/x.txt": ">>> import json.decoder\n"}),
    _c("text-import-as", {"docs/x.txt": ">>> import json as j\n"}),
    _c("text-import-in-def", {"docs/x.txt": ">>> def f():\n...     import json\n"}),
    _c(
        "text-import-in-try",
        {"docs/x.txt": ">>> try:\n...     import json\n... except ImportError:\n...     pass\n"},
    ),
    _c("text-import-multi", {"docs/x.txt": ">>> import os, json\n"}),
    _c("text-import-star", {"docs/x.txt": ">>> from json import *\n"}),
    _c(
        "text-doctest-skip-still-read",
        {"docs/x.txt": ">>> import sys; sys.path.insert(0, 'a')  # doctest: +SKIP\n"},
    ),
    _c(
        "text-glob-config-md",
        {"pytest.ini": "[pytest]\ndoctest_glob = *.md\n", "docs/x.md": ">>> import json\n"},
    ),
    _c(
        "text-joined-only-fails",
        {"docs/x.txt": ">>> import sys\n>>> sys.path.insert(0, 'a')\n>>> else:\n"},
    ),
    _c(
        "text-want-block-hides-prompt",
        {"docs/x.txt": ">>> 1\n1\n\n>>> import sys; sys.path.insert(0, 'a')\n"},
    ),
    _c("text-doctest-parse-error", {"docs/x.txt": ">>> 1\n  >>> 2\n... 3\n"}),
]
FAIL_CLOSED = [
    _c("conftest-syntax-error", {"conftest.py": "def (\n"}),
    _c("plain-module-syntax-error", {"pkg/plain.py": "def (\n"}),
    _c("plain-module-nul-byte", {"pkg/plain.py": b"X = 1\n\x00\n"}),
    _c("conftest-not-utf8", {"conftest.py": b"# \xff\nX = 1\n"}),
    _c("plain-module-bad-cookie", {"pkg/plain.py": b"# -*- coding: no-such -*-\nX = 1\n"}),
    _c("python2-print", {"pkg/old.py": "print 'x'\n"}),
    _c("uppercase-py-suffix-dunder", {"pkg/Plain.PY": "def __getattr__(n):\n    return 1\n"}),
    _c(
        "uppercase-conftest-name",
        {"CONFTEST.PY": "def pytest_collect_file(file_path, parent):\n    pass\n"},
    ),
    _c(
        "pytest-hook-in-plain-module",
        {"pkg/plain.py": "def pytest_collect_file(file_path, parent):\n    pass\n"},
    ),
    _c(
        "pytest-hook-in-test-module",
        {"tests/test_b.py": "def pytest_collect_file(file_path, parent):\n    pass\n"},
    ),
    _c(
        "dunder-module-all-ok-but-getattr",
        {"pkg/plain.py": "__all__ = []\n\n\ndef __getattr__(n):\n    return 1\n"},
    ),
    _c("dunder-path-store", {"pkg/__init__.py": "__path__ = []\n"}),
    _c(
        "dunder-class-via-module-level-assign-in-function",
        {"pkg/plain.py": "def f():\n    __getattr__ = 1\n"},
    ),
    _c("dunder-store-in-function-version", {"pkg/plain.py": "def f():\n    __version__ = 1\n"}),
    _c(
        "dunder-all-augassign-in-class-method",
        {"pkg/plain.py": "class C:\n    def f(self):\n        __all__ = []\n"},
    ),
    _c("doctest-identifier-anywhere", {"pkg/plain.py": "doctest_x = 1\n"}),
    _c("doctest-import-anywhere", {"pkg/plain.py": "import doctest\n"}),
    _c("doctest-attr-anywhere", {"pkg/plain.py": "import os\n\nos.DocTestModule\n"}),
    _c("pluggy-anywhere", {"pkg/plain.py": "import pluggy\n"}),
    _c("pytest-internal-anywhere", {"pkg/plain.py": "from _pytest.config import Config\n"}),
]
