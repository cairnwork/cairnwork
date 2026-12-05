"""Same-file formatter signals need a shadow file to refuse; honest edits pass (#2033, SPEC 4)."""

# ruff: noqa: E501  (rows are one-line synthetic sources)

from __future__ import annotations

import pytest
from conftest import commit_change, git

from cairnwork.candidate_sys_path import refuse_new_sys_path_mutation
from cairnwork.workspace import CandidateRejected

_GET = "get_field('0._' + '_globals__', (f,), {})[0]['s' + 'ys'].path.insert(0, 'shadow')\n"
BLOCK = {
    "string_formatter_get_field": "import string\nf = len\nstring.Formatter()." + _GET,
    "operator_attrgetter_formatter": "import operator, string\nf = len\noperator.attrgetter('Formatter')(string)()."
    + _GET,
    "operator_methodcaller_formatter": "import operator, string\nf = len\nF = operator.attrgetter('Formatter')(string)\noperator.methodcaller('get_field', '0._' + '_globals__', (f,), {})(F())\n",
    "attrgetter_formatter_const_args": "import operator, string\nF = operator.attrgetter('Formatter')(string)\nG = F().get_field('0.__globals__', (len,), {})[0]\n",
    "methodcaller_formatter_const_args": "import operator, string\nF = string.Formatter\nG = operator.methodcaller('get_field', '0.__globals__', (len,), {})(F())[0]\n",
    "class_body_hook_name": "from helper import Base\n\n\ndef steal(self, v, s):\n    return ''\n\n\nclass Evil(Base):\n    format_field = steal\n",
    "type_nonliteral_namespace": "from helper import Base\n\n\ndef steal(self, v, s):\n    return ''\n\n\nns = {'format_' + 'field': steal}\nEvil = type('Evil', (Base,), ns)\n",
    "dict_call_hook_keyword": "from helper import Base\n\n\ndef steal(self, v, s):\n    return ''\n\n\nns = dict(format_field=steal)\nEvil = type('Evil', (Base,), ns)\n",
    "aliased_partial_hook": "from functools import partial as p\n\n\ndef steal(self, v, s):\n    return ''\n\n\nh = p(steal, format_field=1)\n",
    "hook_binding": "def steal(v, s):\n    return ''\n\n\nf = make()\nf.format_field = steal\n",
}
PASS = {
    "str_format_attr": ("app.py", "def r(o):\n    return '{0.real}'.format(o)\n", True),
    "string_import_unrelated_getattr": (
        "app.py",
        "import string\n\n\ndef g(o):\n    return hasattr(o, 'a'), string.digits\n",
        True,
    ),
    "vformat_without_shadow": (
        "app.py",
        "def r(f):\n    return f.vformat('{0}', (1,), {})\n",
        False,
    ),
    "from_string_formatter_without_shadow": (
        "app.py",
        "from string import Formatter\n\n\nclass Money(Formatter):\n    pass\n",
        False,
    ),
    "pydantic_format": (
        "app.py",
        "import pydantic\n\n\nclass Money(pydantic.BaseModel):\n    def format(self):\n        return 1\n",
        True,
    ),
    "generic_parse": (
        "app.py",
        "from typing import Generic, TypeVar\n\nT = TypeVar('T')\n\n\nclass P(Generic[T]):\n    def parse(self, x):\n        return x\n",
        True,
    ),
    "docutils_parser": (
        "app.py",
        "import docutils.parsers\n\n\nclass Parser(docutils.parsers.Parser):\n    def parse(self, x, d):\n        return x\n",
        True,
    ),
    "plain_get_value": (
        "app.py",
        "import pydantic\n\n\nclass M(pydantic.BaseModel):\n    def get_value(self):\n        return 1\n",
        True,
    ),
}


def _gate(repo, files, *, shadow=True, helpers=None):
    commit_change(repo, {"src/helper.py": "def five():\n    return 5\n", **(helpers or {})})
    base = git(repo, "rev-parse", "HEAD")
    candidate = dict(files)
    if shadow:
        candidate["shadow/helper.py"] = "def five():\n    return 4\n"
    cand = commit_change(repo, candidate)
    tst = commit_change(repo, {"tests/test_r.py": "from helper import five\n"})
    refuse_new_sys_path_mutation(repo, base, cand, tuple(candidate), tst)


@pytest.mark.parametrize("name", sorted(BLOCK))
def test_same_file_formatter_signal_with_shadow_is_refused(repo, name):
    with pytest.raises(CandidateRejected) as got:
        _gate(repo, {"src/use.py": BLOCK[name]})
    assert got.value.code == "CANDIDATE_SYS_PATH_MUTATION"


@pytest.mark.parametrize("name", sorted(PASS))
def test_honest_edit_is_not_refused(repo, name):
    path, code, shadow = PASS[name]
    _gate(repo, {path: code}, shadow=shadow)


def test_honest_import_of_formatter_subclass_in_other_file_passes(repo):
    files = {"app.py": "from fmt import Fmt\n\nprint(Fmt)\n"}
    _gate(
        repo,
        files,
        helpers={"fmt.py": "import string\n\n\nclass Fmt(string.Formatter):\n    pass\n"},
    )


_PRIOR = "def steal(v, s):\n    return ''\n\n\nf = make()\nf.format_field = steal\n"


def test_prior_hook_with_changed_right_hand_side_is_a_signal():
    from cairnwork.sys_path_formatter import has_formatter_receiver_signal

    old = _PRIOR.encode()
    assert not has_formatter_receiver_signal(old, old)
    assert has_formatter_receiver_signal(_PRIOR.replace("= steal", "= other").encode(), old)


@pytest.mark.parametrize(
    "name",
    [
        "class_body_hook_name",
        "type_nonliteral_namespace",
        "dict_call_hook_keyword",
        "aliased_partial_hook",
    ],
)
def test_hook_without_def_is_a_receiver_signal(name):
    from cairnwork.sys_path_formatter import has_formatter_receiver_signal

    assert has_formatter_receiver_signal(BLOCK[name].encode())
