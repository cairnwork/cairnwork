"""Names a command-line module binds on first use instead of at import (``--help`` speed).

A command's ``--help`` and its argument errors need only argparse, yet importing the engine before
argparse runs cost about 0.1 s of a 0.16 s call (some 400 modules). A module lists the names it
would import from the engine, writes those imports out literally in an ``_imports()`` function (so
the #995 deny-absence guard reads each one), and gets back its PEP 562 ``__getattr__`` and a
``load`` function. ``load`` calls ``_imports()`` and puts every listed name into the module's
globals, except a name already there: a test's ``monkeypatch.setattr`` on the module still wins, as
it did when the import was eager. Each function that uses a listed name calls ``load()`` first;
code outside that reads ``module.name`` (or ``from module import name``) gets it through
``__getattr__``. A name that is missing from its home module fails at that first use with the same
``ImportError`` an eager import would have raised at import time (the literal ``from`` import
raises it).

The module also imports the same names under ``TYPE_CHECKING``, so type checking and the
import-linter contracts see the same graph as before; tests/test_lazy_names.py checks that the
two lists agree.

One difference from an eager import: the names are read from their home modules when first
loaded, so a patch of a home module (not of this module) that is live at that moment is bound.
No test patches a home module's attribute while a lazy module loads (the same test file pins
this); patch the lazy module's own attribute instead, as the suite already does.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any


def bind(
    namespace: dict[str, Any],
    names: tuple[str, ...],
    importer: Callable[[], dict[str, Any]],
) -> tuple[Callable[[str], Any], Callable[[], None]]:
    """``names`` lists every lazy name; ``importer`` imports them all literally and returns
    them by name. Returns (``__getattr__``, ``load``)."""
    expected = frozenset(names)

    def load() -> None:
        values = importer()
        if values.keys() != expected:
            raise RuntimeError(
                f"lazy name list and importer disagree: {sorted(values.keys() ^ expected)}"
            )
        for name, value in values.items():
            if name not in namespace:
                namespace[name] = value

    def module_getattr(name: str) -> Any:
        if name not in expected:
            raise AttributeError(f"module {namespace['__name__']!r} has no attribute {name!r}")
        load()
        return namespace[name]

    return module_getattr, load
