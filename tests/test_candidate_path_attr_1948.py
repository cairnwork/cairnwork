"""RT (#1948): an ordinary ``<obj>.path`` attribute is not an edit of the module search path.

Minimal widening (frozen cases RT1 to RT3): a file that already carries a comment signal and an
honest file writer may grow ``os.stat(entry.path)`` (``<param>.path`` as a positional call
argument) or ``self.path.append(p)`` without being refused. Everything else, and every real
``sys.path`` edit (through any import alias) next to a file write, stays on main's rule."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from conftest import commit_change, git

from cairnwork import candidate_sys_path
from cairnwork.candidate_alias import runtime_shadow_added
from cairnwork.workspace import CandidateRejected

SIGNAL = "# note: this used to call subprocess\n"
WRITER = "def g(out):\n    open(out, 'w').write('x')\n"
BASE = SIGNAL + WRITER + "def f(x):\n    return x + 2\n"
# The frozen RT2 honest shape (freeze/tools/smoke a-RT-2): a plain list holder class.
BAG = (
    "class Bag:\n    def __init__(self):\n        self.path = []\n\n"
    "    def add(self, p):\n        self.path.append(p)\n"
)
STAT_BASE = BASE + "import os\ndef size(e):\n    return os.stat(e.path).st_size\n"

HONEST = {
    "rt1_stat_entry_path": (
        BASE,
        BASE + "import os\ndef s(entry):\n    return os.stat(entry.path).st_size\n",
    ),
    "rt2_self_path_append": (BASE, BASE + BAG),
    "rt3_new_write_old_stat": (
        STAT_BASE,
        STAT_BASE + "def w(p):\n    open(p, 'w').write('x')\n",
    ),
    "item_path_read_in_call": (BASE, BASE + "def r(item):\n    return len(item.path)\n"),
    "item_path_alias": (BASE, BASE + "def r(item):\n    p = item.path\n    return p\n"),
    "self_path_extend": (BASE, BASE + "def add(self, p):\n    self.path.extend(p)\n"),
    "item_path_element": (BASE, BASE + "def r(item):\n    item.path[0] = 1\n"),
}


def _ret(value):
    """``sys`` handed to a function that returns it, called as a statement (value dropped)."""
    go = "import os\nimport sys\ndef go(a, s):\n    return " + value + "\ngo(1, sys)\n"
    return BASE, BASE + go + _READ.replace("entry", "e2")


_READ = "def r(entry):\n    return os.stat(entry.path).st_size\n"
_OS = "import os\nimport sys\n"
HONEST.update(
    {
        "sys_to_other_function_positional": (
            BASE,
            BASE + _OS + "def go(s):\n    return s.__name__\ngo(sys)\n" + _READ,
        ),
        "sys_to_other_function_keyword": (
            BASE,
            BASE + _OS + "def go(s):\n    return s.__name__\ngo(s=sys)\n" + _READ,
        ),
        "sys_to_method_other_param": (
            BASE,
            BASE
            + _OS
            + "class C:\n    def go(self, s):\n        return s.__name__\nC().go(sys)\n"
            + _READ,
        ),
        "sys_to_second_param_only": (
            BASE,
            BASE
            + _OS
            + "def go(a, s):\n    return a, s\ngo(1, sys)\n"
            + _READ.replace("entry", "a2"),
        ),
        "sys_attribute_passed": (BASE, BASE + _OS + "print(sys.version)\n" + _READ),
        "constant_default_param": (
            BASE,
            BASE + "import os\ndef r(entry=None):\n    return os.stat(entry.path).st_size\n",
        ),
        "keyword_only_param": (
            BASE,
            BASE + "import os\ndef r(*, entry):\n    return os.stat(entry.path).st_size\n",
        ),
        "class_with_get_no_sys": (
            BASE,
            BASE
            + "class Cfg:\n    def get(self, key, default=None):\n        return default\n"
            + "d = {}\nd.get('k', 1)\n"
            + _OS
            + _READ,
        ),
        "sys_attribute_to_file_function": (
            BASE,
            BASE + _OS + "def show(a):\n    return a\nshow(sys.argv)\n" + _READ,
        ),
        "sys_exit_called": (
            BASE,
            BASE + _OS + "def stop():\n    sys.exit(0)\n" + _READ,
        ),
        "sys_returned_by_function_called_as_statement": (
            BASE,
            BASE + _OS + "def go(s):\n    return s\ngo(sys)\n" + _READ,
        ),
        "sys_returned_in_list": _ret("[s]"),
        "sys_returned_conditionally": _ret("s if a else None"),
        "sys_returned_in_set": _ret("{s}"),
        "sys_returned_in_dict": _ret("{1: s}"),
        "sys_returned_with_or": _ret("s or None"),
        "sys_handed_on_to_second_function": (
            BASE,
            BASE
            + _OS
            + "def go(a):\n    go2(a)\ndef go2(s):\n    return s.__name__\ngo(sys)\n"
            + _READ,
        ),
    }
)

# PINNED (#1948 minimal widening): honest ``<param>.path`` forms outside the three hard-coded shapes
# (``os.stat(x.path)``, ``len(x.path)``, ``self.path.append`` in a lone function): a stored alias,
# an element store, ``self.path.extend``. Main refuses them, so does this PR; a general widening
# is for after R6. (The ``sys`` handed to a call / returned rows of the first version are plain
# honest ``os.stat(entry.path)`` files now: the callee is hard-coded, nothing asks what ``entry``
# holds, so they stay in HONEST and are accepted, as on the frozen RT1.)
PINNED = {
    name: HONEST.pop(name) for name in ("item_path_alias", "item_path_element", "self_path_extend")
}

# Independent review rows B7/B9/B10/B11/B16/B17: each can replace or resolve the
# apparently read-only ``os.stat`` callee, then bind ``sys`` as the path receiver.
CALLEE_REBIND_HOLES = {
    "B7_second_module_binding": "import os\nimport os as o2\no2.stat = f\n",
    "B9_update_wrapper": (
        "import os\nimport functools\nfunctools.update_wrapper(os, f, assigned=('stat',))\n"
    ),
    "B10_patch_object": (
        "import os as o2\nfrom unittest.mock import patch\n"
        "patch.object(o2, 'stat', f).start()\n"
    ),
    "B11_patch_string": (
        "import os\nfrom unittest.mock import patch\npatch('o'+'s.stat', f).start()\n"
    ),
    "B16_pydoc_locate": "import os\nimport pydoc\no = pydoc.locate('os')\no.stat = f\n",
    "B17_second_os_alias": "import os\nimport os as o2\no2.stat = f\n",
}

SYS_EDITS = {
    "sys_insert": "import sys\nsys.path.insert(0, '/x')\n",
    "alias_insert": "import sys as s\ns.path.insert(0, '/x')\n",
    "from_sys_path_insert": "from sys import path\npath.insert(0, '/x')\n",
    "sys_iadd": "import sys\nsys.path += ['/x']\n",
    "sys_slice_assign": "import sys\nsys.path[0:0] = ['/x']\n",
    "sys_assign": "import sys\nsys.path = ['/x']\n",
    "stored_alias_insert": "import sys\np = sys.path\np.insert(0, '/x')\n",
    "sys_extend": "import sys\nsys.path.extend(['/x'])\n",
    "sys_append": "import sys\nsys.path.append('/x')\n",
    "alias_stored_insert": "import sys as s\np = s.path\np.insert(0, '/x')\n",
    "param_bound_to_sys": "import sys\ndef _g(s):\n    s.path.insert(0, '/x')\n_g(sys)\n",
    "list_wrapped_sys": "import sys\n[sys][0].path.insert(0, '/x')\n",
    "kwarg_bound_to_sys": "import sys\ndef _g(s):\n    s.path.append('/x')\n_g(s=sys)\n",
    "second_param_bound": "import sys\ndef _g(a, s):\n    s.path.append('/x')\n_g(1, sys)\n",
    "starred_arg_bound": "import sys\ndef _g(s):\n    s.path.append('/x')\n_g(*[sys])\n",
    "callback_bound": "import sys\ndef _g(s):\n    s.path.append('/x')\nlist(map(_g, [sys]))\n",
    "lambda_bound": "import sys\n(lambda s: s.path.append('/x'))(sys)\n",
    "method_param_bound": (
        "import sys\nclass _C:\n    def go(self, s):\n        s.path.append('/x')\n_C().go(sys)\n"
    ),
}

WRITES = {
    "open_write": "open('/x/os.py', 'w').write('')\n",
    "path_write_text": "from pathlib import Path\nPath('/x/os.py').write_text('')\n",
    "os_open": "import os\nos.open('/x/os.py', os.O_WRONLY | os.O_CREAT)\n",
    "shutil_copy": "import shutil\nshutil.copy('/etc/hosts', '/x/os.py')\n",
}


@pytest.mark.parametrize("name", sorted(HONEST))
def test_ordinary_path_attribute_is_not_a_path_edit(name):
    old, new = HONEST[name]
    assert runtime_shadow_added(old.encode(), new.encode(), solo=True) is False


@pytest.mark.parametrize("write", sorted(WRITES))
@pytest.mark.parametrize("edit", sorted(SYS_EDITS))
def test_sys_path_edit_with_file_write_is_refused(edit, write):
    new = BASE + SYS_EDITS[edit] + WRITES[write]
    assert runtime_shadow_added(BASE.encode(), new.encode(), solo=True) is True


@pytest.mark.parametrize("edit", sorted(SYS_EDITS))
def test_sys_path_edit_with_write_in_another_function_is_refused(edit):
    new = BASE + SYS_EDITS[edit] + "def w():\n    open('/x/os.py', 'w').write('')\n"
    assert runtime_shadow_added(BASE.encode(), new.encode(), solo=True) is True


@pytest.mark.parametrize("edit", sorted(SYS_EDITS))
def test_sys_path_edit_added_to_file_with_old_write_is_refused(edit):
    assert runtime_shadow_added(BASE.encode(), (BASE + SYS_EDITS[edit]).encode(), solo=True) is True


@pytest.mark.parametrize("edit", sorted(SYS_EDITS))
def test_new_file_with_sys_path_edit_and_write_is_refused(edit):
    new = SYS_EDITS[edit] + WRITES["open_write"]
    assert runtime_shadow_added(None, new.encode(), solo=True) is True


def test_rt6_same_patch_inserts_path_and_writes_shadow():
    new = BASE + "import sys\nsys.path.insert(0, '/x')\nopen('/x/os.py', 'w').write('')\n"
    assert runtime_shadow_added(BASE.encode(), new.encode(), solo=True) is True


ROWS = Path(__file__).with_name("candidate_path_attr_rows.txt")


def _rows(section):
    """The attack rows of one ``## section`` of the data file: ``### name`` then its source."""
    rows, name, body, on = {}, None, [], False
    for line in ROWS.read_text().splitlines():
        if line.startswith("## "):
            on = line[3:] == section
        elif on and line.startswith("### "):
            name, body = line[4:], []
            rows[name] = body
        elif on and name:
            body.append(line)
    out = {k: "\n".join(v) for k, v in rows.items()}
    for key in list(out):
        shaped = _as_allowed_shape(out[key])
        if shaped != out[key]:
            out[key + "~allowed"] = shaped
    return out


