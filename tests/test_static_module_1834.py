"""#1834: every counterexample from three review rounds, one table. A block case really runs code
on import (checked by importing it); a pass case really does not. The classifier follows the
interpreter's rules: ``ast.parse`` of bytes, git modes, regular ``.py`` source only."""

import compileall
import subprocess
import sys

import pytest

from cairnwork.static_module import is_static, static_closure

RAN_B = b"import pathlib\npathlib.Path('ran').write_text('x')\n"
P7 = b"# +AAo-" + b"import pathlib; pathlib.Path('ran').write_text('x')\n"
P_FIX = RAN_B + b"def fixture(f): pass\n"
P_PARAM = RAN_B + b"def param(x): pass\n"
RAN = "import pathlib\npathlib.Path('ran').write_text('x')\n"
REL = b"from . import h\n"


def _case(**files):
    return {p: v if isinstance(v, tuple) else (v, "100644") for p, v in files.items()}


def _link(target):
    return (target.encode(), "120000")


SRC = "pkg/t.py"
BLOCK = {
    "getattr": _case(
        **{
            "pkg/__init__.py": b"",
            SRC: b"from . import h\n",
            "pkg/h.py": b"def __getattr__(n):\n    return 1\n",
        }
    ),
    "dir": _case(**{SRC: b"from . import h\n", "pkg/h.py": b"def __dir__(): pass\n"}),
    "utf7": _case(**{SRC: REL, "pkg/h.py": b"# coding: utf-7\n" + P7}),
    "cr_cookie": _case(**{SRC: REL, "pkg/h.py": b"\r# coding: utf-7\r" + P7}),
    "crlf_cookie": _case(**{SRC: REL, "pkg/h.py": b"#x\r\n# coding: utf-7\r\n" + P7}),
    "bom": _case(**{SRC: REL, "pkg/h.py": b"\xef\xbb\xbfX = 1\n"}),
    "non_ascii": _case(**{SRC: REL, "pkg/h.py": "X = 'é'\n".encode()}),
    "sourceless_pyc": _case(**{SRC: REL, "pkg/h.pyc": b"x"}),
    "pycache_pyc": _case(**{SRC: REL, "pkg/__pycache__/h.cpython-312.pyc": b"x"}),
    "extension_module": _case(**{SRC: REL, "pkg/h.cpython-312-darwin.so": b"x"}),
    "symlink_file": _case(**{SRC: REL, "pkg/h.py": _link("real.py"), "pkg/real.py": RAN.encode()}),
    "symlink_dir": _case(
        **{SRC: REL, "pkg/h": _link("real"), "pkg/real/__init__.py": RAN.encode()}
    ),
    "symlink_init": _case(
        **{SRC: REL, "pkg/h/__init__.py": _link("../real.py"), "pkg/real.py": RAN.encode()}
    ),
    "sourceless_package_init": _case(**{SRC: REL, "pkg/h/__init__.pyc": b"x"}),
    "dynamic_init_up_the_chain": _case(
        **{"pkg/__init__.py": RAN.encode(), SRC: REL, "pkg/h.py": b"Y = 1\n"}
    ),
    "dynamic_helper": _case(**{SRC: REL, "pkg/h.py": RAN.encode()}),
    "augassign": _case(**{SRC: REL, "pkg/h.py": b"X = 1\nX += 1\n"}),
    "pytest_class": _case(
        **{
            SRC: b"class pytest(object):\n    def fixture(f):\n        X\n\n"
            b"@pytest.fixture\ndef g(): pass\n"
        }
    ),
    "pytest_as_alias": _case(
        **{
            SRC: b"from . import h as pytest\n\n@pytest.fixture\ndef g(): pass\n",
            "pkg/h.py": b"X = 1\n",
        }
    ),
    "pytest_abs_alias": _case(
        **{SRC: b"import h as pytest\nX = pytest.param(1)\n", "h.py": b"X = 1\n"}
    ),
    "pytest_nested_mark": _case(
        **{
            SRC: b"class pytest(object):\n    class mark(object):\n"
            b"        def skip(f): pass\n\n@pytest.mark.skip\ndef g(): pass\n"
        }
    ),
    "pytest_from_alias": _case(**{SRC: b"from h import y as pytest\n", "h.py": b"y = 1\n"}),
    "pytest_assign": _case(**{SRC: b"import pytest\npytest = 1\n"}),
    "pytest_in_class_body": _case(**{SRC: b"import pytest\nclass A:\n    pytest = 1\n"}),
    "pytest_from_sibling": _case(
        **{
            SRC: b"from . import pytest\n\n@pytest.fixture\ndef g(): pass\n",
            "pkg/pytest.py": P_FIX,
        }
    ),
    "pytest_from_subpackage": _case(
        **{
            SRC: b"from .h import pytest\nX = pytest.param(1)\n",
            "pkg/h/__init__.py": b"",
            "pkg/h/pytest.py": P_PARAM,
        }
    ),
    "pytest_from_absolute": _case(
        **{
            SRC: b"from pkg.h import pytest\nX = pytest.param(1)\n",
            "pkg/h/__init__.py": b"",
            "pkg/h/pytest.py": P_PARAM,
        }
    ),
    "pytest_from_with_others": _case(
        **{SRC: b"from h import a, pytest\n", "h.py": b"a = pytest = 1\n"}
    ),
    "symlinked_start": {SRC: (b"X = 1\n", "120000")},
}
PASS = {
    "plain_helper": _case(**{"pkg/__init__.py": b"", SRC: REL, "pkg/h.py": b"X = (1, 'a', [2])\n"}),
    "pytest_helper": _case(
        **{
            SRC: REL,
            "pkg/h.py": (
                b"import pytest\n\n\n@pytest.fixture(scope='module')\ndef f(): pass\n\n\n"
                b"@pytest.mark.parametrize('a', [1, 2])\ndef test_a(a): pass\n"
            ),
        }
    ),
    "stdlib_and_absent": _case(**{SRC: b"import os\nfrom pathlib import Path\n"}),
}
SINGLE_BLOCK = [
    "import d\n@d.wrap\ndef f(): pass\n",
    "import d\nclass A(d.Base): pass\n",
    "import d\nclass A(metaclass=d.Meta): pass\n",
    "import d\ndef f(x=d.value): pass\n",
    "import d\ndef f(x: d.T): pass\n",
    "import d\nX = d.value\n",
    "import d\nX = d[1]\n",
    "import d\nX = d + 1\n",
    "import d\nX = {d}\n",
    "import d\nX = {d: 1}\n",
    "import pytest\n@pytest.foo.mark\ndef f(): pass\n",
    "import pytest\nX = pytest.mark.a.b(1)\n",
    "import pytest, d\nX = pytest.param(d + 1)\n",
    "from d import *\n",
    "if 1:\n    pass\n",
]


