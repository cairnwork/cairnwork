"""Issue #2342: the config key ``import_paths`` is not pytest's ``import_path``.

Only ``import_paths`` ending a word, after no letter or digit, stops matching, and not inside a
str, bytes or f-string literal that is subscripted directly (a slice can cut it down to another
name); every other name holding ``import_path`` stays refused. An escaped newline right before
the key (``"\\nimport_paths"``) is still refused: a known false refusal, left on the safe side.
The first cases use the #1779 harness: the base carries ``import inspect``, so only the
statement check decides. The last ones bind an alias in the base, which the candidate only uses.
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
] + [
    "import pydoc\n" + line + "\n"
    for line in (
        "f = pydoc.locate('_pytest.pathlib.import_paths'[:-1])",
        "f = pydoc.locate(f'_pytest.pathlib.import_paths'[:-1])",
        "f = pydoc.locate(b'_pytest.pathlib.import_paths'[:-1].decode())",
        "f = pydoc.locate('_pytest.pathlib.import_paths x'[:-3])",
        'f = pydoc.locate("_pytest.pathlib.import_paths\'"[:-2])',
        "f = pydoc.locate('_pytest.pathlib.import_paths\"'[:-2])",
        "f = pydoc.locate('_pytest.pathlib.import_paths-\"-'[:-4])",
        "f = pydoc.locate(\"_pytest.pathlib.import_paths''\"[:-3])",
        "f = pydoc.locate(f'_pytest.pathlib.import_paths{\"\"}'[:-1])",
        "f = pydoc.locate(f\"_pytest.pathlib.import_paths{x['a']}\"[:-2])",
    )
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
    "run(import_paths='[]')\n",
    "import_paths = '[]'\n",
    "v = cfg.get(import_paths, '[]')\n",
    "assert task.import_paths == '[src]'\n",
    "v = normalize_import_paths('[a]')\n",
    "print(task.import_paths, '[core]')\n",
    "v = json.dumps(import_paths) + '[x]'\n",
    "v = args.import_paths or '[]'\n",
    "text = 'import_paths = \"[src]\"'\n",
    "def g(import_paths, sep='['):\n    return None\n",
    "'''import_paths: see '[core]' table.'''\n",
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


GROWTH_LIMIT = 10  # linear is about 4, quadratic about 16


def _growth(work, small: int, runs: int = 3) -> float:
    """Best time of ``work(4 * small)`` over best time of ``work(small)``; a busy machine slows
    both alike. One warm-up call first so imports and caches do not land on the short side."""
    import time

    work(small // 4)

    def best(size: int) -> float:
        times = []
        for _ in range(runs):
            started = time.perf_counter()
            work(size)
            times.append(time.perf_counter() - started)
        return min(times)

    return best(small * 4) / max(best(small), 1e-6)


@pytest.mark.parametrize(
    "make",
    [
        lambda n: "x = '" + "import_paths " * n + "'\n",  # one long line
        lambda n: "x = [\n" + "import_paths,\n" * n + "]\n",  # short lines unparse into one
    ],
    ids=["one-line", "many-lines"],
)
def test_the_config_key_check_is_not_quadratic(make):
    from cairnwork.candidate_statements import machinery_changed
    from cairnwork.candidate_sys_path import (
        _MACHINERY_WORDS,
        _REACH_WORDS,
        DYNAMIC_ACCESS_DENYLIST,
    )

    def work(n: int) -> None:
        source = make(n).encode()
        machinery_changed(None, source, _MACHINERY_WORDS, _REACH_WORDS, DYNAMIC_ACCESS_DENYLIST)

    assert _growth(work, small=2000) < GROWTH_LIMIT
