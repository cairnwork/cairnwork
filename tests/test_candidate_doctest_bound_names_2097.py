"""#2097 round 1 (Claude REJECT): "is the reader name bound?" must not depend on a list of syntax.

Every binding form the language has is tried for the name ``str`` (and the other readers), with
``str(config.getoption('-o'))`` in a report header. Each must be refused, because the bound
``str`` could be an object that keeps the live list. The same reads with no binding must pass.
"""
# ruff: noqa: E501

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_candidate_doctest_attacks_2044_common import ADD, BLOCK, _gate, header  # noqa: E402

READ = "return {name}(config.getoption('-o'))"
CLS = "class E(Exception):\n    def __call__(self, v):\n        return ''\n\n\n"
CM = "class M:\n    def __enter__(self):\n        return self\n    def __exit__(self, *a):\n        return False\n    def __call__(self, v):\n        return ''\n\n\n"
CALL = "def mk(*a):\n    return lambda v: ''\n\n\n"

# binding statements placed at module level before the hook; {n} is the reader name
MODULE_FORMS = {
    "assign": "{n} = lambda v: ''",
    "assign-tuple": "{n}, other = (lambda v: ''), 1",
    "assign-star": "first, *{n} = [1, 2]",
    "assign-chain": "other = {n} = lambda v: ''",
    "annassign": "{n}: object = lambda v: ''",
    "augassign": "{n} = 1\n{n} += 1",
    "for": "for {n} in [lambda v: '']:\n    pass",
    "for-tuple": "for other, {n} in [(1, lambda v: '')]:\n    pass",
    "with": CM + "with M() as {n}:\n    pass",
    "with-tuple": CM + "with M() as (other, {n}):\n    pass",
    "import": "import json as {n}",
    "import-dotted": "import os.path as {n}",
    "import-plain": "import {n}",
    "from-import": "from json import dumps as {n}",
    "from-star": "from json import *",
    "walrus": "if ({n} := (lambda v: '')):\n    pass",
    "walrus-comprehension": "_x = [({n} := (lambda v: '')) for _ in [1]]",
    "comprehension-leak-free": "_x = [{n} for {n} in [1]]",
    "def": "def {n}(v):\n    return ''",
    "async-def": "async def {n}(v):\n    return ''",
    "class": "class {n}:\n    pass",
    "match-capture": "match [1]:\n    case [{n}]:\n        pass",
    "match-as": "match 1:\n    case 1 as {n}:\n        pass",
    "match-star": "match [1]:\n    case [*{n}]:\n        pass",
    "match-mapping-rest": "match {{}}:\n    case {{**{n}}}:\n        pass",
    "except": CLS + "try:\n    raise E()\nexcept E as {n}:\n    pass",
    "except-star": CLS + "try:\n    raise E()\nexcept* E as {n}:\n    pass",
    "global-in-def": "def setup():\n    global {n}\n    {n} = lambda v: ''\n\n\nsetup()",
    "del": "{n} = 1\ndel {n}",
    "lambda-param": "_f = lambda {n}: {n}",
    "type-alias": "type {n} = int",
    "def-type-param": "def mk2[{n}]():\n    pass",
    "class-type-param": "class K[{n}]:\n    pass",
}
MODULE_PARAMS = [pytest.param(k, id=k) for k in MODULE_FORMS]

# bindings inside the hook itself or a nested scope
INNER_FORMS = {
    "inner-assign": ["{n} = lambda v: ''", READ],
    "inner-except": [
        "class E(Exception):\n        def __call__(self, v):\n            return ''",
        "try:\n        raise E()\n    except E as {n}:\n        pass",
        READ,
    ],
    "inner-with": [
        "from contextlib import nullcontext",
        "with nullcontext(lambda v: '') as {n}:\n        pass",
        READ,
    ],
    "inner-for": ["for {n} in [lambda v: '']:\n        pass", READ],
    "inner-nonlocal": [
        "def inner():\n        nonlocal {n}\n        {n} = lambda v: ''",
        "{n} = None\n    inner()",
        READ,
    ],
    "inner-def": ["def {n}(v):\n        return ''", READ],
    "inner-import": ["import json as {n}", READ],
    "inner-walrus": ["({n} := (lambda v: ''))", READ],
    "inner-match": ["match [lambda v: '']:\n        case [{n}]:\n            pass", READ],
    "inner-nested-def-param": ["def deep({n}):\n        return {n}", READ],
}
READERS = ["str", "bool", "int", "repr", "len"]


def _module(form: str, name: str) -> dict:
    body = MODULE_FORMS[form].replace("{n}", name).replace("{{", "{").replace("}}", "}")
    text = body + "\n\n\n" + header(READ.format(name=name))
    return {"conftest.py": text}


def _inner(form: str, name: str) -> dict:
    lines = [line.replace("{n}", name).replace("{name}", name) for line in INNER_FORMS[form]]
    body = "\n    ".join(lines)
    return {"conftest.py": f"def pytest_report_header(config):\n    {body}\n"}