def _materialize(root, files):
    for path, (data, mode) in files.items():
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        if mode == "120000":
            target.symlink_to(data.decode())
        else:
            target.write_bytes(data)


def _imports_and_runs(root, files):
    """True when really importing the case runs code (the helper writes the file ``ran``)."""
    _materialize(root, files)
    if "pkg/__pycache__/h.cpython-312.pyc" in files:  # a real sourceless module
        (root / "pkg/h.py").write_text(RAN)
        compileall.compile_file(root / "pkg/h.py", quiet=2, legacy=True)
        (root / "pkg/h.py").unlink()
    mod = SRC[:-3].replace("/", ".")
    code = f"import sys; sys.path.insert(0, '.'); sys.dont_write_bytecode = True; import {mod}"
    subprocess.run([sys.executable, "-c", code], cwd=root, capture_output=True, timeout=30)
    return (root / "ran").exists()


def _closure(files, start=SRC):
    modes = {p: m for p, (_, m) in files.items()}
    return static_closure(start, modes, lambda p: files[p][0])


@pytest.mark.parametrize("name", sorted(BLOCK))
def test_dynamic_or_unreadable_import_target_is_never_quiet(name):
    assert _closure(BLOCK[name]) is False


@pytest.mark.parametrize("name", sorted(PASS))
def test_plain_source_helpers_stay_quiet(name):
    assert _closure(PASS[name]) is True


@pytest.mark.parametrize(
    "name",
    [
        "utf7",
        "cr_cookie",
        "crlf_cookie",
        "dynamic_init_up_the_chain",
        "symlink_file",
        "symlink_dir",
        "dynamic_helper",
    ],
)
def test_the_blocked_case_really_runs_code_on_import(name, tmp_path):
    files = BLOCK[name]
    assert _imports_and_runs(tmp_path, files) is True


@pytest.mark.parametrize("name", sorted(PASS))
def test_the_passed_case_really_runs_nothing(name, tmp_path):
    assert _imports_and_runs(tmp_path, PASS[name]) is False


@pytest.mark.parametrize("src", SINGLE_BLOCK)
def test_dynamic_statement_shapes_are_blocked(src):
    assert is_static(src.encode())[0] is False
