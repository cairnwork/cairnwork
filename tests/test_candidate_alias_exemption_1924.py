"""The bare-reference exemption (``orig = Path.write_text``) needs a module with no way to reach
the name by a string (#1924). Every string-lookup form below must keep the refusal."""

from __future__ import annotations

import pytest

from cairnwork.candidate_alias import runtime_shadow_added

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
        "import __main__\n"
        f"[getattr(__main__, n) for n in dir(__main__) if n == 'orig'][0]{ARGS}"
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
