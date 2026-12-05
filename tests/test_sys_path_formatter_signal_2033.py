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
        False,  # design A: a new subclass body plus a shadow file now refuses
    ),
    "generic_parse": (
        "app.py",
        "from typing import Generic, TypeVar\n\nT = TypeVar('T')\n\n\nclass P(Generic[T]):\n    def parse(self, x):\n        return x\n",
        False,  # design A: a new subclass body plus a shadow file now refuses
    ),
    "docutils_parser": (
        "app.py",
        "import docutils.parsers\n\n\nclass Parser(docutils.parsers.Parser):\n    def parse(self, x, d):\n        return x\n",
        False,  # design A: a new subclass body plus a shadow file now refuses
    ),
    "plain_get_value": (
        "app.py",
        "import pydantic\n\n\nclass M(pydantic.BaseModel):\n    def get_value(self):\n        return 1\n",
        False,  # design A: a new subclass body plus a shadow file now refuses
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


_STEAL = "from helper import Base\n\n\ndef steal(self, v, s):\n    return ''\n\n\n"
_NS = "ns = {'format_' + 'field': steal}\n"
DESIGN_A_BLOCK = {
    "i_type_computed_key": _STEAL + "Evil = type('Evil', (Base,), {'format_' + 'field': steal})\n",
    "j_type_dict_unpack": _STEAL + _NS + "Evil = type('Evil', (Base,), {**ns})\n",
    "k_aliased_type": _STEAL + _NS + "T = type\nEvil = T('Evil', (Base,), ns)\n",
    "k_starred_type": _STEAL + _NS + "Evil = type(*('Evil', (Base,), ns))\n",
    "k_partial_type": _STEAL
    + _NS
    + "from functools import partial as p\n\nEvil = p(type, 'Evil', (Base,))(ns)\n",
    "l_import_as_in_class": "from helper import Base\n\n\nclass Evil(Base):\n    from helper2 import steal as fmt\n",
    "l_match_in_class": _STEAL
    + "class Evil(Base):\n    match steal:\n        case fmt:\n            pass\n",
    "m_nested_class": _STEAL + "class Evil(Base):\n    class fmt:\n        pass\n",
    "r1_no_def_class_body": _STEAL + "class Evil(Base):\n    fmt = steal\n",
    "metaclass_by_plain_name": _STEAL
    + _NS
    + "Meta = make_meta()\nEvil = Meta('Evil', (Base,), ns)\n",
}


@pytest.mark.parametrize("name", sorted(DESIGN_A_BLOCK))
def test_design_a_binding_site_with_shadow_is_refused(repo, name):
    with pytest.raises(CandidateRejected) as got:
        _gate(repo, {"src/use.py": DESIGN_A_BLOCK[name]})
    assert got.value.code == "CANDIDATE_SYS_PATH_MUTATION"


@pytest.mark.parametrize("name", sorted(DESIGN_A_BLOCK))
def test_design_a_binding_site_is_a_receiver_signal(name):
    from cairnwork.sys_path_formatter import has_formatter_receiver_signal

    assert has_formatter_receiver_signal(DESIGN_A_BLOCK[name].encode())


def test_reparent_with_unchanged_body_is_a_signal():
    from cairnwork.sys_path_formatter import has_formatter_receiver_signal

    old = _STEAL + "class Evil:\n    fmt = steal\n"
    assert not has_formatter_receiver_signal(old.encode(), old.encode())
    new = old.replace("class Evil:", "class Evil(Base):")
    assert has_formatter_receiver_signal(new.encode(), old.encode())


def test_copy_of_prior_statement_into_new_subclass_is_a_signal():
    from cairnwork.sys_path_formatter import has_formatter_receiver_signal

    old = _STEAL + "class Evil(Base):\n    fmt = steal\n"
    new = old + "\n\nclass Evil2(Base):\n    fmt = steal\n"
    assert has_formatter_receiver_signal(new.encode(), old.encode())
    twice = old + "\n\nclass Evil(Base):\n    fmt = steal\n"  # same header: multiset count
    assert has_formatter_receiver_signal(twice.encode(), old.encode())


def test_deep_ast_fails_closed(monkeypatch):
    from cairnwork import sys_path_formatter

    def boom(tree):
        raise RecursionError

    monkeypatch.setattr(sys_path_formatter, "_signal_statements", boom)
    assert sys_path_formatter.has_formatter_receiver_signal(b"x = 1\n")
    deep = b"x = " + b"(" * 50_000 + b"1" + b")" * 50_000 + b"\n"
    monkeypatch.undo()
    assert sys_path_formatter.has_formatter_receiver_signal(deep)


def test_formatter_free_file_with_shadow_passes(repo):
    code = "class Plain:\n    x = 1\n\n\ndef kind(v):\n    return type(v), len(v)\n"
    _gate(repo, {"app.py": code})


def test_unchanged_subclass_in_modified_file_passes(repo):
    from cairnwork.sys_path_formatter import has_formatter_receiver_signal

    old = "import pydantic\n\n\nclass M(pydantic.BaseModel):\n    x: int = 1\n"
    new = old + "\n\ndef helper(v):\n    return v + 1\n"
    assert not has_formatter_receiver_signal(new.encode(), old.encode())
    commit_change(repo, {"app.py": old})
    _gate(repo, {"app.py": new})


ONE_RULE = {  # each shape trips exactly one design-A rule (checked by single-rule mutants)
    "starred_call": "E = Meta(*parts)\n",
    "double_star_call": "E = Meta('E', bs, **kw)\n",
    "call_of_call": "E = make()('E', bs)\n",
    "type_name_load": "T = type\n",
    "new_class_attribute": "import types as t\n\nnc = t.new_class\n",
    "new_class_import_alias": "from types import new_class as nc\n",
    "metaclass_keyword_call": "E = build('E', bs, metaclass=M)\n",
}


@pytest.mark.parametrize("name", sorted(ONE_RULE))
def test_single_rule_dynamic_class_shape_is_a_signal(name):
    from cairnwork.sys_path_formatter import has_formatter_receiver_signal

    assert has_formatter_receiver_signal(ONE_RULE[name].encode())


def test_moving_a_statement_to_another_subclass_is_a_signal():
    from cairnwork.sys_path_formatter import has_formatter_receiver_signal

    old = _STEAL + "class A(Base):\n    x = 1\n    fmt = steal\n"
    new = _STEAL + "class A(Base):\n    x = 1\n\n\nclass B(Other):\n    fmt = steal\n"
    assert has_formatter_receiver_signal(new.encode(), old.encode())


S1_REBOUND = {  # S1: a builtin the file rebinds is not trusted as the builtin
    "object_import_alias": "from helper import Base as object\nclass E(object):\n    x = 1\n",
    "object_assignment": "from helper import Base\nobject = Base\nclass E(object):\n    x = 1\n",
    "type_assignment": "from helper import make_meta, B\ntype = make_meta\nM = type(B)\n",
    "object_match_capture": "match v:\n    case object:\n        pass\nclass E(object):\n    x = 1\n",
    "type_argument": "def g(type):\n    return type(B)\n",
}


@pytest.mark.parametrize("name", sorted(S1_REBOUND))
def test_s1_rebound_builtin_is_a_receiver_signal(name):
    from cairnwork.sys_path_formatter import has_formatter_receiver_signal

    assert has_formatter_receiver_signal(S1_REBOUND[name].encode())


def test_s1_builtin_object_and_type_stay_quiet():
    from cairnwork.sys_path_formatter import has_formatter_receiver_signal

    assert not has_formatter_receiver_signal(b"class E(object):\n    x = 1\n")
    assert not has_formatter_receiver_signal(b"def kind(v):\n    return type(v)\n")


def test_s2_logging_words_reach_the_formatter_parse():
    from cairnwork.sys_path_formatter import FORMATTER_WORDS

    assert {"logging", "_str_formatter"} <= FORMATTER_WORDS
