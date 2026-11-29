"""Path comparisons of the namespace shadow check, on the casefold and the NFC key (#1714)."""

from __future__ import annotations

from cairnwork.test_commit_paths import _keys


def _spellings(listing: list[str], paths: tuple[str, ...]) -> dict[str, list[str]]:
    """Each path, and the path with a directory spelled as the base or another path spells it
    (equal up to case): on APFS both land in the one directory, whose on-disk case Python
    matches."""
    wanted = {k for path in paths for prefix in _dir_prefixes(path) for k in _keys(prefix)}
    spelled: dict[str, set[str]] = {}
    for entry in (*listing, *paths):
        for prefix in _dir_prefixes(entry):
            for key in _keys(prefix):
                if key in wanted:
                    spelled.setdefault(key, set()).add(prefix)
    return {
        path: list(
            dict.fromkeys(
                [path]
                + [
                    other + path[len(prefix) :]
                    for prefix in _dir_prefixes(path)
                    for other in sorted({o for k in _keys(prefix) for o in spelled[k]} - {prefix})
                ]
            )
        )
        for path in paths
    }


def _dir_prefixes(path: str) -> list[str]:
    parts = path.split("/")
    return ["/".join(parts[:depth]) for depth in range(1, len(parts))]


def _relative(path: str, root: str) -> str | None:
    if not root:
        return path
    parts, tops = path.split("/"), root.split("/")
    return (
        "/".join(parts[len(tops) :]) if len(parts) > len(tops) and _prefixed(parts, tops) else None
    )


def _under_any(path: str, tops: tuple[str, ...]) -> bool:
    return any(_prefixed(path.split("/"), top.split("/")) for top in tops)


def _under_exact(path: str, tops: tuple[str, ...]) -> bool:
    """Casefold-only ``_under_any``: the test-root exclusion is an exemption, so it never widens."""
    parts = [p.casefold() for p in path.split("/")]
    return any(
        parts[: len(t)] == [p.casefold() for p in t] for top in tops if (t := top.split("/"))
    )


def _prefixed(parts: list[str], tops: list[str]) -> bool:
    """Whether the leading parts equal tops, part by part, on either key (more is refused)."""
    return len(parts) >= len(tops) and all(
        set(_keys(a)) & set(_keys(b)) for a, b in zip(parts, tops, strict=False)
    )


def _fold(parts) -> tuple[tuple[str, ...], ...]:
    """The casefold key and the NFC key of dotted parts, each as a tuple."""
    return tuple(tuple(_keys(part)[i] for part in parts) for i in (0, 1))
