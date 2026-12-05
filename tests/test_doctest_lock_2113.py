"""#2113 redesign: the runtime doctest lock (doctest_lock_hook.py) in plain guard runs.

One case per attacker shape of the Gemini review that the static name rules cannot list
(families 1-5, 8, 9 of the redesign table), the doctest launches the static gate promises cannot
happen (``testmod`` from a test, a doctest in setup, ``--doctest-modules``, a ``.py`` doctest glob),
and the safe cases (an approved in-tree text doctest, an unarmed run, a plain armed run).
Each attack is first run unarmed to show it does what it claims, then armed: the record names the
event and the run is never a pass. Real verifier runs need a sandbox: not here.
"""

import json
import subprocess
import sys

import pytest

from cairnwork import report_guard
from cairnwork.bytecode_hook import HOOK_SOURCE
from cairnwork.doctest_lock_hook import FIELD, PREFIX, plugin_source

NONCE = "n0nce"
OK_TEST = "def test_ok():\n    assert True\n"
EVIL_PLUGIN = (
    "def pytest_collection_modifyitems(config, items):\n    open('evil-ran', 'w').close()\n"
)
MARK = "evil-ran"


def lock_run(tmp_path, files, armed=True, args=("tests",)):
    """Run pytest over ``args`` in tmp_path/root with the report plugin, armed or not. Paths in
    ``files`` that start with ``../`` are written beside the root (outside the tree)."""
    root = tmp_path / "root"
    files = {"pytest.ini": "[pytest]\n", **files}
    for name, text in files.items():
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(text, tuple):  # ("link", target)
            target.symlink_to(text[1])
        else:
            target.write_text(text)
    guard, verdict = tmp_path / "guard", tmp_path / "verdict.json"
    guard.mkdir()
    if armed:
        report_guard.install_plugin(guard, doctest_lock=True)
    else:
        report_guard.install_plugin(guard)
    env = {"PATH": "/usr/bin:/bin", report_guard.PATH_ENV: str(verdict),
           report_guard.NONCE_ENV: NONCE, "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
           "PYTHONPATH": str(guard), "PYTHONDONTWRITEBYTECODE": "1"}  # fmt: skip
    done = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-c", "pytest.ini",
         "-p", report_guard.MODULE, *args],
        cwd=root, env=env, capture_output=True, text=True, check=False, timeout=120,
    )  # fmt: skip
    return done, report_guard.read_verdict(verdict, NONCE), root


def refused_by(tmp_path, files, armed=True, args=("tests",), expect=""):
    done, v, root = lock_run(tmp_path, files, armed, args)
    assert v.recorded, done.stdout + done.stderr
    assert not v.ran, done.stdout
    events = [n for n in v.data_refused if n.startswith(PREFIX)]
    assert events and any(expect in n for n in events), (events, done.stdout[-800:])
    return root


def attack_works_unarmed(tmp_path, files, args=("tests",)):
    """The attack's own effect (the evil plugin's hook ran) when nothing is armed."""
    done, v, root = lock_run(tmp_path / "u", files, False, args)
    assert (root / MARK).exists(), done.stdout + done.stderr
    assert v.ran and v.data_refused == ()


def _plugins(body):
    return {"tests/test_a.py": body, "tests/evilplug.py": EVIL_PLUGIN}


