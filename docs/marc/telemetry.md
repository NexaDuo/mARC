# Token Telemetry Dashboard

No measured telemetry has been published yet. This dashboard is populated only
from a real measurement run (a minor/major release-tag push, or a
`workflow_dispatch` opted into `real_run=true`); no chart is shown until that
has happened at least once.

## Factory scorecard

Run the read-only report over an inclusive UTC merge-date range, using the
local `gh` authentication. Choose the PR workflow name if it is not `CI`.

```sh
python3 core/scripts/factory_scorecard.py --repo OWNER/REPO --from 2026-12-01 --to 2026-12-17
python3 core/scripts/factory_scorecard.py --repo OWNER/REPO --from 2026-12-01 --to 2026-12-17 --json
```

Use `--followup-days N` for the reopen/revert window. A window is incomplete
until N days have elapsed. Reverts count canonical git revert messages on the
target branch; owner comment counts and SHA-grouped review rounds are proxies.
CI counts PR-event attempts on the final SHA initiated before the first green
completion (within the merge time), including retries. Lead time starts on
the earliest trusted claim on a linked issue in the report's repository.

Existing task and Claude ledgers lack reliable PR identifiers. Attribute
recorded usage explicitly, with `--task-ledger PR TASK PATH` and/or
`--claude-ledger PR SESSION PATH`. Repeat for distinct ledger selectors.
Task totals include Codex input (already inclusive of cached input) and
output, and Claude fresh input, output and cache reads/writes. Claude turn
telemetry uses the last record per turn. The two columns are independent
and can overlap; do not add them. Missing mappings or usage show
`unavailable` (JSON null). Aggregate sums identify the number of PRs with
data. Only observed evidence is counted, without extrapolating missing
telemetry or treating owner comments as a count of decisions.

Historical review or claim times are unavailable when a trusted pre-merge
comment was edited later (or lacked an edit timestamp), because GitHub's
current comment body cannot establish the historical record. The JSON
includes counts of affected comments. The revert proxy recognizes both
canonical ordinary and merge-commit revert messages.

## Static factory snapshot

Given the JSON produced by the scorecard and `board.py decisions --json`,
combine them into a console report:

```sh
python3 core/scripts/factory_report.py --scorecard scorecard.json --decisions decisions.json
```

The renderer reads the two files and prints to standard output. The
snapshots must identify the same repository. It does not contact GitHub,
invoke agents, start a service, or modify either input. Ages and readings
reflect the supplied snapshots; live agent activity, refresh and controls
remain outside this read-only scope.
