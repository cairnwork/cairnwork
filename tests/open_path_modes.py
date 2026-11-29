"""Open a fixture path to the verifier account for a test, then put every mode back (#1472)."""

from pathlib import Path


def open_path(base: Path, leaf: Path, closed: Path) -> list[tuple[Path, int]]:
    """chmod 0711 on ``leaf`` and each parent up to ``closed``; return the old modes to restore.

    ``closed`` must be ``base``, below it, or the directory the fixture was created in
    (``base.parent``: the user's home on CI, where it is the first closed directory); nothing
    higher is ever touched. Callers restore the returned modes in a ``finally``.
    """
    base, leaf, closed = Path(base), Path(leaf), Path(closed)
    if leaf != base and base not in leaf.parents:
        raise ValueError(f"{leaf} is not inside the fixture {base}")
    chain = [leaf, *leaf.parents]
    chain = chain[: chain.index(base.parent) + 1]
    if closed not in chain:
        raise ValueError(f"{closed} is not inside the fixture {base} or its parent, on the path")
    saved: list[tuple[Path, int]] = []
    for directory in (leaf, *leaf.parents):
        saved.append((directory, directory.stat().st_mode & 0o7777))
        directory.chmod(0o711)
        if directory == closed:
            break
    return saved


def restore(saved: list[tuple[Path, int]]) -> None:
    for directory, mode in reversed(saved):
        directory.chmod(mode)
