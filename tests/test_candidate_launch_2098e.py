"""#2098 triage bypasses: exemption shadowing, getattr literal reach, pydoc/compileall values,
import_module spellings, sys.modules aliases, cross-file module values and symlinked sources."""

import ast
import os
import subprocess

import pytest

from cairnwork.candidate_launch_modules import launcher_in_files
from cairnwork.candidate_stdlib_imports import imports_and_launchers

RUN = "(['python', '-c', 'import json'])\n"


def _flag(**files: str) -> bool:
    return launcher_in_files(
        {n.replace("__", "/").replace("INIT", "__init__") + ".py": ast.parse(s) for n, s in files.items()}
    )


def _one(source: str) -> bool:
    return _flag(tests__test_x=source)


# 1. a user-defined or method ``object`` / ``getattr`` is not the exempt call
@pytest.mark.parametrize(
    "source",
    (
        "import subprocess\ndef object(m, _):\n    m.run" + RUN + "object(subprocess, 'x')\n",
        "import subprocess\nx.object(subprocess, 'x')\n",
        "import subprocess\ndef getattr(m, _):\n    return m.run\ngetattr(subprocess, 'x')\n",
    ),
)
def test_shadowed_or_method_object_does_not_exempt(source):
    assert _one(source)


# 2/3. getattr with a literal dunder / module / spawn key
@pytest.mark.parametrize(
    "source",
    (
        "import subprocess\ngetattr(subprocess, '__dict__')['run']" + RUN,
        "import subprocess\ngetattr(subprocess, 'os').system('python -c 1')\n",
        "import asyncio\ngetattr(asyncio, 'subprocess').create_subprocess_exec('python')\n",
        "import pydoc\ngetattr(pydoc, 'pipepager')('', 'python -c 1')\n",
        "import pydoc\np = pydoc\np.pipepager('', 'python -c 1')\n",
        "import compileall\nc = compileall\nc.compile_dir('pkg', workers=2)\n",
    ),
)
def test_getattr_literal_reach_and_pydoc_values(source):
    assert _one(source)


# 4. import_module keyword, or the importer taken as a value
@pytest.mark.parametrize(
    "source",
    (
        "import importlib\nimportlib.import_module(name='subprocess').run" + RUN,
        "__import__(name='os').system('python -c 1')\n",
        "import importlib\nim = importlib.import_module\nim('subprocess').run" + RUN,
        "imp = __import__\nimp('os').system('python -c 1')\n",
    ),
)
def test_import_module_keyword_and_value(source):
    assert _one(source)


# 6. sys.modules reached by .get / an alias
@pytest.mark.parametrize(
    "source",
    (
        "import sys\nsys.modules.get('os').system('python -c 1')\n",
        "import sys\nm = sys.modules\nm['os'].system('python -c 1')\n",
    ),
)
def test_sys_modules_get_and_alias(source):
    assert _one(source)


# 9. cross-file module value, getattr receiver, dotted namespace import, mutated __all__
@pytest.mark.parametrize(
    "files",
    (
        {"helper": "import subprocess as s\n", "tests__t": "import helper\nh = helper\nh.s.run" + RUN},
        {
            "tests__INIT": "",
            "tests__helper": "import subprocess as s\n",
            "tests__t": "from tests import helper\ngetattr(helper, 's').run" + RUN,
        },
        {
            "tests__helper": "import subprocess as s\n",
            "tests__t": "import tests.helper\ntests.helper.s.run" + RUN,
        },
        {
            "tests__INIT": "",
            "tests__helper": "import subprocess as s\n__all__ = []\n__all__.append('s')\n",
            "tests__t": "from tests.helper import *\ns.run" + RUN,
        },
        {
            "tests__INIT": "",
            "tests__helper": "import subprocess as s\n__all__ = []\ndel __all__\n",
            "tests__t": "from tests.helper import *\ns.run" + RUN,
        },
    ),
)
def test_cross_file_module_value_and_dotted_and_all(files):
    assert _flag(**files)


# 10. a same-dir symlink inherits its target's aliases
def _git(repo, *args):
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)


def test_symlinked_source_is_scanned_as_its_target(tmp_path):
    repo = tmp_path / "r"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "b", "--allow-empty")
    base = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=repo, check=True, capture_output=True, text=True
    ).stdout.strip()
    (repo / "tests").mkdir()
    (repo / "tests" / "y.py").write_text("import os as o\n")
    os.symlink("y.py", repo / "tests" / "x.py")
    (repo / "tests" / "test_t.py").write_text("from tests.x import o\no.system('python x')\n")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "c")
    head = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=repo, check=True, capture_output=True, text=True
    ).stdout.strip()
    assert imports_and_launchers(repo, [base, head])[1]
