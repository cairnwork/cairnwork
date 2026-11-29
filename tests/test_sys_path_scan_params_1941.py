"""Issue #1941: a parameter named like an imported module is not that module (synthetic source).

``import os`` / ``import stat`` next to ``def __init__(self, stat)`` made the scanner read the
parameter as the module. Only a bare read of a function's own parameter is exempt; the real module
handed to it is flagged where the caller names it, and ``sys`` / ``os`` are never exempt."""

from __future__ import annotations

import pytest

from cairnwork.sys_path_scan import scan_sys_path_blob

HEAD = "import os\nimport stat\n"

PASSES = {
    "issue shape": HEAD
    + "class Entry:\n    def __init__(self, stat):\n        self._stat: os.stat_result = stat\n",
    "plain def": HEAD + "def f(stat):\n    return stat\n",
    "async def": HEAD + "async def f(stat):\n    return stat\n",
    "keyword only": HEAD + "def f(*, stat):\n    return stat\n",
    "positional only": HEAD + "def f(stat, /):\n    return stat\n",
    "star args": HEAD + "def f(*stat):\n    return stat\n",
    "star kwargs": HEAD + "def f(**stat):\n    return stat\n",
    "lambda": HEAD + "h = lambda stat: stat\n",
    "closure read": HEAD + "def f(stat):\n    def g():\n        return stat\n    return g\n",
    "method in class": HEAD + "class C:\n    def m(self, stat):\n        return [stat, stat]\n",
    "comprehension reads it": HEAD + "def f(stat):\n    return [stat for _ in range(2)]\n",
}

# A caller in a deferred test commit is never scanned, so a parameter spelled like an
# import-sensitive module could receive that module unseen: it is not exempt.
BLOCKS = {
    "sensitive parameter site": "import site\n\ndef f(site):\n    return site\n",
    "sensitive parameter importlib": "import importlib\ndef f(importlib):\n    return importlib\n",
    "sensitive parameter runpy lambda": "import runpy\nh = lambda runpy: runpy\n",
    "sensitive keyword-only util": "import importlib.util\n\ndef f(*, util):\n    return util\n",
    # The import alone is quiet for these names; only excluding the parameter keeps it flagged.
    "quiet import, sensitive parameter logging": (
        "import logging\ndef f(logging):\n    return logging\n"
    ),
    "quiet import, sensitive parameter unittest": (
        "import unittest\ndef f(unittest):\n    return unittest\n"
    ),
    "quiet import, sensitive parameter pytest": (
        "import pytest\ndef f(pytest):\n    return pytest\n"
    ),
    "quiet import, sensitive parameter concurrent": (
        "import concurrent\nh = lambda concurrent: concurrent\n"
    ),
    "quiet import, sensitive parameter _pytest": (
        "import _pytest\ndef f(*, _pytest):\n    return _pytest\n"
    ),
    "sys parameter": "def f(sys):\n    return sys\n",
    "os parameter": "import os\n\ndef f(os):\n    return os\n",
    "os alias parameter": "import os as o\n\ndef f(o):\n    return o\n",
    "sys alias parameter": "import sys as s\n\ndef f(s):\n    return s\n",
    "module read in another function": HEAD
    + "def f(stat):\n    return 1\n\ndef g():\n    return stat\n",
    "module read at top level": HEAD + "def f(stat):\n    return stat\n\nx = stat\n",
    "caller passes the module": HEAD + "def f(stat):\n    return stat\n\nf(stat)\n",
    "caller passes it by star": HEAD + "def f(*stat):\n    return stat\n\nf(*[stat])\n",
    "caller passes it by double star": HEAD
    + "def f(**stat):\n    return stat\n\nf(**{'m': stat})\n",
    "caller passes it to a lambda": HEAD + "h = lambda stat: stat\nh(stat)\n",
    "default value": HEAD + "def f(x=stat):\n    return x\n",
    "lambda default": HEAD + "h = lambda x=stat: x\n",
    "annotation": HEAD + "def f(a: stat):\n    return a\n",
    "return annotation": HEAD + "def f(a) -> stat:\n    return a\n",
    "decorator": HEAD + "@stat\ndef f(stat):\n    return stat\n",
    "reassigned": HEAD + "def f(stat):\n    stat = os\n    return stat\n",
    "reassigned by augmented assign": HEAD + "def f(stat):\n    stat += 1\n    return stat\n",
    "deleted": HEAD + "def f(stat):\n    del stat\n    return stat\n",
    "walrus": HEAD + "def f(stat):\n    (stat := os)\n    return stat\n",
    "for target": HEAD + "def f(stat):\n    for stat in []:\n        pass\n    return stat\n",
    "with target": HEAD
    + "def f(stat):\n    with open('x') as stat:\n        pass\n    return stat\n",
    "except target": HEAD
    + "def f(stat):\n    try:\n        pass\n    except OSError as stat:\n        pass\n"
    "    return stat\n",
    "import inside": HEAD + "def f(stat):\n    import stat\n    return stat\n",
    "def inside": HEAD + "def f(stat):\n    def stat():\n        pass\n    return stat\n",
    "class inside": HEAD + "def f(stat):\n    class stat:\n        pass\n    return stat\n",
    "match capture": HEAD
    + "def f(stat):\n    match 1:\n        case stat:\n            pass\n    return stat\n",
    "global in an inner function": HEAD
    + "def f(stat):\n    def g():\n        global stat\n        return stat\n    return g\n",
    "nonlocal closure": HEAD
    + "def f(stat):\n    def g():\n        nonlocal stat\n        stat = os\n        return stat\n"
    "    return g\n",
    "class scope": HEAD + "def f(stat):\n    class C:\n        stat = stat\n    return C\n",
    "comprehension target": HEAD + "def f(stat):\n    return [stat for stat in stat]\n",
    "comprehension reads the module": HEAD + "def f(xs):\n    return [stat for _ in xs]\n",
    "inner function re-binds": HEAD
    + "def f(stat):\n    g = lambda stat: stat\n    return stat, g\n",
}


@pytest.mark.parametrize("name", list(PASSES))
def test_bare_read_of_own_parameter_is_not_a_module_use(name: str) -> None:
    assert scan_sys_path_blob(PASSES[name].encode()) is False


@pytest.mark.parametrize("name", list(BLOCKS))
def test_every_other_use_of_the_module_name_is_still_flagged(name: str) -> None:
    assert scan_sys_path_blob(BLOCKS[name].encode()) is True


@pytest.mark.parametrize("name", ["logging", "unittest", "pytest", "concurrent", "_pytest"])
def test_the_import_alone_is_quiet_so_the_exclusion_is_what_flags_the_parameter(name: str) -> None:
    assert scan_sys_path_blob(f"import {name}\n".encode()) is False
