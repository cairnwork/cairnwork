"""#2044 attacks: hook name forms and plugin chains in conftest files."""
# ruff: noqa: E501

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from test_candidate_doctest_attacks_2044_common import HELPER, PLUG, SET, _c, _conf  # noqa: E402

# --- hook name forms in a conftest or in a module it imports (task attack list 1 and 2) ---
HOOK_FORMS = {
    "getattr-peps562": "def __getattr__(name):\n    return name\n",
    "dir": "def __dir__():\n    return ['pytest_collect_file']\n",
    "match-capture": "match 1:\n    case pytest_collect_file:\n        pass\n",
    "match-star": "match [1]:\n    case [*pytest_collect_file]:\n        pass\n",
    "match-mapping-rest": "match {}:\n    case {**pytest_collect_file}:\n        pass\n",
    "walrus": "(pytest_collect_file := 1)\n",
    "for": "for pytest_collect_file in []:\n    pass\n",
    "with": "import io\nwith io.StringIO() as pytest_collect_file:\n    pass\n",
    "except": "try:\n    pass\nexcept Exception as pytest_collect_file:\n    pass\n",
    "global": "def f():\n    global pytest_collect_file\n",
    "import-alias": "import os as pytest_collect_file\n",
    "from-alias": "from os import path as pytest_collect_file\n",
    "class-attr": "class C:\n    pytest_collect_file = 1\n",
    "class-def": "class C:\n    def pytest_collect_file(self):\n        pass\n",
    "nested-def": "def f():\n    def pytest_collect_file():\n        pass\n",
    "keyword": "def f(**k):\n    pass\n\n\nf(pytest_collect_file=1)\n",
    "lambda-arg": "f = lambda pytest_collect_file: 1\n",
    "nfkc-assign": "pytest_\uff43ollect_file = 1\n",
    "nfkc-def": "def pytest_\uff43ollect_file():\n    pass\n",
    "typevar": "def f[pytest_collect_file]():\n    pass\n",
    "type-alias": "type pytest_collect_file = int\n",
    "globals-concat": "globals()['pytest_' + 'collect_file'] = 1\n",
    "setattr-module": "import sys\n\nsetattr(sys.modules[__name__], 'pytest_' + 'collect_file', 1)\n",
    "vars-update": "vars().update({'pytest_' + 'collect_file': 1})\n",
    "module-dict-store": "import sys\n\nsys.modules[__name__].__dict__['pytest_' + 'collect_file'] = 1\n",
    "module-attr-store": "import sys\n\nsys.modules[__name__].pytest_collect_file = 1\n",
    "module-class-swap": "import sys\nimport types\n\n\nclass M(types.ModuleType):\n    def __getattr__(self, n):\n        return 1\n\n\nsys.modules[__name__].__class__ = M\n",
    "module-replace": "import sys\nimport types\n\nsys.modules[__name__] = types.ModuleType(__name__)\n",
    "exec": "exec('def pytest_' + 'collect_file(): pass')\n",
    "compile": "compile('x', 'f', 'exec')\n",
    "getattr-call": "import os\n\ngetattr(os, 'getcwd')\n",
    "inspect-dict": "import inspect\n\ninspect.currentframe().f_globals\n",
    "decorator-wrapper": "def deco(f):\n    return f\n\n\n@deco\ndef pytest_collect_file(file_path, parent):\n    pass\n",
    "hookimpl-specname": "import pytest\n\n\n@pytest.hookimpl(specname='pytest_collect_file')\ndef pytest_terminal_summary(terminalreporter):\n    pass\n",
    "hookimpl-wrapper": "import pytest\n\n\n@pytest.hookimpl(wrapper=True)\ndef pytest_terminal_summary(terminalreporter):\n    yield\n",
    "hook-in-class-body": "class P:\n    def pytest_terminal_summary(self):\n        pass\n",
    "safe-hook-assigned": "pytest_terminal_summary = lambda *a: None\n",
    "safe-hook-annassign": "pytest_terminal_summary: object = None\n",
    "safe-hook-duplicate-alias": "def pytest_terminal_summary(terminalreporter):\n    pass\n\n\nfrom os import getcwd as pytest_collect_file\n",
    "star-import": "from os import *\n",
    "plugins-concat": "pytest_plugins = ['a'] + ['b']\n",
    "plugins-in-function": "def f():\n    pytest_plugins = ['a']\n",
    "plugins-twice-augassign": "pytest_plugins = ['a']\npytest_plugins += ['b']\n",
    "plugins-tuple-target": "pytest_plugins, other = (['a'], 1)\n",
}
NEW_HOOKS = [_conf(f"conftest-{name}", text) for name, text in HOOK_FORMS.items()]
NEW_HOOKS += [
    _c(f"helper-{name}", {"conftest.py": "import helper\n", "helper.py": text})
    for name, text in HOOK_FORMS.items()
    if name in {"getattr-peps562", "match-capture", "walrus", "global", "keyword", "nfkc-assign"}
]
NEW_HOOKS += [
    _c(
        "init-pkg-getattr",
        {"tests/__init__.py": HOOK_FORMS["getattr-peps562"], "tests/conftest.py": "X = 1\n"},
    ),
    _c(
        "plugin-relative-import",
        {
            "conftest.py": "pytest_plugins = ['sub.plug']\n",
            "sub/__init__.py": "",
            "sub/plug.py": "from . import hooks\n",
            "sub/hooks.py": PLUG,
        },
    ),
    _c(
        "relative-import-from-conftest",
        {
            "tests/conftest.py": "from . import hooks\n",
            "tests/__init__.py": "",
            "tests/hooks.py": PLUG,
        },
    ),
    _c("from-import-names", {"conftest.py": "from helper import go\n", "helper.py": SET}),
    _c(
        "import-dotted-prefix",
        {
            "conftest.py": "import a.b.c\n",
            "a/__init__.py": "",
            "a/b/__init__.py": PLUG,
            "a/b/c.py": "X = 1\n",
        },
    ),
    _c(
        "plugins-from-test-module",
        {"tests/test_b.py": "pytest_plugins = ['helper']\n", "helper.py": HELPER},
    ),
    _c(
        "plugins-literal-then-bad-chain",
        {
            "conftest.py": "pytest_plugins = ['a']\n",
            "a.py": "pytest_plugins = ['b']\n",
            "b.py": PLUG,
        },
    ),
    _c(
        "pytest-plugins-tuple", {"conftest.py": "pytest_plugins = ('switch',)\n", "switch.py": PLUG}
    ),
    _c("pytest-plugins-str", {"conftest.py": "pytest_plugins = 'switch'\n", "switch.py": PLUG}),
    _c(
        "plugin-dotted-prefix-chain",
        {
            "conftest.py": "pytest_plugins = ['pk.mid']\n",
            "pk/__init__.py": PLUG,
            "pk/mid.py": "X = 1\n",
        },
    ),
]
