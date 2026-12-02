"""#2003: a base config in a subdirectory whose pythonpath goes ``..`` through a link keeps its
roots when the candidate deletes, edits or renames that config."""

import pytest

from tests.test_candidate_stdlib_root_symlink_1996 import BODY, _run

_CFG = {
    "pytest.ini": "[pytest]\npythonpath = {v}\n",
    "setup.cfg": "[tool:pytest]\npythonpath = {v}\n",
    "pyproject.toml": '[tool.pytest.ini_options]\npythonpath = ["{v}"]\n',
}
_DIRS = {"deep/dir/k.txt": "", "deep/pkg5/__init__.py": ""}
_LINKS = {"x": "deep/dir"}
_CAND = {"deep/pkg5/json.py": BODY}


def _base(name):
    return {**_DIRS, f"sub/{name}": _CFG[name].format(v="../x/../pkg5")}


@pytest.mark.parametrize("name", sorted(_CFG))
@pytest.mark.parametrize("action", ["delete", "edit", "rename"])
def test_nested_base_config_dotdot_through_link_blocks(tmp_path, name, action):
    cand, delete = dict(_CAND), ()
    if action == "delete":
        delete = (f"sub/{name}",)
    elif action == "edit":
        cand[f"sub/{name}"] = _CFG[name].format(v="other")
    else:
        cand[f"sub/moved_{name}"] = _CFG[name].format(v="../x/../pkg5")
        delete = (f"sub/{name}",)
    out = _run(tmp_path, _base(name), _LINKS, cand, delete=delete)
    assert "CANDIDATE_SYS_PATH_MUTATION" in out