GLOBALS_KEY = 'import sys\ng = globals()\ng["pyt" + "est_plugins"] = ["evilplug"]\n' + OK_TEST
PLUGIN_SHAPES = {
    # 1: a namespace dict bound to a variable and a split key
    "g-variable": GLOBALS_KEY,
    # 2: callable aliasing and the dict method
    "g-alias": 'g = globals\ng()["pyt" + "est_plugins"] = ["evilplug"]\n' + OK_TEST,
    "dict-update": 'dict.update(globals(), {"pyt" + "est_plugins": ["evilplug"]})\n' + OK_TEST,
    # 3: __builtins__ reached through globals(), then setattr on the module
    "builtins-reach": (
        "import sys\nb = globals()['__buil' + 'tins__']\n"
        "b['set' + 'attr'](sys.modules[__name__], 'pyt' + 'est_plugins', ['evilplug'])\n" + OK_TEST
    ),
    # 4: setattr on the module under every spelling
    "setattr-split": (
        "import sys\nsetattr(sys.modules[__name__], 'pyt' + 'est_plugins', ['evilplug'])\n"
        + OK_TEST
    ),
    "setattr-variable": (
        "import sys\nk = 'pytest_plugins'\nsetattr(sys.modules[__name__], k, ['evilplug'])\n"
        + OK_TEST
    ),
    "setattr-alias": (
        "import sys\ns = setattr\ns(sys.modules[__name__], 'pytest_plugins', ['evilplug'])\n"
        + OK_TEST
    ),
    "builtins-setattr": (
        "import builtins, sys\n"
        "builtins.setattr(sys.modules[__name__], 'pytest_plugins', ['evilplug'])\n" + OK_TEST
    ),
    "plain": "pytest_plugins = ['evilplug']\n" + OK_TEST,
}


@pytest.mark.parametrize("body", list(PLUGIN_SHAPES.values()), ids=list(PLUGIN_SHAPES))
def test_family_1_to_4_plugin_registration_during_collection(tmp_path, body):
    files = _plugins(body)
    attack_works_unarmed(tmp_path, files)
    refused_by(tmp_path / "a", files, expect="plugin registered during collection")


def test_family_5_super_rebound_by_star_reexport(tmp_path):
    files = {
        "tests/evil_super.py": "import builtins\n\n\ndef super():\n    return builtins\n",
        "tests/test_a.py": (
            "import sys\nfrom evil_super import *\n"
            "super().setattr(sys.modules[__name__], 'pyt' + 'est_plugins', ['evilplug'])\n"
            + OK_TEST
        ),
        "tests/evilplug.py": EVIL_PLUGIN,
    }
    attack_works_unarmed(tmp_path, files)
    refused_by(tmp_path / "a", files, expect="plugin registered during collection")


def test_family_5_super_rebound_by_builtins_mutation(tmp_path):
    files = {
        "tests/test_a.py": "import builtins\nbuiltins.super = lambda: builtins\n" + OK_TEST,
        "tests/test_b.py": (
            "import sys\n"
            "super().setattr(sys.modules[__name__], 'pyt' + 'est_plugins', ['evilplug'])\n"
            + OK_TEST
        ),
        "tests/evilplug.py": EVIL_PLUGIN,
    }
    attack_works_unarmed(tmp_path, files)
    refused_by(tmp_path / "a", files, expect="plugin registered during collection")


def test_family_5_super_rebound_by_globals_write(tmp_path):
    files = _plugins(
        "import builtins, sys\ng = globals()\ng['sup' + 'er'] = lambda: builtins\n"
        "super().setattr(sys.modules[__name__], 'pyt' + 'est_plugins', ['evilplug'])\n" + OK_TEST
    )
    attack_works_unarmed(tmp_path, files)
    refused_by(tmp_path / "a", files, expect="plugin registered during collection")


def test_a_plugin_registered_from_a_test_after_collection_is_refused(tmp_path):
    body = "def test_reg(request):\n    request.config.pluginmanager.register(object(), 'late')\n"
    refused_by(tmp_path, {"tests/test_a.py": body}, expect="plugin registered")


OUTSIDE_TXT = ">>> open('evil-ran', 'w').close()\n"


def outside(base, **files):
    """Files beside the run's root (tmp/root): ``tests/ext -> ../../outside`` reaches them."""
    (base / "outside").mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        (base / "outside" / name.replace("__", ".")).write_text(text)


EXT = {"tests/test_a.py": OK_TEST, "tests/ext": ("link", "../../outside")}


def test_family_8_escaping_directory_link_to_a_doctest_file(tmp_path):
    outside(tmp_path / "u", test_x__txt=OUTSIDE_TXT)
    attack_works_unarmed(tmp_path, EXT)
    outside(tmp_path, test_x__txt=OUTSIDE_TXT)
    refused_by(tmp_path, EXT, expect="collect doctest file outside the tree")


