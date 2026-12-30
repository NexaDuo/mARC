#!/bin/sh
# Existing provider catalog entrypoint. JSON handling lives in Python.
root=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd -P) || { echo '{}'; exit 0; }
python3 -I "$root/scripts/agy_hook.py" "$@" || echo '{}'
