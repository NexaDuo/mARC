#!/bin/sh
# Compatibility entrypoint for provider catalogs that still use a shell.
root=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd -P) || exit 0
export CLAUDE_PLUGIN_ROOT="${CLAUDE_PLUGIN_ROOT:-$root}"
python3 -I "$root/scripts/hook_runtime.py" outdated-recheck 2>/dev/null || true
