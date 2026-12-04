"""#2045 D2: import roots named by Python sources (AST writers, environment writes, links)."""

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
    (f"    os.environ['PYTHONPATH'] = {J}\n", TV),
    ("    os.environ['PYTHONPATH'] = 'a:vendor'\n", "vendor"),
    ("    os.environ.setdefault('PYTHONPATH', 'vendor')\n", "vendor"),
    ("    os.environ.update(PYTHONPATH='vendor')\n", "vendor"),
    ("    subprocess.run(['x'], env={'PYTHONPATH': 'vendor'})\n", "vendor"),
    ("    subprocess.run(['x'], env=dict(os.environ, PYTHONPATH='vendor'))\n", "vendor"),
    ("    from os import environ as e\n    e['PYTHONPATH'] = 'vendor'\n", "vendor"),
    ("    os.environ |= {'PYTHONPATH': 'vendor'}\n", "vendor"),
    ("    dict.update(os.environ, {'PYTHONPATH': 'vendor'})\n", "vendor"),
    ("    mock.patch.dict(os.environ, {'PYTHONPATH': 'vendor'}).start()\n", "vendor"),
    ("    with patch.dict('os.environ', PYTHONPATH='vendor'):\n        pass\n", "vendor"),
]


@pytest.mark.parametrize(("body", "root"), NAMED)
def test_a_readable_writer_names_one_root(tmp_path: Path, body: str, root: str) -> None:
    roots = _roots(tmp_path, _w(body))
    assert not roots.wide, roots.reasons
    assert root in roots.explicit


def test_nox_session_env_names_a_root(tmp_path: Path) -> None:
    nox = (
        "import nox\n\n\n@nox.session\ndef t(session):\n    session.env['PYTHONPATH'] = 'vendor'\n"
    )
    roots = _roots(tmp_path, {"noxfile.py": nox})
    assert not roots.wide and "vendor" in roots.explicit


def test_pytest_addopts_written_in_source_is_read(tmp_path: Path) -> None:
    roots = _roots(tmp_path, _w("    os.environ['PYTEST_ADDOPTS'] = '-p vendorplug'\n"))
    assert not roots.wide and "vendorplug" in roots.plugins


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
    "    subprocess.run(['x'], env={'PYTHONPATH': f'{ROOT}/vendor'})\n",
    "    os.environ.update(build_env())\n",
    "    subprocess.run(['x'], env=make_env())\n",
    "    os.environ[name] = value\n",
    "    os.environ[name] = 'vendor'\n",
    "    os.environ.update({**extra})\n",
    "    os.environ['PYTEST_ADDOPTS'] = opts\n",
    "    e = os.environ\n    e['PYTHONPATH'] = 'vendor'\n",
    "    from tests.support import s\n    s.path.insert(0, 'vendor')\n",
    "    from tests.a import sys\n    sys.path.insert(0, 'vendor')\n",
    "    from tests.a import path as p\n    p.append('vendor')\n",
    "    from tests.support import s\n    s.path += ['vendor']\n",
    "    os.sys.path.insert(0, 'vendor')\n",
    "    mock.patch.dict(os.environ, extra).start()\n",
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
    "    OPTIONS = {'PYTHONPATH': 'vendor'}\n",
    "    call('PYTHONPATH', 'vendor', PYTHONPATH='vendor')\n",
    '    """os.environ[\'PYTHONPATH\'] = \'vendor\'"""\n',
    "    os.environ.get('PYTHONPATH', os.getcwd())\n    os.getenv('PYTHONPATH', d)\n",
    "    os.environ.get('PYTEST_ADDOPTS', str(1))\n",
    "    mock.patch.dict(os.environ, {'HOME': 'h'}, clear=True).start()\n",
    "    self.path.insert(0, 'vendor')\n    cfg.path.append('vendor')\n",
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


