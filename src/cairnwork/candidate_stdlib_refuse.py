"""The refusal loop of the standard-library-named gate (#1829, #2049, #2050)."""

from __future__ import annotations

import posixpath
import unicodedata

from cairnwork.candidate_stdlib_links import is_module
from cairnwork.test_commit_paths import _keys
from cairnwork.workspace import CandidateRejected


def _fold(name: str) -> str:
    return unicodedata.normalize("NFC", name).casefold()


def refuse_named(named, tree, imported, roots, launcher: bool, loose: bool) -> None:
    """Raise for a judged file that can replace a standard-library module (#1829, #2049, #2050)."""
    for path, ctype, directory, indirect in named:
        if indirect:  # a link view or a stdlib-named package member: gated, modules only (#2050)
            if is_module(path) and (launcher or loose or _fold(directory) in (roots or ())):
                raise CandidateRejected(
                    "CANDIDATE_SYS_PATH_MUTATION",
                    f"{path!r}: adds a file named like a standard-library module where it can be "
                    "an import root, so it could replace the real module at run time",
                )
            continue
        if (
            directory == ""
            or _fold(directory) == "src"
            or loose
            or _fold(directory) in (roots or ())
            or "/__pycache__/" in f"/{path.casefold()}/"
            or (posixpath.join(directory, "__init__.py") not in tree)
            or (ctype == "ADD" and (launcher or _name_is_imported(path, imported, tree)))
            or (launcher and ctype == "MODIFY")
        ):
            raise CandidateRejected(
                "CANDIDATE_SYS_PATH_MUTATION",
                f"{path!r}: adds a file named like a standard-library module where it can be an "
                "import root, so it could replace the real module at run time",
            )


def _name_is_imported(path: str, imported: dict[str, set[str]], tree: dict[str, str]) -> bool:
    parts = path.split("/")
    leaf = parts[-1]
    name = parts[-2] if leaf.casefold().split(".", 1)[0] == "__init__" and len(parts) > 1 else leaf
    if name == "__pycache__" and len(parts) > 1:
        return False
    name = name.split(".", 1)[0]
    wanted = set(_keys(name))
    directory = "/".join(parts[:-1])
    for source, names in imported.items():
        source_dir = source.rpartition("/")[0]
        # A bare import in a regular package module cannot resolve a sibling as top-level.
        # Nor can one of its sub-packages: nothing puts the package directory itself in front.
        if (source_dir == directory or source_dir.startswith(directory + "/")) and posixpath.join(
            directory, "__init__.py"
        ) in tree:
            continue
        if "*" in names or wanted & names:
            return True
    return False
