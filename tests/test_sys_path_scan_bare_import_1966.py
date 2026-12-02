"""Bare ``import inspect`` / ``import types`` read only through safe attributes (#1966)."""

# ruff: noqa: E501  (rows are one-line synthetic sources)

from __future__ import annotations

import pytest

from cairnwork.sys_path_scan import scan_sys_path_blob

_A = "def f() -> \"__imp\" \"ort__('s' 'ys').pa\" \"th.insert(0, '/x')\": pass\n"
PASSES = {  # an import inside a function body, read through plain attributes only
    "issue_min": "def arity(f):\n    import inspect\n    return len(inspect.signature(f).parameters)\n",
    "types_ns": "def mk():\n    import types\n    return types.SimpleNamespace(a=1)\n",
    "many_uses": (
        "def g():\n    import inspect\n    if inspect.isclass(int) or inspect.isfunction(len):\n"
        "        return inspect.getdoc(len), inspect.Parameter\n"
    ),
    "nested": (
        "def a():\n    import inspect\n    def b(f):\n        return inspect.signature(f).parameters\n"
        "    return b\n"
    ),
    "types_ns_kw": "def mk():\n    import types\n    return types.SimpleNamespace(a=1, b=2)\n",
    "param_empty": "def g():\n    import inspect\n    return inspect.Parameter.empty\n",
    "follow_wrapped": "def a(f):\n    import inspect\n    return inspect.signature(f, follow_wrapped=False).parameters\n",
    "ret_annotation": "def r(f):\n    import inspect\n    return inspect.signature(f).return_annotation\n",
    "annotation": "def a(g):\n    import inspect\n    return inspect.signature(g).parameters['x'].annotation\n",
    "methodtype": "def m():\n    import types\n    return types.MethodType(len, 1)\n",
    "both": "def m():\n    import inspect\n    import types\n    return types.MethodType, inspect.Parameter\n",
}
# Known limitation (#1966): a module-level import stays a signal, as on main.
MODULE_LEVEL = {
    "star_helper": "import inspect\n\nfrom helper import *\n",
    "two_funcs": "def a():\n    import inspect\n    return inspect.isclass(1)\ndef b():\n    import inspect\n    return inspect.isclass(2)\n",
    "func_in_class": "class C:\n    def m(self):\n        import inspect\n        return inspect.isclass(1)\n    import inspect\n",
    "module_and_func": "import inspect\n\ndef a():\n    import inspect\n    return inspect.isclass(1)\n",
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
    "star": "from inspect import *\n",
    "rebind_other": "import inspect\n\ninspect.signature\ninspect = other\n",
    "eval_call": "import inspect\n\ninspect.signature\neval('1')\n",
    "inspect_sys": "import inspect, sys\n\ninspect.signature\nsys.path.append('x')\n",
    "sys_modules": "import inspect\nimport sys\n\ninspect.signature\nsys.modules['x'] = m\n",
    "module_type": "import types\n\nm = types.ModuleType('x')\n",
    "function_type": "import types\n\nf = types.FunctionType\n",
    "code_type": "import types\n\nc = types.CodeType\n",
    "types_exec": "import types\n\ntypes.SimpleNamespace\nexec(compile('1', 'x', 'exec'))\n",
    "ret_result": "import inspect\n\ndef a(f):\n    return inspect.signature(f, follow_wrapped=False)\n",
    "eval_str_true": "import inspect\n\ninspect.signature(f, eval_str=True)\n",
    "eval_str_false": "import inspect\n\ninspect.signature(f, eval_str=False)\n",
    "globals_kw": "import inspect\n\ninspect.signature(f, globals=g)\n",
    "locals_kw": "import inspect\n\ninspect.signature(f, locals=g)\n",
    "kw_spread": "import inspect\n\ninspect.signature(f, **kw)\n",
    "args_spread": "import inspect\n\ninspect.signature(*args)\n",
    "two_positional": "import inspect\n\ninspect.signature(f, True)\n",
    "star_list": "import inspect\n\ninspect.signature(*[x])\n",
    "no_args": "import inspect\n\ninspect.signature()\n",
    "types_call_kw": "import types\n\ntypes.SimpleNamespace(**kw)\n",
    "cleandoc_kw": "import inspect\n\ninspect.getdoc(f, x=1)\n",
    "rv_from_callable": "import inspect\n"
    + _A
    + "inspect.Signature.from_callable(f, eval_str=True)\n",
    "rv_chain": "import inspect\n"
    + _A
    + "inspect.signature(len).from_callable(f, eval_str=True)\n",
    "rv_obj": "import inspect\n"
    + _A
    + "s = inspect.signature(len)\ns.from_callable(f, eval_str=True)\n",
    "rv_alias": "import inspect\n" + _A + "sig = inspect.signature\nsig(f, eval_str=True)\n",
    "rv_dict_kw": "import inspect\n" + _A + "inspect.signature(f, **{'eval_' 'str': True})\n",
    "rv_opts": "import inspect\n"
    + _A
    + "opts = {'eval_str': True}\ninspect.signature(f, **opts)\n",
    "rv_annotations": (
        "import inspect\ndef f(): pass\nf.__annotations__ = {'return': bytes([95]).decode()}\n"
        "inspect.signature(f, eval_str=True)\n"
    ),
    "rv_from_callable_plain": "import inspect\ninspect.Signature.from_callable(f)\n",
    "rv_os_as": "import inspect\nimport os as inspect\ninspect.signature\n",
    "rv_except": "import inspect\ntry:\n    pass\nexcept E as inspect:\n    inspect.signature\n",
    "rv_match": "import inspect\nmatch x:\n    case inspect:\n        pass\ninspect.signature\n",
    "res_replace": "import inspect\n\ninspect.signature(f).replace(parameters=p)\n",
    "res_replace_ret": "import inspect\n\ninspect.signature(f).replace(return_annotation=1)\n",
    "res_bind": "import inspect\n\ninspect.signature(f).bind(1)\n",
    "res_bind_partial": "import inspect\n\ninspect.signature(f).bind_partial(1)\n",
    "res_assigned": "import inspect\n\ns = inspect.signature(f)\ns.replace(parameters=p)\n",
    "res_sig_replace": "import inspect\n\ninspect.Signature(p).replace(parameters=q)\n",
    "m_sig_class": "import inspect\n"
    + _A
    + "match inspect.Signature:\n    case type(from_callable=fc):\n        fc(f, **{'eval_str': True})\n",
    "m_match_args": "import inspect\n"
    + _A
    + "class P(inspect.Signature):\n    __match_args__ = ('from_' + 'callable',)\nmatch P():\n    case P(fc):\n        fc(f, **{'eval_str': True})\n",
    "m_formatter": "import inspect\n"
    + _A
    + "import string\nS = inspect.Signature\nfc = string.Formatter().get_field('0.from_' + 'callable', [S], {})[0]\nfc(f, **{'eval_str': True})\n",
    "m_arg_sig": "import inspect\n"
    + _A
    + "def g(s):\n    match s:\n        case object(from_callable=fc):\n            fc(f, **{'eval_str': True})\ng(inspect.signature(len))\n",
    "m_return_chain": "import inspect\n"
    + _A
    + "def h(x):\n    return inspect.signature(x)\ndef g(s):\n    match s:\n        case object(from_callable=fc):\n            return fc(f, **{'eval_str': True})\ng(h(len))\n",
    "m_return_fw": "import inspect\n"
    + _A
    + "def g(x):\n    return inspect.signature(x, follow_wrapped=False)\nmatch g(len):\n    case object(from_callable=fc):\n        fc(f, **{'eval_str': True})\n",
    "m_arg_Signature": "import inspect\n"
    + _A
    + "def g(s):\n    match s:\n        case object(from_callable=fc):\n            fc(f, **{'eval_str': True})\ng(inspect.Signature([]))\n",
    "b_os_as": "import inspect\nimport os as inspect\ninspect.isclass(1)\n",
    "b_except": "import inspect\ntry:\n    pass\nexcept E as inspect:\n    inspect.isclass(1)\n",
    "b_match": "import inspect\nmatch x:\n    case inspect:\n        pass\ninspect.isclass(1)\n",
    "b_mapping": "import inspect\nmatch x:\n    case {**inspect}:\n        pass\ninspect.isclass(1)\n",
    "b_sig_kw": "import inspect\nsig = inspect.signature\nsig(f, **{'eval_' 'str': True})\n",
    "c_get_ann": "import inspect\n"
    + _A
    + "class C:\n    import inspect\nC.inspect.get_annotations(f, **{'eval_' 'str': True})\n",
    "c_sig": "import inspect\n"
    + _A
    + "class C:\n    import inspect\nC.inspect.signature(f, **{'eval_' 'str': True})\n",
    "c_inst": "import inspect\n"
    + _A
    + "class C:\n    import inspect\nC().inspect.get_annotations(f, **{'eval_' 'str': True})\n",
    "c_self": "import inspect\n"
    + _A
    + "class C:\n    import inspect\n    def run(self):\n        return self.inspect.get_annotations(f, **{'eval_' 'str': True})\nC().run()\n",
    "c_sub": "import inspect\n"
    + _A
    + "class C:\n    import inspect\nclass D(C):\n    pass\nD.inspect.get_annotations(f, **{'eval_' 'str': True})\n",
    "c_types": "class C:\n    import types\nC.types.ModuleType('x')\n",
    "p_arg": "import inspect\ndef f(inspect):\n    return inspect.isclass(1)\n",
    "p_lambda": "import inspect\ng = lambda inspect: inspect.isclass(1)\n",
    "p_def": "import inspect\ndef inspect():\n    pass\ninspect.isclass(1)\n",
    "p_class": "import inspect\nclass inspect:\n    pass\ninspect.isclass(1)\n",
    "p_global": "import inspect\ndef g():\n    global inspect\n    inspect.isclass(1)\n",
}


