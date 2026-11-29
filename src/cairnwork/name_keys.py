"""Name comparison that treats case and Unicode form as one (#1714).

One APFS name is one file whatever its case or NFC/NFD spelling, so a candidate path is compared
with a configured or base name on either key of ``test_commit_paths._keys``. Matching only ever adds
hits, so a check built on it can only refuse more.
"""

from __future__ import annotations

from cairnwork.test_commit_paths import _keys


def same_name(a: str, b: str) -> bool:
    """``a`` and ``b`` share a comparison key."""
    return not set(_keys(a)).isdisjoint(_keys(b))


def rest_under(path: str, top: str) -> str | None:
    """What lies below directory ``top`` in ``path`` (``""`` for the first level's own name with a
    trailing slash), compared part by part; None when ``path`` is not inside ``top``."""
    parts, tops = path.split("/"), top.split("/")
    if len(parts) <= len(tops) or not all(
        same_name(p, t) for p, t in zip(parts, tops, strict=False)
    ):
        return None
    return "/".join(parts[len(tops) :])
