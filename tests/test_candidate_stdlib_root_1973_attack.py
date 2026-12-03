"""#1973 stdlib-name root-gap attacks: compare changed rules against the real git gate."""

import pytest

from tests.test_candidate_stdlib_root_1829 import _gate

BODY = "X = 1\n"


@pytest.mark.parametrize(
    "compiled", ["html.cpython-312.pyc", "html.cpython-312.opt-1.pyc", "html.cpython-312.opt-2.pyc"]
)
def test_pycache_compiled_stdlib_names_are_refused(tmp_path, compiled):
    base = {"pkg/__init__.py": "", "tests/test_probe.py": "def test_x(): pass\n"}
    assert "CANDIDATE_SYS_PATH_MUTATION" in _gate(
        tmp_path, base, {f"pkg/__pycache__/{compiled}": b"compiled"}
    )


@pytest.mark.parametrize(
    "statement", ["from .json import X", "from . import json", "from ..json import X"]
)
def test_relative_imports_do_not_count_as_bare_stdlib_imports(tmp_path, statement):
    base = {"pkg/__init__.py": "", "pkg/json.py": BODY}
    candidate = {"pkg/__init__.py": f"{statement}\n", "pkg/json.py": BODY, "pkg/html.py": BODY}
    assert _gate(tmp_path, base, candidate) == ""


def test_bare_import_inside_regular_package_does_not_expose_sibling(tmp_path):
    files = {"pkg/__init__.py": "", "pkg/other.py": "import json\n"}
    assert _gate(tmp_path, files, {**files, "pkg/json.py": BODY}) == ""


def test_bare_import_from_tests_still_exposes_namespace_package_member(tmp_path):
    base = {"tests/test_x.py": "import json\n", "pkg/other.py": BODY}
    assert "CANDIDATE_SYS_PATH_MUTATION" in _gate(tmp_path, base, {**base, "pkg/json.py": BODY})


@pytest.mark.parametrize(
    "text",
    [
        "print 'x'\n",
        "print 'x'\nimport html\n",
    ],
    ids=["unrelated-syntax-error", "syntax-error-with-bare-import"],
)
def test_unparsable_source_only_blocks_when_regex_finds_relevant_signal(tmp_path, text):
    base = {"tests/data/old.py": text}
    reason = _gate(tmp_path, base, {**base, "pkg/html.py": BODY})
    if "import html" in text:
        assert "CANDIDATE_SYS_PATH_MUTATION" in reason
    else:
        # origin/main refuses this shape; the floor requires retaining that verdict.
        assert "CANDIDATE_SYS_PATH_MUTATION" in reason


@pytest.mark.parametrize(
    ("config", "extra"),
    [
        pytest.param(
            "[pytest]\npython_files = test_*.pyw\n",
            {
                "tests/test_l.pyw": (
                    "import subprocess\nsubprocess.run(['python3','-c','import html'],cwd='pkg')\n"
                )
            },
            id="custom-python-files-pyw-launch",
        ),
        pytest.param(
            "[pytest]\naddopts = --doctest-glob=*.txt\n",
            {
                "docs/t.txt": (
                    ">>> import subprocess\n"
                    ">>> subprocess.run(['python3','-c','import html'],cwd='pkg')\n"
                )
            },
            id="doctest-txt-launch",
        ),
        pytest.param(
            "[pytest]\naddopts = --doctest-glob=*.rst\n",
            {
                "README.rst": (
                    ">>> import os\n>>> os.system('cd pkg && python3 -c \"import html\"')\n"
                )
            },
            id="doctest-rst-launch",
        ),
        pytest.param(
            "[pytest]\npython_files = *\n",
            {
                "tests/check_l": (
                    "import subprocess\nsubprocess.run(['python3','-c','import html'],cwd='pkg')\n"
                )
            },
            id="all-files-extensionless-launch",
        ),
    ],
)
def test_non_python_pytest_sources_fail_closed(tmp_path, config, extra):
    base = {"pytest.ini": config, "pkg/__init__.py": "", **extra}
    assert "CANDIDATE_SYS_PATH_MUTATION" in _gate(tmp_path, base, {"pkg/html.py": BODY})


def test_default_pytest_config_does_not_trigger_unknown_launcher(tmp_path):
    base = {
        "pytest.ini": "[pytest]\naddopts = -q\n",
        "pkg/__init__.py": "",
        "docs/readme.txt": "plain text, no doctests\n",
    }
    assert _gate(tmp_path, base, {"pkg/html.py": BODY}) == ""
