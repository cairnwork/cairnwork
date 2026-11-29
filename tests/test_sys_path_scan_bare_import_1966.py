"""Bare ``import inspect`` / ``import types`` read only through safe attributes (#1966)."""

from __future__ import annotations

import pytest

from cairnwork.sys_path_scan import scan_sys_path_blob

PASSES = {
    "issue_min": (
        "import inspect\n\ndef arity(f):\n    return len(inspect.signature(f).parameters)\n"
    ),
    "types_ns": "import types\n\nx = types.SimpleNamespace(a=1)\n",
    "many_uses": (
        "import inspect\n\nif inspect.isclass(int) or inspect.isfunction(len):\n"
        "    d = inspect.getdoc(len)\n    p = inspect.Parameter\n"
    ),
    "nested": (
        "import inspect\n\ndef a():\n    def b(f):\n        return inspect.signature(f)\n"
        "    return b\n"
    ),
    "both": "import inspect\nimport types\n\nt = types.MethodType\ns = inspect.Signature\n",
}
BLOCKS = {
    "passed": "import inspect\n\nf(inspect)\n",
    "assigned": "import inspect\n\nm = inspect\n",
    "getmodule": "import inspect\n\nm = inspect.getmodule(f)\n",
    "frame": "import inspect\n\ng = inspect.currentframe().f_globals\n",
    "other_attr": "import types\n\nx = types.FunctionType\n",
    "from_import": "from inspect import signature\n",
    "asname": "import inspect as i\n\ni.signature\n",
    "dotted": "import inspect.foo\n",
    "mixed": "import types, site\n",
    "importlib": "import importlib\n",
    "site": "import site\n",
    "sys_path": "import inspect\nimport sys\n\ninspect.signature\nsys.path.insert(0, 'x')\n",
    "exec": "import inspect\n\ninspect.signature\nexec('x')\n",
    "dunder_import": "import inspect\n\ninspect.signature\n__import__('x')\n",
    "shadow": "import inspect\n\ndef f(inspect):\n    return inspect.signature\n",
    "shadow_other": "import inspect\n\ndef f(inspect):\n    return inspect.getmodule\n",
    "del": "import inspect\n\ninspect.signature\ndel inspect\n",
    "rebind": "import inspect\n\ninspect = 3\n",
    "rebind_import": "import inspect\nimport inspect\n\ninspect.signature\n",
    "dict": "import inspect\n\ninspect.signature\ninspect.__dict__\n",
    "store_attr": "import inspect\n\ninspect.signature = 1\n",
    "def_name": "import inspect\n\ndef inspect():\n    pass\n\ninspect.signature\n",
    "global": "import inspect\n\ndef f():\n    global inspect\n    inspect.signature\n",
}


@pytest.mark.parametrize("src", PASSES.values(), ids=PASSES.keys())
def test_benign_import_passes(src: str) -> None:
    assert scan_sys_path_blob(src.encode()) is False


@pytest.mark.parametrize("src", BLOCKS.values(), ids=BLOCKS.keys())
def test_suspicious_import_blocks(src: str) -> None:
    assert scan_sys_path_blob(src.encode()) is True
