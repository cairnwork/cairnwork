"""Writers reached without a direct call are still writers (#1718, #1750, #1485, #1349, #1350).

Every snippet puts a search-path edit next to the writer form; each must be refused."""

from __future__ import annotations

import pytest

from cairnwork import candidate_alias_indirect as indirect
from cairnwork import candidate_alias_writes as writes
from cairnwork.candidate_alias import runtime_shadow_added

PATH_EDIT = "import sys\nsys.path.insert(0, 'deep')\n"

MUST_REFUSE = {
    "from_copy": "from shutil import copy\ncopy('a', 'b')",
    "from_copy_alias": "from shutil import copy as c\nc('a', 'b')",
    "from_link": "from os import link\nlink('a', 'b')",
    "from_copy_rebound": "from shutil import copy\nw = copy\nw('a', 'b')",
    "from_move_value": "from shutil import move\nlist(map(move, ['a'], ['b']))",
    "path_touch": "from pathlib import Path\nPath('deep/foo.py').touch()",
    "getattr_module": "import shutil\ngetattr(shutil, 'copy')('a', 'b')",
    "getattr_dynamic": "import shutil\nn = 'co' + 'py'\ngetattr(shutil, n)('a', 'b')",
    "getattr_os_open": "import os\ngetattr(os, 'open')('a', 577)",
    "setattr_module": "import gzip\nsetattr(gzip, 'open', len)",
    "module_dict": "import gzip\ngzip.__dict__['open'] = len",
    "vars_module": "import gzip\nvars(gzip).update(open=len)",
    "modules_table": "import sys\nsys.modules['gzip'].open = len",
    "import_module_literal": "import importlib\nm = importlib.import_module('shutil')",
    "import_module_dynamic": "import importlib\nm = importlib.import_module('shu' + 'til')",
    "import_module_alias": "from importlib import import_module as im\nm = im('os')",
    "import_module_value": "import importlib\nim = importlib.import_module",
    # Pinned unflagged in #1347 (binds nothing); a writer handed to a callee is a value use.
    "with_arg_no_as": "import shutil\nwith ctx(shutil.copy):\n    pass",
    "dunder_import": "m = __import__('shutil')",
    "map_value": "import shutil\nlist(map(shutil.copy, ['a'], ['b']))",
    "return_value": "import shutil\ndef f():\n    return shutil.copy",
    "yield_value": "import shutil\ndef f():\n    yield shutil.copy",
    "append_value": "import shutil\nl = []\nl.append(shutil.copy)",
    "setattr_value": "import shutil\nclass C: pass\nsetattr(C, 'w', shutil.copy)",
    "decorator": "import shutil\n@shutil.copy\ndef f(): pass",
    "starred_list": "import shutil\nw = [*[shutil.copy]]",
    "dict_value": "import shutil\nd = {'a': shutil.copy}",
    "conditional": "import shutil\nw = shutil.copy if sys else None",
    "partial": "import shutil, functools\nw = functools.partial(shutil.copy, 'a')",
    "gzipfile_value": "import gzip\nw = [gzip.GzipFile]",
    "fdopen_value": "import os\nw = (os.fdopen,)",
    "os_open_value": "import os\nlist(map(os.open, ['a']))",
    "ambiguous_module_value": "import shutil\nshutil = None\nw = shutil.copy\nw",
    "self_rebound_module_value": "import shutil\nshutil = shutil\nm = [shutil.copy]",
    "star_os_open": "from os import *\nopen('deep/foo.py', flags=577)",
    "star_shutil_rebound": "from shutil import *\nw = copy\nw('a', 'b')",
    "star_shutil_list": "from shutil import *\nl = [copy]\nl[0]('a', 'b')",
    "star_shutil_direct": "from shutil import *\ncopy('a', 'b')",
    "star_tempfile_rebound": "from tempfile import *\nw = NamedTemporaryFile\nw('a')",
}

MUST_PASS = {
    "read_open": "with open('data.txt') as f:\n    f.read()",
    "plain_getattr": "getattr(object(), 'name', None)",
    "getattr_non_writer_module": "import math\ngetattr(math, 'pi')",
    "import_module_other": "import importlib\nm = importlib.import_module('json')",
    "from_other_name": "from shutil import which\nwhich('git')",
    "star_shutil_other_name": "from shutil import *\nwhich('git')",
    "isinstance_check": "import io\nx = isinstance(3, int)",
    "os_path_join": "import os\np = os.path.join('a', 'b')",
}


@pytest.mark.parametrize("shape", sorted(MUST_REFUSE))
def test_an_indirect_writer_form_is_flagged(shape):
    source = (PATH_EDIT + MUST_REFUSE[shape] + "\n").encode()
    assert runtime_shadow_added(None, source) is True


@pytest.mark.parametrize("shape", sorted(MUST_PASS))
def test_ordinary_code_next_to_a_path_edit_is_not_flagged(shape):
    source = (PATH_EDIT + MUST_PASS[shape] + "\n").encode()
    assert runtime_shadow_added(None, source) is False


def test_a_writer_added_after_the_path_edit_is_flagged_too():
    old = (PATH_EDIT).encode()
    new = (PATH_EDIT + "from shutil import copy\ncopy('a', 'b')\n").encode()
    assert runtime_shadow_added(old, new) is True


