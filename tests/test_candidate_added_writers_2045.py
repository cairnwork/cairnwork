"""#2045 D2: import roots named by Python sources (AST writers, links)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from cairnwork.candidate_added_roots import ImportRoots, import_roots

Files = dict[str, str | tuple[str, str]]


def _git(cwd: Path, *args: str) -> str:
    cmd = ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args]
    return subprocess.run(cmd, cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def _repo(tmp_path: Path, files: Files) -> tuple[Path, str]:
    """Writes ``files`` (a ``("link", target)`` value is a symlink) and commits them."""
    repo = tmp_path / "repo"
    if not (repo / ".git").exists():
        repo.mkdir(parents=True, exist_ok=True)
        _git(repo, "init", "-q")
    for name, body in files.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.is_symlink() or path.exists():
            path.unlink()
        if isinstance(body, tuple):
            path.symlink_to(body[1])
        else:
            path.write_text(body)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "c")
    return repo, _git(repo, "rev-parse", "HEAD")


def _roots(tmp_path: Path, files: Files) -> ImportRoots:
    return import_roots(*_repo(tmp_path, files))


def _w(body: str, path: str = "tests/conftest.py") -> Files:
    return {path: "import os, sys\nfrom pathlib import Path\n\n\ndef add():\n" + body}


J = "os.path.join('third_party', 'vendor')"
TV = "third_party/vendor"
NAMED = [  # (source, the one root it names)
    ("    sys.path.insert(0, 'ven' + 'dor')\n", "vendor"),
    ("    from site import addsitedir\n    addsitedir('vendor')\n", "vendor"),
    ("    from site import addsitedir as ad\n    ad('vendor')\n", "vendor"),
    ("    from sys import path as p\n    p.insert(0, 'vendor')\n", "vendor"),
    ("    import sys as s\n    s.path.insert(0, 'vendor')\n", "vendor"),
    ("    sys.path[:0] = ['vendor']\n", "vendor"),
    ("    sys.path: list = ['vendor']\n", "vendor"),
    ("    sys.path.extend(['vendor'])\n", "vendor"),
    ("    sys.path.__iadd__(['vendor'])\n", "vendor"),
    ("    sys.path += ['vendor']\n", "vendor"),
    (f"    sys.path.insert(0, {J})\n", TV),
    ("    sys.path.insert(0, os.sep.join(['third_party', 'vendor']))\n", TV),
    ("    sys.path.append(str(Path(__file__).parent.parent / 'third_party' / 'vendor'))\n", TV),
    (
        "    sys.path.insert(0, os.path.join(os.path.dirname(__file__), 'sub', 'lib'))\n",
        "tests/sub/lib",
    ),
    ("    sys.path.insert(0, os.path.abspath(os.path.dirname(__file__) + '/../src'))\n", "src"),
    ("    sys.path.append(str(Path(__file__).resolve().parent / 'lib'))\n", "tests/lib"),
]


@pytest.mark.parametrize(("body", "root"), NAMED)
def test_a_readable_writer_names_one_root(tmp_path: Path, body: str, root: str) -> None:
    roots = _roots(tmp_path, _w(body))
    assert not roots.wide, roots.reasons
    assert root in roots.explicit


WIDE = [
    "    sys.path.insert(0, '%s/vendor' % os.getcwd())\n",
    "    sys.path.insert(0, '{}/vendor'.format(os.getcwd()))\n",
    "    sys.path.insert(0, f'{ROOT}/vendor')\n",
    "    sys.path.insert(0, ROOT)\n",
    "    sys.path.insert(0, '/opt/vendor')\n",
    "    sys.path.insert(0, ''.join(['ven', 'dor']))\n",
    "    sys.path.insert(0, 'venXdor'.replace('X', ''))\n",
    "    sys.path.insert(0, '../outside')\n",
    "    sys.path.insert(i, 'vendor')\n",
    "    sys.path.__setitem__(slice(0, 0), ['vendor'])\n",
    "    p = sys.path\n    p.insert(0, 'vendor')\n",
    "    ins = sys.path.insert\n    ins(0, 'vendor')\n",
    "    keep(sys.path)\n",
    "    getattr(sys, 'path').insert(0, 'vendor')\n",
    "    for sys.path in [['vendor']]:\n        pass\n",
    "    s = sys\n    s.path.insert(0, 'vendor')\n",
    "    g(sys)\n",
    "    f = site.addsitedir\n    f('vendor')\n",
    "    sys.path.insert(-1, 'vendor')\n",
    "    sys.path.insert(0, '..')\n",
    "    g(sys.path)\n",
]


@pytest.mark.parametrize("body", WIDE)
def test_an_unreadable_writer_widens(tmp_path: Path, body: str) -> None:
    roots = _roots(tmp_path, _w(body))
    assert roots.wide and "vendor" not in roots.explicit


def test_unparsable_and_too_deep_sources_widen(tmp_path: Path) -> None:
    assert _roots(tmp_path / "a", {"tests/conftest.py": "def (:\n"}).wide
    deep = "sys.path.insert(0, " + " + ".join(["'a'"] * 3000) + ")\n"
    assert _roots(tmp_path / "b", {"tests/conftest.py": "import sys\n" + deep}).wide


QUIET = [
    "    if 'vendor' not in sys.path:\n        print('missing')\n    return len(sys.path)\n",
    "    sys.path.remove('x')\n    sys.path.pop()\n    sys.path.copy()\n    print(sys.path)\n",
    "    mock.patch('x.y', f'{os.sep}a')\n",
    "    os.environ['HOME'] = f'{os.sep}h'\n",
    "    subprocess.run(['git', '-C', f'{os.sep}r'])\n",
    "    env = {**os.environ, 'LANG': 'C'}\n",
    "    importlib.import_module(name)\n",
    "    monkeypatch.setattr(sys, 'argv', [])\n    getattr(sys, 'version_info')\n",
    "    sys.path.sort()\n    sys.path.reverse()\n    sys.path.clear()\n    sys.path.index('x')\n",
    "    for p in sys.path:\n        print(p)\n    x = sys.path[:]\n    assert sys.path[0]\n",
    "    print(f'{sys.path}')\n    y = [*sys.path]\n    sys.exit(0)\n",
]


@pytest.mark.parametrize("body", QUIET)
def test_reads_and_loose_words_do_not_widen(tmp_path: Path, body: str) -> None:
    roots = _roots(tmp_path, _w(body))
    assert not roots.wide and roots.reasons == () and "vendor" not in roots.explicit


def test_writer_root_seen_through_a_link(tmp_path: Path) -> None:
    files: Files = {
        **_w("    sys.path.insert(0, 'build/vendor')\n"),
        "out/vendor/m.py": "",
        "build": ("link", "out"),
    }
    assert "out/vendor" in _roots(tmp_path, files).explicit
    moved = _roots(tmp_path, {"out2/vendor/m.py": "", "build": ("link", "out2")})
    assert "out2/vendor" in moved.explicit


def test_writers_order_around_config_roots(tmp_path: Path) -> None:
    body = "    sys.path.append('tail')\n    sys.path.insert(0, 'head')\n"
    files = {"pytest.ini": "[pytest]\npythonpath = src\n", **_w(body, "t/conftest.py")}
    c = _roots(tmp_path / "c", files)
    assert c.order.index("head") < c.order.index("src") < c.order.index("tail")
    assert len(set(c.order)) == len(c.order) and set(c.order) == c.explicit


def test_relative_inserts_and_appends_around_the_verifier_roots(tmp_path: Path) -> None:
    body = "    sys.path.insert(0, 'v')\n    sys.path.append('t')\n    sys.path += ['u']\n"
    order = import_roots(*_repo(tmp_path, _w(body)), import_paths=["lib"]).order
    assert order.index("tests/v") < order.index("lib") < order.index("t") < order.index("u")


@pytest.mark.parametrize(
    ("body", "first"),
    [
        ("    sys.path.insert(0, 'a')\n    sys.path.insert(0, 'b')\n", "b"),
        ("    sys.path.insert(0, 'a')\n    sys.path.insert(1, 'b')\n", "a"),
    ],
)
def test_inserts_keep_their_run_order(tmp_path: Path, body: str, first: str) -> None:
    order = _roots(tmp_path, _w(body)).order
    assert order.index(first) < order.index({"a": "b", "b": "a"}[first])


@pytest.mark.parametrize("path", ["tests/conftest.py", "tests/support.py"])
def test_test_commit_sources_join_the_roots(tmp_path: Path, path: str) -> None:
    repo, base = _repo(tmp_path, {"src/m.py": ""})
    _, head = _repo(tmp_path, _w("    sys.path.insert(0, 'vendor')\n", path))
    assert "vendor" not in import_roots(repo, base).explicit
    assert "vendor" in import_roots(repo, base, test_commit=head).explicit


def _blocked(roots: ImportRoots, *real: str) -> bool:
    return roots.wide or any(r in roots.explicit for r in real)


def _reasons(roots: ImportRoots, word: str) -> bool:
    return roots.wide and any(word in r for r in roots.reasons)


_PJ = "os.path.join(os.path.dirname(__file__), 'link', '..', 'vendor')"
_PP = "str(Path(__file__).parent / 'link' / '..' / 'vendor')"
_J = f"import os, sys\nsys.path.insert(0, {_PJ})\n"
_P = f"import sys\nfrom pathlib import Path\nsys.path.insert(0, {_PP})\n"


@pytest.mark.parametrize(
    ("body", "link", "target"),
    [
        ("import sys\nsys.path.insert(0, 'link/../vendor')\n", "link", "out/sub"),
        (_J, "tests/link", "../out/sub"),
        (_P, "tests/link", "../out/sub"),
    ],
)
def test_dotdot_after_a_component_does_not_collapse_through_a_link(
    tmp_path: Path, body: str, link: str, target: str
) -> None:
    files: Files = {"tests/conftest.py": body, link: ("link", target)}
    roots = _roots(tmp_path, {**files, "out/vendor/m.py": "", "out/sub/x.py": ""})
    assert _blocked(roots, "out/vendor")


def test_a_symlinked_source_is_not_read_as_its_link_text(tmp_path: Path) -> None:
    body = "import os, sys\nsys.path.insert(0, os.path.join(os.path.dirname(__file__), 'lib'))\n"
    files: Files = {"tests/shared/c.py": body, "tests/conftest.py": ("link", "shared/c.py")}
    assert _blocked(_roots(tmp_path, files), "tests/lib")


SYS_HOPS = [
    "import sys\nsys.__dict__['path'].insert(0, 'vendor')\n",
    "import sys\nsys.__getattribute__('path').insert(0, 'vendor')\n",
    "import sys\nsys.__setattr__('path', ['vendor'])\n",
    "import os\nos.sys.path.insert(0, 'vendor')\n",
    "import os\nos.path.os.sys.path.insert(0, 'vendor')\n",
    "import posixpath\nposixpath.os.sys.path.insert(0, 'vendor')\n",
    "from os import sys\nsys.path.insert(0, 'vendor')\n",
    "from os import sys as s\ns.path.insert(0, 'vendor')\n",
    "from posixpath import os as o\no.sys.path.insert(0, 'vendor')\n",
    "import os\ngetattr(os, 'sys').path.insert(0, 'vendor')\n",
    "import sys\nsys.modules['sys'].path.insert(0, 'vendor')\n",
    "from foo import bar as sys\nsys.path.insert(0, 'vendor')\n",
]


@pytest.mark.parametrize("body", SYS_HOPS)
def test_sys_reached_without_its_name_is_blocked(tmp_path: Path, body: str) -> None:
    assert _blocked(_roots(tmp_path, {"tests/conftest.py": body}), "vendor")


@pytest.mark.parametrize(
    ("support", "conftest"),
    [
        ("import sys as s\n", "from tests.support import s\ns.path.insert(0, 'vendor')\n"),
        ("import sys\n", "from helper import sys as q\nq.path.insert(0, 'vendor')\n"),
    ],
)
def test_sys_handed_over_by_another_module_is_blocked(
    tmp_path: Path, support: str, conftest: str
) -> None:
    files: Files = {
        "tests/support.py": support,
        "tests/helper.py": support,
        "tests/conftest.py": conftest,
    }
    assert _blocked(_roots(tmp_path, files), "vendor")


MUST_PASS = [
    "import os\nos.environ.get('PYTHONPATH', os.getcwd())\nos.getenv('PYTHONPATH', d)\n",
    "import os\nos.environ.get('PYTEST_ADDOPTS', str(1))\nos.environ['HOME'] = 'x'\n",
    "import sys\n",
    "import sys\nsys.exit(0)\nprint(sys.platform, sys.version_info)\n",
    "from os import path\nfrom os import getcwd\n",
    "import xsys\nimport xsite\n",
    "import sys as s\nprint(s.path)\n",
    "import sys\nfrom helper import thing\nprint(len(sys.path), 'x' in sys.path)\n",
]


@pytest.mark.parametrize("body", MUST_PASS)
def test_honest_reads_stay_quiet(tmp_path: Path, body: str) -> None:
    roots = _roots(tmp_path, {"tests/conftest.py": body})
    assert not roots.wide and roots.reasons == ()


@pytest.mark.parametrize(
    ("body", "first", "second"),
    [
        ("    site.addsitedir('a')\n    sys.path.insert(0, 'b')\n", "b", "a"),
        ("    sys.path.append('b')\n    site.addsitedir('a')\n", "b", "a"),
        ("    sys.path[:0] = ['a', 'b']\n", "a", "b"),
    ],
)
def test_writers_keep_their_order(tmp_path: Path, body: str, first: str, second: str) -> None:
    order = _roots(tmp_path, _w("    import site\n" + body, "conftest.py")).order
    assert order.index(first) < order.index(second)


def test_an_insert_past_the_front_entries_is_not_placed_before_config_roots(
    tmp_path: Path,
) -> None:
    files = {"pytest.ini": "[pytest]\npythonpath = src\n", **_w("    sys.path.insert(3, 'x')\n")}
    roots = _roots(tmp_path, files)
    assert roots.wide or roots.order.index("x") > roots.order.index("src")


def test_addsitedir_taken_as_a_value_says_so(tmp_path: Path) -> None:
    body = "    import site\n    f = site.addsitedir\n    f('vendor')\n"
    assert _reasons(_roots(tmp_path, _w(body)), "addsitedir")


REBOUND = [
    "sys = Fake()\nsys.path.insert(0, 'vendor')\n",
    "def sys():\n    pass\n\n\nsys.path.insert(0, 'vendor')\n",
    "import site\n\n\ndef site():\n    pass\n\n\nsite.addsitedir('vendor')\n",
]


@pytest.mark.parametrize("body", REBOUND)
def test_a_rebound_sys_or_site_name_widens(tmp_path: Path, body: str) -> None:
    assert _reasons(_roots(tmp_path, {"tests/conftest.py": body}), "rebound")
