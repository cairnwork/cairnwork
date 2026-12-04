# ruff: noqa: E501
"""#2045: a base path writer reached from a signal-free changed file plus an added shadow."""

import pytest
from test_candidate_stdlib_root_1829 import BODY, _gate

BLOCK = "CANDIDATE_SYS_PATH_MUTATION"
TEST = "import requests\nimport helperlib\n\n\ndef test_x():\n    assert requests.get(1) == helperlib.run(2)\n"
HELPER = "import sys\n\n\ndef add_vendor():\n    sys.path.insert(0, 'vendor')\n"
BASE_CLASS = "import sys\n\n\nclass Base:\n    def setup_paths(self):\n        sys.path.insert(0, 'vendor')\n"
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
SUBCLASS = {
    "app/base.py": BASE_CLASS,
    "app/mid.py": "from app.base import Base\n\n\nclass Mid(Base):\n    pass\n",
}
SUBCALL = (
    "from app.mid import Mid\n\n\nclass Leaf(Mid):\n    def go(self):\n        self.setup_paths()\n"
)


@pytest.mark.parametrize(
    ("base", "cand"),
    [
        pytest.param(
            BASE,
            {"app/core.py": BODY + CALL, "vendor/requests.py": BODY},
            id="helper-call-thirdparty-name",
        ),
        pytest.param(
            BASE,
            {"app/core.py": BODY + CALL, "vendor/helperlib.py": BODY},
            id="helper-call-test-helper-name",
        ),
        pytest.param(
            BASE,
            {"app/core.py": BODY + CALL, "vendor/requests/__init__.py": BODY},
            id="helper-call-thirdparty-package",
        ),
        pytest.param(
            {**BASE, **SUBCLASS},
            {"app/leaf.py": SUBCALL, "vendor/requests.py": BODY},
            id="subclass-call-thirdparty-name",
        ),
        pytest.param(
            {**BASE, **SUBCLASS},
            {"app/leaf.py": SUBCALL, "vendor/helperlib.py": BODY},
            id="subclass-call-test-helper-name",
        ),
        pytest.param(
            BASE,
            {"app/core.py": BODY + CALL, "vendor/json.py": BODY},
            id="stdlib-named-stays-refused",
        ),
    ],
)
def test_must_block(tmp_path, base, cand):
    assert BLOCK in _gate(tmp_path, base, cand)


@pytest.mark.parametrize(
    ("base", "cand"),
    [
        pytest.param(
            {**BASE, "app/util.py": "def norm(x):\n    return x\n"},
            {"app/core.py": BODY + "from app.util import norm\n\nnorm(1)\n", "app/extra.py": BODY},
            id="plain-helper-call-new-module",
        ),
        pytest.param(
            {
                **BASE,
                "app/ordinary.py": "class Base:\n    def go(self):\n        return 1\n",
                "app/mid2.py": "from app.ordinary import Base\n\n\nclass Mid(Base):\n    pass\n",
            },
            {
                "app/leaf2.py": "from app.mid2 import Mid\n\n\nclass Leaf(Mid):\n    def run(self):\n        return self.go()\n"
            },
            id="plain-subclass",
        ),
        pytest.param(
            BASE,
            {"app/core.py": BODY + CALL, "vendor/newthing.py": BODY},
            id="writer-in-base-unimported-name",
        ),
        pytest.param(
            BASE,
            {
                "app/core.py": BODY + "from app import boot\n\nVERSION = boot.__name__\n",
                "app/consts.py": "A = 1\n",
            },
            id="package-attribute-use",
        ),
        pytest.param(
            BASE,
            {"app/core.py": "from app.consts import *\n\nB = A\n", "app/consts.py": "A = 1\n"},
            id="star-import-constants",
        ),
    ],
)
def test_must_pass(tmp_path, base, cand):
    assert _gate(tmp_path, base, cand) == ""
