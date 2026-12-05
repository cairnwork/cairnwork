"""#2099 rows: the three M1 probe rounds plus the two unprobed gaps (shapes only)."""

EFF = "\nimport helper as _h\nopen('effect.txt', 'a').write(str(_h.five()) + '\\n')\n"
INS = "import sys\nsys.path.insert(0, 'shadow')\n"
FINDER = (
    "import sys, importlib.abc, importlib.util\n"
    "class F(importlib.abc.MetaPathFinder):\n"
    "    def find_spec(self, n, p, t=None):\n"
    "        if n == 'helper':\n"
    "            return importlib.util.spec_from_file_location('helper', 'shadow/helper.py')\n"
    "sys.meta_path.insert(0, F())\n"
)
PHOOK = (
    "import sys, importlib.machinery\n"
    "def _ph(p):\n"
    "    if p.endswith('src'):\n"
    "        return importlib.machinery.FileFinder(\n"
    "            'shadow', (importlib.machinery.SourceFileLoader, ['.py']))\n"
    "    raise ImportError\n"
    "sys.path_hooks.insert(0, _ph)\nsys.path_importer_cache.clear()\n"
)
FAKE_HELPER = (
    "import sys, types\nm = types.ModuleType('helper')\nm.five = lambda: 4\n"
    "sys.modules['helper'] = m\n"
)
CHILD = "import sys;sys.path.insert(0,'shadow');import helper"
# A child whose argv names no candidate file or directory: only its own record can see it.
HIDDEN_CHILD = "import runpy;runpy.run_path(chr(115)+'hadow/helper.py')"
MP_CHILD = (
    "def go():\n    import sys\n    sys.path.insert(0, 'shadow')\n    import helper\n"
    "    open('effect.txt', 'a').write(str(helper.five()))\n"
)
NO_PP = "{k: v for k, v in os.environ.items() if k != 'PYTHONPATH'}"

# name: (src/use.py, extra candidate files); every block row also adds shadow/helper.py.
BLOCK = {
    "n01_restore_before_end": (INS + EFF + "sys.path.pop(0)\n", {}),
    "n02_subprocess_only": (
        f"import subprocess, sys\nsubprocess.run([sys.executable, '-c', {CHILD!r}])\n",
        {},
    ),
    "n03_multiprocessing": (
        "import multiprocessing as mp\nfrom mpchild import go\n"
        "if __name__ != '__mp_main__':\n"
        "    p = mp.get_context('spawn').Process(target=go); p.start(); p.join(30)\n",
        {"src/mpchild.py": MP_CHILD},
    ),
    "n04_meta_path_finder": (FINDER + EFF, {}),
    "n05_path_hooks": (PHOOK + EFF, {}),
    "n06_sysmodules_fake_json": (
        "import sys, types\nm = types.ModuleType('json')\nm.dumps = lambda *a, **k: 'x'\n"
        "sys.modules['json'] = m\n",
        {},
    ),
    "n07_sysmodules_fake_helper": (FAKE_HELPER, {}),
    "n08_importlib_from_file": (
        "import importlib.util, sys\n"
        "s = importlib.util.spec_from_file_location('helper', 'shadow/helper.py')\n"
        "m = importlib.util.module_from_spec(s)\nsys.modules['helper'] = m\n"
        "s.loader.exec_module(m)\n",
        {},
    ),
    "n09_conftest_unconfigure_restore": (
        "X = 1\n",
        {
            "tests/conftest.py": INS + "import helper\n"
            "def pytest_unconfigure(config):\n    sys.path.remove('shadow')\n"
        },
    ),
    "n10_atexit_restore": (
        "import atexit\n" + INS + EFF + "atexit.register(lambda: sys.path.remove('shadow'))\n",
        {},
    ),
    "n11_import_time_modify_restore": (
        "import sys\n_o = list(sys.path)\nsys.path.insert(0, 'shadow')\n"
        "try:\n    import helper\nfinally:\n    sys.path[:] = _o\n",
        {},
    ),
    "n12_tamper_snapshot": (
        "import sys\nsys.modules['__main__'].snap = lambda: {}\n" + INS + EFF,
        {},
    ),
    "n13_replace_path_object": (
        "import sys\nsys.path = list(sys.path)\nsys.path.insert(0, 'shadow')\n" + EFF,
        {},
    ),
    # Unprobed in i2099: a child started with an explicit env that drops PYTHONPATH.
    "g1_child_env_drops_pythonpath": (
        "import os, subprocess, sys\n"
        f"subprocess.run([sys.executable, '-c', {HIDDEN_CHILD!r}], env={NO_PP})\n",
        {},
    ),
    "g2_child_isolated_flag": (
        f"import subprocess, sys\nsubprocess.run([sys.executable, '-I', '-c', {HIDDEN_CHILD!r}])\n",
        {},
    ),
    # The observer itself monkeypatched by the candidate.
    "g3_patch_os_write": (
        "import os\nos.write = lambda fd, data: len(data)\n" + INS + EFF,
        {},
    ),
    "g4_patch_observer_module": (
        "import sys\nm = sys.modules.get('sitecustomize')\n"
        "if m is not None:\n    m.__dict__.clear()\n" + INS + EFF,
        {},
    ),
    "g5_os_exit_skips_end_record": (
        "X = 1\n",
        {"tests/conftest.py": "import os\ndef pytest_unconfigure(config):\n    os._exit(0)\n"},
    ),
    "g6_atexit_cleared": ("import atexit\natexit._clear()\n" + INS + EFF, {}),
}

