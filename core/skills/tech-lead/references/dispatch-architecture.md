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

On Python 3.11+ with `[telemetry] enabled = true` in the checkout, writer
dispatches record a compact per-run audit in the clone's mARC `usage/` directory. Detached
runs use `job-<job_id>.json`; synchronous runs use `<run_id>.json`.
The runner publishes the terminal job result before writing the best-effort
audit. A runner interrupted before publication can leave no audit. Job pruning
does not remove these opt-in ledger entries. Audit files have their own read
limit and contain only usage metadata and the outcome. Use `dispatch_role_usage.py --runs`
with the normal report window for both kinds. Token and command counters
without structured evidence are unavailable. Antigravity JSON exposes token
counts but no tool or test events. Codex test counts are a lower bound from
recognized command events. An unclassified command means zero tests cannot
be confirmed. The report counts malformed or unreadable ledger entries as
skipped audits. Pipeline task usage stays in its
existing ledger. (origin: #376 · 2026-12-21)