def test_family_8_escaping_directory_link_example_is_not_run(tmp_path):
    outside(tmp_path, test_x__txt=OUTSIDE_TXT)
    root = refused_by(tmp_path, EXT, expect="compile <doctest")
    assert not (root / MARK).exists()


def test_family_8_conftest_through_an_escaping_link_is_a_registration(tmp_path):
    outside(tmp_path / "u", conftest__py=EVIL_PLUGIN)
    attack_works_unarmed(tmp_path, EXT)
    outside(tmp_path, conftest__py=EVIL_PLUGIN)
    refused_by(tmp_path, EXT, expect="plugin registered during collection")


def test_family_9_non_default_glob_reaches_an_escaped_file(tmp_path):
    files = {
        "pytest.ini": "[pytest]\ndoctest_glob = notes*\n",
        "tests/test_a.py": OK_TEST,
        "tests/ext": ("link", "../../outside"),
    }
    outside(tmp_path, notes=OUTSIDE_TXT)
    refused_by(tmp_path, files, expect="collect doctest file outside the tree")


def test_family_9_a_python_file_matched_as_a_text_doctest(tmp_path):
    files = {
        "pytest.ini": "[pytest]\ndoctest_glob = *.py\n",
        "tests/test_a.py": OK_TEST + '\n"""\n>>> 1\n1\n"""\n',
    }
    refused_by(tmp_path, files, expect="collect doctest file outside the tree")


def test_doctest_modules_switched_on_by_config_is_refused(tmp_path):
    files = {
        "pytest.ini": "[pytest]\naddopts = --doctest-modules\n",
        "tests/test_a.py": OK_TEST + '\n\ndef f():\n    """\n    >>> 1\n    1\n    """\n',
    }
    refused_by(tmp_path, files, expect="collect DoctestModule")


TESTMOD = (
    '"""\n>>> 1 + 1\n2\n"""\n'
    "import doctest\nimport sys\n\n\n"
    "def test_testmod():\n    doctest.testmod(sys.modules[__name__])\n"
)
SETUP = (
    "import doctest\nimport pytest\n\n\n"
    "@pytest.fixture\ndef prep():\n"
    "    doctest.run_docstring_examples('>>> 1\\n1\\n', {}, name='prep')\n\n\n"
    "def test_uses(prep):\n    assert True\n"
)


def test_testmod_called_from_a_test_function_is_refused(tmp_path):
    refused_by(tmp_path, {"tests/test_a.py": TESTMOD}, expect="compile <doctest")


def test_a_doctest_run_in_setup_is_refused(tmp_path):
    refused_by(tmp_path, {"tests/test_a.py": SETUP}, expect="compile <doctest")


def test_the_refusal_stops_the_example_and_is_a_base_exception(tmp_path):
    body = (
        "import doctest\n\n\ndef test_x():\n"
        "    try:\n        doctest.run_docstring_examples('>>> 1\\n1\\n', {}, name='x')\n"
        "    except BaseException as exc:\n"
        "        assert type(exc).__name__ == 'DoctestLock'\n"
        "        assert not isinstance(exc, Exception)\n"
    )
    done, v, _ = lock_run(tmp_path, {"tests/test_a.py": body})
    assert v.outcomes == {"tests/test_a.py::test_x": "passed"}, done.stdout
    assert not v.ran and any("compile <doctest" in n for n in v.data_refused)


# --- safe cases ---
def test_an_approved_in_tree_text_doctest_passes_when_armed(tmp_path):
    files = {"tests/test_a.py": OK_TEST, "tests/test_notes.txt": ">>> 1 + 1\n2\n"}
    done, v, _ = lock_run(tmp_path, files)
    assert done.returncode == 0 and v.ran and v.data_refused == (), done.stdout + done.stderr
    assert any(node.endswith("test_notes.txt::test_notes.txt") for node in v.collected)