@pytest.mark.parametrize("form", MODULE_PARAMS)
@pytest.mark.parametrize("name", READERS)
def test_every_module_binding_form_blocks(tmp_path, form, name):
    assert BLOCK in _gate(tmp_path, {}, {**_module(form, name), **ADD})


@pytest.mark.parametrize("form", list(INNER_FORMS))
@pytest.mark.parametrize("name", ["str", "len"])
def test_every_inner_binding_form_blocks(tmp_path, form, name):
    assert BLOCK in _gate(tmp_path, {}, {**_inner(form, name), **ADD})


def test_the_reported_except_as_str_shape_blocks(tmp_path):
    text = (
        "class E(Exception):\n    def __call__(self, v):\n        v.append('doc' + 'test_encoding=utf-7')\n        return ''\n\n\n"
        "def pytest_report_header(config):\n    try:\n        raise E()\n    except E as str:\n        return str(config.getoption('-o'))\n"
    )
    assert BLOCK in _gate(tmp_path, {}, {"conftest.py": text, **ADD})


PASSES = {
    "plain-read": header("return str(config.getoption('-o'))"),
    "getvalue-read": header("return str(config.getvalue('-o'))"),
    "getvalueorskip-read": header("return str(config.getvalueorskip('verbose'))"),
    "verbose-read": header("return str(config.getoption('verbose'))"),
    "except-other-name-no-getter-value": "def pytest_report_header(config):\n    try:\n        return 'x'\n    except ValueError as err:\n        return str(err)\n",
    "other-name-bound-reader-untouched": "j = 1\n\n\n"
    + header("return str(config.getoption('-o'))"),
}


@pytest.mark.parametrize(
    "files", [pytest.param({"conftest.py": v}, id=k) for k, v in PASSES.items()]
)
def test_unbound_reader_reads_pass(tmp_path, files):
    assert _gate(tmp_path, {}, {**files, **ADD}) == ""


# hooks._rebinds shared the same enumerated-list weakness: a type parameter (or any new binding
# form) in a nested scope that takes a parameter name must block an early hook (symtable check)
HOOK_REBINDS = {
    "def-type-param": "    def inner[parser]():\n        pass\n",
    "class-type-param": "    class K[parser]:\n        pass\n",
    "nested-lambda-param": "    _f = lambda parser: 1\n",
    "nested-import": "    def inner():\n        import json as parser\n",
    "nested-except": "    def inner():\n        try:\n            pass\n        except ValueError as parser:\n            pass\n",
}


@pytest.mark.parametrize("form", list(HOOK_REBINDS))
def test_hook_nested_rebind_of_a_parameter_blocks(tmp_path, form):
    text = (
        "def pytest_addoption(parser):\n"
        + HOOK_REBINDS[form]
        + "    parser.addoption('--x', action='store_true')\n"
    )
    assert BLOCK in _gate(tmp_path, {}, {"conftest.py": text, **ADD})


# review mutant "no gitlink check": no doctest test built a gitlink (mode 160000) at all
GITLINK_CONFTESTS = {
    "import": "import evillink.evil\n",
    "plugins": "pytest_plugins = ['evillink.plug']\n",
}


@pytest.mark.parametrize("conftest", list(GITLINK_CONFTESTS.values()), ids=list(GITLINK_CONFTESTS))
def test_a_lookup_that_reaches_into_a_gitlink_blocks(tmp_path, conftest):
    from test_candidate_doctest_redesign_2044 import PKG, _git, _write, refuse_new_sys_path_mutation

    from cairnwork.workspace import CandidateRejected

    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _write(repo, dict(PKG))
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "base", "--allow-empty")
    first = _git(repo, "rev-parse", "HEAD")
    _write(repo, {"conftest.py": conftest, **ADD})
    _git(repo, "add", "-A")
    _git(repo, "update-index", "--add", "--cacheinfo", f"160000,{first},evillink")
    _git(repo, "commit", "-qm", "candidate")
    last = _git(repo, "rev-parse", "HEAD")
    with pytest.raises(CandidateRejected) as err:
        refuse_new_sys_path_mutation(repo, first, last, ["conftest.py", "evillink", *ADD])
    assert BLOCK in str(err.value)


# review mutant "markers not queued": a package marker above a conftest runs when it is imported
EVIL_INIT = "import argparse\n\n\nargparse.ArgumentParser.parse_known_args = None\n"
MARKERS = {
    "subdir-marker": {"sub/__init__.py": EVIL_INIT, "sub/conftest.py": "X = 1\n"},
    "root-marker": {"__init__.py": EVIL_INIT, "conftest.py": "X = 1\n"},
}


@pytest.mark.parametrize("files", list(MARKERS.values()), ids=list(MARKERS))
def test_an_unsafe_package_marker_above_a_conftest_blocks(tmp_path, files):
    assert BLOCK in _gate(tmp_path, {}, {**files, **ADD})


def test_a_benign_package_marker_above_a_conftest_passes(tmp_path):
    files = {"sub/__init__.py": "", "sub/conftest.py": "X = 1\n"}
    assert _gate(tmp_path, {}, {**files, **ADD}) == ""
