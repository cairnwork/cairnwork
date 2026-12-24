# Sourced by the two venv setup scripts: a rebuild that fails leaves the working venv as it was.
# The OLD venv is moved aside, not the new one: a venv holds its own absolute path (script
# shebangs), so it has to be built where it will be used.
# After SIGKILL or a power cut the path holds a partial venv (or none) and the old one is in
# .<name>.old beside it: run the setup script again, or remove the partial one and move it back.
VENV_AT= VENV_TMP= VENV_HAD=0  # never the caller's: venv_exit removes what these name

# <venv>: put back what a stopped rebuild had moved aside.
venv_recover() {
    local old="${1:h}/.${1:t}.old"
    rm -rf "${1:h}/.${1:t}.dead"
    [[ -d "$old" ]] || return 0
    rm -rf "$1" && mv "$old" "$1" && echo "restored the previous $1" >&2
}

# <venv>: move it out of the way; venv_exit brings it back unless venv_keep ran.
venv_aside() {
    VENV_HAD=0
    [[ ! -e "$1" ]] || VENV_HAD=1
    VENV_AT="$1"
    (( ! VENV_HAD )) || mv "$1" "${1:h}/.${1:t}.old"
}

# The new venv passed every check.
venv_keep() {
    local old="${VENV_AT:h}/.${VENV_AT:t}.old" dead="${VENV_AT:h}/.${VENV_AT:t}.dead"
    (( ! VENV_HAD )) || mv "$old" "$dead"
    VENV_AT=
    rm -rf "$dead"
}

venv_exit() {
    local rc=$?
    # Restore first, print after: a closed or broken stderr must not stop it, nor a second signal.
    set +e
    trap '' INT TERM HUP PIPE
    rm -f "$VENV_TMP"
    [[ -n "$VENV_AT" ]] || return 0
    (( VENV_HAD )) || rm -rf "$VENV_AT"
    venv_recover "$VENV_AT"
    local old="${VENV_AT:h}/.${VENV_AT:t}.old"
    [[ ! -d "$old" ]] || echo "error: restore failed, the previous venv is in $old" >&2
    echo "error: the rebuild of $VENV_AT did not finish (exit $rc)" >&2
}

# Without these a signal ends zsh with no EXIT trap.
trap venv_exit EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM
trap 'exit 141' PIPE