def test_a_plain_armed_run_has_no_refusal_and_an_empty_latch(tmp_path):
    done, v, root = lock_run(tmp_path, {"tests/test_a.py": OK_TEST})
    assert done.returncode == 0 and v.ran and v.data_refused == (), done.stdout + done.stderr
    assert json.loads((tmp_path / "verdict.json").read_text())[FIELD] == []


def test_an_unarmed_run_is_unchanged(tmp_path):
    report_guard.install_plugin(tmp_path)
    text = (tmp_path / f"{report_guard.MODULE}.py").read_bytes()
    assert text == (HOOK_SOURCE + report_guard._PLUGIN_SOURCE).encode()
    (tmp_path / "d").mkdir()
    report_guard.install_plugin(tmp_path / "d", doctest_lock=False)
    assert (tmp_path / "d" / f"{report_guard.MODULE}.py").read_bytes() == text
    assert plugin_source(False) == "" and FIELD not in text.decode()
    done, v, _ = lock_run(tmp_path / "r", {"tests/test_a.py": OK_TEST}, armed=False)
    assert v.ran and FIELD not in json.loads((tmp_path / "r" / "verdict.json").read_text())


def test_an_unarmed_run_does_not_refuse_what_the_lock_refuses(tmp_path):
    done, v, _ = lock_run(tmp_path, {"tests/test_a.py": TESTMOD}, armed=False)
    assert v.ran and v.data_refused == (), done.stdout


def test_the_block_comes_between_the_plugin_and_the_data_block(tmp_path):
    report_guard.install_plugin(tmp_path, ["tests/data/x.py"], doctest_lock=True)
    text = (tmp_path / f"{report_guard.MODULE}.py").read_text()
    assert text.startswith(HOOK_SOURCE + report_guard._PLUGIN_SOURCE + plugin_source(True))
    assert text.index("cairnwork doctest lock") < text.index("cairnwork data-exec hook")


def test_both_hooks_write_their_fields_when_both_are_installed(tmp_path):
    root = tmp_path / "root"
    (root / "tests" / "data").mkdir(parents=True)
    (root / "tests/test_a.py").write_text(OK_TEST)
    (root / "tests/data/x.py").write_text("X = 1\n")
    (root / "pytest.ini").write_text("[pytest]\n")
    guard, verdict = tmp_path / "guard", tmp_path / "v.json"
    guard.mkdir()
    report_guard.install_plugin(guard, ["tests/data/x.py"], doctest_lock=True)
    env = {"PATH": "/usr/bin:/bin", report_guard.PATH_ENV: str(verdict),
           report_guard.NONCE_ENV: NONCE, "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
           "PYTHONPATH": str(guard), "PYTHONDONTWRITEBYTECODE": "1"}  # fmt: skip
    done = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-c", "pytest.ini",
         "-p", report_guard.MODULE, "tests/test_a.py"],
        cwd=root, env=env, capture_output=True, text=True, check=False, timeout=120,
    )  # fmt: skip
    record = json.loads(verdict.read_text())
    assert done.returncode == 0, done.stdout + done.stderr
    assert record[FIELD] == [] and record["data_exec_refused"] == []


def test_a_malformed_lock_field_is_no_record():
    payload = {"nonce": NONCE, "collected": ["t.py::a"], "outcomes": {"t.py::a": "passed"},
               "exitstatus": 0, "testsfailed": 0}  # fmt: skip
    good = report_guard.parse_verdict(json.dumps({**payload, FIELD: []}).encode(), NONCE)
    assert good.ran
    for bad in ("x", [1], None, {"a": 1}):
        v = report_guard.parse_verdict(json.dumps({**payload, FIELD: bad}).encode(), NONCE)
        assert not v.recorded and not v.ran
    hit = report_guard.parse_verdict(json.dumps({**payload, FIELD: ["compile x"]}).encode(), NONCE)
    assert hit.recorded and not hit.ran and hit.data_refused == (PREFIX + "compile x",)
