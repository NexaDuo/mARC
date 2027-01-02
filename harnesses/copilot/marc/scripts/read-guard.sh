#!/bin/sh
# Compatibility entrypoint. Without usable Python, guarded calls require
# explicit confirmation instead of proceeding or preventing interactive repair.
# Messages are static: no path is ever interpolated into the JSON.
mode=${1:-}
ask() {
    if [ "$mode" = "--pre" ]; then
        printf '{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"ask","permissionDecisionReason":"%s"}}\n' "$1"
    fi
    exit 0
}

# pwd -W (Git Bash only) gives the form a native Python opens even when MSYS
# argument conversion is off (MSYS_NO_PATHCONV); elsewhere it fails over to -P.
dir=$(CDPATH='' cd -P -- "$(dirname -- "$0")" && { pwd -W 2>/dev/null || pwd -P; }) || exit 2
[ -r "$dir/find-python.sh" ] ||
    ask 'mARC read guard could not start. Confirm this call or reinstall the plugin from a trusted terminal.'
marc_python=
# shellcheck source=/dev/null
. "$dir/find-python.sh"
marc_find_python ||
    ask 'mARC read guard found no usable Python. Install Python 3 and put it on PATH outside the project (the Microsoft Store shortcut does not count). If that python3 is a link, put its directory before the shortcut. Confirm this call meanwhile.'
# One attempt only: a started interpreter may already have consumed the input.
# The || keeps an inherited errexit from ending the script before the decision.
status=0
output=$("$marc_python" -I "$dir/read_guard.py") || status=$?
case $status in
    0) [ -z "$output" ] || printf '%s\n' "$output" ;;
    2) exit 2 ;;
    *) ask 'mARC read guard started Python but it failed. Confirm this call or repair Python from a trusted terminal.' ;;
esac