def test_the_indirect_tables_cover_every_value_writer_of_the_call_detector():
    assert writes._WRITER_VALUES <= indirect.WRITER_ATTRS
    assert writes._WRITE_ATTRS <= indirect.WRITER_ATTRS


def _flagged(body: str) -> bool:
    return runtime_shadow_added(None, (PATH_EDIT + body + "\n").encode())


def test_a_star_imported_writer_is_flagged():
    for call in ("rename('a', 'b')", "replace('a', 'b')", "symlink('a', 'b')", "link('a', 'b')"):
        assert _flagged("from os import *\n" + call) is True, call
    assert _flagged("from os import *\nw = [link]") is True
    assert _flagged("from os import *\nlistdir('.')") is False


def test_a_module_opener_used_as_a_value_is_flagged():
    value = "list(map({}.open, ['deep/x.py'], ['w']))"
    for module in ("io", "codecs", "builtins", "gzip", "bz2", "lzma", "tarfile"):
        assert _flagged(f"import {module}\n" + value.format(module)) is True, module
    assert _flagged("import io\nio.open('data.txt')") is False


_PATH_PREFIX = "import sys\nsys.path.insert(0,'deep')\n"


@pytest.mark.parametrize(
    "shape",
    [
        "from pathlib import Path as P\nw = P.write_text\nw(P('deep/foo.py'),'x')",
        "from pathlib import Path\nw = Path.write_text",
        "from pathlib import Path\nw = Path.write_bytes",
        "from pathlib import Path\nw = Path.open",
        "from pathlib import PurePath as Q\nw = Q.touch",
        "from pathlib import PosixPath\nw = PosixPath.write_text",
        "from pathlib import WindowsPath\nw = WindowsPath.write_bytes",
        "import pathlib\nw = pathlib.Path.write_text",
        "import pathlib as pl\nw = pl.Path.write_bytes",
        "from pathlib import Path\nw = Path('x').write_text",
        "from pathlib import Path\nlist(map(Path.write_text, []))",
        "from pathlib import Path\ng = getattr(Path, 'write_text')",
        "import pathlib\ng = getattr(pathlib.Path, 'open')",
        "from pathlib import Path as P\nAlias = P\nw = Alias.write_text",
        "from pathlib import Path\nA = Path\nB = A\nw = B.write_bytes",
        "import pathlib\nA = pathlib.Path\nw = A.write_bytes",
        "from pathlib import Path\nA = Path\nw = getattr(A, 'write_text')",
        "from pathlib import Path\nA: type = Path\nw = A.touch",
        "from pathlib import Path\nA, = (Path,)\nw = A.write_text",
        "from pathlib import Path\n(A, B) = (Path, 1)\nw = A.write_bytes",
        "from pathlib import Path\nfor A in (Path,):\n    w = A.touch",
        "from pathlib import Path\nA = [Path][0]\nw = A.write_text",
        "from pathlib import Path\nA = Path if 1 else None\nw = A.write_text",
        "import pathlib\nA = getattr(pathlib, 'Path')\nw = A.write_text",
        "from pathlib import Path\nA = (Path)\nw = getattr(A, 'write_bytes')",
        "def f(cls):\n    return cls.write_text",
        "import operator\nfrom pathlib import Path\noperator.attrgetter('write_text')(Path('o'))",
        "import operator\nfrom pathlib import Path\noperator.methodcaller('touch')(Path('o'))",
        "import functools\nw = functools.partial(getattr, Path('o'), 'write_bytes')",
        "from pathlib import Path\nx = f(Path('o'), name='write_text')",
        "w = obj.write_text",
        "import io\nw = io.open\nw('deep/foo.py', 'w')",
        "import io\nw = io.open\nw('f', 'r')\nw('deep/foo.py', 'w')",
        "import io\nw = io.open\nw('f', 'r')\nx = w",
        "from pathlib import Path\nw = Path.write_text\nw(Path('deep/foo.py'), 'x')",
        "import io\nw = io.open\nw = io.open\nw('f', 'r')",
        "from pathlib import Path\nA = 3\nw = A.write_text",
    ],
)
def test_a_pathlib_method_used_as_a_value_is_flagged(shape):
    # ``w`` is used afterwards: a reference nothing uses is allowed (test_candidate_alias_1310).
    assert runtime_shadow_added(None, (_PATH_PREFIX + shape + "\nw\n").encode())


@pytest.mark.parametrize(
    "shape",
    [
        "from pathlib import Path\nw = Path.read_text",
        "from pathlib import Path\nw = Path.exists",
        "from pathlib import Path\nPath('data.txt').read_text()",
        "from pathlib import Path\nPath('data.txt').open()",
        "from pathlib import Path\ng = getattr(Path, 'read_text')",
        "s = 'write_text'\nt = ['touch', 'copy']",
        "def f():\n    '''write_text, then touch'''\n    return 1",
        "from pathlib import Path\nA = Path\nw = A.read_text",
        "from pathlib import Path\norig = Path.write_text",
        "import io\nr = io.open\nr('f', 'r')",
    ],
)
def test_pathlib_reads_are_not_flagged(shape):
    assert not runtime_shadow_added(None, (_PATH_PREFIX + shape + "\n").encode())
