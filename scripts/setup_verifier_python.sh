#!/bin/zsh
# One-time setup, after setup_verifier_user.sh: the Python the verifier account runs.
#
# The verifier account cannot read the owner's home, so it needs its own interpreter
# and pytest under the shared root. Files are owner-written, group-readable (0750).
# The venv is rebuilt from nothing each time: do not run this while verifications are running, or
# twice at once. A rebuild that fails puts the old venv back (scripts/venv_swap.sh).
# Run as the owner, without sudo: zsh scripts/setup_verifier_python.sh
set -euo pipefail

# The shared root matches verifier_account.DEFAULT_ROOT; override for Linux (/var/lib/cairnwork).
ROOT="${CAIRNWORK_VERIFIER_ROOT:-/Users/Shared/cairnwork}"
HERE="${0:A:h}"
PYTEST=$(awk '/^name = "pytest"$/ {getline; gsub(/[^0-9.]/, ""); print; exit}' "$HERE/../uv.lock")
[[ -n "$PYTEST" ]] || { echo "pytest version not found in uv.lock"; exit 1; }
source "$HERE/venv_swap.sh"
venv_recover "$ROOT/venv"

umask 027
# uv's default link mode keeps a file's mode (a hard link: its group too) from uv's cache, so what
# the account could read depended on who had filled the cache. Copies into a fresh venv are this
# script's own files, and the chmod below cannot reach the cache.
export UV_LINK_MODE=copy
uv python install 3.13 --install-dir "$ROOT/python"
PY=$(uv python find 3.13 --managed-python --no-project 2>/dev/null | grep "^$ROOT/python/" || true)
[[ -n "$PY" ]] || PY=$(ls -d "$ROOT"/python/cpython-3.13*/bin/python3.13 | tail -1)
# pytest's own dependencies follow uv.lock too, not whatever was released last.
CONS=$(mktemp "${TMPDIR:-/tmp}/cairnwork-constraints.XXXXXX")
VENV_TMP="$CONS"
uv export --directory "$HERE/.." --frozen --only-dev --no-hashes --no-emit-project \
    --no-header --no-annotate --format requirements-txt > "$CONS"
venv_aside "$ROOT/venv"
uv venv --python "$PY" "$ROOT/venv"
uv pip install --python "$ROOT/venv/bin/python" -c "$CONS" "pytest==$PYTEST"
# A copy on macOS keeps the cache's group, and every copy keeps the cache's mode: set both.
# (Not named GID: in zsh that sets the group of this process.)
VGID=$(ls -ldn "$ROOT" | awk '{print $4}')
# No recursive chmod: on Linux, chmod by a shell that has not picked up the group yet strips a
# directory's setgid. Directories are already right from umask 027.
find "$ROOT/venv" ! -type l ! -group "$VGID" -exec chgrp "$VGID" {} +
find "$ROOT/venv" -type f -exec chmod g+rX,g-w,o-rwx {} +
# Fail here rather than in the first verification: the import below runs as the owner.
# __pycache__ is left out: Python falls back to the source when it cannot read the bytecode.
BAD=$(find "$ROOT/python" "$ROOT/venv" -name __pycache__ -prune -o ! -type l \( ! -group "$VGID" -o ! -perm -040 -o -type d ! -perm -010 \) -print)
if [[ -n "$BAD" ]]; then
    echo "error: the verifier account (group $VGID) cannot read these files (first 5):" >&2
    LINES_=("${(@f)BAD}")
    print -rl -- "${(@)LINES_[1,5]}" >&2
    echo "Is $ROOT setgid and in that group? See scripts/setup_verifier_user*.sh." >&2
    exit 1
fi
"$ROOT/venv/bin/python" -c "import pytest, sys; print(sys.executable, 'pytest', pytest.__version__)"
venv_keep
