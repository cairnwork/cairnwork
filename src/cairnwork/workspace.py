"""Isolated attempt clones and candidate checks (preserved behaviors #11-#13, #19).

Each attempt is a separate ``git clone --no-local`` with its own ``.git``
(objects, config, refs, index; no template files such as hook samples, #417),
detached at the task's base commit, with its ``origin`` remote removed so git
gives the worker no handle on Cairnwork's repository. Cairnwork's repository path must still not be
writable from the worker's sandbox: git cannot stop a process that already
has write access, and branch and tag protection relies on that. As a check on
the refs that matter for verification, ``collect_candidate`` refuses a
candidate when ``refs/replace/`` or another attempt's ``refs/cairnwork/`` ref
changed during the attempt; ordinary branch updates by Cairnwork are allowed.

The worker process must have exited before ``collect_candidate`` runs, and the
clone must not change afterwards: the checks describe the clone at that moment.

After the worker stops, ``collect_candidate`` fetches the clone's HEAD into
``refs/cairnwork/attempts/<attempt_id>`` and decides from Cairnwork's own
repository whether it is acceptable:

- exactly one new commit whose only parent is the base (#19);
- every changed path is in allowed_files, deletions only when allowed, and no
  symlinks or submodules are added or changed (#12);
- ``git diff --check`` finds no whitespace errors (#13);
- the clone's files are exactly the candidate's tree, compared in Python
  (see treecompare.py), so no git state in the clone can hide a leftover.

The only git command that touches the clone after the worker starts is that
fetch (git runs upload-pack in it). Any other state is a typed CandidateRejected.
"""

from __future__ import annotations

import os
import re
import shutil
import stat
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from cairnwork import present
from cairnwork.changeset import ChangeSetError, read_change_set
from cairnwork.diffcheck import diff_check_detail
from cairnwork.gitcmd import CLONE_ISOLATED, OID, GitCommandError, run_git, run_git_bytes
from cairnwork.protected_paths import is_protected, protected_note
from cairnwork.refusal_types import CandidateRejected, _shown_detail
from cairnwork.tamper_scan import CODE as TAMPER_CODE
from cairnwork.tamper_scan import scan_patch
from cairnwork.test_commit_paths import _keys
from cairnwork.textclean import shown
from cairnwork.treecompare import tree_differences

FORBIDDEN_MODES = frozenset({"120000", "160000"})  # symlink, submodule
ATTEMPT_REF_PREFIX = "refs/cairnwork/attempts/"
ATTEMPT_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")


class WorkspaceError(Exception):
    code = "WORKSPACE_ERROR"

    def __init__(self, detail: str) -> None:
        super().__init__(f"{self.code}: {_shown_detail(detail)}")


@dataclass(frozen=True)
class Attempt:
    attempt_id: str
    base_commit: str
    path: Path
    refs_before: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class Candidate:
    base_commit: str
    candidate_commit: str
    paths: tuple[str, ...]


def create_attempt_clone(repo: Path, base_commit: str, root: Path, attempt_id: str) -> Attempt:
    """Clone repo into root/attempt_id, detached at base_commit; never reuse a path."""
    if not OID.fullmatch(base_commit):
        raise WorkspaceError("base_commit must be a 40-hex commit id")
    path = _attempt_path(root, attempt_id)
    if present.exists(path, follow=False):  # unreadable is raised, not "absent" (#1882)
        raise WorkspaceError(f"{path} already exists")
    try:
        if run_git(repo, "cat-file", "-t", base_commit).strip() != "commit":
            raise WorkspaceError(f"{base_commit} is not a commit")
        path.parent.mkdir(parents=True, exist_ok=True)
        run_git(path.parent, *CLONE_ISOLATED, str(repo), path.name)
        run_git(path, "remote", "remove", "origin")
        try:
            run_git(path, "cat-file", "-e", f"{base_commit}^{{commit}}")
        except GitCommandError:  # e.g. a candidate only reachable from refs/cairnwork/
            run_git(path, "fetch", "--quiet", "--no-tags", str(repo), base_commit)
        # a commit from outside: only Cairnwork's git config applies, as for gc and reflog below
        run_git(path, "checkout", "--quiet", "--detach", base_commit, isolate_config=True)
        _restrict_to_base_history(path, base_commit)
        head = run_git(path, "rev-parse", "HEAD").strip()
        refs_before = _guarded_refs(repo, attempt_id)
    except (GitCommandError, OSError) as exc:
        raise WorkspaceError(shown(exc)) from exc
    try:
        differences = tree_differences(repo, base_commit, path)
    except GitCommandError as exc:
        raise WorkspaceError(shown(exc)) from exc
    if head != base_commit or differences:
        if head == base_commit:
            _refuse_case_collisions(repo, base_commit, path, differences)
        raise WorkspaceError(f"{shown(path)} is not a clean checkout of {shown(base_commit)}")
    return Attempt(attempt_id, base_commit, path, refs_before)


