#!/bin/sh
# The catalog matcher already limits this hook to compact SessionStart.
# Native form in Git Bash (pwd -W), see scripts/read-guard.sh.
root=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && cd -P . && { pwd -W 2>/dev/null || pwd -P; }) || exit 0
helper="$root/scripts/find-python.sh"
marc_python=
# shellcheck source=/dev/null
if [ -r "$helper" ] && . "$helper" && marc_find_python && "$marc_python" -I "$root/scripts/hook_runtime.py" invariants-card 2>/dev/null; then
  exit 0
fi
refs="$root/skills/tech-lead/references"
card="${MARC_INVARIANTS_CARD:-$refs/invariants-card.md}"
[ -f "$card" ] && [ -r "$card" ] || exit 0
cat "$card" 2>/dev/null || exit 0
[ -z "${MARC_INVARIANTS_CARD:-}" ] || exit 0
printf '\n[mARC] Integration profile unresolved. Integration is blocked until the trusted target configuration resolves. PR prerequisites follow as a reminder.\n'
if [ -f "$refs/invariants-pr.md" ]; then
  cat "$refs/invariants-pr.md" 2>/dev/null || true
fi