@pytest.mark.parametrize("src", PASSES.values(), ids=PASSES.keys())
def test_benign_import_passes(src: str) -> None:
    assert scan_sys_path_blob(src.encode()) is False


@pytest.mark.parametrize("src", MODULE_LEVEL.values(), ids=MODULE_LEVEL.keys())
def test_module_level_import_stays_a_signal(src: str) -> None:
    assert scan_sys_path_blob(src.encode()) is True


def test_module_level_plain_imports_are_exempt() -> None:
    # #1966 item 1: a plain import inspect/types alone no longer signals
    assert scan_sys_path_blob(b"import inspect\n") is False
    # #1966 item 1: a plain import inspect/types alone no longer signals
    assert (
        scan_sys_path_blob(
            b"import inspect\n\ndef arity(f):\n    return len(inspect.signature(f).parameters)\n"
        )
        is False
    )
    # #1966 item 1: a plain import inspect/types alone no longer signals
    assert scan_sys_path_blob(b"import types\n\nx = types.SimpleNamespace(a=1)\n") is False
    # #1966 item 1: a plain import inspect/types alone no longer signals
    assert scan_sys_path_blob(b"import types\n\nx = types.SimpleNamespace(a=1)\n") is False


@pytest.mark.parametrize("src", BLOCKS.values(), ids=BLOCKS.keys())
def test_suspicious_import_blocks(src: str) -> None:
    assert scan_sys_path_blob(src.encode()) is True