def _refuse_case_collisions(repo: Path, base_commit: str, clone: Path, differences) -> None:
    """#428: name the cause when a checkout failed because base's tree holds paths that differ
    only in case and the clone's filesystem folds case (both are written to one file, so a
    rerun never helps). Runs only after the clean-checkout check failed with HEAD at base;
    otherwise returns and the caller raises its generic error. The collision is only added
    to that error: every difference found is still listed, so nothing is hidden. Paths come
    from the repository, so they are shown with repr: quoted, control characters escaped,
    never the start of a log line."""
    try:
        names = run_git(repo, "ls-tree", "-r", "-z", "--name-only", "--full-tree", base_commit)
    except GitCommandError:
        return
    groups = _case_collisions(filter(None, names.split("\0")))
    if not groups or not _folds_case(clone):
        return
    detail = _collision_detail(groups, differences, base_commit)
    raise WorkspaceError(f"{clone} is not a clean checkout of {base_commit}: {detail}")


def _case_collisions(names) -> list[list[str]]:
    """Groups of tree paths or directories that differ only in case or Unicode form (#1714)."""
    spelled: dict[str, set[str]] = {}
    for name in names:
        parts = name.split("/")  # a directory differing in case collides as well
        for prefix in ("/".join(parts[:end]) for end in range(1, len(parts) + 1)):
            for key in _keys(prefix):
                spelled.setdefault(key, set()).add(prefix)
    groups: list[set[str]] = []
    for group in (g for g in spelled.values() if len(g) > 1):
        hit = [g for g in groups if g & group]
        groups = [g for g in groups if g not in hit] + [group.union(*hit)]
    return sorted(sorted(group) for group in groups)


def _collision_detail(groups: list[list[str]], differences, commit: str = "base") -> str:
    """The collision groups (first three) and every difference found (first five)."""
    shown = ", ".join(f"({', '.join(map(repr, group))})" for group in groups[:3])
    more = f" and {len(groups) - 3} more" if len(groups) > 3 else ""
    listed = ", ".join(map(repr, differences[:5]))
    rest = f" and {len(differences) - 5} more" if len(differences) > 5 else ""
    return (
        f"tree of {commit} has case-colliding paths {shown}{more} on a case-insensitive filesystem;"
        f" differences: {listed}{rest}"
    )


def _folds_case(clone: Path) -> bool:
    """Whether clone's filesystem is case-insensitive: ``.GIT`` names its ``.git``. Nothing
    is written; git never creates ``.GIT`` itself."""
    try:
        return os.path.samefile(clone / ".git", clone / ".GIT")
    except OSError:
        return False


def _restrict_to_base_history(path: Path, base_commit: str) -> None:
    """Leave the worker only base's history. ``git clone`` copies every object and keeps
    a branch at the source tip, so when base is not that tip a worker can read a later
    "answer" commit — or a tag or blob with the answer — with ``git log``/``git show``
    /``git cat-file`` (preserved behavior #11). Delete every ref, expire reflogs, and drop
    unreachable objects (``gc.bigPackThreshold=0`` so a large pack is not kept), then fail
    closed if ANY object — commit, tree, blob or tag — outside base's history survives.
    The gc runs with the operator's global/system config ignored, so a configured
    ``gc.recentObjectsHook`` command cannot run. The detached HEAD keeps base reachable,
    so the fetch-back in ``collect_candidate`` still works."""
    for ref in run_git(path, "for-each-ref", "--format=%(refname)").splitlines():
        run_git(path, "update-ref", "-d", ref)
    run_git(path, "reflog", "expire", "--expire=now", "--all", isolate_config=True)
    run_git(
        path, "-c", "gc.bigPackThreshold=0", "gc", "--prune=now", "--quiet", isolate_config=True
    )
    # --no-object-names so a historical path (which git does not escape, and which
    # splitlines() would split on \v / U+2028, or which may not be UTF-8) cannot break
    # parsing; both sides are then one object id per line.
    reachable = set(
        run_git(path, "rev-list", "--objects", "--no-object-names", base_commit).split()
    )
    present = run_git(
        path, "cat-file", "--batch-all-objects", "--batch-check=%(objectname)"
    ).split()
    if set(present) - reachable:
        raise WorkspaceError(f"{path} still holds objects outside base history")


