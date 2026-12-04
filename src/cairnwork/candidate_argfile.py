"""An ``@file`` word after ``-k`` / ``-m`` in a pytest config (#2045).

pytest expands ``@name`` as an argument file wherever the word stands, so ``-k @name`` is an
ordinary expression only when no such file exists in the tree."""

from __future__ import annotations

import re

_WORD = re.compile(
    r"""(?:^|[\s,\[({:'"])-[km](?:\s*[=\s]\s*|['"]\s*,\s*['"])['"]?@([^\s'",\]}]+)"""
)


def argfile_in_tree(text: str, paths) -> bool:
    """Whether a ``-k @name`` / ``-m @name`` in ``text`` names a file that the tree holds."""
    lowered = {p.casefold() for p in paths}
    for name in _WORD.findall(text):
        key = name.casefold().lstrip("./")
        if key in lowered or any(p.endswith("/" + key) for p in lowered):
            return True
    return False