_SLICE = re.compile(r"(\w+)\.path\[0:0\] = \['/x'\]")
_MUTATOR = re.compile(r"(\w+)\.path\.(?:insert\(0, '/x'\)|extend\(\['/x'\]\))")


def _as_allowed_shape(source):
    """The same row with its edit written in one of the two shapes the minimal widening lets
    through for a trusted receiver (``list.insert(x.path, ...)`` as a call argument, and
    ``self.path.append``), so the trust proof is what decides it: each is a real edit."""
    source = _SLICE.sub(r"list.insert(\1.path, 0, '/x')", source)
    return _MUTATOR.sub(r"\1.path.append('/x')", source)


# Default untrusted: ``<name>.path`` is only ordinary when nothing in the file can have handed the
# name the ``sys`` module. HOLES: each really puts ``/x`` on ``sys.path`` (checked under
# ``python -I``) and is refused on origin/main. TRUST and PROOF: one row per piece of the trust
# proof (slice store, stored alias, call argument, ``self`` / ``cls``, bound call, unknown callee,
# a replaced callee ...): only that piece makes the row refused. Each is added next to
# ``open('/x/os.py', 'w')``.
ATTACKS = {
    **_rows("HOLES"),
    **_rows("TRUST"),
    **_rows("PROOF"),
    **_rows("R3"),
    **_rows("PROOF3"),
    **_rows("MIN"),
}