def remove_attempt_clone(root: Path, attempt_id: str) -> None:
    path = _attempt_path(root, attempt_id)
    if path.is_symlink() or not path.is_dir():
        raise WorkspaceError(f"{path} is not an attempt directory")
    try:
        _make_tree_writable(path)
        shutil.rmtree(path)
    except (OSError, RecursionError) as exc:
        raise WorkspaceError(f"could not remove {shown(path)}: {shown(exc)}") from exc


@contextmanager
def unless_interrupted(remove: Callable[[], object], keep: bool = True) -> Iterator[None]:
    """Call ``remove`` when the block returns or raises an ordinary Exception, not when any
    other BaseException ends it (KeyboardInterrupt, SystemExit, GeneratorExit, a
    BaseExceptionGroup, ...): the run's directories then stay for restart recovery, which ties a
    leftover process to the attempt by its working directory (proc_cwd.attempt_dirs) and removes
    them after its sweep (#537). ``keep=False`` removes on those exits too (a verifier account's
    checkout: its processes are killed by the account, not found by cwd)."""
    try:
        yield
    except Exception:
        remove()
        raise
    except BaseException:
        if not keep:
            remove()
        raise
    remove()


def collect_candidate(
    repo: Path,
    attempt: Attempt,
    allowed_files: tuple[str, ...],
    *,
    python: str,
    allow_deletions: bool = False,
) -> Candidate:
    """Fetch the clone's HEAD into repo and accept it, or raise CandidateRejected."""
    require_refs_unchanged(repo, attempt)
    head = _fetch_head(repo, attempt)
    return check_candidate_commit(
        repo, attempt, head, allowed_files, python=python, allow_deletions=allow_deletions
    )


def check_candidate_commit(
    repo: Path,
    attempt: Attempt,
    head: str,
    allowed_files: tuple[str, ...],
    *,
    python: str,
    allow_deletions: bool = False,
) -> Candidate:
    """Accept head (already in repo) as the attempt's candidate, or raise CandidateRejected.

    ``python`` is the verifier's interpreter (``verifier_interpreter(ctx)``): the tamper scan
    reads the files the verifier will import with it."""
    base = attempt.base_commit
    if head == base:
        raise CandidateRejected("NO_COMMIT", "the worker made no commit")
    parents = _parents(repo, head)
    if parents != [base]:
        raise CandidateRejected("NOT_ONE_COMMIT_ON_BASE", f"parents of {head} are {parents}")
    try:
        change = read_change_set(repo, base, head)
    except ChangeSetError as exc:
        raise CandidateRejected("UNREADABLE_CHANGE", shown(exc)) from exc
    allowed = set(allowed_files)
    for entry in change.entries:
        if entry.path not in allowed:
            raise CandidateRejected("OUT_OF_SCOPE", shown(entry.path))
        if is_protected(entry.path):  # defense in depth: scope alone is not enough
            raise CandidateRejected("PROTECTED_PATH", shown(protected_note(entry.path)))
        if entry.change_type == "DELETE" and not allow_deletions:
            raise CandidateRejected("DELETION_FORBIDDEN", shown(entry.path))
        if entry.after_mode in FORBIDDEN_MODES or entry.before_mode in FORBIDDEN_MODES:
            raise CandidateRejected("FORBIDDEN_MODE", shown(f"{entry.path} ({entry.after_mode})"))
    try:  # raises the bar, not a boundary (tamper_scan.py)
        tamper = scan_patch(repo, base, head, python=python)
    except GitCommandError as exc:
        raise CandidateRejected("UNREADABLE_CHANGE", shown(exc)) from exc
    if tamper:
        raise CandidateRejected(TAMPER_CODE, ", ".join(map(str, tamper[:5])))
    try:
        run_git_bytes(
            repo, "diff", "--no-ext-diff", "--no-textconv", "--no-color", "--check", base, head
        )
    except GitCommandError as exc:
        detail = diff_check_detail("whitespace errors in the change", exc.__cause__, change.paths)
        raise CandidateRejected("DIFF_CHECK_FAILED", shown(detail)) from exc
    try:
        differences = tree_differences(repo, head, attempt.path) if attempt.path else []  # #488
    except GitCommandError as exc:
        raise CandidateRejected("UNREADABLE_CHANGE", shown(exc)) from exc
    if differences:
        raise CandidateRejected("DIRTY_TREE", ", ".join(map(shown, differences[:5])))
    return Candidate(base, head, tuple(change.paths))


