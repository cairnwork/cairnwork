"""#1948 (Codex round 2): a ``HELD`` name taken from another module stays a path write.

Moved out of ``test_candidate_stdlib_root_loose_1948`` (file size cap); nothing changed."""

import pytest

from cairnwork.candidate_path_write import writes_import_path
from cairnwork.sys_path_names import HELD
from tests.test_candidate_stdlib_root_1829 import _gate
from tests.test_candidate_stdlib_root_loose_1948 import _case

# every name sys_path_names.HELD lists, taken from another module in any ``from`` form or as an
# attribute: the holder may be sys, os or an import-system module under that name (Codex round 2)
HELD_NAMES = sorted(HELD)
HELD_SHAPES = [
    "from random import {n}\n",
    "from random import _{n}\n",
    "from logging import {n} as a\n",
    "from logging import _{n} as a\n",
    "from . import {n}\n",
    "from .x import _{n} as a\n",
    "import logging\nx = logging.{n}\n",
    "import logging\nx = logging._{n}\n",
]


@pytest.mark.parametrize("name", HELD_NAMES)
@pytest.mark.parametrize("shape", HELD_SHAPES)
def test_detector_flags_held_names_from_another_module(shape, name):
    assert writes_import_path(shape.format(n=name).encode()) is True


@pytest.mark.parametrize("kind", ["MODIFY", "ADD"])
@pytest.mark.parametrize("name", HELD_NAMES)
@pytest.mark.parametrize("shape", HELD_SHAPES[1::3])
def test_held_name_already_in_the_tree_stays_refused(tmp_path, kind, shape, name):
    base, cand = _case(kind, "types", {"tools/run.py": shape.format(n=name)})
    assert "CANDIDATE_SYS_PATH_MUTATION" in _gate(tmp_path, base, cand)


@pytest.mark.parametrize(
    "source",
    [
        'from random import _os as o\no.environ["PYTHONPATH"] = "pkg"\n',
        "from random import _os as o\no.environ[k] = v\n",
        "from logging import sys as s\ns.path.append(1)\n",
        "from tempfile import _os\n_os.environ.update(x)\n",
        "import logging\nlogging.os.environ[k] = v\n",
        "import random\nrandom._os.putenv('PYTHONPATH', 'x')\n",
        "from random import _os as o\nfrom os import path\no.system('x')\n",
    ],
    ids=[
        "random-os-env",
        "random-os-dynamic",
        "logging-sys",
        "tempfile-os",
        "attr-os",
        "attr-putenv",
        "mixed",
    ],
)
def test_alias_of_os_or_sys_through_another_module_is_a_write(source):
    assert writes_import_path(source.encode()) is True
