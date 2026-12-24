"""The one path validator for ``allowed_files``: the Issue intake and ``check_task`` (submit)
both call ``path_refusal``, and ``check_candidate_commit`` re-runs ``is_protected`` on every
changed path, so no entry point can disagree about which paths a task may touch.

The list starts from the Nexus one (CI, governance, dependencies, task cards, test
configuration, conftest). Cairnwork's own gate files are added so a task cannot rewrite the
rules that judge it when Cairnwork works on its own repository: the size and Pyright gates,
the security policy, the lint/type configuration, and every package that decides, verifies,
notarizes or sandboxes (``src/cairnwork*``). The rules apply to any target repository: a
client repo that happens to hold such a path is refused too (fail closed, one rule set).
"""

from __future__ import annotations

import fnmatch
import os
import re
from pathlib import PurePosixPath
from typing import Any

from cairnwork.protected_policy import POLICY_ENV, ResolvedPolicy, resolve
from cairnwork_protocol.ids import MAX_ID_BYTES

GITIGNORE = ".gitignore"  # the one dotted file name an allowed file may have
SAFE_PATH = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_./-]*")
PROTECTED_PATHS = (
    ".github",
    ".nexus-core",
    ".gitmodules",
    "docs/governance",
    "docs/agents",
    "docs/testing/test_impact_map.md",
    "tasks",
    "pyproject.toml",
    "uv.lock",
    "AGENTS.md",
    "CLAUDE.md",
    "GEMINI.md",
    "MUSE_PROTO.md",
    "nexus/services/external_intelligence*",
    "scripts/ops/trusted_*",
    "scripts/ops/external_intelligence*",
    "scripts/ops/eia_nightly*",
    "scripts/ops/com.nexus.eia-nightly*",
    "pytest.ini",
    "pytest.toml",
    ".pytest.toml",
    ".pytest.ini",
    "setup.cfg",
    "tox.ini",
    "policy",
    "Makefile",
    # Cairnwork's own gate files (#77)
    "scripts/check_size.py",
    "scripts/pyright_gate.py",
    "SECURITY.md",
    "ruff.toml",
    "pyrightconfig.json",
    "scripts/setup_verifier_user.sh",  # run with privilege by CI and the host setup
    "scripts/setup_verifier_python.sh",
    "scripts/setup_target_venv.sh",
    "scripts/venv_swap.sh",  # sourced by the two setup scripts
    "src/cairnwork*",  # every src/cairnwork package, present or future (prefix match, casefolded)
)
PROTECTED_NAMES = (
    "conftest.py",
    "sitecustomize.py",
    "governance_baseline_manifest*.json",
    "taskfile*",
    "makefile",
    ".pre-commit-config*",
)


_policy: ResolvedPolicy | None = None


def active_policy() -> ResolvedPolicy:
    """The one resolved policy every enforcement site reads (#1585 AC6), resolved once."""
    global _policy
    if _policy is None:
        _policy = resolve(PROTECTED_PATHS, os.environ.get(POLICY_ENV))
    return _policy


def path_refusal(path: Any) -> tuple[str, str] | None:
    """``(reason code, detail)`` when ``path`` may not be an allowed file, else None."""
    if not isinstance(path, str):
        return "TASK_ALLOWED_FILES_INVALID", repr(path)
    if len(path) > MAX_ID_BYTES:  # Core refuses a longer text (#645); SAFE_PATH is ASCII below
        return "TASK_ALLOWED_FILES_INVALID", f"{path[:40]!r}... is over {MAX_ID_BYTES} bytes"
    if is_protected(path):  # first, so ".github/x" is "protected" rather than "dotted"
        return "TASK_ALLOWED_FILES_PROTECTED", protected_note(path)
    checked = path  # only a final segment of exactly ".gitignore" is let through (as "x")
    if path == GITIGNORE or path.endswith("/" + GITIGNORE):
        checked = path[: -len(GITIGNORE)] + "x"
    if not SAFE_PATH.fullmatch(checked) or PurePosixPath(checked).as_posix() != checked:
        return "TASK_ALLOWED_FILES_INVALID", repr(path)
    if any(part.startswith(".") for part in PurePosixPath(checked).parts):  # a/.env, a/../b
        return "TASK_ALLOWED_FILES_INVALID", path
    return None


def protected_rule(path: str, repo: str | None = None) -> str | None:
    """The ``PROTECTED_NAMES`` or ``PROTECTED_PATHS`` pattern ``path`` matches (as written in the
    list), or None when the path is not protected."""
    low = path.casefold()
    name = PurePosixPath(low).name
    for pattern in PROTECTED_NAMES:
        if fnmatch.fnmatchcase(name, pattern):
            return pattern
    for entry in active_policy().paths_for(repo):
        rule = entry.casefold()
        if rule.endswith("*"):
            if low.startswith(rule[:-1]):
                return entry
        elif low == rule or low.startswith(rule + "/"):
            return entry
    return None


def is_protected(path: str) -> bool:
    return protected_rule(path) is not None


def protected_note(path: str) -> str:
    """#963: ``"<path>: protected by Cairnwork policy (rule: <pattern>)..."`` for a protected path,
    ``""`` for any other: the refusal is a policy choice, not a finding about the change."""
    rule = protected_rule(path)
    if rule is None:
        return ""
    # the path is candidate text: printable ASCII, cut, no "::" or "##[" a CI log reads as a command
    shown = re.sub(r"[^ -~]", "?", path)[:200].replace("::", ": :").replace("##[", "# #[")
    return (
        f"{shown}: protected by Cairnwork policy (rule: {rule!r} in protected_paths.py);"
        " this is not a finding about the change"
    )
