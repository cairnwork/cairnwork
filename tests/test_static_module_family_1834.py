"""#1834 review round 2: module-level hooks and files the .py-only resolver cannot see."""

import pytest

from cairnwork.static_module import is_static, static_closure

DUNDER = [
    "def __getattr__(name):\n    return 1\n",
    "def __dir__():\n    return []\n",
    "class __X:\n    pass\n",
    "async def __getattr__(name):\n    return 1\n",
]
COOKIE = [
    b"# -*- coding: utf-7 -*-\nX = 1\n",
    b"#!/usr/bin/env python\n# coding=utf-7\nX = 1\n",
    b"# vim: set fileencoding=latin-1 :\nX = 1\n",
    b"# coding: utf-8\nX = 1\n",
]


@pytest.mark.parametrize("src", DUNDER)
def test_dunder_named_definition_is_dynamic(src):
    assert is_static(src.encode())[0] is False


@pytest.mark.parametrize("src", COOKIE)
def test_a_coding_cookie_is_dynamic(src):
    assert is_static(src)[0] is False


def test_a_comment_that_merely_names_coding_later_is_static():
    assert is_static(b"X = 1\n\n\n# coding: utf-8\n")[0] is True


def _closure(start, files):
    return static_closure(start, frozenset(files), lambda p: files.get(p, b"X = 1\n"))


OPAQUE = [
    {"tests/helper.pyc": b""},
    {"tests/helper.cpython-312-darwin.so": b""},
    {"tests/helper.pyd": b""},
    {"tests/helper": b"../real"},  # a symlink named like the module (file or directory)
]


@pytest.mark.parametrize("extra", OPAQUE)
def test_an_import_naming_an_opaque_base_entry_is_not_static(extra):
    files = {"tests/test_x.py": b"import helper\n", **extra}
    assert _closure("tests/test_x.py", files) is False


def test_a_symlinked_package_directory_is_not_static():
    files = {"tests/test_x.py": b"import pkg.mod\n", "tests/pkg": b"../realpkg"}
    assert _closure("tests/test_x.py", files) is False


def test_from_import_of_a_symlinked_name_is_not_static():
    files = {"tests/test_x.py": b"from pkg import mod\n", "tests/pkg": b"../realpkg"}
    assert _closure("tests/test_x.py", files) is False


def test_plain_helper_with_unrelated_entries_stays_static():
    files = {
        "tests/test_x.py": b"import helper\n",
        "tests/helper.py": b"X = 1\n",
        "tests/helper_data.json": b"{}",
        "tests/data/blob.bin": b"",
    }
    assert _closure("tests/test_x.py", files) is True


def test_a_pycache_bytecode_of_a_relative_import_is_not_static():
    files = {
        "tests/pkg/__init__.py": b"X = 1\n",
        "tests/pkg/t.py": b"from . import helper\n",
        "tests/pkg/__pycache__/helper.cpython-312.pyc": b"",
    }
    assert _closure("tests/pkg/t.py", files) is False


CR_COOKIE = [
    b"\r# coding: utf-7\rX = 1\r",
    b"\r\n# coding: utf-7\r\nX = 1\r\n",
    b"# x\r# coding=utf-7\rX = 1\r",
    b"\n\r# coding: utf-7\nX = 1\n",
]


@pytest.mark.parametrize("src", CR_COOKIE)
def test_a_cookie_after_cr_or_mixed_line_ends_is_dynamic(src):
    assert is_static(src)[0] is False


def test_pycache_with_a_static_sibling_and_package_init_is_not_static():
    files = {
        "tests/__init__.py": b"X = 1\n",
        "tests/helper.py": b"X = 1\n",
        "tests/__pycache__/helper.cpython-312.pyc": b"",
        "tests/test_x.py": b"from . import helper\n",
    }
    assert _closure("tests/test_x.py", files) is False