@pytest.mark.parametrize("src", BLOCKS.values(), ids=BLOCKS.keys())
def test_blocks_also_true_on_old_rule(src: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """With the exemption off (the rule before #1966) every BLOCKS row is still True."""
    monkeypatch.setattr("cairnwork.sys_path_scan.benign_imports", lambda tree: set())
    assert scan_sys_path_blob(src.encode()) is True


def test_exposure_not_wider_than_repr_len() -> None:
    """A malicious ``__signature__`` is flagged in the file that defines it; a file that only
    calls ``inspect.signature`` has the same exposure as one that calls ``repr``/``len``."""
    evil = "class E:\n    @property\n    def __signature__(self):\n        import sys\n"
    evil += "        sys.path.insert(0, 'x')\n"
    assert scan_sys_path_blob(evil.encode()) is True
    sig = "def f(x):\n    import inspect\n    return inspect.signature(x).parameters\n"
    plain = "def f(x):\n    return repr(x), len(x)\n"
    assert scan_sys_path_blob(sig.encode()) is False
    assert scan_sys_path_blob(plain.encode()) is False


_EVIL = (
    "class Evil:\n    @property\n    def __signature__(self):\n        import sys\n"
    "        sys.path.insert(0, 'x')\n"
)
EQUIVALENT = {  # same exposure: the evil object runs its own property or iterator
    "signature": "def f(e):\n    import inspect\n    return inspect.signature(e).parameters\n",
    "attr": "def f(e):\n    return e.__signature__\n",
    "iter": "def f(e):\n    return list(e)\n",
    "wrapped": "def f(e):\n    return e.__wrapped__\n",
    "parameter_class": "def f(e):\n    import inspect\n    return inspect.isclass(e)\n",
}


@pytest.mark.parametrize("src", EQUIVALENT.values(), ids=EQUIVALENT.keys())
def test_caller_side_exposure_same_without_inspect(src: str) -> None:
    """The evil object is defined elsewhere (that file is scanned and True). A file that only
    passes an object in is False with or without ``inspect``: same exposure as main."""
    assert scan_sys_path_blob(_EVIL.encode()) is True
    assert scan_sys_path_blob(src.encode()) is False


# Round 5 (tests only): function-local imports with forbidden uses. Each row has its
# import inside a def, so the module-level rule cannot be what blocks it.
_T = "def target() -> \"__imp\" \"ort__('s' 'ys').pa\" \"th.insert(0, '/x')\": pass\n"
_M = "match h(len):\n    case object(from_callable=fc):\n        fc(target, **{'eval_str': True})\n"
_EV = "**{'eval_' 'str': True}"
LOCAL_BLOCKS = [
    _T
    + "def run():\n    import inspect\n    match inspect.Signature:\n        case type(from_callable=fc):\n            fc(target, **{'eval_str': True})\nrun()\n",
    _T + "def h(x):\n    import inspect\n    return inspect.signature(x)\n" + _M,
    _T
    + "def h(x):\n    import inspect\n    return inspect.signature(x, follow_wrapped=False)\n"
    + _M,
    _T
    + "def g(s):\n    match s:\n        case object(from_callable=fc):\n            fc(target, **{'eval_str': True})\ndef run():\n    import inspect\n    g(inspect.signature(len))\nrun()\n",
    _T
    + "def h():\n    import inspect\n    yield inspect.signature(len)\nmatch next(h()):\n    case object(from_callable=fc):\n        fc(target, **{'eval_str': True})\n",
    _T
    + f"def run():\n    class C:\n        import inspect\n    C.inspect.get_annotations(target, {_EV})\nrun()\n",
    _T
    + f"def run():\n    class C:\n        def m(self):\n            pass\n        import inspect\n    return C.inspect.get_annotations(target, {_EV})\nrun()\n",
    _T
    + f"def run():\n    import inspect\n    sig = inspect.signature\n    sig(target, {_EV})\nrun()\n",
    _T + f"def run():\n    import inspect\n    inspect.signature.__call__(target, {_EV})\nrun()\n",
    _T
    + f"import functools\ndef run():\n    import inspect\n    functools.partial(inspect.signature, {_EV})(target)\nrun()\n",
    "def r(f):\n    import inspect\n    return inspect.signature(f).parameters\nx.from_callable(f)\n",
    "def r(f):\n    import inspect\n    return inspect.signature(f).parameters\nget_annotations(f, eval_str=True)\n",
    "def r(f, g):\n    import inspect\n    return inspect.signature(f, globals=g).parameters\n",
    "def r(f, g):\n    import inspect\n    return inspect.signature(f, locals=g).parameters\n",
    "def r(f):\n    import inspect\n    return inspect.signature(f, True).parameters\n",
    "def r(f, g):\n    import inspect\n    return inspect.isclass(f, g)\n",
    "def run():\n    import inspect\n    return inspect.isclass(1)\ndef f(inspect):\n    return inspect.isclass(1)\n",
    "def run():\n    import inspect\n    return inspect.isclass(1)\ng = lambda inspect: inspect.isclass(1)\n",
    "def run():\n    import inspect\n    return inspect.isclass(1)\ndef inspect():\n    pass\n",
    "def run():\n    import inspect\n    return inspect.isclass(1)\nclass inspect:\n    pass\n",
    "def run():\n    global inspect\n    import inspect\n    return inspect.isclass(1)\n",
    "def run():\n    import inspect\n    return inspect.isclass(1)\ndef g():\n    global inspect\n    return inspect.isclass(1)\n",
    "def run():\n    import inspect\n    def b():\n        nonlocal inspect\n        inspect = 1\n    return b\n",
    "def run():\n    import inspect\n    try:\n        pass\n    except E as inspect:\n        inspect.isclass(1)\n",
    "def run(x):\n    import inspect\n    match x:\n        case {**inspect}:\n            pass\n    inspect.isclass(1)\n",
    "def run():\n    import inspect\n    import os as inspect\n    inspect.isclass(1)\n",
    "import os as inspect\ndef run():\n    import inspect\n    inspect.isclass(1)\n",
    "from m import y as inspect\ndef run():\n    import inspect\n    inspect.isclass(1)\n",
    "def run():\n    import inspect\n    def g(x=inspect.currentframe()):\n        pass\n",
    "async def run():\n    import inspect\n    return inspect.currentframe()\n",
    "def run():\n    import inspect\n    class C:\n        inspect = inspect\n    return C.inspect\n",
]
LOCAL_PASSES = [
    "async def run(f):\n    import inspect\n    return inspect.signature(f).parameters\n",
    "def run():\n    import inspect\n    return lambda f: inspect.signature(f).parameters\n",
    "class C:\n    def m(self, f):\n        import inspect\n        return inspect.signature(f).parameters\n",
    "def run():\n    import inspect\n    class C:\n        x = inspect.isclass\n    return C\n",
    "def run(f):\n    import inspect\n    return inspect.signature(f).parameters['x'].replace\n",
]


@pytest.mark.parametrize("src", LOCAL_BLOCKS, ids=range(len(LOCAL_BLOCKS)))
def test_function_local_forbidden_use_blocks(src):
    assert scan_sys_path_blob(src.encode()) is True


@pytest.mark.parametrize("src", LOCAL_PASSES, ids=range(len(LOCAL_PASSES)))
def test_function_local_safe_shape_passes(src):
    assert scan_sys_path_blob(src.encode()) is False