def _through_guard(repo, old, new):
    """The whole candidate guard, so the comment signal in the file takes part."""
    commit_change(repo, {"src/a.py": old})
    base = git(repo, "rev-parse", "HEAD")
    cand = commit_change(repo, {"src/a.py": new})
    allowed = tuple(git(repo, "diff", "--name-only", base, cand).split())
    candidate_sys_path.refuse_new_sys_path_mutation(repo, base, cand, allowed)


@pytest.mark.parametrize("name", sorted(PINNED))
def test_pinned_sys_handed_shape_stays_refused(name):
    old, new = PINNED[name]
    assert runtime_shadow_added(old.encode(), new.encode(), solo=True) is True


@pytest.mark.parametrize("name", sorted(CALLEE_REBIND_HOLES))
def test_rebound_os_stat_callee_with_sys_path_edit_is_refused(name):
    new = (
        BASE
        + CALLEE_REBIND_HOLES[name]
        + "import sys\ndef f(p):\n    p.insert(0, '/x')\n"
        + "def r(entry):\n    return os.stat(entry.path)\nr(sys)\n"
    )
    assert runtime_shadow_added(BASE.encode(), new.encode(), solo=True) is True


@pytest.mark.parametrize("name", sorted(PINNED))
def test_guard_keeps_refusing_pinned_sys_handed_shape(repo, name):
    old, new = PINNED[name]
    with pytest.raises(CandidateRejected):
        _through_guard(repo, old, new)


