"""#1829: a stdlib-named file is still refused in a directory the base makes an import root.

Two gaps on main: a candidate that edits the base pytest config to drop a ``pythonpath`` entry
escaped the root check for that directory, and ``src/`` (passed by the trusted caller as an
import path) was exempt when it held an ``__init__.py``. A stdlib-named file in an ordinary
package directory stays allowed. Every case builds a real git tree and runs the real gate."""

from cairnwork import candidate_stdlib_root
from tests.test_candidate_stdlib_root_1829 import BODY, _gate


def test_base_pythonpath_root_stays_protected_when_candidate_removes_setting(tmp_path):
    base = {
        "pytest.ini": "[pytest]\npythonpath = pkg\n",
        "pkg/__init__.py": "",
    }
    candidate = {
        "pytest.ini": "[pytest]\n",
        "pkg/json.py": BODY,
    }
    assert "CANDIDATE_SYS_PATH_MUTATION" in _gate(tmp_path, base, candidate)


def test_stdlib_name_in_non_root_package_dir_stays_allowed(tmp_path):
    base = {"pkg/__init__.py": ""}
    assert _gate(tmp_path, base, {"pkg/json.py": BODY}) == ""


def test_src_import_root_is_protected_even_with_package_marker(tmp_path):
    base = {"src/__init__.py": ""}
    assert "CANDIDATE_SYS_PATH_MUTATION" in _gate(tmp_path, base, {"src/json.py": BODY})


def test_private_stdlib_names_are_in_the_fixed_list():
    for name in ("_json", "_strptime"):
        assert name in candidate_stdlib_root._STDLIB
