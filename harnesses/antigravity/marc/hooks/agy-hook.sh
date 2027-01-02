#!/bin/sh
# Existing provider catalog entrypoint. JSON handling lives in Python.
# Native form in Git Bash (pwd -W), see scripts/read-guard.sh.
root=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && cd -P . && { pwd -W 2>/dev/null || pwd -P; }) || { echo '{}'; exit 0; }
helper="$root/scripts/find-python.sh"
marc_python=
# shellcheck source=/dev/null
if ! { [ -r "$helper" ] && . "$helper" && marc_find_python && "$marc_python" -I "$root/scripts/agy_hook.py" "$@"; }; then
    case "${1:-}:${2:-}" in
        team-toml-dump:SessionStart)
            printf '%s\n' '{"injectSteps":[{"systemMessage":{"systemMessage":"[mARC] Project configuration could not load. The compatibility hook requires a working python3."}}]}' ;;
        *) printf '%s\n' '{}' ;;
    esac
fi
