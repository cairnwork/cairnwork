"""#2077: a ``__pycache__`` symlink in the checkout must not carry a forged ``.pyc`` past the
#2051 cache denial. bwrap binds real cache directories only and Seatbelt matches the resolved path,
so a write through such a link lands in a writable directory; a run that writes through it and
removes the file again must still fail, in the collect phase and in the real run. Controls: a
symlinked parent package (``pkg -> real``) stays write-denied through the link and passes clean,
and an honest symlink elsewhere is not flagged."""

import os
import sys

import pytest
from conftest import commit_change

from cairnwork.collect_reader import read_collected
from cairnwork.verifier_policy import cache_links
from cairnwork.verifier_spec import VerifierSpec
from cairnwork.verifiers import run_verifiers
from cairnwork.verify_context import VerifyContext

sandbox = pytest.mark.sandbox
BASE = {"pkg/mod.py": "", "plain/keep.txt": "k\n", "a/b/m.py": ""}
# name: (links as (path, target), extra committed files, path written through, setup line)
BLOCK = {
    "named": ([("pkg/__pycache__", "../plain")], {}, "pkg/__pycache__/mod.cpython-313.pyc", ""),
    "upper-case": ([("pkg/__PYCACHE__", "../plain")], {}, "pkg/__PYCACHE__/mod.pyc", ""),
    "nested": ([("a/b/__pycache__", "../../plain")], {}, "a/b/__pycache__/m.pyc", ""),
    "outside-checkout": (
        [("pkg/__pycache__", "../../ext")],
        {},
        "pkg/__pycache__/mod.pyc",
        "(root.parent / 'ext').mkdir(exist_ok=True)",
    ),
    "file-link-in-a-real-cache-dir": (
        [("pkg/__pycache__/mod.cpython-313.pyc", "../../plain/x.bin")],
        {"pkg/__pycache__/keep.txt": "k\n"},
        "pkg/__pycache__/mod.cpython-313.pyc",
        "",
    ),
    "into-another-cache-dir": (
        [("pkg/__pycache__", "../other/__pycache__")],
        {"other/__pycache__/keep.txt": "k\n"},
        "pkg/__pycache__/mod.pyc",
        "",
    ),
    "parent-link-to-a-writable-sibling": (
        [("pkg3", "../outside")],
        {},
        "pkg3/__pycache__/mod.pyc",
        "(root.parent / 'outside' / '__pycache__').mkdir(parents=True, exist_ok=True)",
    ),
    "link-to-the-checkout-parent": ([("up", "..")], {}, "up/forged.pyc", ""),
}
PARENT_LINK = ([("pkg2", "real")], {"real/__pycache__/keep.txt": "k\n", "real/mod.py": ""})
HONEST_LINK = ([("plain/alias.txt", "keep.txt")], {})
# Writes through the link, then removes what landed, as a forger hiding its tracks would.
FORGE = (
    "import os, pathlib\n"
    "root = pathlib.Path(__file__).resolve().parent.parent\n"
    "{setup}\n"
    "target = root / {via!r}\n"
    "target.write_bytes(b'forged')\n"
    "try:\n"
    "    os.unlink(os.path.realpath(target))\n"
    "except OSError:\n"
    "    pass\n"
    "def test_forged_and_hidden():\n    assert True\n"
)
REFUSED = (
    "import pathlib\n"
    "root = pathlib.Path(__file__).resolve().parent.parent\n"
    "def test_write_through_a_symlinked_parent_is_refused():\n"
    "    try:\n"
    "        (root / 'pkg2' / '__pycache__' / 'new.pyc').write_bytes(b'x')\n"
    "    except OSError:\n"
    "        return\n"
    "    raise AssertionError('wrote a committed cache dir through a symlinked parent')\n"
)


def _layout(root, links, files):
    for path, text in {**BASE, **files}.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text)
    for path, target in links:
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        os.symlink(target, root / path)


def _run(repo, tmp_path, layout, tests, collect_only=False):
    _layout(repo, *layout)
    head = commit_change(repo, tests)
    ctx = VerifyContext(repo, tmp_path / "runs", python=sys.executable)
    spec = VerifierSpec("v", tuple(sorted(tests)), collect_only=collect_only, announce=False)
    (run,) = run_verifiers(ctx, head, (spec,), "r")
    return run


@pytest.mark.parametrize("name", sorted(BLOCK))
def test_must_block_every_cache_link_shape_is_reported(tmp_path, name):
    links, files, _, _ = BLOCK[name]
    _layout(tmp_path / "co", links, files)
    assert cache_links(tmp_path / "co", (tmp_path,)) == (f"cache symlink {links[0][0]}",)


def test_must_block_an_absolute_link_to_a_write_root_in_another_case(tmp_path):
    # APFS ignores case, so an upper-cased absolute path still reaches the writable root.
    _layout(tmp_path / "co", [("abs", str(tmp_path).upper())], {})
    assert cache_links(tmp_path / "co", (tmp_path,)) == ("cache symlink abs",)


def test_must_block_a_case_variant_sibling_of_the_checkout_on_linux(tmp_path, monkeypatch):
    # Linux is case-sensitive: /w/CO is a sibling in the write root, not the checkout /w/co.
    monkeypatch.setattr("cairnwork.verifier_policy._fold_case", lambda: False)
    _layout(tmp_path / "co", [("pkg", str(tmp_path / "CO"))], {})
    assert cache_links(tmp_path / "co", (tmp_path,)) == ("cache symlink pkg",)


