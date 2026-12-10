"""Shared helpers for the #2044 doctest launch gate attacker round (split from one file)."""
# ruff: noqa: E501

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_candidate_doctest_redesign_2044 import ADD, BLOCK, PATHEDIT, _gate  # noqa: E402,F401

PLUG = "def pytest_configure(config):\n    config.option.doctestmodules = True\n"
SET = "def go(config):\n    config.option.doctestglob = ['*.md']\n"
HELPER = "X = 1\n"
CONCAT = "'--doc' + 'testmodules'"
GLOB = "'doc' + 'testglob'"
INI = "[pytest]\naddopts = --doctestmodules\n"


def _h(name, params, *body):
    return f"def {name}({params}):\n" + "".join(f"    {line}\n" for line in body)


def addon(*body):
    return _h("pytest_addoption", "parser", *body)


def header(*body):
    return _h("pytest_report_header", "config", *body)


def _c(id_, files):
    return pytest.param(files, id=id_)


def _conf(id_, text, **more):
    return _c(id_, {"conftest.py": text, **more})
