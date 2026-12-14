"""Names a command-line module binds on first use instead of at import (``--help`` speed).

A command's ``--help`` and its argument errors need only argparse, yet importing the engine
before argparse runs cost about 0.1 s of a 0.16 s call (some 400 modules). A module lists the
names it would import from the engine and gets back its PEP 562 ``__getattr__`` and a ``load``
function. ``load`` imports every listed name into the module's globals, except a name already
there: a test's ``monkeypatch.setattr`` on the module still wins, as it did when the import was
eager. Each function that uses a listed name calls ``load()`` first; code outside that reads
``module.name`` (or ``from module import name``) gets it through ``__getattr__``. A name that is
missing from its home module fails at that first use with the same ``ImportError`` an eager
import would have raised at import time.

The module also imports the same names under ``TYPE_CHECKING``, so type checking and the
import-linter contracts see the same graph as before; tests/test_lazy_names.py checks that the
two lists agree.

One difference from an eager import: the names are read from their home modules when first
loaded, so a patch of a home module (not of this module) that is live at that moment is bound.
No test patches a home module's attribute while a lazy module loads (the same test file pins
this); patch the lazy module's own attribute instead, as the suite already does.
"""

from __future__ import annotations

import importlib
from collections.abc import Callable
from typing import Any


def bind(
    namespace: dict[str, Any], names: dict[str, str], modules: dict[str, str] | None = None
) -> tuple[Callable[[str], Any], Callable[[], None]]:
    """``names`` maps each name to its home module, ``modules`` each name bound to a whole
    module (``import m`` / ``from package import m``) to that module. Returns (``__getattr__``,
    ``load``)."""
    modules = modules or {}

    def load() -> None:
        for name, module_name in modules.items():
            if name not in namespace:
                namespace[name] = importlib.import_module(module_name)
        for name, home in names.items():
            if name not in namespace:
                module = importlib.import_module(home)
                try:
                    namespace[name] = getattr(module, name)
                except AttributeError:
                    raise ImportError(f"cannot import name {name!r} from {home!r}") from None

    def module_getattr(name: str) -> Any:
        if name not in names and name not in modules:
            raise AttributeError(f"module {namespace['__name__']!r} has no attribute {name!r}")
        load()
        return namespace[name]

    return module_getattr, load
