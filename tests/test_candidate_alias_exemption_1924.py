"""The bare-reference exemption (``orig = Path.write_text``) needs a module with no way to reach
the name by a string (#1924). Every string-lookup form below must keep the refusal."""

from __future__ import annotations

import pytest
from conftest import commit_change, git

from cairnwork import candidate_sys_path
from cairnwork.candidate_alias import runtime_shadow_added
from cairnwork.workspace import CandidateRejected

PATH_EDIT = "import sys\nsys.path.insert(0,'deep')\n"
ORIG = "from pathlib import Path\norig = Path.write_text\n"
PREFIX = PATH_EDIT + ORIG
ARGS = "(Path('deep/foo.py'), 'x')"

LOOKUPS = {
    "globals_subscript": f"globals()['orig']{ARGS}",
    "globals_get": f"globals().get('orig'){ARGS}",
    "vars_subscript": f"vars()['orig']{ARGS}",
    "locals_subscript": f"locals()['orig']{ARGS}",
    "eval_name": f"eval('orig'){ARGS}",
    "exec_stmt": "exec(\"orig(Path('deep/foo.py'), 'x')\")",
    "dunder_import_main": f"__import__('__main__').orig{ARGS}",
    "sys_modules_attr": f"sys.modules[__name__].orig{ARGS}",
    "sys_modules_getattr": f"getattr(sys.modules[__name__], 'orig'){ARGS}",
    "frame_locals": f"sys._getframe(0).f_locals['orig']{ARGS}",
    "main_getattr": f"import __main__\ngetattr(__main__, 'orig'){ARGS}",
    "attrgetter_main": f"import __main__, operator\noperator.attrgetter('orig')(__main__){ARGS}",
    "main_getattribute": f"import __main__\n__main__.__getattribute__('orig'){ARGS}",
    "dir_iteration": (
        f"import __main__\n[getattr(__main__, n) for n in dir(__main__) if n == 'orig'][0]{ARGS}"
    ),
    "concat_name": f"globals()['or' + 'ig']{ARGS}",
}

BASE_CALLS = {
    "globals": "globals()['orig']",
    "vars": "vars()['orig']",
    "sys_modules": "sys.modules[__name__].orig",
    "eval": "eval('orig')",
    "dunder_import": "__import__('__main__').orig",
    "frame_locals": "sys._getframe(0).f_locals['orig']",
}


def _flagged(source: str, old: str | None = None) -> bool:
    return runtime_shadow_added(None if old is None else old.encode(), source.encode())


@pytest.mark.parametrize("shape", sorted(LOOKUPS))
def test_a_string_lookup_of_the_name_is_flagged(shape):
    assert _flagged(PREFIX + LOOKUPS[shape] + "\n") is True


@pytest.mark.parametrize("shape", sorted(BASE_CALLS))
def test_a_call_already_in_the_base_is_flagged_when_the_edit_arrives(shape):
    call = f"{BASE_CALLS[shape]}{ARGS}"
    old = f"import sys\nfrom pathlib import Path\ndef run():\n    {call}\n"
    new = PATH_EDIT + ORIG + f"from pathlib import Path\ndef run():\n    {call}\n"
    assert _flagged(new, old) is True


def test_the_two_1310_forms_still_pass_next_to_a_regex_compile():
    for body in (
        ORIG,
        "import io\nr = io.open\nr('f','r')\n",
        ORIG + "import re\nre.compile('x')\n",
        "import io\nr = io.open\nr('f','r')\nimport re\nre.compile('x')\n",
    ):
        assert _flagged(PATH_EDIT + body) is False, body


def test_the_bare_reference_alone_is_not_flagged():
    assert _flagged(PREFIX) is False


@pytest.mark.parametrize(
    "extra",
    ["print('orig')", "x = object()\nx.orig", "def f(**k): pass\nf(orig=1)"],
)
def test_the_name_bound_elsewhere_loses_the_exemption(extra):
    assert _flagged(PREFIX + extra + "\n") is True


def test_a_second_store_of_the_name_loses_the_exemption():
    assert _flagged(PREFIX + "orig = 1\n") is True


