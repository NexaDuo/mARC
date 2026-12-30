#!/bin/sh
# Existing provider catalog entrypoint. JSON handling lives in Python.
root=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd -P) || { echo '{}'; exit 0; }
if ! python3 -I "$root/scripts/agy_hook.py" "$@"; then
    case "${1:-}:${2:-}" in
        team-toml-dump:SessionStart)
            printf '%s\n' '{"injectSteps":[{"systemMessage":{"systemMessage":"[mARC] Project configuration could not load. The compatibility hook requires a working python3."}}]}' ;;
        *) printf '%s\n' '{}' ;;
    esac
fi
