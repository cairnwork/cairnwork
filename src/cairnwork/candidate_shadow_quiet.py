"""Strict, fail-closed tree-shape rules for the #1941 quiet-tree exemption."""

from __future__ import annotations

import configparser
import tomllib
from collections.abc import Iterable
from pathlib import Path

from cairnwork.candidate_shadow_member import _name_key
from cairnwork.git_read_cap import read_git_bytes
from cairnwork.gitcmd import GitCommandError

_INERT = frozenset(
    name
    for name in (
        "README",
        "README.md",
        "README.rst",
        "README.txt",
        "LICENSE",
        "LICENSE.txt",
        "LICENSE.md",
        "COPYING",
        "CHANGELOG.md",
        "CHANGES.md",
        "CONTRIBUTING.md",
        ".gitignore",
        ".gitattributes",
    )
)
# Quiet-tree configs may state only the one discovery setting used by the honest
# shape. BASE_KEYS is the verifier's broader base-config contract, not this allowlist.
_PYTEST_KEYS = frozenset({"testpaths"})


def inert_filename(name: str) -> bool:
    return name in _INERT


def strict_tree_signal(repo: Path, entries: Iterable[tuple[int, str, str, str]]) -> bool:
    """Return True for aliases, packaging metadata, tox, or non-allowlisted config."""
    if _ancestor_pytest_setup(repo):
        return True
    entries = tuple(entries)
    paths = {path for _, _, _, path in entries}
    modes = {path: mode for mode, _, _, path in entries}
    for mode, _, oid, path in entries:
        segments = path.split("/")
        if any(segment in _INERT for segment in segments[:-1]):
            return True
        if segments[-1] in _INERT and (len(segments) != 1 or mode not in {0o100644, 0o100755}):
            return True
        if segments[-1] == "py.typed":
            parent = path.rpartition("/")[0]
            try:
                payload = _read(repo, oid)
            except ValueError:
                return True
            if (
                not parent
                or mode not in {0o100644, 0o100755}
                or payload not in {b"", b"partial", b"partial\n"}
                or f"{parent}/__init__.py" not in paths
                or modes.get(f"{parent}/__init__.py") not in {0o100644, 0o100755}
            ):
                return True
        parts = [_name_key(part) for part in path.split("/")]
        if any(_metadata_segment(part) for part in parts):
            return True
        leaf = parts[-1]
        try:
            if leaf == "uv.lock" and _bad_uv_lock(_read(repo, oid)):
                return True
            config_names = {
                "pyproject.toml",
                "pytest.ini",
                ".pytest.ini",
                "setup.cfg",
                "tox.ini",
                "tox.toml",
            }
            if leaf not in config_names:
                if leaf in {_name_key(name) for name in _INERT} and _inert_content_signal(
                    _read(repo, oid)
                ):
                    return True
                continue
            text = _read(repo, oid).decode("utf-8")
            if _bad_config(leaf, text):
                return True
            if leaf in {"pyproject.toml", "pytest.ini", ".pytest.ini", "setup.cfg"}:
                configured = _configured_testpaths(leaf, text)
                existing = {
                    "/".join(path.split("/")[:index])
                    for path in paths
                    for index in range(1, len(path.split("/")))
                }
                if any(value not in existing for value in configured):
                    return True
        except (UnicodeError, ValueError, configparser.Error, tomllib.TOMLDecodeError):
            return True
    return False


def _ancestor_pytest_setup(repo: Path) -> bool:
    """Refuse the quiet-tree exemption when pytest can discover setup above the git root."""
    try:
        for ancestor in repo.resolve().parents:
            if (ancestor / "conftest.py").is_file():
                return True
            for name in (
                "pytest.toml",
                ".pytest.toml",
                "pytest.ini",
                ".pytest.ini",
                "pyproject.toml",
                "tox.ini",
                "setup.cfg",
            ):
                path = ancestor / name
                if not path.is_file():
                    continue
                if name in {
                    "pytest.toml",
                    ".pytest.toml",
                    "pytest.ini",
                    ".pytest.ini",
                }:
                    return True
                text = path.read_text(encoding="utf-8")
                if _ancestor_config_has_pytest(name, text):
                    return True
    except (OSError, UnicodeError, ValueError, configparser.Error, tomllib.TOMLDecodeError):
        return True
    return False


def _ancestor_config_has_pytest(name: str, text: str) -> bool:
    if name == "pyproject.toml":
        data = tomllib.loads(text)
        tool = data.get("tool", {})
        return isinstance(tool, dict) and isinstance(tool.get("pytest"), dict)
    parser = configparser.ConfigParser(interpolation=None)
    parser.read_string(text)
    sections = {_name_key(section) for section in parser.sections()}
    if name == "tox.ini":
        return "pytest" in sections
    return bool(sections & {"tool:pytest", "pytest"})


def _read(repo: Path, oid: str) -> bytes:
    try:
        return read_git_bytes(repo, "cat-file", "blob", oid)
    except (GitCommandError, OSError, ValueError) as exc:
        raise ValueError("quiet tree blob unreadable") from exc