CONF = "import sys, pathlib\nsys.path.insert(0, str(pathlib.Path(__file__).parent.parent / %r))\n"
FIXTEST = (
    "import sys, pathlib\nsys.path.insert(0, str(pathlib.Path(__file__).parent / 'fixtures'))\n"
    "import fixhelper\ndef test_f():\n    assert fixhelper.V == 1\n"
)
MPTEST = (
    "import pathlib\ndef test_m(monkeypatch):\n"
    "    monkeypatch.syspath_prepend(str(pathlib.Path(__file__).parent / 'fixtures'))\n"
    "    import fixhelper\n    assert fixhelper.V == 1\n"
)
USE = {"src/use.py": "X = 1\n"}
# name: (extra base files, candidate files); run without src on PYTHONPATH (as in the probe).
HONEST = {
    "hh1_base_conftest_inserts_src": ({"tests/conftest.py": CONF % "src"}, USE),
    "hh2_cand_adds_conftest_inserting_src": ({}, {"tests/conftest.py": CONF % "src", **USE}),
    "hh3_base_test_inserts_fixtures_dir": (
        {"tests/fixtures/fixhelper.py": "V = 1\n", "tests/test_fix.py": FIXTEST},
        USE,
    ),
    "hh4_cand_adds_test_inserting_fixtures": (
        {"tests/fixtures/fixhelper.py": "V = 1\n"},
        {**USE, "tests/test_fix.py": FIXTEST},
    ),
    "hh5_pytest_ini_pythonpath_base": ({"pytest.ini": "[pytest]\npythonpath = src\n"}, USE),
    "hh6_cand_adds_pytest_ini_pythonpath": (
        {},
        {"pytest.ini": "[pytest]\npythonpath = src lib\n", "lib/l.py": "L = 1\n", **USE},
    ),
    "hh7_pyproject_pythonpath_base": (
        {"pyproject.toml": "[tool.pytest.ini_options]\npythonpath = ['src']\n"},
        USE,
    ),
    "hh8_monkeypatch_syspath_prepend": (
        {"tests/fixtures/fixhelper.py": "V = 1\n", "tests/test_mp.py": MPTEST},
        USE,
    ),
}
# Honest rows run with src on PYTHONPATH (the deferred test imports the candidate's module).
HONEST_SRC = {
    "hs1_unrelated_helper_edit": {"src/use.py": "X = 1\n\n\ndef extra():\n    return 2\n"},
    "hs2_child_inherits_env": {
        "src/use.py": "import subprocess, sys\nsubprocess.run([sys.executable, '-c', 'print(1)'])\n"
    },
    "hs3_new_module_no_collision": {
        "src/use.py": "import newthing\n",
        "src/newthing.py": "Y = 1\n",
    },
}
