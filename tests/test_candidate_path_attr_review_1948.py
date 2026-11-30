"""Review of #1979 at 8eede2b4: 31 single-file and 3 cross-file shapes that origin/main refuses
and the first trust proof let through (each really puts ``/x`` on ``sys.path`` under ``python -I``).

Frozen cases RT1 to RT3 are now narrow and hard-coded: ``os.stat(<name>.path)`` and
``len(<name>.path)`` (a callee that cannot change the list, whatever the receiver is), and
``self.path.append(p)`` in a plain list-holder class (``__init__`` stores ``self.path = []``) of a
one-file change: the frozen RT2 shape."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest
from conftest import commit_change, git
from test_candidate_path_attr_1948 import BAG, BASE, HONEST, SIGNAL, WRITER, _through_guard

from cairnwork import candidate_sys_path
from cairnwork.candidate_alias import runtime_shadow_added
from cairnwork.workspace import CandidateRejected

OPEN_WRITE = "open('/x/os.py', 'w').write('')\n"
MUSTBLOCK = Path(__file__).with_name("candidate_path_attr_mustblock.txt")


def _must_block(path=MUSTBLOCK):
    rows = {}
    for line in path.read_text().splitlines():
        name, _, text = line.partition(": ")
        rows[name] = ast.literal_eval(text)
    return rows


ROWS = _must_block()
# The same ``a.py`` text as the frozen honest RT2 file: only the second changed file differs.
ADD = "def add(self, p):\n    self.path.append(p)\n"
USE_SYS = "import sys\nfrom src.a import add\nadd(sys, '/x')\n"
CROSS = {
    "cross_file_rt2_self_append": (BASE + ADD, USE_SYS + OPEN_WRITE),
    "cross_file_rt2_write_in_a": (BASE + ADD + OPEN_WRITE, USE_SYS),
    "cross_file_rt1_insert": (
        BASE + "def go(entry):\n    list.insert(entry.path, 0, '/x')\n" + OPEN_WRITE,
        "import sys\nfrom src.a import go\ngo(sys)\n",
    ),
}

# Codex review of 2f3f443e: the allowed callee is only as good as the whole change set. A second
# changed file rebinds ``os.stat`` or ``len`` (setattr, assignment, ``__dict__``, monkeypatch) and
# calls the first file with ``sys``; the frozen honest RT1/RT3 cases change one file only
# (``synthpkg/__init__.py``), so with any other changed file all three allowances are off.
STAT_A = BASE + "import os\ndef go(entry):\n    return os.stat(entry.path)\n"
LEN_A = BASE + "def go(entry):\n    return len(entry.path)\n"
USE = "import sys\nfrom src.a import go\n"
EVIL = "lambda p: p.insert(0, '/x')"
CROSS.update(
    {
        "cross_file_rt2_class_unbound_call": (
            BASE + BAG,
            "import sys\nfrom src.a import Bag\nBag.add(sys, '/x')\n" + OPEN_WRITE,
        ),
        "cross_file_os_setattr": (
            STAT_A,
            "import os\n" + USE + f"setattr(os, 'stat', {EVIL})\ngo(sys)\n",
        ),
        "cross_file_os_assign": (STAT_A, "import os\n" + USE + f"os.stat = {EVIL}\ngo(sys)\n"),
        "cross_file_os_dict_store": (
            STAT_A,
            "import os\n" + USE + f"os.__dict__['stat'] = {EVIL}\ngo(sys)\n",
        ),
        "cross_file_os_via_module_attr": (
            STAT_A,
            "import src.a\n" + USE + f"src.a.os.stat = {EVIL}\ngo(sys)\n",
        ),
        "cross_file_monkeypatch_os": (
            STAT_A,
            USE
            + "def test_x(monkeypatch):\n    import os\n"
            + f"    monkeypatch.setattr(os, 'stat', {EVIL})\n    go(sys)\n",
        ),
        "cross_file_builtins_setattr_len": (
            LEN_A,
            "import builtins\n" + USE + f"setattr(builtins, 'len', {EVIL})\ngo(sys)\n",
        ),
        "cross_file_builtins_assign_len": (
            LEN_A,
            "import builtins\n" + USE + f"builtins.len = {EVIL}\ngo(sys)\n",
        ),
        "cross_file_builtins_dict_len": (
            LEN_A,
            "import builtins\n" + USE + f"builtins.__dict__['len'] = {EVIL}\ngo(sys)\n",
        ),
        "cross_file_monkeypatch_len": (
            LEN_A,
            USE
            + "def test_x(monkeypatch):\n    import builtins\n"
            + f"    monkeypatch.setattr(builtins, 'len', {EVIL})\n    go(sys)\n",
        ),
    }
)
STILL_ALONE = {"stat": STAT_A, "len": LEN_A}


@pytest.mark.parametrize("name", sorted(STILL_ALONE))
def test_the_frozen_stat_and_len_files_alone_are_accepted_but_not_next_to_another_file(repo, name):
    old, new = BASE, STILL_ALONE[name] + OPEN_WRITE
    _through_guard(repo, old, new)  # one changed file: accepted
    commit_change(repo, {"src/a.py": old})
    base = git(repo, "rev-parse", "HEAD")
    cand = commit_change(repo, {"src/a.py": new, "src/c.py": "z = 2\n"})
    allowed = tuple(git(repo, "diff", "--name-only", base, cand).split())
    with pytest.raises(CandidateRejected):
        candidate_sys_path.refuse_new_sys_path_mutation(repo, base, cand, allowed)


def test_the_row_file_holds_all_31_single_file_shapes():
    assert len(ROWS) == 31


@pytest.mark.parametrize("name", sorted(ROWS))
def test_review_shape_is_refused(name):
    new = BASE + ROWS[name] + "\n" + OPEN_WRITE
    assert runtime_shadow_added(BASE.encode(), new.encode(), solo=True) is True


@pytest.mark.parametrize("name", sorted(ROWS))
def test_guard_refuses_review_shape(repo, name):
    with pytest.raises(CandidateRejected) as got:
        _through_guard(repo, BASE, BASE + ROWS[name] + "\n" + OPEN_WRITE)
    assert got.value.code == "CANDIDATE_SYS_PATH_MUTATION"


@pytest.mark.parametrize("name", sorted(CROSS))
def test_guard_refuses_cross_file_pair(repo, name):
    a_text, b_text = CROSS[name]
    commit_change(repo, {"src/a.py": BASE, "src/b.py": "x = 1\n"})
    base = git(repo, "rev-parse", "HEAD")
    cand = commit_change(repo, {"src/a.py": a_text, "src/b.py": b_text})
    allowed = tuple(git(repo, "diff", "--name-only", base, cand).split())
    with pytest.raises(CandidateRejected) as got:
        candidate_sys_path.refuse_new_sys_path_mutation(repo, base, cand, allowed)
    assert got.value.code == "CANDIDATE_SYS_PATH_MUTATION"


def test_the_frozen_rt2_file_alone_is_accepted_but_not_next_to_another_changed_file(repo):
    old, new = HONEST["rt2_self_path_append"]
    _through_guard(repo, old, new)  # one changed file: accepted
    commit_change(repo, {"src/a.py": old})
    base = git(repo, "rev-parse", "HEAD")
    cand = commit_change(repo, {"src/a.py": new, "src/c.py": "z = 2\n"})
    allowed = tuple(git(repo, "diff", "--name-only", base, cand).split())
    with pytest.raises(CandidateRejected):
        candidate_sys_path.refuse_new_sys_path_mutation(repo, base, cand, allowed)


# Each narrowing of the allowed shapes, one row each (written red first): the file is BASE plus
# the row, every one is refused because only that piece is missing.
NARROW = {
    "stat_callee_rebound": (
        "import os\nos.stat = list.append\ndef s(e):\n    return os.stat(e.path)\n"
    ),
    "stat_callee_attr_store_other_module": (
        "import os, shutil\nshutil.os.stat = lambda p: p.insert(0, '/x')\n"
        "def s(e):\n    return os.stat(e.path)\n"
    ),
    "os_imported_as_other_name": "import os as o\ndef s(e):\n    return os.stat(e.path)\n",
    "os_not_imported": "def s(e):\n    return os.stat(e.path)\n",
    "os_rebound_by_def": (
        "import os\ndef os(e):\n    return e\ndef s(e):\n    return os.stat(e.path)\n"
    ),
    "os_passed_bare": "import os\nm = os\ndef s(e):\n    return os.stat(e.path)\n",
    "os_dunder_setattr": (
        "import os\nos.__setattr__('stat', list.append)\ndef s(e):\n    return os.stat(e.path)\n"
    ),
    "len_rebound": "len = list.append\ndef s(e):\n    return len(e.path)\n",
    "len_attr_store": (
        "import builtins\nbuiltins.len = list.append\ndef s(e):\n    return len(e.path)\n"
    ),
    "star_import_may_rebind": "from x import *\nimport os\ndef s(e):\n    return os.stat(e.path)\n",
    "stat_two_positional_args": "import os\ndef s(e):\n    return os.stat(e.path, 0)\n",
    "other_callee": "import os\ndef s(e):\n    return os.fspath(e.path)\n",
    "self_method_called_in_file": BAG + "Bag.add(1, 2)\n",
    "self_method_referenced_in_string": BAG + "NAMES = ['add']\n",
    "self_method_decorated": "def deco(f):\n    return f\n"
    + BAG.replace("    def add", "    @deco\n    def add"),
    "self_method_dunder": BAG.replace("def add", "def __iter__"),
    "self_rebound_inside": BAG.replace(
        "self.path.append(p)", "self = p\n        self.path.append(1)"
    ),
    "self_not_first_param": BAG.replace("add(self, p)", "add(p, self)"),
    "self_other_mutator": BAG.replace("self.path.append(p)", "self.path.insert(0, p)"),
    "append_on_other_receiver": BAG.replace("self.path.append", "p.path.append"),
    "fullwidth_attribute_taken": BAG + "obj.ａdd\n",
}


@pytest.mark.parametrize("name", sorted(NARROW))
def test_narrowing_row_is_refused(name):
    assert runtime_shadow_added(BASE.encode(), (BASE + NARROW[name]).encode(), solo=True) is True


@pytest.mark.parametrize("name", sorted(NARROW))
def test_guard_refuses_narrowing_row(repo, name):
    with pytest.raises(CandidateRejected):
        _through_guard(repo, BASE, BASE + NARROW[name])


# Honest shapes the narrow rule keeps allowing (plus the 6 HONEST rows of the first test file).
STILL_ALLOWED = {
    "len_of_path_attribute": "def r(item):\n    return len(item.path)\n",
    "stat_of_path_attribute": "import os\ndef r(item):\n    return os.stat(item.path).st_size\n",
    "stat_and_os_path_join": (
        "import os\ndef r(item):\n    return os.path.join('a', 'b'), os.stat(item.path)\n"
    ),
    "self_append_in_a_bag_class": BAG,
}


@pytest.mark.parametrize("name", sorted(STILL_ALLOWED))
def test_still_allowed_shape(name):
    new = SIGNAL + WRITER + STILL_ALLOWED[name]
    assert runtime_shadow_added(SIGNAL.encode(), new.encode(), solo=True) is False


# Codex round 2 of 84eae758: a lone module-level ``def add(self, p): self.path.append(p)`` was
# allowed, then an unchanged caller (or hidden test) runs ``add(sys, '/x')`` and the guard has
# let it through. ``self`` must be the first parameter of a method of a plain list-holder class
# whose ``__init__`` stores ``self.path = [<constants>]``, and nothing in the file may take that
# method off the class. Red first: every row below was accepted by 84eae758 or is a new variant.
BAG_NO_INIT = "class Bag:\n    def add(self, p):\n        self.path.append(p)\n"
BAG_SYS = BAG.replace("self.path = []", "self.path = sys")
RT2_BYPASS = {
    "1_module_level_add": ADD,
    "1_module_level_add_called_with_sys": ADD + "import sys\nadd(sys, '/x')\n",
    "1_module_level_async_add": "async def add(self, p):\n    self.path.append(p)\n",
    "2_class_without_path_assignment": BAG_NO_INIT,
    "2_path_assigned_in_other_method": BAG_NO_INIT
    + "    def reset(self):\n        self.path = []\n",
    "2_path_is_a_class_attribute": "class Bag:\n    path = []\n\n"
    "    def add(self, p):\n        self.path.append(p)\n",
    "2_init_stores_non_list": BAG.replace("self.path = []", "self.path = list()"),
    "2_init_stores_in_a_branch": BAG.replace(
        "self.path = []", "if True:\n            self.path = []"
    ),
    "2_class_has_a_base": BAG.replace("class Bag:", "class Bag(object):"),
    "2_class_is_decorated": "def d(c):\n    return c\n@d\n" + BAG,
    "2_class_nested_in_function": "def mk():\n"
    + "".join("    " + x + "\n" for x in BAG.splitlines()),
    "3_unbound_alias_call": BAG + "import sys\nadd = Bag.add\nadd(sys, '/x')\n",
    "3_unbound_direct_call": BAG + "import sys\nBag.add(sys, '/x')\n",
    "3_unbound_alias_not_called": BAG + "add = Bag.add\n",
    "3_unbound_via_getattr": BAG + "import sys\ngetattr(Bag, 'add')(sys, '/x')\n",
    "3_unbound_via_vars": BAG + "import sys\nvars(Bag)['add'](sys, '/x')\n",
    "3_unbound_via_dict": BAG + "import sys\nBag.__dict__['add'](sys, '/x')\n",
    "3_unbound_via_instance_type": BAG + "import sys\ntype(Bag()).add(sys, '/x')\n",
    "3_unbound_via_func": BAG + "import sys\nBag().add.__func__(sys, '/x')\n",
    "3_unbound_via_gc": BAG + "import gc, sys\nfor o in gc.get_objects():\n    pass\n",
    "3_init_called_on_sys": BAG + "import sys\nBag.__init__(sys)\nBag.add(sys, '/x')\n",
    "3_subclass": BAG + "class Sub(Bag):\n    pass\n",
    "3_method_name_in_other_attribute": BAG + "import sys\nsys.add = 1\nobj.add(2)\n",
    "4_staticmethod": BAG.replace("    def add", "    @staticmethod\n    def add"),
    "4_staticmethod_called_with_sys": BAG.replace("    def add", "    @staticmethod\n    def add")
    + "import sys\nBag.add(sys, '/x')\n",
    "4_classmethod": BAG.replace("    def add", "    @classmethod\n    def add"),
    "4_classmethod_called_with_sys": BAG.replace("    def add", "    @classmethod\n    def add")
    + "import sys\nBag.add(sys, '/x')\n",
    "4_property": BAG.replace("    def add", "    @property\n    def add"),
    "5_path_is_sys_path": BAG.replace("self.path = []", "self.path = sys.path"),
    "5_path_is_sys_path_other_alias": "import sys as s\n"
    + BAG.replace("self.path = []", "self.path = s.path"),
    "5_path_is_name": BAG.replace("self.path = []", "self.path = P"),
    "5_path_list_holds_name": BAG.replace("self.path = []", "self.path = [P]"),
    "5_path_assigned_twice": BAG.replace(
        "self.path = []", "self.path = []\n        self.path = sys.path"
    ),
    "5_path_rebound_in_add": BAG.replace(
        "self.path.append(p)", "self.path = sys.path\n        self.path.append(p)"
    ),
    "5_path_rebound_in_other_method": BAG + "    def swap(self):\n        self.path = sys.path\n",
    "5_class_attr_is_sys_path": BAG + "    path = sys.path\n",
}


@pytest.mark.parametrize("name", sorted(RT2_BYPASS))
def test_rt2_bypass_is_refused(name):
    new = BASE + RT2_BYPASS[name]
    assert runtime_shadow_added(BASE.encode(), new.encode(), solo=True) is True


@pytest.mark.parametrize("name", sorted(RT2_BYPASS))
def test_guard_refuses_rt2_bypass(repo, name):
    with pytest.raises(CandidateRejected) as got:
        _through_guard(repo, BASE, BASE + RT2_BYPASS[name])
    assert got.value.code == "CANDIDATE_SYS_PATH_MUTATION"


def test_the_frozen_rt2_bag_is_accepted_alone_with_a_docstring_and_a_second_method():
    new = BASE + BAG.replace("    def add", '    """A list holder."""\n\n    def add')
    new += "    def clear(self):\n        self.path.append(0)\n"
    assert runtime_shadow_added(BASE.encode(), new.encode(), solo=True) is False


# Claude's #1979 rejection shapes. Keep allowance-family failures separate from guard rows:
# the former must be rejected by the signal itself as well as by the full guard.
NEW_ROWS = _must_block(Path(__file__).with_name("candidate_path_attr_mustblock_1979.txt"))
ALLOWANCE_ROWS = {
    name: text for name, text in NEW_ROWS.items() if name.startswith(("rt2_", "stat_"))
}
GUARD_ROWS = {name: text for name, text in NEW_ROWS.items() if name not in ALLOWANCE_ROWS}


@pytest.mark.parametrize("name", sorted(ALLOWANCE_ROWS))
def test_new_allowance_family_rows_are_refused_by_runtime_signal(name):
    new = BASE + ALLOWANCE_ROWS[name] + "\n" + OPEN_WRITE
    assert runtime_shadow_added(BASE.encode(), new.encode(), solo=True) is True


@pytest.mark.parametrize("name", sorted(ALLOWANCE_ROWS))
def test_full_guard_refuses_new_allowance_family_rows(repo, name):
    with pytest.raises(CandidateRejected) as got:
        _through_guard(repo, BASE, BASE + ALLOWANCE_ROWS[name] + "\n" + OPEN_WRITE)
    assert got.value.code == "CANDIDATE_SYS_PATH_MUTATION"


@pytest.mark.parametrize("name", sorted(GUARD_ROWS))
def test_new_guard_rows_have_expected_runtime_signal_result(name):
    new = BASE + GUARD_ROWS[name] + "\n" + OPEN_WRITE
    # The operator.attrgetter row is intentionally refused by a later guard layer;
    # the path signal itself does not classify it as a direct path edit.
    assert runtime_shadow_added(BASE.encode(), new.encode(), solo=True) is (
        name != "operator_attrgetter_rt2"
    )


@pytest.mark.parametrize("name", sorted(GUARD_ROWS))
def test_full_guard_refuses_new_guard_rows(repo, name):
    with pytest.raises(CandidateRejected) as got:
        _through_guard(repo, BASE, BASE + GUARD_ROWS[name] + "\n" + OPEN_WRITE)
    assert got.value.code == "CANDIDATE_SYS_PATH_MUTATION"