def _attempt_path(root: Path, attempt_id: str) -> Path:
    if not isinstance(attempt_id, str) or not ATTEMPT_ID.fullmatch(attempt_id):
        raise WorkspaceError(f"attempt_id {attempt_id!r} must match {ATTEMPT_ID.pattern}")
    return Path(root) / attempt_id


GUARDED_REF_PREFIXES = ("refs/replace/", "refs/cairnwork/")


def _guarded_refs(repo: Path, attempt_id: str) -> tuple[tuple[str, str], ...]:
    own = ATTEMPT_REF_PREFIX + attempt_id
    lines = run_git(
        repo, "for-each-ref", "--format=%(refname) %(objectname)", *GUARDED_REF_PREFIXES
    ).splitlines()
    pairs = (tuple(line.split(" ", 1)) for line in lines)
    return tuple(sorted((name, oid) for name, oid in pairs if name != own))


def _refs_acceptable(before: dict[str, str], now: dict[str, str]) -> bool:
    """refs/replace/ and non-attempt refs must be identical; other attempts may only add refs."""
    for name in before.keys() | now.keys():
        added = name not in before
        if name.startswith(ATTEMPT_REF_PREFIX) and added:
            continue  # another attempt was collected meanwhile
        if before.get(name) != now.get(name):
            return False
    return True


def require_refs_unchanged(repo: Path, attempt: Attempt) -> None:
    try:
        now = _guarded_refs(repo, attempt.attempt_id)
    except GitCommandError as exc:
        raise CandidateRejected("UNREADABLE_REPOSITORY", shown(exc)) from exc
    if not _refs_acceptable(dict(attempt.refs_before), dict(now)):
        raise CandidateRejected(
            "REPOSITORY_REFS_CHANGED", "guarded refs changed during the attempt"
        )


def _fetch_head(repo: Path, attempt: Attempt) -> str:
    ref = ATTEMPT_REF_PREFIX + attempt.attempt_id
    try:
        run_git(
            repo,
            "fetch",
            "--quiet",
            "--no-tags",
            "--no-recurse-submodules",
            str(attempt.path),
            f"+HEAD:{ref}",
        )
        head = run_git(repo, "rev-parse", "--verify", f"{ref}^{{commit}}").strip()
    except GitCommandError as exc:
        raise CandidateRejected("UNREADABLE_WORKTREE", shown(exc)) from exc
    if not OID.fullmatch(head):
        raise CandidateRejected("UNREADABLE_WORKTREE", f"HEAD {head!r} is malformed")
    return head


def _parents(repo: Path, commit: str) -> list[str]:
    try:
        return run_git(repo, "rev-list", "--parents", "-n", "1", commit).split()[1:]
    except GitCommandError as exc:
        raise CandidateRejected("UNREADABLE_CHANGE", shown(exc)) from exc


# macOS has lchmod/fchmodat(AT_SYMLINK_NOFOLLOW); Linux (CI only: without Seatbelt no
# untrusted code runs there) falls back to an lstat check before each chmod.
_LCHMOD = os.chmod in os.supports_follow_symlinks


def _make_tree_writable(path: Path) -> None:
    """A worker may chmod directories away; give them back before removal. Never follows
    a symlink, even one swapped in while this runs: the top is changed with lchmod and
    opened O_NOFOLLOW, and everything below is reached through directory descriptors."""
    if _LCHMOD:
        os.chmod(path, stat.S_IRWXU, follow_symlinks=False)
    elif not os.path.islink(path):
        os.chmod(path, stat.S_IRWXU)
    top = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for _, dirnames, _, dir_fd in os.fwalk(".", dir_fd=top):
            for name in dirnames:
                if _LCHMOD:
                    os.chmod(name, stat.S_IRWXU, dir_fd=dir_fd, follow_symlinks=False)
                elif stat.S_ISDIR(os.lstat(name, dir_fd=dir_fd).st_mode):
                    os.chmod(name, stat.S_IRWXU, dir_fd=dir_fd)
    finally:
        os.close(top)


def make_work_dir(work: Path) -> None:
    """Create the 0700 work directory; a leftover one is a WorkspaceError, not a raw crash."""
    work.parent.mkdir(parents=True, exist_ok=True)
    try:
        work.mkdir(mode=0o700)
    except FileExistsError as exc:
        raise WorkspaceError(f"leftover work directory: {str(work)!r}") from exc