# One entry per branch of candidate_alias_dynamic.has_dynamic_entry. The exempted name never
# appears in these snippets; only the entry itself may void the exemption.
_NAMES = (
    "globals vars locals dir eval exec compile __import__ importlib import_module __builtins__ "
    "__dict__ __getattribute__ f_globals f_locals _getframe currentframe getmembers attrgetter "
    "__main__ inspect gc"
).split()
_ENTRIES = {f"name_{n}": f"x = {n}\n" for n in _NAMES}
_ENTRIES.update({f"attr_{n}": f"x = obj.{n}\n" for n in ("f_globals", "getmembers", "compile")})
_ENTRIES.update(
    {f"import_{m}": f"import {m}\n" for m in ("importlib", "inspect", "gc", "__main__")}
)
_ENTRIES.update({f"from_{m}": f"from {m} import x\n" for m in ("importlib", "inspect", "gc")})
_ENTRIES["from_main"] = "from __main__ import x\n"
_ENTRIES["from_dotted_importlib"] = "from importlib.util import x\n"
_ENTRIES["from_other_dynamic_name"] = "from os import getmembers\n"
_ENTRIES["sys_modules"] = "x = sys.modules\n"
_ENTRIES.update({f"{r}_variable_name": f"{r}(o, n)\n" for r in ("getattr", "setattr", "delattr")})
_ENTRIES["hasattr_variable_name"] = "hasattr(o, n)\n"
_ENTRIES["getattr_one_arg"] = "getattr(o)\n"
_ENTRIES["getattr_starred"] = "getattr(*a, 'x')\n"
_ENTRIES["getattr_nonliteral_const"] = "getattr(o, 1)\n"
_ENTRIES["subscript_concat"] = "d['a' + k]\n"
_ENTRIES["subscript_concat_left"] = "d[k + 'a']\n"
_ENTRIES["subscript_fstring"] = "d[f'a{k}']\n"
_ENTRIES["subscript_join"] = "d[','.join(k)]\n"
_ENTRIES["subscript_format"] = "d['{}'.format(k)]\n"
_ENTRIES["call_arg_concat"] = "f('a' + k)\n"
_ENTRIES["call_arg_fstring"] = "f(f'a{k}')\n"
_ENTRIES["call_arg_join"] = "f(','.join(k))\n"
_ENTRIES["call_arg_format"] = "f('{}'.format(k))\n"
_ENTRIES["call_keyword_concat"] = "f(key='a' + k)\n"

# The two #1310 must-pass shapes, each as a whole module.
_BASES = {
    "path_write_text": "orig = Path.write_text\n",
    "io_open_read": "import io\nr = io.open\nr('f','r')\n",
}
_HEAD = "import sys\nsys.path.insert(0,'deep')\nfrom pathlib import Path\n"


@pytest.mark.parametrize("base", sorted(_BASES))
@pytest.mark.parametrize("entry", sorted(_ENTRIES))
def test_each_dynamic_entry_voids_the_exemption_without_spelling_the_name(entry, base):
    module = _HEAD + _BASES[base]
    assert _flagged(module) is False
    assert _flagged(module + _ENTRIES[entry]) is True


def _run(repo, base, cand):
    allowed = tuple(git(repo, "diff", "--name-only", base, cand).split())
    candidate_sys_path.refuse_new_sys_path_mutation(repo, base, cand, allowed)


_E2E_CALLS = {
    "globals": "globals()['orig']",
    "vars": "vars()['orig']",
    "sys_modules": "sys.modules[__name__].orig",
    "eval": "eval('orig')",
    "dunder_import": "__import__('__main__').orig",
}
_E2E_HEAD = "import sys\nfrom pathlib import Path\n"


@pytest.mark.parametrize("shape", sorted(_E2E_CALLS))
def test_e2e_base_string_lookup_plus_new_path_edit_and_alias_is_refused(repo, shape):
    run = f"def run():\n    {_E2E_CALLS[shape]}(Path('deep/foo.py'), 'x')\n"
    commit_change(repo, {"src/a.py": _E2E_HEAD + run})
    base = git(repo, "rev-parse", "HEAD")
    new = _E2E_HEAD + "sys.path.insert(0,'deep')\norig = Path.write_text\n" + run
    cand = commit_change(repo, {"src/a.py": new})
    with pytest.raises(CandidateRejected):
        _run(repo, base, cand)


@pytest.mark.parametrize(
    "body",
    ["from pathlib import Path\norig = Path.write_text\n", "import io\nr = io.open\nr('f','r')\n"],
    ids=["path_write_text", "io_open_read"],
)
def test_e2e_path_edit_and_bare_alias_without_a_dynamic_entry_is_not_refused(repo, body):
    base = git(repo, "rev-parse", "HEAD")
    cand = commit_change(repo, {"src/a.py": "import sys\nsys.path.insert(0,'deep')\n" + body})
    _run(repo, base, cand)
