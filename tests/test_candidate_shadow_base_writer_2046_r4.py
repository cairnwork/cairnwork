"""#2046 round 4: pytest addopts written in quoted or list form must be read like the plain
form: an argument file or a glued ``-c`` hidden inside a toml list is still refused."""

import pytest
from test_candidate_shadow_base_writer_2046_r3 import _base, _t
from test_candidate_shadow_base_writer_2046_selfattack import _gate

M = "X = 2\n"
PP = '[project]\nname = "p"\ndependencies = ["requests"]\n'
ARGS = {"args.txt": "-o\npythonpath=vendor\n"}


def _cfg(name, text, extra=None):
    return {
        **_base(_t("requests"), ["requests"], writer="X = 1\n"),
        name: text,
        **(extra or {}),
    }


def _toml(addopts, table="[tool.pytest.ini_options]"):
    return PP + f"{table}\naddopts = {addopts}\n"


BLOCK = {
    "F1": ("pyproject.toml", _toml('["-k", "@args.txt"]')),
    "F9": ("pyproject.toml", _toml('"-k @args.txt"')),
    "F10": ("pyproject.toml", _toml('["-k=@args.txt"]')),
    "F11": ("pyproject.toml", _toml('["-k @args.txt"]')),
    "F12": ("pyproject.toml", _toml('["-m", "@args.txt"]')),
    "F13": ("tox.ini", "[testenv]\ncommands = pytest {posargs:-k @args.txt}\n"),
    "C1f": ("pyproject.toml", _toml('["@args.txt"]')),
    "C1g": ("pyproject.toml", _toml('["@args.txt"]', "[tool.pytest]")),
    "C1q": ("pyproject.toml", _toml("['\"@args.txt\"']")),
}


@pytest.mark.parametrize("key", list(BLOCK))
def test_a_hidden_argument_file_that_exists_is_refused(tmp_path, key):
    name, text = BLOCK[key]
    base = _cfg(name, text)
    assert _gate(tmp_path, base, {**ARGS, "vendor/requests.py": M}) != ""


@pytest.mark.parametrize("item", ['"-cfoo.ini"', '"-ofoo=1"'], ids=["C1m", "glued-o"])
def test_a_glued_config_flag_in_a_list_is_refused(tmp_path, item):
    base = _cfg("pyproject.toml", _toml(f"[{item}]"))
    assert _gate(tmp_path, base, {"vendor/requests.py": M}) != ""


def test_a_filter_expression_without_a_file_still_passes(tmp_path):
    base = _cfg("pyproject.toml", _toml('["-k", "@smoke"]'))
    assert _gate(tmp_path, base, {"vendor/requests.py": M}) == ""
