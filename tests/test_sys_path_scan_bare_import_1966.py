"""Bare ``import inspect`` / ``import types`` read only through safe attributes (#1966)."""

from __future__ import annotations

import pytest

from cairnwork.sys_path_scan import scan_sys_path_blob

_A = "def f() -> \"__imp\" \"ort__('s' 'ys').pa\" \"th.insert(0, '/x')\": pass\n"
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
    "kw_free": "import inspect\n\ndef f(g):\n    return inspect.signature(g).parameters\n",
    "types_ns_kw": "import types\n\nx = types.SimpleNamespace(a=1, b=2)\n",
    "param_empty": "import inspect\n\ne = inspect.Parameter.empty\n",
    "arity_a": "import inspect\n\ndef a(f):\n    return inspect.signature(f).parameters\n",
    "follow_wrapped": (
        "import inspect\n\ndef a(f):\n    return inspect.signature(f, follow_wrapped=False)\n"
    ),
    "arity_len": "import inspect\n\ndef a(f):\n    return len(inspect.signature(f).parameters)\n",
    "ret_annotation": "import inspect\n\nr = inspect.signature(f).return_annotation\n",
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
    "star": "from inspect import *\n",
    "rebind_other": "import inspect\n\ninspect.signature\ninspect = other\n",
    "eval_call": "import inspect\n\ninspect.signature\neval('1')\n",
    "inspect_sys": "import inspect, sys\n\ninspect.signature\nsys.path.append('x')\n",
    "sys_modules": "import inspect\nimport sys\n\ninspect.signature\nsys.modules['x'] = m\n",
    "module_type": "import types\n\nm = types.ModuleType('x')\n",
    "function_type": "import types\n\nf = types.FunctionType\n",
    "code_type": "import types\n\nc = types.CodeType\n",
    "types_exec": "import types\n\ntypes.SimpleNamespace\nexec(compile('1', 'x', 'exec'))\n",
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
}


@pytest.mark.parametrize("src", PASSES.values(), ids=PASSES.keys())
def test_benign_import_passes(src: str) -> None:
    assert scan_sys_path_blob(src.encode()) is False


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
    sig = "import inspect\n\ndef f(x):\n    return inspect.signature(x)\n"
    plain = "def f(x):\n    return repr(x), len(x)\n"
    assert scan_sys_path_blob(sig.encode()) is False
    assert scan_sys_path_blob(plain.encode()) is False


_EVIL = (
    "class Evil:\n    @property\n    def __signature__(self):\n        import sys\n"
    "        sys.path.insert(0, 'x')\n"
)
EQUIVALENT = {  # same exposure: the evil object runs its own property or iterator
    "signature": "import inspect\n\ndef f(e):\n    return inspect.signature(e)\n",
    "attr": "def f(e):\n    return e.__signature__\n",
    "iter": "def f(e):\n    return list(e)\n",
    "wrapped": "def f(e):\n    return e.__wrapped__\n",
    "signature_class": "import inspect\n\ndef f(e):\n    return inspect.Signature(e)\n",
}


@pytest.mark.parametrize("src", EQUIVALENT.values(), ids=EQUIVALENT.keys())
def test_caller_side_exposure_same_without_inspect(src: str) -> None:
    """The evil object is defined elsewhere (that file is scanned and True). A file that only
    passes an object in is False with or without ``inspect``: same exposure as main."""
    assert scan_sys_path_blob(_EVIL.encode()) is True
    assert scan_sys_path_blob(src.encode()) is False
