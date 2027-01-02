#!/bin/sh
# Compatibility entrypoint for provider catalogs that still use a shell.
# Native form in Git Bash (pwd -W), see scripts/read-guard.sh.
root=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && cd -P . && { pwd -W 2>/dev/null || pwd -P; }) || exit 0
export CLAUDE_PLUGIN_ROOT="${CLAUDE_PLUGIN_ROOT:-$root}"
helper="$root/scripts/find-python.sh"
marc_python=
# shellcheck source=/dev/null
{ [ -r "$helper" ] && . "$helper" && marc_find_python && "$marc_python" -I "$root/scripts/hook_runtime.py" outdated-recheck 2>/dev/null; } || true
