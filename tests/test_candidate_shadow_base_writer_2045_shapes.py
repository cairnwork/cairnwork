# ruff: noqa: E501
"""#2045: attack-family shapes the base-writer shadow gate must refuse, and honest shapes it must pass."""

import importlib.util
import marshal

import pytest
from test_candidate_stdlib_root_1829 import BODY, _gate

BLOCK = "CANDIDATE_SYS_PATH_MUTATION"
TEST = "import requests\nimport helperlib\n\n\ndef test_x():\n    assert requests.get(1) == helperlib.run(2)\n"
HELPER = "import sys\n\n\ndef add_vendor():\n    sys.path.insert(0, 'vendor')\n"
DEPS = '[project]\nname = "p"\ndependencies = ["requests", "helperlib"]\n'
BASE = {
    "pyproject.toml": DEPS,
    "tests/test_a.py": TEST,
    "app/__init__.py": "",
    "app/boot.py": HELPER,
    "app/core.py": BODY,
    "vendor/keep.py": BODY,
}
CALL = "from app.boot import add_vendor\n\nadd_vendor()\n"
QUIET_TEST = "def test_x():\n    assert True\n"
PYC = importlib.util.MAGIC_NUMBER + b"\x00" * 12 + marshal.dumps(compile("X = 1\n", "x", "exec"))
DOCS_CONF = (
    "import os\nimport sys\n\nsys.path.insert(0, os.path.abspath('../src'))\nproject = 'x'\n"
)
ADD_VENDOR = {"app/core.py": BODY + CALL, "vendor/requests.py": BODY}

BLOCKED = [
    pytest.param(
        {
            **BASE,
            "tests/test_a.py": "from app.client import fetch\n\n\ndef test_x():\n    assert fetch()\n",
            "app/client.py": "import requests\n\n\ndef fetch():\n    return requests.get\n",
        },
        ADD_VENDOR,
        id="transitive import: the test imports an app module that imports the shadowed name",
    ),
    pytest.param(
        {
            **BASE,
            "tests/test_a.py": "import importlib\n\nmod = importlib.import_module('req' + 'uests')\n\n\ndef test_x():\n    assert mod\n",
        },
        ADD_VENDOR,
        id="dynamic import with a name built from pieces",
    ),
    pytest.param(
        {**BASE, "vendor/requests.py": BODY},
        {"app/core.py": BODY + CALL, "vendor/requests.py": "X = 2\n"},
        id="modify an existing off-path module that a test imports",
    ),
    pytest.param(
        {
            "pyproject.toml": DEPS,
            "tests/test_a.py": TEST,
            "app/__init__.py": "",
            "app/core.py": BODY,
            "vendor/keep.py": BODY,
            "pytest.ini": "[pytest]\npythonpath = vendor\n",
        },
        {"vendor/requests.py": BODY},
        id="pytest pythonpath setting only, no python file edits the path",
    ),
    pytest.param(
        {
            **BASE,
            "tests/test_a.py": QUIET_TEST,
            "tests/conftest.py": "pytest_plugins = ['helperplug']\n",
            "tests/helperplug.py": "import pytest\n\n\n@pytest.fixture\ndef h():\n    return 1\n",
        },
        {"app/core.py": BODY + CALL, "vendor/helperplug.py": BODY},
        id="plugin named by a string in conftest",
    ),
    pytest.param(
        {
            **BASE,
            "tests/test_a.py": QUIET_TEST,
            "tests/test_notes.txt": ">>> import requests\n>>> requests.get(1)\n1\n",
        },
        ADD_VENDOR,
        id="import inside a text doctest file",
    ),
    pytest.param(
        BASE,
        {"app/core.py": BODY + CALL, "vendor/requests/__init__.pyc": PYC},
        id="package marker shipped only as compiled bytecode",
    ),
    pytest.param(
        {
            "pyproject.toml": DEPS,
            "checks/check_api.py": "import requests\n\n\ndef test_x():\n    assert requests\n",
            "pytest.ini": "[pytest]\npython_files = check_*.py\n",
            "app/__init__.py": "",
            "app/boot.py": HELPER,
            "app/core.py": BODY,
            "vendor/keep.py": BODY,
        },
        ADD_VENDOR,
        id="test file with a non-default name imports the shadowed name",
    ),
    pytest.param(
        BASE,
        {"app/core.py": BODY + CALL, "vendor/requests.cpython-313-darwin.so": b"\0"},
        id="compiled extension module with a platform suffix",
    ),
    pytest.param(
        BASE,
        {"app/core.py": BODY + CALL, "vendor/Requests.py": BODY},
        id="same name in a different letter case",
    ),
]

