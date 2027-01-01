#!/bin/zsh
# Build the Python environment the verifier account uses for one target repository.
#
# Usage (as the owner, without sudo, after setup_verifier_python.sh):
#     zsh scripts/setup_target_venv.sh <clean clone of the target repo> <name> [python version]
#
# The Python version defaults to 3.13; use the one the target's CI uses (Nexus-new: 3.12).
# Installs exactly what the target's uv.lock pins (all groups and extras, without the
# project itself: the verifier imports it from the checkout under test) into
# /Users/Shared/cairnwork/venvs/<name>, plus pytest if the lock has none. Files are
# owner-written and group-readable (umask 027), so the account can run but not change
# them. Point the intake at it with config.json {"verifier_python": ".../bin/python"}.
# Rebuild after the target's lock changes; a missing package makes verifiers fail. A rebuild
# starts from an empty venv: do not run it while verifications are running, or twice at once. A
# rebuild that fails puts the old venv back (scripts/venv_swap.sh).
set -euo pipefail

ROOT="${CAIRNWORK_VERIFIER_ROOT:-/Users/Shared/cairnwork}"
CLONE="${1:?usage: setup_target_venv.sh <repo clone> <name>}"
NAME="${2:?usage: setup_target_venv.sh <repo clone> <name>}"
PYVER="${3:-3.13}"
[[ "$PYVER" =~ '^3\.[0-9]+$' ]] || { echo "bad python version: $PYVER"; exit 1; }
[[ "$NAME" =~ '^[A-Za-z0-9][A-Za-z0-9_.-]*$' ]] || { echo "bad name: $NAME"; exit 1; }
[[ -f "$CLONE/uv.lock" ]] || { echo "$CLONE has no uv.lock"; exit 1; }
VENV="$ROOT/venvs/$NAME"
WANT=$(awk -F'"' '/^requires-python/ {print $2; exit}' "$CLONE/pyproject.toml")
echo "target requires-python: ${WANT:-unknown}"
source "${0:A:h}/venv_swap.sh"
venv_recover "$VENV"

umask 027
# uv's default link mode keeps a file's mode (a hard link: its group too) from uv's cache, so what
# the account could read depended on who had filled the cache. Copies into a fresh venv are this
# script's own files, and the chmod below cannot reach the cache.
export UV_LINK_MODE=copy
mkdir -p "$ROOT/venvs"
uv python install "$PYVER" --install-dir "$ROOT/python"
PY=$(ls -d "$ROOT"/python/cpython-"$PYVER".*/bin/python"$PYVER" | tail -1)
[[ -x "$PY" ]] || { echo "no Python $PYVER under $ROOT/python"; exit 1; }
REQS=$(mktemp "${TMPDIR:-/tmp}/cairnwork-reqs.XXXXXX")
VENV_TMP="$REQS"
uv export --directory "$CLONE" --frozen --all-groups --all-extras --no-hashes \
    --no-emit-project --no-header --no-annotate --format requirements-txt > "$REQS"
venv_aside "$VENV"
uv venv --python "$PY" "$VENV"
uv pip install --python "$VENV/bin/python" -r "$REQS"
"$VENV/bin/python" -c "import pytest" 2>/dev/null || uv pip install --python "$VENV/bin/python" pytest
# A copy on macOS keeps the cache's group, and every copy keeps the cache's mode: set both.
# (Not named GID: in zsh that sets the group of this process.)
VGID=$(ls -ldn "$ROOT" | awk '{print $4}')
# No recursive chmod: on Linux, chmod by a shell that has not picked up the group yet strips a
# directory's setgid. Directories are already right from umask 027.
find "$VENV" ! -type l ! -group "$VGID" -exec chgrp "$VGID" {} +
find "$VENV" -type f -exec chmod g+rX,g-w,o-rwx {} +
# Fail here rather than in the first verification: the import below runs as the owner.
# __pycache__ is left out: Python falls back to the source when it cannot read the bytecode.
BAD=$(find "$ROOT/python" "$VENV" -name __pycache__ -prune -o ! -type l \( ! -group "$VGID" -o ! -perm -040 -o -type d ! -perm -010 \) -print)
if [[ -n "$BAD" ]]; then
    echo "error: the verifier account (group $VGID) cannot read these files (first 5):" >&2
    LINES_=("${(@f)BAD}")
    print -rl -- "${(@)LINES_[1,5]}" >&2
    echo "Is $ROOT setgid and in that group? See scripts/setup_verifier_user*.sh." >&2
    exit 1
fi
"$VENV/bin/python" -I -c "import pytest, sys; print(sys.executable, 'pytest', pytest.__version__)"
venv_keep
