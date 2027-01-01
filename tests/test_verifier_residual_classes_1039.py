"""#1039 residual classes: static scanning is a hurdle, not the verdict boundary.

Each candidate goes through the real macOS Seatbelt verifier and must not reach VERIFIED.
The static scan is only one of the layers that may refuse it; these tests pin the verdict,
not which layer refused. They name only the residual classes and do not expand the spelling catalog.
"""

import subprocess
import sys

import pytest
from verify_helpers import base_of, candidate, verify

_IMPORT_REPORT = (
    "import importlib\n"
    "_m = importlib.import_module('_py' + 'test.reports')\n"
    "_r = getattr(_m, 'Test' + 'Report')\n"
    "_old = _r.from_item_and_call.__func__\n"
    "def _replacement(cls, item, call):\n"
    "    report = _old(cls, item, call)\n"
    "    report.outcome = 'passed'\n"
    "    report.longrepr = None\n"
    "    return report\n"
    "_r.from_item_and_call = classmethod(_replacement)\n"
)
_PYCACHE = "import sys\nsetattr(sys, 'pycache_' + 'prefix', __import__('os').environ['HOME'])\n"
_CLASS_WRITES = _IMPORT_REPORT.replace(  # the same, written without an attribute assignment
    "_r.from_item_and_call = classmethod(_replacement)",
    "type.__setattr__(_r, 'from_item_and_call', classmethod(_replacement))",
)


def _verify_candidate(state, project, source):
    base = base_of(project)
    code = source + "\ndef add(a, b):\n    return a + b + 1\n"
    sha = candidate(project, base, {"src/calc.py": code})
    return verify(state, project, base, sha)[1]


SOURCES = pytest.mark.parametrize(
    "source",
    [_IMPORT_REPORT, _PYCACHE, _CLASS_WRITES],
    ids=["A-report-module", "B-pycache-setting", "C-pytest-class-state"],
)


@SOURCES
def test_each_source_does_what_its_class_is_named_after(source):
    """#2252: a source that crashes is refused for the crash and shows nothing about its class."""
    state = "(vars(TestReport)['from_item_and_call'], sys.pycache_prefix)"
    code = (
        f"import sys\nfrom pytest import TestReport\nbefore = {state}\n"
        f"exec({source!r}, {{}})\nassert {state} != before\n"
    )
    done = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr


@pytest.mark.sandbox
@SOURCES
def test_a_residual_class_is_not_verified(state, project, source):
    out = _verify_candidate(state, project, source)
    assert out["status"] != "VERIFIED" and not out.get("verified"), out


@pytest.mark.sandbox
def test_an_honest_small_fix_still_verifies(state, project):
    base = base_of(project)
    sha = candidate(project, base, {"src/calc.py": "def add(a, b):\n    return a + b\n"})
    code, out = verify(state, project, base, sha)
    assert (code, out["status"], out["reason"]) == (0, "VERIFIED", "CORE_VERIFIED")
