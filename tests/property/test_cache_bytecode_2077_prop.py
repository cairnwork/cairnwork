"""#2077 (Issue #2051): bytecode reaches a checkout neither as a test-commit path nor unnoticed
through a symlink: cache paths are out of scope, and cache or escaping links are reported."""

from __future__ import annotations

import importlib
import tempfile
from pathlib import Path

from hypothesis import example, given, settings
from hypothesis import strategies as st

from cairnwork import test_commit_paths

CACHES = ["__pycache__", "__PyCache__", "__PYCACHE__"]
LOOKALIKES = ["__pycache___", "_pycache_", "pycache"]  # ordinary names, not the cache directory
SUFFIXES = [".pyc", ".pyo", ".PYC", ".Pyo"]
# what the path carries -> whether a test commit may not carry it
PARTS = {
    **{f"{cache}/test_a.py": True for cache in CACHES},
    **{f"test_a{suffix}": True for suffix in SUFFIXES},
    **{f"{name}/test_a.py": False for name in LOOKALIKES},
    "test_pyc.py": False,
    "test_a.pyc.py": False,
}
# link target -> whether it is reported even under a harmless link name
TARGETS = {
    "cache": True,  # a __pycache__ directory inside the checkout
    "run": True,  # the other write root
    "beside": True,  # inside checkout.parent, a write root, but outside the checkout
    "elsewhere": True,  # outside the checkout and under no read-only root
    "module": False,  # an ordinary file of the checkout
    "system": False,  # outside, under a read-only root
}


@settings(deadline=None)
@given(
    st.sampled_from(["tests/", "tests/unit/"]),
    st.sampled_from(sorted(PARTS)),
    st.sampled_from(["A", "M", "D"]),
)
@example("tests/", "__pycache__/test_a.py", "A")
@example("tests/", "test_a.pyc", "M")
def test_a_test_commit_cannot_carry_bytecode(prefix: str, tail: str, status: str) -> None:
    """A ``__pycache__`` directory or a ``.pyc``/``.pyo`` file, in any case, is out of scope for
    every status; a name that only resembles one stays in scope."""
    assert test_commit_paths.out_of_scope(prefix + tail, status) is PARTS[tail]


def _reported(checkout: Path, write_roots: tuple[Path, ...]) -> tuple[str, ...]:
    """The fix's link scan. Without it nothing reports a link, so the answer is then empty."""
    try:
        policy = importlib.import_module("cairnwork.verifier_policy")
    except ModuleNotFoundError as exc:
        if exc.name != "cairnwork.verifier_policy":
            raise
        return ()
    return policy.cache_links(checkout, write_roots)


@settings(deadline=None)
@given(
    st.sampled_from(["", "pkg", "tests/unit", "tests/__pycache__"]),
    st.sampled_from(["helper", *LOOKALIKES, *CACHES]),
    st.sampled_from(sorted(TARGETS)),
)
@example("", "helper", "beside")  # leaves the checkout for a write root
@example("pkg", "helper", "cache")  # points into a cache
@example("pkg", "__PyCache__", "module")  # is a cache, by name
@example("tests/__pycache__", "helper", "module")  # sits in a cache
@example("pkg", "helper", "module")
@example("pkg", "helper", "system")
def test_a_link_that_can_divert_bytecode_is_reported(where: str, name: str, kind: str) -> None:
    """A symlink is reported exactly when it is, sits in or points into a ``__pycache__``, or
    leaves the checkout for anywhere but a read-only system root."""
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp).resolve()
        checkout, run_dir = base / "work" / "co", base / "run"
        places = {
            "cache": checkout / "lib" / "__pycache__",
            "run": run_dir,
            "beside": base / "work" / "beside",
            "elsewhere": base / "elsewhere",
            "module": checkout / "mod.py",
            "system": Path("/usr/lib"),
        }
        for made in ("cache", "run", "beside", "elsewhere"):
            places[made].mkdir(parents=True)
        places["module"].write_text("x = 1\n")
        link = checkout / where / name
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(places[kind])

        found = _reported(checkout, (checkout.parent, run_dir))

        diverts = TARGETS[kind] or name in CACHES or "__pycache__" in where
        rel = link.relative_to(checkout).as_posix()
        assert found == ((f"cache symlink {rel}",) if diverts else ())
