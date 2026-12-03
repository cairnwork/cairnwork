"""Interpreter-independent names that can shadow Python's standard library."""

from __future__ import annotations

import sys

_EXTRA_OLD = frozenset(
    "_bootsubprocess _compression _crypt _msi _sha256 _sha512 _testinternalcapi "
    "_xxinterpchannels _xxsubinterpreters _xxtestfuzz xxsubtype".split()
)

STDLIB_NAMES = frozenset(sys.stdlib_module_names) | frozenset(sys.builtin_module_names) | _EXTRA_OLD
