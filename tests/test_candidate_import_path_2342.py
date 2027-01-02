"""Issue #2342: ``import_path`` (pytest's function) matches as a whole name, not as a substring.

Same harness as the #1779 cases: the base carries ``import inspect``, so only the statement check
decides.
"""

import pytest
from test_candidate_machinery_words_1779 import _verdict

MUST_BLOCK = [
    "m = import_path(p)\n",
    "m = pathlib.import_path(p, root=r)\n",
    "f = mod.import_path\n",
    "from _pytest.pathlib import import_path\n",
    "from _pytest.pathlib import import_path as ip\n",
    "from compat import thing as import_path\n",
    "def import_path(p):\n    return p\n",
    "def g(import_path):\n    return 1\n",
    "run(import_path=p)\n",
    "match obj:\n    case object(import_path=f):\n        pass\n",
    "n = 'import_path'\n",
    "n = b'import_path'\n",
    "n = '_pytest.pathlib.import_path'\n",
    "n = '_pytest.pathlib:import_path'\n",
    "v = getattr(obj, 'import_path')\n",
]

MUST_PASS = [
    "imports = core.get('import_paths', [])\n",
    "raise ValueError('core.import_paths must be a list of strings')\n",
    "import_paths = []\n",
    "paths = task.import_paths\n",
    "run(import_paths=paths)\n",
    "def g(import_paths):\n    return 1\n",
    "v = getattr(task, 'import_paths')\n",
    "from compat import normalize_import_paths\n",
]


@pytest.mark.parametrize("added", MUST_BLOCK)
def test_import_path_by_name_stays_refused(tmp_path, added):
    assert _verdict(tmp_path, "", added) == "CANDIDATE_SYS_PATH_MUTATION"


@pytest.mark.parametrize("added", MUST_PASS)
def test_longer_name_holding_import_path_is_not_refused(tmp_path, added):
    assert _verdict(tmp_path, "", added) is None
