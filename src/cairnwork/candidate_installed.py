"""What the gate host has installed, for the base-path writer check (#2045).

A name a test imports may be provided by an installed distribution whose import name differs from
its distribution name, or that a test only reaches through another installed package. Neither
shows in the tree, so the check reads the installed metadata and a small built-in table."""

from __future__ import annotations

import functools
import re
from importlib import metadata

_DIST_OF = {
    "yaml": "pyyaml",
    "pil": "pillow",
    "sklearn": "scikit-learn",
    "bs4": "beautifulsoup4",
    "jwt": "pyjwt",
    "attr": "attrs",
    "cv2": "opencv-python",
    "dateutil": "python-dateutil",
    "dotenv": "python-dotenv",
    "serial": "pyserial",
    "docx": "python-docx",
    "git": "gitpython",
    "zmq": "pyzmq",
    "skimage": "scikit-image",
    "openssl": "pyopenssl",
    "crypto": "pycryptodome",
    "nacl": "pynacl",
    "magic": "python-magic",
    "jose": "python-jose",
    "ldap": "python-ldap",
    "usb": "pyusb",
    "fitz": "pymupdf",
    "mysqldb": "mysqlclient",
    "psycopg2": "psycopg2-binary",
}
_REQ = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)")
_GONE = (OSError, ValueError, UnicodeError, KeyError, TypeError, AttributeError)


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).casefold()


@functools.cache
def _load() -> tuple[dict[str, list[str]], dict[str, list[str]]]:
    """Top-level import name -> distributions, and distribution -> required distributions."""
    by_import: dict[str, list[str]] = {}
    requires: dict[str, list[str]] = {}
    try:
        for dist in metadata.distributions():
            name = dist.metadata["Name"]
            if not name:
                continue
            key = _norm(name)
            requires[key] = [
                _norm(m.group(1))
                for r in dist.requires or ()
                if "extra ==" not in r and (m := _REQ.match(r))
            ]
            for top in (dist.read_text("top_level.txt") or "").split():
                by_import.setdefault(top.casefold(), []).append(key)
    except _GONE:
        pass
    return by_import, requires


class Installed:
    """Distribution facts keyed by casefolded import name."""

    def __init__(self, named: set[str]) -> None:
        self.by_import, self.requires = _load()
        self._dist_imports: dict[str, set[str]] = {}
        for top, dists in self.by_import.items():
            for dist in dists:
                self._dist_imports.setdefault(dist, set()).add(top)
        self.transitive = self._reach(named)

    def dists(self, key: str) -> set[str]:
        """Distribution names (underscored) that may provide this import name."""
        found = set(self.by_import.get(key, ()))
        if key in _DIST_OF:
            found.add(_norm(_DIST_OF[key]))
        return {d.replace("-", "_") for d in found}

    def installed(self, key: str) -> bool:
        return key in self.by_import

    def _reach(self, named: set[str]) -> set[str]:
        """Import names of every distribution an installed package a test names requires."""
        todo = [d for key in named for d in self.by_import.get(key, ())]
        seen: set[str] = set()
        while todo:
            dist = todo.pop()
            if dist in seen:
                continue
            seen.add(dist)
            todo.extend(self.requires.get(dist, ()))
        out: set[str] = set()
        for dist in seen:
            out.add(dist.replace("-", "_"))
            out |= self._dist_imports.get(dist, set())
        return out
