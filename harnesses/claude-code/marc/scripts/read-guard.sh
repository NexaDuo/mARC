#!/bin/sh
# Compatibility entrypoint. Without usable Python, guarded calls require
# explicit confirmation instead of proceeding or preventing interactive repair.
runtime_unavailable() {
    if [ "${1:-}" = "--pre" ]; then
        printf '%s\n' '{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"ask","permissionDecisionReason":"mARC read guard could not start. Confirm this call or repair Python from a trusted terminal."}}'
    fi
    exit 0
}

dir=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P) || exit 2
python=$(command -v python3) || runtime_unavailable "${1:-}"
case "$python" in
    /*|[A-Za-z]:[\\/]*) ;;
    *) runtime_unavailable "${1:-}" ;;
esac
# App Execution Aliases are under AppData/Local/Microsoft/WindowsApps.
# Installed Store packages can have an actual interpreter in Program Files/WindowsApps.
case "$python" in
    *[\\/][Mm][Ii][Cc][Rr][Oo][Ss][Oo][Ff][Tt][\\/][Ww][Ii][Nn][Dd][Oo][Ww][Ss][Aa][Pp][Pp][Ss][\\/]*)
        runtime_unavailable "${1:-}" ;;
esac
output=$("$python" -I "$dir/read_guard.py")
case $? in
    0) [ -z "$output" ] || printf '%s\n' "$output" ;;
    2) exit 2 ;;
    *) runtime_unavailable "${1:-}" ;;
esac
