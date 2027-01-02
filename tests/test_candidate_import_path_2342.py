"""Issue #2342: the config key ``import_paths`` is not pytest's ``import_path``.

Only ``import_paths`` ending a word, after no letter or digit, stops matching, and not inside a
literal that is subscripted directly; every other name holding ``import_path`` stays refused. An
escaped newline right before the key (``"\\nimport_paths"``) is still refused: a known false
refusal, left on the safe side. The first cases use the #1779 harness: the base carries
``import inspect``, so only the statement check decides. The last ones bind an alias in the base,
which the candidate only uses.
"""

import pytest
from conftest import git
from test_candidate_machinery_words_1779 import HEAD, NAME, TAIL, _verdict

from cairnwork.candidate_sys_path import refuse_new_sys_path_mutation
from cairnwork.workspace import CandidateRejected

HELPER = "pkg/helper.py"
IMP = "from _pytest.pathlib import import_path"
AS_PRIVATE = {HELPER: f"{IMP} as _import_path\n"}
AS_PUBLIC = {HELPER: f"{IMP} as my_import_path\n"}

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
    "import_paths_x(p)\n",
    "import_pathsx(p)\n",
    "import_paths2(p)\n",
    "m = helper.import_pathss\n",
    "m = pyimport_paths(p)\n",  # holds the separate word pyimport
    "m = import_paths\u00e9(p)\n",
    "m = x1import_paths(p)\n",
    "m = \u00e9import_paths(p)\n",
    "import pydoc\nf = pydoc.locate('_pytest.pathlib.import_paths'[:-1])\n",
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
    "v = normalize_import_paths(p)\n",
    "v = task['import_paths'][0]\n",
]


@pytest.mark.parametrize("added", MUST_BLOCK)
def test_import_path_by_name_stays_refused(tmp_path, added):
    assert _verdict(tmp_path, "", added) == "CANDIDATE_SYS_PATH_MUTATION"


@pytest.mark.parametrize("added", MUST_PASS)
def test_longer_name_holding_import_path_is_not_refused(tmp_path, added):
    assert _verdict(tmp_path, "", added) is None


# (base files, base lines of the judged file, added lines): main refused each one.
BASE_BOUND = {
    "helper-alias": (AS_PRIVATE, "", "from pkg.helper import _import_path\nm = _import_path(x)\n"),
    "same-file-alias": ({}, f"{IMP} as _import_path\n", "m = _import_path(x)\n"),
    "assigned-alias": ({}, f"{IMP}\nmy_import_path = import_path\n", "m = my_import_path(x)\n"),
    "helper-star": (AS_PUBLIC, "", "from pkg.helper import *\nmy_import_path(x)\n"),
    "package-star": (
        {"pkg/sub/__init__.py": f"{IMP} as my_import_path\n__all__ = ['my_import_path']\n"},
        "",
        "from pkg.sub import *\nmy_import_path(x)\n",
    ),
    "star-in-base": (AS_PUBLIC, "from pkg.helper import *\n", "my_import_path(x)\n"),
    "alias-as-value": ({}, f"{IMP} as _import_path\n", "f = _import_path\n"),
    "module-attribute": (AS_PRIVATE, "from pkg import helper\n", "f = helper._import_path\n"),
    "getattr-string": (
        AS_PUBLIC,
        "from pkg import helper\n",
        "f = getattr(helper, 'my_import_path')\n",
    ),
    "locate-string": (
        AS_PRIVATE,
        "import pydoc\n",
        "f = pydoc.locate('pkg.helper._import_path')\n",
    ),
    "getmodule": (
        {HELPER: f"{IMP} as _import_path\ndef obj():\n    pass\n"},
        "from pkg.helper import obj\n",
        "f = inspect.getmodule(obj)._import_path\n",
    ),
}


@pytest.mark.parametrize(("files", "base_extra", "added"), BASE_BOUND.values(), ids=BASE_BOUND)
def test_use_of_a_longer_name_bound_in_the_base_stays_refused(tmp_path, files, base_extra, added):
    git(tmp_path, "init", "-q")
    git(tmp_path, "config", "user.email", "a@b")
    git(tmp_path, "config", "user.name", "a")
    main = HEAD + base_extra + TAIL
    for name, text in {"pkg/__init__.py": "", NAME: main, **files}.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-qm", "base")
    base = git(tmp_path, "rev-parse", "HEAD")
    (tmp_path / NAME).write_text(main + added)
    git(tmp_path, "commit", "-qam", "candidate")
    cand = git(tmp_path, "rev-parse", "HEAD")
    with pytest.raises(CandidateRejected) as err:
        refuse_new_sys_path_mutation(tmp_path, base, cand, [NAME])
    assert err.value.code == "CANDIDATE_SYS_PATH_MUTATION"
