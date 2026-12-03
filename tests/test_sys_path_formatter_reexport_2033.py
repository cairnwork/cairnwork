"""A string.Formatter reached through an unchanged repo module is still refused (#2033)."""

from __future__ import annotations

import pytest
from conftest import commit_change, git

from cairnwork.candidate_sys_path import refuse_new_sys_path_mutation
from cairnwork.workspace import CandidateRejected

_STRING_F = "import string\nF = string.Formatter\n"
_HOOK = (
    "\n\ndef steal(v, s):\n    return ''\n\n\nf = {obj}\nf.format_field = steal\n"
    "f.vformat('{{0.__glo' + 'bals__}}', (len,), {{}})\n"
)
_USE = "src/use.py"


def _hook(head: str, obj: str, indent: str = "") -> str:
    body = head + _HOOK.format(obj=obj)
    if not indent:
        return body
    return head + "".join(indent + ln + "\n" for ln in _HOOK.format(obj=obj).strip().splitlines())


BLOCK = {
    "helper_returns_instance": (
        {"src/fmtlib.py": "import string\n\n\ndef mk():\n    return string.Formatter()\n"},
        _USE,
        _hook("from fmtlib import mk", "mk()"),
    ),
    "reexport_from_import": (
        {"src/fmtlib.py": _STRING_F},
        _USE,
        _hook("from fmtlib import F", "F()"),
    ),
    "module_attribute": (
        {"src/fmtlib.py": _STRING_F},
        _USE,
        _hook("import fmtlib as h", "h.F()"),
    ),
    "star_import": (
        {"src/fmtlib.py": _STRING_F},
        _USE,
        _hook("from fmtlib import *", "F()"),
    ),
    "package_init": (
        {"src/pkg/__init__.py": _STRING_F},
        _USE,
        _hook("from pkg import F", "F()"),
    ),
    "relative_import": (
        {"src/pkg/__init__.py": "", "src/pkg/core.py": _STRING_F},
        "src/pkg/use.py",
        _hook("from .core import F", "F()"),
    ),
    "multi_level_chain": (
        {
            "src/low.py": _STRING_F,
            "src/mid.py": "from low import F\n",
            "src/top.py": "from mid import F\n",
        },
        _USE,
        _hook("from top import F", "F()"),
    ),
    "function_level_import": (
        {"src/fmtlib.py": _STRING_F},
        _USE,
        "def go():\n    from fmtlib import F\n" + _hook("", "F()", indent="    ") + "\n\ngo()\n",
    ),
    "dotted_submodule_attribute": (
        {"src/pkg/__init__.py": "", "src/pkg/sub.py": _STRING_F},
        _USE,
        _hook("import pkg.sub", "pkg.sub.F()"),
    ),
    "from_package_submodule": (
        {"src/pkg/__init__.py": "", "src/pkg/sub.py": _STRING_F},
        _USE,
        _hook("from pkg import sub", "sub.F()"),
    ),
    "repo_root_layout": (
        {"fmtlib.py": _STRING_F},
        _USE,
        _hook("from fmtlib import F", "F()"),
    ),
}

PASS = {
    "module_without_formatter": (
        {"src/fmtlib.py": "F = dict\n"},
        _USE,
        "from fmtlib import F\nprint(F())\n",
    ),
    "logging_formatter_helper": (
        {"src/fmtlib.py": "import logging\nF = logging.Formatter\n"},
        _USE,
        "from fmtlib import F\nprint(F('%(message)s'))\n",
    ),
    "string_template_helper": (
        {"src/fmtlib.py": "import string\nF = string.Template\n"},
        _USE,
        "from fmtlib import F\nprint(F('$a').substitute(a=1))\n",
    ),
    "string_constants_helper": (
        {"src/fmtlib.py": "import string\nF = string.digits\n"},
        _USE,
        "from fmtlib import F\nprint(F)\n",
    ),
    "unresolvable_import": (
        {},
        _USE,
        "from nowhere_at_all import F\nprint(F)\n",
    ),
}


def _gate(repo, helpers, consumer, code):
    commit_change(repo, {"src/helper.py": "def five():\n    return 5\n", **helpers})
    base = git(repo, "rev-parse", "HEAD")
    cand = commit_change(repo, {consumer: code, "shadow/helper.py": "def five():\n    return 4\n"})
    tst = commit_change(repo, {"tests/test_r.py": "from helper import five\n"})
    refuse_new_sys_path_mutation(repo, base, cand, (consumer, "shadow/helper.py"), tst)


@pytest.mark.parametrize("name", sorted(BLOCK))
def test_formatter_reached_through_repo_module_is_refused(repo, name):
    helpers, consumer, code = BLOCK[name]
    with pytest.raises(CandidateRejected) as got:
        _gate(repo, helpers, consumer, code)
    assert got.value.code == "CANDIDATE_SYS_PATH_MUTATION"


@pytest.mark.parametrize("name", sorted(PASS))
def test_honest_repo_module_is_not_refused(repo, name):
    helpers, consumer, code = PASS[name]
    _gate(repo, helpers, consumer, code)