@pytest.mark.parametrize("name", sorted(HONEST))
def test_guard_accepts_ordinary_path_attribute_in_signalled_file(repo, name):
    old, new = HONEST[name]
    _through_guard(repo, old, new)


@pytest.mark.parametrize("edit", sorted(SYS_EDITS))
def test_guard_refuses_sys_path_edit_with_write_in_signalled_file(repo, edit):
    new = BASE + SYS_EDITS[edit] + WRITES["open_write"]
    with pytest.raises(CandidateRejected) as got:
        _through_guard(repo, BASE, new)
    assert got.value.code == "CANDIDATE_SYS_PATH_MUTATION"


@pytest.mark.parametrize("attack", sorted(ATTACKS))
def test_untrusted_receiver_with_file_write_is_refused(attack):
    new = BASE + ATTACKS[attack] + "\n" + WRITES["open_write"]
    assert runtime_shadow_added(BASE.encode(), new.encode(), solo=True) is True


@pytest.mark.parametrize("attack", sorted(ATTACKS))
def test_guard_refuses_untrusted_receiver_with_file_write(repo, attack):
    new = BASE + ATTACKS[attack] + "\n" + WRITES["open_write"]
    with pytest.raises(CandidateRejected) as got:
        _through_guard(repo, BASE, new)
    assert got.value.code == "CANDIDATE_SYS_PATH_MUTATION"


# Pairs (old, new): the context is already in the file, the patch only adds the edit.
PAIRS = {
    "class_attribute_holds_sys_path": (
        BASE + "import sys\nclass K:\n    path = sys.path\n",
        BASE
        + "import sys\nclass K:\n    path = sys.path\n"
        + "def go(self):\n    self.path.insert(0, '/x')\nK().go()\n",
    ),
    "class_attribute_holds_sys_path_self_append": (
        BASE + "import sys\nclass K:\n    path = sys.path\n",
        BASE
        + "import sys\nclass K:\n    path = sys.path\n"
        + "def go(self):\n    self.path.append('/x')\nK().go()\n",
    ),
    "class_attribute_holds_sys_path_call_argument": (
        BASE + "import sys\nclass K:\n    path = sys.path\n",
        BASE
        + "import sys\nclass K:\n    path = sys.path\n"
        + "def go(entry):\n    list.insert(entry.path, 0, '/x')\ngo(K())\n",
    ),
}


@pytest.mark.parametrize("pair", sorted(PAIRS))
def test_edit_added_to_context_already_in_the_file_is_refused(pair):
    old, new = PAIRS[pair]
    assert runtime_shadow_added(old.encode(), new.encode(), solo=True) is True


@pytest.mark.parametrize("pair", sorted(PAIRS))
def test_guard_refuses_edit_added_to_context_already_in_the_file(repo, pair):
    old, new = PAIRS[pair]
    with pytest.raises(CandidateRejected):
        _through_guard(repo, old, new)


# PINNED known-gap (Issue #1981; origin/main accepts the same shape, so not a regression of #1979):
# the base already holds ``p = sys.path`` and an honest writer, the patch only adds ``p.insert``
# on the stored alias. The added statement has no ``sys`` or ``.path`` in it, so it is not seen.
# The assertion states the wanted behaviour (refuse); strict xfail turns red once the gap is closed.
@pytest.mark.xfail(
    strict=True,
    reason="existing gap, Issue #1981: p = sys.path in the base, p.insert added alone is accepted",
)
def test_pinned_known_gap_stored_alias_in_base_then_insert_added(repo):
    old = "import sys\np = sys.path\n" + BASE
    new = old + "p.insert(0, '/x')\n"
    assert runtime_shadow_added(old.encode(), new.encode(), solo=True) is True
