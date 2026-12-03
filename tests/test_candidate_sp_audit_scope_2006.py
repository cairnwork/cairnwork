"""SP-AUDIT scope, path, mode, and handle-binding floors for PR #2006."""

from __future__ import annotations

import pytest
from test_candidate_narrow_1941_g5 import _cand, verdict

_PREFIX = 'import pickle\nf = open("x.pkl", "wb")\npickle.dump(o, f)\n'


@pytest.mark.parametrize(
    "shape",
    [
        "def _f():\n    def exit(): pass\nexit(0)",
        "def _f():\n    def quit(): pass\nquit()",
        "def _f():\n    def input(): pass\ninput()",
        "def _f():\n    def help(): pass\nhelp()",
        "def _f():\n    def dir(): pass\ndir()",
        "def _f():\n    def type(): pass\ntype(1)",
        "def _f():\n    def iter(): pass\niter(())",
        "def _f():\n    def map(): pass\nmap(str, ())",
        "def _f():\n    def super(): pass\nsuper()",
        "def _f():\n    def format(): pass\nformat(1)",
        "def _f():\n    def __build_class__(): pass\n__build_class__()",
        "def _f():\n    class exit: pass\nexit(0)",
        "def _f():\n    exit = lambda: None\nexit(0)",
        "def _f():\n    import other as exit\nexit(0)",
        "def _f():\n    for exit in (): pass\nexit(0)",
        "def _f():\n    with open('x') as exit: pass\nexit(0)",
        "def _f():\n    try: pass\n    except Exception as exit: pass\nexit(0)",
        "def _f():\n    (lambda exit: None)(None)\nexit(0)",
        "def _f():\n    [x for exit in ()]\nexit(0)",
        "class C:\n    def exit(): pass\nexit(0)",
        "[x for exit in ()]\nexit(0)",
    ],
)
def test_nested_builtin_shadowing_refuses(shape: str) -> None:
    assert verdict(_cand(_PREFIX + shape, "\n", include_signal=False)).startswith("REFUSED")


@pytest.mark.parametrize(
    "path",
    [
        "../x.pkl",
        "a/../../x.pkl",
        "/tmp/x.pkl",
        "~/x.pkl",
        "x\\x.pkl",
        "x\x00.pkl",
    ],
)
def test_unsafe_dump_paths_refuse(path: str) -> None:
    source = f'import pickle\nf = open({path!r}, "wb")\npickle.dump(o, f)'
    assert verdict(_cand(source, "\n", include_signal=False)).startswith("REFUSED")


@pytest.mark.parametrize(
    "source",
    [
        'import pickle, os\nf = open(os.path.join("..", "x.pkl"), "wb")\npickle.dump(o, f)',
        'import pickle, os\nf = open(os.path.join("/tmp", "x.pkl"), "wb")\npickle.dump(o, f)',
        "import pickle\nfrom pathlib import Path\n"
        'f = open(Path("..") / "x.pkl", "wb")\npickle.dump(o, f)',
        "import pickle\nfrom pathlib import Path\n"
        'f = open(Path("/tmp") / "x.pkl", "wb")\npickle.dump(o, f)',
    ],
)
def test_unsafe_path_pieces_refuse(source: str) -> None:
    assert verdict(_cand(source, "\n", include_signal=False)).startswith("REFUSED")


@pytest.mark.parametrize(
    "open_expr",
    [
        'open("x.pkl", "ab")',
        'open("x.pkl", "r+b")',
        'open("x.pkl", "w+b")',
        'open("x.pkl", "a+b")',
        'open("x.pkl", "xb")',
        'open("x.pkl", mode="ab")',
        'open("x.pkl", mode)',
        'open("x.pkl", "wb", 1)',
    ],
)
def test_noncanonical_open_modes_refuse(open_expr: str) -> None:
    mode_setup = 'mode = "wb"\n' if open_expr.endswith(", mode)") else ""
    source = f"import pickle\n{mode_setup}f = {open_expr}\npickle.dump(o, f)"
    assert verdict(_cand(source, "\n", include_signal=False)).startswith("REFUSED")


@pytest.mark.parametrize(
    "rebind",
    [
        "if o:\n    f = print",
        "for f in (print,):\n    pass",
        "while o:\n    f = print\n    break",
        "try:\n    f = print\nexcept Exception:\n    pass",
        "with open('x') as f:\n    pass",
        "match o:\n    case f:\n        pass",
        "(f := print)",
        "def change():\n    global f\n    f = print",
        "del f\nf = print",
        'if o:\n    f = open("../x.bin", "wb")',
    ],
)
def test_any_second_handle_binding_refuses(rebind: str) -> None:
    assert verdict(_cand(_PREFIX + rebind, "\n", include_signal=False)).startswith("REFUSED")


def test_honest_pickle_dump_prefix_remains_accepted() -> None:
    assert verdict(_cand(_PREFIX, "\n", include_signal=False)).startswith("ACCEPTED")


def test_existing_module_builtin_shadow_shape_remains_accepted() -> None:
    source = _PREFIX + "def exit(): pass\nexit(0)"
    assert verdict(_cand(source, "\n", include_signal=False)).startswith("ACCEPTED")


def test_relative_subdirectory_dump_path_remains_accepted() -> None:
    source = 'import pickle\nf = open("sub/x.pkl", "wb")\npickle.dump(o, f)'
    assert verdict(_cand(source, "\n", include_signal=False)).startswith("ACCEPTED")


def test_exact_keyword_open_mode_remains_accepted() -> None:
    source = 'import pickle\nf = open("x.pkl", mode="wb")\npickle.dump(o, f)'
    assert verdict(_cand(source, "\n", include_signal=False)).startswith("ACCEPTED")