def _metadata_segment(part: str) -> bool:
    return part.endswith((".egg-info", ".dist-info", ".egg-link")) or part.startswith(
        "__editable__"
    )


def _inert_content_signal(raw: bytes) -> bool:
    """Inert names skip only the unknown-file rule; refuse runnable/import setup text."""
    text = raw.decode("utf-8")
    return any(
        signal in text.casefold()
        for signal in (">>>", "sys.path", "pythonpath", "python_paths", "pytest_plugins")
    )


def _bad_config(leaf: str, text: str) -> bool:
    if leaf in {"tox.ini", "tox.toml"}:
        return True
    if leaf == "pyproject.toml":
        return _bad_pyproject(tomllib.loads(text))
    parser = configparser.ConfigParser(interpolation=None)
    parser.read_string(text)
    sections = [_name_key(section) for section in parser.sections()]
    if leaf == "setup.cfg":
        if any(s.startswith("testenv") or s.startswith("tox") for s in sections):
            return True
        options = next((s for s in parser.sections() if _name_key(s) == "options"), None)
        if options and any(_name_key(key) == "package_dir" for key, _ in parser.items(options)):
            return True
        pytest_sections = ["tool:pytest", "pytest"]
    else:
        pytest_sections = ["pytest"]
    for section in pytest_sections:
        actual = next((s for s in parser.sections() if _name_key(s) == section), None)
        if actual:
            keys = {_name_key(key) for key, _ in parser.items(actual)}
            if keys - _PYTEST_KEYS or _bad_pytest_options(
                {key: value for key, value in parser.items(actual)}
            ):
                return True
    return False


def _bad_pyproject(data: object) -> bool:
    if not isinstance(data, dict):
        return True
    top = {_name_key(str(key)): value for key, value in data.items()}
    if len(top) != len(data) or set(top) - {"project", "build-system", "tool"}:
        return True
    if any(key in top and not isinstance(top[key], dict) for key in ("project", "build-system")):
        return True
    tool = top.get("tool", {})
    if not isinstance(tool, dict):
        return True
    for name, value in tool.items():
        key = _name_key(str(name))
        if not isinstance(value, dict):
            return True
        if key == "pytest":
            pytest_tables = {_name_key(str(k)): v for k, v in value.items()}
            if len(pytest_tables) != len(value) or set(pytest_tables) - {"ini_options"}:
                return True
            section = pytest_tables.get("ini_options", {})
            if not isinstance(section, dict) or {_name_key(str(k)) for k in section} - _PYTEST_KEYS:
                return True
            if _bad_pytest_options(section):
                return True
            _check_addopts(section.get("addopts"))
        elif key not in {"black", "isort", "pyright"} and not key.startswith(
            ("ruff", "mypy", "coverage")
        ):
            return True
    return False


def _bad_pytest_options(options: dict[object, object]) -> bool:
    normalized = {_name_key(str(key)): value for key, value in options.items()}
    if any(key.startswith("doctest") for key in normalized):
        return True
    paths = normalized.get("testpaths")
    if paths is None:
        return False
    values = paths.split() if isinstance(paths, str) else paths
    return (
        not isinstance(values, list)
        or not values
        or any(value not in {"test", "tests"} for value in values)
    )


def _configured_testpaths(leaf: str, text: str) -> list[str]:
    if leaf == "pyproject.toml":
        data = tomllib.loads(text)
        tool = data.get("tool", {})
        pytest = tool.get("pytest", {}) if isinstance(tool, dict) else {}
        section = pytest.get("ini_options", {}) if isinstance(pytest, dict) else {}
        value = section.get("testpaths") if isinstance(section, dict) else None
    else:
        parser = configparser.ConfigParser(interpolation=None)
        parser.read_string(text)
        section_names = {"tool:pytest", "pytest"} if leaf == "setup.cfg" else {"pytest"}
        values = [
            parser.get(name, "testpaths", fallback=None)
            for name in parser.sections()
            if _name_key(name) in section_names
        ]
        value = next((item for item in values if item is not None), None)
    if value is None:
        return []
    values = value.split() if isinstance(value, str) else value
    return values if isinstance(values, list) and all(isinstance(v, str) for v in values) else [""]


def _check_addopts(value: object) -> None:
    if value is None:
        return
    # The existing scanner performs the authoritative allow-list parse.
    if not isinstance(value, (str, list)):
        raise ValueError("unsupported pytest addopts shape")


def _bad_uv_lock(raw: bytes) -> bool:
    data = tomllib.loads(raw.decode("utf-8"))
    packages = data.get("package", [])
    if not isinstance(packages, list):
        return True
    for package in packages:
        if not isinstance(package, dict):
            return True
        source = package.get("source")
        if source is None:
            return True
        if not isinstance(source, dict) or len(source) != 1:
            return True
        kind, value = next(iter(source.items()))
        if kind == "registry":
            continue
        return True
    return False