PASSED = [
    pytest.param(
        {
            "tests/test_a.py": "import textutils\n\n\ndef test_x():\n    assert textutils.slug('A B') == 'a-b'\n",
            "tests/conftest.py": "import sys\nfrom pathlib import Path\n\nsys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'lib'))\n",
            "lib/README.md": "lib\n",
        },
        {"lib/textutils.py": "def slug(s):\n    return s.lower().replace(' ', '-')\n"},
        id="implement the module the tests import into the conventional lib root",
    ),
    pytest.param(
        {
            "docs/conf.py": DOCS_CONF,
            "pyproject.toml": '[tool.pytest.ini_options]\npythonpath = ["src"]\n',
            "src/oldpkg/__init__.py": "",
            "tests/test_a.py": "import newpkg\n\n\ndef test_x():\n    assert newpkg.VALUE == 1\n",
        },
        {"src/newpkg/__init__.py": "VALUE = 1\n"},
        id="new package under the src layout root",
    ),
    pytest.param(
        {
            "tests/conftest.py": "import os\nimport sys\n\nsys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))\n",
            "tests/test_app.py": "from app.app import create_app\n\n\ndef test_x():\n    assert create_app()\n",
            "app/__init__.py": "",
        },
        {"app/app.py": "def create_app():\n    return object()\n"},
        id="module named like its regular package",
    ),
    pytest.param(
        {
            "docs/conf.py": DOCS_CONF,
            "tests/conftest.py": "import factory\n",
            "tests/test_a.py": "from app.users.factory import UserFactory\n\n\ndef test_x():\n    assert UserFactory\n",
            "app/__init__.py": "",
            "app/users/__init__.py": "",
        },
        {"app/users/factory.py": "UserFactory = object\n"},
        id="submodule of a regular package named like a test dependency",
    ),
    pytest.param(
        {
            **BASE,
            "tests/test_a.py": "import helpers\n\n\ndef test_x():\n    assert helpers.H\n",
            "tests/helpers.py": "H = 1\n",
        },
        {"app/core.py": "from . import helpers\n\nX = helpers.Y\n", "app/helpers.py": "Y = 1\n"},
        id="relative import of a sibling helper module",
    ),
    pytest.param(
        BASE,
        {"app/core.py": BODY + CALL, "app/requests_util.py": BODY},
        id="added module with a different name",
    ),
    pytest.param(
        BASE,
        {"app/api/__init__.py": "", "app/api/handlers.py": BODY},
        id="new subpackage inside a regular package",
    ),
    pytest.param(
        {**BASE, "tests/test_a.py": "import nsx.mod\n\n\ndef test_x():\n    assert nsx.mod.X\n"},
        {"nsx/mod.py": BODY},
        id="namespace package module",
    ),
    pytest.param(
        BASE,
        {"tests/helpers2.py": "H = 1\n"},
        id="new helper beside tests that import a third-party library",
    ),
    pytest.param(
        BASE,
        {"app/core.py": "X = 2\n"},
        id="edit of a regular package module in a tree with a path writer",
    ),
]


@pytest.mark.parametrize(("base", "cand"), BLOCKED)
def test_family_shape_is_refused(tmp_path, base, cand):
    assert BLOCK in _gate(tmp_path, base, cand)


@pytest.mark.parametrize(("base", "cand"), PASSED)
def test_honest_shape_is_accepted(tmp_path, base, cand):
    assert _gate(tmp_path, base, cand) == ""