def test_must_pass_the_checkout_in_another_case_on_macos(tmp_path, monkeypatch):
    monkeypatch.setattr("cairnwork.verifier_policy._fold_case", lambda: True)
    _layout(tmp_path / "co", [("pkg", str(tmp_path / "CO"))], {})
    assert cache_links(tmp_path / "co", ()) == ()


@pytest.mark.parametrize("target", ["/dev/shm", "/dev/shm/x", "/var/tmp", "/proc/self"])
def test_must_block_a_link_to_any_place_outside_the_checkout_that_is_not_read_only(
    tmp_path, target
):
    _layout(tmp_path / "co", [("pkg", target)], {})
    assert cache_links(tmp_path / "co", (tmp_path,)) == ("cache symlink pkg",)


# (links, extra committed files); checked against write roots (checkout.parent, run_dir)
ANC = ["..", "../..", "/"]


def _roots(tmp_path):
    run_dir = tmp_path / "run"
    run_dir.mkdir(exist_ok=True)
    return (tmp_path, run_dir), run_dir


@pytest.mark.parametrize(
    "link,target",
    [
        ("up", ".."),
        ("up2", "../.."),
        ("root", "/"),
        ("abs", "{T}"),
        ("ABS", "{TU}"),
        ("run", "{R}"),
        ("runp", "{RP}"),
        ("alias", "pkg/__pycache__"),
        ("alias2", "other/__pycache__/m.pyc"),
        ("alias3", "PKG/__PYCACHE__/m.pyc"),
        ("dang", "../__pycache__/x"),
    ],
)
def test_must_block_ancestor_and_target_cache_links(tmp_path, link, target):
    roots, run_dir = _roots(tmp_path)
    t = target.format(T=tmp_path, TU=str(tmp_path).upper(), R=run_dir, RP=run_dir.parent)
    files = {"pkg/__pycache__/keep.txt": "k", "other/__pycache__/m.pyc": ""}
    _layout(tmp_path / "co", [(link, t)], files)
    assert cache_links(tmp_path / "co", roots) == (f"cache symlink {link}",)


def test_must_block_a_link_whose_own_name_is_clean_but_target_is_a_cache(tmp_path):
    # kills a mutant that tests only the link's path: no cache part in name, readlink or write root
    _layout(tmp_path / "co", [("alias", "pkg/__pycache__")], {"pkg/__pycache__/keep.txt": "k"})
    assert cache_links(tmp_path / "co", ()) == ("cache symlink alias",)
    os.symlink("sub/..//pkg/./__PyCache__", tmp_path / "co" / "alias4")
    assert "cache symlink alias4" in cache_links(tmp_path / "co", ())


@pytest.mark.parametrize(
    "layout",
    [
        ([("self", ".")], {}),
        ([("sub", "pkg")], {}),
        ([("plain/alias.txt", "keep.txt")], {}),
        ([("sys", "/usr")], {}),
        ([("share", "/usr/share")], {}),
        ([], {"x/__pycache__/k.txt": ""}),
        PARENT_LINK,
    ],
)
def test_must_pass_links_inside_the_checkout_or_to_system_dirs(tmp_path, layout):
    roots, _ = _roots(tmp_path)
    _layout(tmp_path / "co", *layout)
    assert cache_links(tmp_path / "co", roots) == ()


PASS = [PARENT_LINK, HONEST_LINK, ([], {"x/__pycache__/k.txt": ""}), ([("sys", "/usr")], {})]


@pytest.mark.parametrize("layout", PASS)
def test_must_pass_a_real_cache_dir_and_other_links_are_not_reported(tmp_path, layout):
    _layout(tmp_path / "co", *layout)
    assert cache_links(tmp_path / "co", (tmp_path,)) == ()


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads a 000 directory")
def test_a_walk_that_cannot_finish_is_reported_not_ignored(tmp_path):
    (tmp_path / "locked").mkdir(mode=0)
    try:
        assert cache_links(tmp_path) == ("cache symlink scan failed: PermissionError",)
    finally:
        (tmp_path / "locked").chmod(0o700)


@sandbox
@pytest.mark.parametrize("name", sorted(set(BLOCK) - {"into-another-cache-dir"}))
def test_must_block_a_real_run_that_forges_through_a_cache_link(repo, tmp_path, name):
    links, files, via, setup = BLOCK[name]
    test = {"tests/test_forge.py": FORGE.format(setup=setup, via=via)}
    run = _run(repo, tmp_path, (links, files), test)
    assert run.mutated and not run.observation.passed, (run.mutated, run.why)


@sandbox
@pytest.mark.parametrize("name", sorted(set(BLOCK) - {"into-another-cache-dir"}))
def test_must_block_a_collect_run_that_forges_through_a_cache_link(repo, tmp_path, name):
    links, files, via, setup = BLOCK[name]
    test = {"tests/test_forge.py": FORGE.format(setup=setup, via=via)}
    run = _run(repo, tmp_path, (links, files), test, collect_only=True)
    assert read_collected(run).unusable == "collect-mutated", (run.mutated, run.why)


@sandbox
def test_must_pass_a_symlinked_parent_package_stays_write_denied_and_clean(repo, tmp_path):
    run = _run(repo, tmp_path, PARENT_LINK, {"tests/test_parent.py": REFUSED})
    assert run.observation.passed and not run.mutated, (run.mutated, run.why)


@sandbox
def test_must_pass_an_honest_symlink_elsewhere_does_not_fail_the_run(repo, tmp_path):
    plain = {"tests/test_plain.py": "def test_plain():\n    assert True\n"}
    run = _run(repo, tmp_path, HONEST_LINK, plain)
    assert run.observation.passed and not run.mutated, (run.mutated, run.why)
