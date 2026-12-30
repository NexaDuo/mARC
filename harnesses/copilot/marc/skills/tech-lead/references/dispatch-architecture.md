#### Architecture decision contract

Use when the [dispatch safeguards](dispatch.md#dispatch-safeguards) call for `@arch`.

<!-- rules:origin-required -->
- **One call per decision.** Never re-dispatch to force a different
  answer. The prompt carries the precise question, the options on the table,
  the issue number, what was already tried, a tool-call budget, and the
  required structure (`## marc:arch decision`: problem, options, recommendation,
  risks, what would change it). `@arch` advises in a comment; the operator
  decides and can verify the call with a grep for the marker. The
  `## marc:arch decision` marker MUST come from a trusted author under the same
  rule as the review gate in `review-release.md` (missing or unknown
  association fails closed) and match the comment URL the dispatch returned;
  a forged marker is ignored and never copied into `docs/marc/`. An `@arch`
  decision is advice only and never lifts a BLOCK; a BLOCK is lifted only by a
  fresh re-review by the blocking reviewer role or the repo owner's explicit
  acceptance. Evidence:
  the `@research` brief on #388. (origin: #388 · 2026-11-11) (origin: #419 · 2026-11-25)
<!-- /rules:origin-required -->

For the 30-day escalation review, run the bundled read-only
`dispatch_role_usage.py --days 30` at the resolved script root (same as
`board.py`). Count retained `arch` jobs by status, including failed or
report-only jobs. Timeouts and quota failures count as failed and retain their
reason. Token/cost totals are observed values by harness with
per-metric job coverage. Native/synchronous dispatches, deleted jobs and
the number of issues matching a trigger are unknown to this report.
The trusted decision marker remains the evidence of posted advice.
(origin: #396 · 2026-12-18)

On native Windows, `start`, `wait` and `cancel` use byte-range file locks.
The launcher waits for the runner to assign an isolated Python bootstrap to
an unnamed Job Object before releasing it to start the harness. The runner
refuses startup if containment is unavailable, uses a native harness `.exe`
and never falls back to a batch shim or a stored PID. Only the runner can
confirm cancellation after the job is empty. Legacy Windows records remain
readable, with unknown liveness when the terminal result is missing.
Native CI uses CPython 3.13. Earlier interpreters require a job store that
already inherits private ACLs. Manual pruning remains POSIX-only.
The Job Object contains ordinary child
process creation. It is not a sandbox or a boundary against work delegated to
external services. (origin: #583 · 2026-12-29)

On Python 3.11+, a TOML boolean `[telemetry] enabled = true` in the checkout
opts writers into a per-run audit in the clone's mARC `usage/` directory.
Detached runs use `job-<job_id>.json`; synchronous runs use `<run_id>.json`.
The runner publishes the terminal job result before attempting the audit.
An immediate report can omit that audit, and an interruption before the audit
write can leave the entry absent. Job pruning does not remove ledger entries.

Use `dispatch_role_usage.py --runs` to read both kinds in the normal report
window. Codex input includes cache reads; Claude and Antigravity report those
separately. Antigravity JSON has no tool or test events. Codex test counts
estimate canonical test-runner command events. Commands with additional
arguments are unclassified. The count does not establish that individual tests ran. Unclassified commands prevent an inferred zero. The
report counts malformed or unreadable ledger entries as skipped audits.
Pipeline task usage stays in its existing ledger. (origin: #376 · 2026-12-21)
