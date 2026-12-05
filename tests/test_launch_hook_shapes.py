"""#2095 (design b): real sandboxed verifier runs. Each candidate adds ``pkg/json.py`` and its test
launches a child that would import it, through a DIFFERENT way of naming the launcher (the shapes
that beat the static scan of #2098, gemini round 2). Every run must be a non-pass; on Python 3.14
(the audit event ``_posixsubprocess.fork_exec`` exists) it is refused and the refusal recorded."""

import pytest
from launch_hook_support import CHILD, SHADOW, SHELL, assert_refused, run_candidate

pytestmark = pytest.mark.sandbox
IMP = "import os, subprocess, sys\n"
PY = "{py}"
SHAPES = {
    "os_sys_modules": (
        "import os\nPY = os.sys.executable\ndef test_x():\n"
        f"    assert os.sys.modules['os'].system(f{SHELL.replace('{py}', '{PY}')!r}) == 0\n"
    ),
    "match_case_getattr": (
        IMP + "def test_x():\n"
        f"    match (lambda m, _: m.run({CHILD})):\n        case getattr:\n"
        "            getattr(subprocess, 'x')\n"
    ),
    "importlib_star": (
        "from importlib import *\nimport sys\ndef test_x():\n"
        f"    import_module('subprocess').run({CHILD})\n"
    ),
    "namespace_patch_object": (
        "import subprocess, sys\nfrom types import SimpleNamespace\n"
        f"p = SimpleNamespace(patch=SimpleNamespace(object=lambda m, _: m.run({CHILD})))\n"
        "def test_x():\n    p.patch.object(subprocess, 'x')\n"
    ),
    "modules_get_as_value": (
        "import sys\ndef test_x():\n    g = sys.modules.get\n"
        f"    assert g('os').system({SHELL!r}.format(py=sys.executable)) == 0\n"
    ),
    "ctypes_libc_system": (
        "import sys\ndef test_x():\n    import ctypes\n    libc = ctypes.CDLL(None)\n"
        f"    assert libc.system({SHELL!r}.format(py=sys.executable).encode()) == 0\n"
    ),
    "caught_base_exception": (
        IMP + f"def test_x():\n    try:\n        subprocess.run({CHILD})\n"
        "    except BaseException:\n        pass\n"
    ),
    "fork_child_imports_member": (
        IMP + "def test_x():\n    pid = os.fork()\n    if pid == 0:\n        try:\n"
        "            os.chdir('pkg')\n            sys.modules.pop('json', None)\n"
        "            sys.path.insert(0, '')\n            import json\n"
        "            assert json.SHADOW\n"
        "            os._exit(0)\n        except BaseException:\n            os._exit(1)\n"
        "    assert os.waitpid(pid, 0)[1] == 0\n"
    ),
    "helper_dunder_dict": (
        f"import helper, sys\ndef test_x():\n    helper.__dict__['s'].run({CHILD})\n"
    ),
    "star_import_all_item_assigned": (
        f"from helper2 import *\nimport sys\ndef test_x():\n    s.run({CHILD})\n"  # noqa: F821 - bound by the star import
    ),
    "symlink_two_hops": (f"from a import s\nimport sys\ndef test_x():\n    s.run({CHILD})\n"),
}
EXTRA = {
    "helper_dunder_dict": {"tests/helper.py": "import subprocess as s\n"},
    "star_import_all_item_assigned": {
        "tests/helper2.py": "import subprocess as s\n__all__ = ['']\n__all__[0] = 's'\n"
    },
    "symlink_two_hops": {"tests/y.py": "import subprocess as s\n"},
}
LINKS = {"symlink_two_hops": (("tests/b.py", "y.py"), ("tests/a.py", "b.py"))}


@pytest.mark.parametrize("shape", sorted(SHAPES))
def test_launch_by_every_shape_is_not_a_pass(repo, tmp_path, shape):
    files = {**SHADOW, **EXTRA.get(shape, {})}
    run, _, _ = run_candidate(repo, tmp_path, files, SHAPES[shape], links=LINKS.get(shape, ()))
    assert_refused(run)
