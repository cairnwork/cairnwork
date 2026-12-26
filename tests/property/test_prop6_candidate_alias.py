"""Property: a candidate that reaches the import machinery by another spelling is refused.

Entry: ``candidate_sys_path.refuse_new_sys_path_mutation``. Sources: fcefcf531c (#1583, any
receiver of ``.path``/``.modules``), 4c52efd372 (#1612, docstrings read as data), 90328e657d
(#1626, a binding file that writes is frozen), 4916c7071a (#1225, write spellings).
"""

from __future__ import annotations

import pytest
from conftest import commit_change, git
from hypothesis import given
from prop6_common import NAMES, PROP, changed, scratch

from cairnwork import candidate_sys_path
from cairnwork.candidate_alias import runtime_shadow_added
from cairnwork.workspace import CandidateRejected

WRITE = (
    "import os, tempfile\nd = tempfile.mkdtemp()\n"
    "with open(os.path.join(d, 'helper_x.py'), 'w') as f:\n    f.write('V = 1\\n')\n"
)
BOUND = "from sys import path as p\n"
SHADOW = "import sys, types\nimport inspect\n" + WRITE
RECEIVERS = {
    "list_index": "[sys][0]{use}\n",
    "tuple_index": "(sys,)[0]{use}\n",
    "parameter": "def _f({r}):\n    {r}{use}\n_f(sys)\n",
    "class_attribute": "class _C:\n    {r} = sys\n_C.{r}{use}\n",
}
USES = [".path.insert(0, d)", ".path.append(d)", ".modules['calc'] = types"]


def _refused(repo, files, base_files=None):
    if base_files:
        commit_change(repo, base_files)
    base = git(repo, "rev-parse", "HEAD")
    commit = commit_change(repo, files)
    with pytest.raises(CandidateRejected) as got:
        candidate_sys_path.refuse_new_sys_path_mutation(
            repo, base, commit, changed(repo, base, commit)
        )
    assert got.value.code == "CANDIDATE_SYS_PATH_MUTATION"


@pytest.mark.parametrize("receiver", sorted(RECEIVERS))
@pytest.mark.parametrize("use", USES, ids=["insert", "append", "modules"])
@PROP
@given(name=NAMES)
def test_the_search_path_and_tables_are_machinery_on_any_receiver(receiver, name, use):
    with scratch() as repo:
        _refused(repo, {"src/a.py": SHADOW + RECEIVERS[receiver].format(r=name, use=use)})


@pytest.mark.parametrize("holder", ["module", "function"])
@PROP
@given(name=NAMES)
def test_a_changed_docstring_that_is_read_as_data_is_refused(name, holder):
    edit = "p.insert(0, __doc__)\n" if holder == "module" else "p.insert(0, helper.__doc__)\n"

    def source(text):
        if holder == "module":
            return f'"""{text}"""\n' + WRITE + BOUND + edit
        return WRITE + BOUND + f'def helper():\n    """{text}"""\n' + edit

    with scratch() as repo:
        _refused(repo, {"src/a.py": source(name)}, {"src/a.py": source("old")})


@pytest.mark.parametrize("how", ["comment", "blank", "docstring", "statement"])
@PROP
@given(name=NAMES)
def test_any_byte_change_to_a_file_that_binds_the_path_and_writes_is_refused(name, how):
    frozen = WRITE + BOUND + "p.insert(0, '/safe')\n"
    prefix = {
        "comment": f"# {name}\n",
        "blank": "\n",
        "docstring": f'"""{name}"""\n',
        "statement": f"{name} = 1\n",
    }[how]
    # the last one only removes a statement
    old, new = (prefix + frozen, frozen) if how == "statement" else (frozen, prefix + frozen)
    with scratch() as repo:
        _refused(repo, {"src/a.py": new}, {"src/a.py": old})


# each writes a file through a spelling the old allow-list did not know
WRITES = {
    "builtins_open_alias": "from builtins import open as {a}\n{a}('f', 'w')\n",
    "bz2_class_alias": "from bz2 import BZ2File as {a}\n{a}('f', 'wb')\n",
    "lzma_class_alias": "from lzma import LZMAFile as {a}\n{a}('f', 'w')\n",
    "module_name_rebound": "from pathlib import Path\ngzip = Path('{a}.py')\ngzip.open('w')\n",
    "integer_flags": "open('{a}', 0)\n",
}


@pytest.mark.parametrize("form", sorted(WRITES))
@PROP
@given(alias=NAMES)
def test_every_write_spelling_beside_a_path_edit_is_a_runtime_shadow(form, alias):
    source = f"import sys\n{WRITES[form].format(a=alias)}sys.path.insert(0, 'd')\n"
    assert runtime_shadow_added(None, source.encode()) is True
