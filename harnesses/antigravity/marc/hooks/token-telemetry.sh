#!/bin/sh
# Compatibility entrypoint for provider catalogs that still use a shell.
root=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd -P) || exit 0
python3 -I "$root/scripts/hook_support.py" token-telemetry 2>/dev/null || true
