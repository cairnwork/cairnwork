"""Shared helpers for the inv2 (pb) bounded tests (split from test_inv2_pb_bounded.py)."""

from __future__ import annotations

import collections
import itertools
import os
import unicodedata

PROVE = os.environ.get("INV2_PROVE") == "1"
HITS: collections.Counter = collections.Counter()


def _seqs(alphabet, max_len):
    for n in range(max_len + 1):
        yield from itertools.product(alphabet, repeat=n)


def _hidden(ch: str) -> bool:
    cat = unicodedata.category(ch)
    return cat[0] == "C" or cat in ("Zl", "Zp")
