"""Re-importing the real ``os`` does not turn its read-only calls into writes (#1225)."""

from __future__ import annotations

import pytest

from cairnwork.candidate_alias import runtime_shadow_added


def _flagged(snippet: str) -> bool:
    source = f"import sys\n{snippet}\nsys.path.insert(0, 'lib')\n".encode()
    return runtime_shadow_added(None, source)


@pytest.mark.parametrize(
    "snippet",
    [
        "import os\ndef here():\n    import os\n    return os.getcwd()",
        "import os\nimport os.path\nhome = os.getenv('HOME')",
        "import os.path\nimport os\nos.getcwd()",
        "import os\nimport os\nos.fdopen(3)",
        "import os\ntry:\n    import os.path\nexcept ImportError:\n    pass\nos.getcwd()",
    ],
)
def test_reimported_os_read_is_allowed(snippet):
    assert _flagged(snippet) is False


@pytest.mark.parametrize(
    "call",
    [
        "os.rename('a', 'b')",
        "os.replace('a', 'b')",
        "os.open('f', 0)",
        "os.fdopen(3, 'w')",
        "move = os.rename",
        "os.replace = helper",
    ],
)
def test_reimported_os_write_is_still_flagged(call):
    assert _flagged(f"import os\nimport os.path\n{call}") is True


@pytest.mark.parametrize(
    "rebind",
    [
        "import helpers as os",
        "import os.path as os",
        "from helpers import os",
        "os = something",
        "del os",
        "def f(os):\n    pass",
        "for os in items:\n    pass",
    ],
)
def test_rebound_os_is_still_ambiguous(rebind):
    assert _flagged(f"import os\nimport os\n{rebind}\nos.getcwd()") is True


def test_conditional_only_imports_stay_ambiguous():
    assert _flagged("if flag:\n    import os\n    import os.path\nos.getcwd()") is True