UNSAFE = [  # (source, the root it may name): it must widen or name that root
    ("    mock.patch.dict(os.environ, values={'PYTHONPATH': 'vendor'}).start()\n", "vendor"),
    (
        "    mock.patch.dict(in_dict='os.environ', values={'PYTHONPATH': 'vendor'}).start()\n",
        "vendor",
    ),
    ("    os.environ.__ior__({'PYTHONPATH': 'vendor'})\n", "vendor"),
    ("    os.environb[b'PYTHONPATH'] = b'vendor'\n", "vendor"),
    ("    monkeypatch.setitem(os.environ, 'PYTHONPATH', 'vendor')\n", "vendor"),
    ("    for e in (os.environ,):\n        e['PYTHONPATH'] = 'vendor'\n", "vendor"),
    ("    def g(e=os.environ):\n        e['PYTHONPATH'] = 'vendor'\n", "vendor"),
    ("    e = os.environ if c else {}\n    e['PYTHONPATH'] = 'vendor'\n", "vendor"),
    ("    e = x or os.environ\n    e['PYTHONPATH'] = 'vendor'\n", "vendor"),
    ("    a, b = os.environ, 1\n    a['PYTHONPATH'] = 'vendor'\n", "vendor"),
    ("    envs = [os.environ]\n    envs[0]['PYTHONPATH'] = 'vendor'\n", "vendor"),
    ("    f = lambda: os.environ\n    f()['PYTHONPATH'] = 'vendor'\n", "vendor"),
    ("    subprocess.run(['pytest'], cwd='pkg', env={'PYTHONPATH': 'vendor'})\n", "pkg/vendor"),
    (
        "    os.environ['PYTHONPATH'] = 'vendor'\n    subprocess.run(['pytest'], cwd='pkg')\n",
        "pkg/vendor",
    ),
    ("    os.environ['PYTHONPATH'] = 'vendor'\n    os.chdir('pkg')\n", "pkg/vendor"),
    ("    os.environ['PYTHONPATH'] = 'vendor'\n    monkeypatch.chdir('pkg')\n", "pkg/vendor"),
    (
        "    os.environ['PYTHONPATH'] = 'vendor'\n    with contextlib.chdir('pkg'):\n        pass\n",
        "pkg/vendor",
    ),
    ("    from .support import s\n    s.path.insert(0, 'vendor')\n", "vendor"),
    ("    from . import support\n    support.path.insert(0, 'vendor')\n", "vendor"),
    ("    from .support import path as p\n    p.append('vendor')\n", "vendor"),
    ("    from tests.support import *\n    path.insert(0, 'vendor')\n", "vendor"),
]


@pytest.mark.parametrize(("body", "root"), UNSAFE)
def test_an_environment_or_import_shape_widens_or_names_its_root(
    tmp_path: Path, body: str, root: str
) -> None:
    roots = _roots(tmp_path, _w(body))
    assert roots.wide or root in roots.explicit


@pytest.mark.parametrize(
    "body",
    [
        "    subprocess.run(['git', 'x'], cwd='pkg', env={'HOME': 'h'})\n",
        "    os.environ.setdefault('LANG', 'C')\n    os.environ['X'] = 'y'\n",
        "    monkeypatch.setenv('HOME', 'h')\n    os.chdir('pkg')\n",
        "    from .support import helper\n    helper.run()\n    print(helper.name)\n",
        "    from tests.support import *\n    print(sys.path)\n",
    ],
)
def test_the_same_shapes_stay_quiet_when_they_read_or_write_other_keys(
    tmp_path: Path, body: str
) -> None:
    roots = _roots(tmp_path, _w(body))
    assert not roots.wide and roots.reasons == ()


def test_a_gitlink_argfile_named_in_a_source_widens(tmp_path: Path) -> None:
    repo, _ = _repo(tmp_path, _w("    os.environ['PYTEST_ADDOPTS'] = '@args.txt'\n"))
    _git(repo, "update-index", "--add", "--cacheinfo", f"160000,{'a' * 40},args.txt")
    _git(repo, "commit", "-q", "-m", "link")
    assert import_roots(repo, _git(repo, "rev-parse", "HEAD")).wide


def test_mutants_semicolon_dict_ior_and_env_root_order(tmp_path: Path) -> None:
    for i, body in enumerate(
        [
            "    os.environ['PYTHONPATH'] = 'a;vendor'\n",
            "    dict.__ior__(os.environ, {'PYTHONPATH': 'vendor'})\n",
        ]
    ):
        roots = _roots(tmp_path / str(i), _w(body))
        assert not roots.wide and "vendor" in roots.explicit
    body = "    sys.path.append('tail')\n    os.environ['PYTHONPATH'] = 'mid'\n"
    order = _roots(tmp_path / "o", _w(body + "    sys.path.insert(0, 'head')\n")).order
    assert order.index("head") < order.index("mid") < order.index("tail")
