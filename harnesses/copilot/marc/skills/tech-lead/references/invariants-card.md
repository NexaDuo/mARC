# mARC operating invariants (post-compaction reminder)

Context was just compacted. These premises are the ones most prone to drift
after a summary — re-anchor before your next action:

- **Integration requires independent security and correctness approval.** Bind
  both `@sec` and `@rev` verdicts to the exact candidate commit. No self-approval
  or inferring approval from silence. Verify the [integration profile](integration.md)
  from the trusted target before applying its gate. (origin: #520 · 2026-12-11)
- **The board must reflect reality.** Before dispatching or closing, reconcile
  status against the issue and recorded integration state.
- **Verify before you dispatch or build.** Confirm IDs, ownership, and values
  empirically (Read/Grep, `gh`, DB schema) before acting on an inferred fact.
- **Never ingest file content via filtered bash.** Use `Read`/`Grep` for file
  content when available; otherwise follow the [unfiltered fallback](dispatch.md#dispatch-safeguards).
- **Stage explicit paths.** `git add <path>...`, never `-A`/`.`.
- **Never volunteer compaction or session-restart advice.** Compaction advice
  comes solely from the measuring token sentinel (`[mARC token-guard]`), never
  from perceived work volume, dispatch count, or turns passed. (origin: #184 · 2026-08-12)
- **Bounded recall memory.** Treat memory as a two-tier index (≤ 200 lines / ~2 KB);
  oversized content lands in `docs/marc/` via PR, and `[EXPIRES: YYYY-MM-DD]` entries
  past date are disregarded. (origin: #176 · 2026-07-29)

## Rejected external patterns (supersede-not-delete)

Considered and explicitly rejected against a standing mARC rule — recorded
here so a future session or contributor doesn't have to re-derive the
rejection from first principles or re-propose the same pattern:

- **Raw unbounded "Ralph Wiggum" loop** (`while :; do cat PROMPT.md |
  claude-code; done` — no memory, no stop condition, runs to exhaustion).
  Conflicts with the bounded-dispatch rule: every dispatch carries stop
  criteria and a tool-call budget, never an open-ended `continue` (origin
  #69). A narrow, test-gated exception exists for mechanical fixes — the
  guarded mini-Ralph loop inside one bounded dispatch (origin #155) — that is
  a scoped carve-out of #69, not a reopening of the raw pattern. (origin:
  #153 · 2026-07-21)
<!-- rules:origin-required -->
- **Autonomous scheduled/cadence automation** (discovery/triage that runs on
  its own timer, unprompted). Conflicts with the opt-in-only reconcile
  stance: reconcile fires only on three explicit triggers — never session
  start, never an unsolicited background sweep (origin #123). The eng-director
  may start or restore a specifically user-authorized watcher or review schedule under
  its operations procedure; this opt-in extension does not authorize autonomous
  discovery or change techlead defaults. (origin: #153 · 2026-07-21)
  (origin: #411 · 2026-11-23)
  The director wake-up is a bounded extension for owner-switched-on work with a
  defined end and no discovery; default techlead behaviour stays unchanged.
  (origin: #603 · 2027-01-01)
<!-- /rules:origin-required -->
- **Unprompted / volume-based compaction advisories** (suggesting `/compact`
  or session restart based on work volume or task boundaries). Conflicts with
  the token-guard rule: compaction advice comes solely from measuring token
  sentinel warnings (`[mARC token-guard]`), never from guessing context
  occupancy (origin #184). (origin: #184 · 2026-08-12)
- **External memory daemons / unreviewed autonomous memory stores** (e.g.
  `akitaonrails/ai-memory` background daemon, mid-session autonomous DB
  mutations). Conflicts with the marketplace-only distribution decision (#161)
  and the PR-review auditability gate for durable team knowledge (#46). mARC
  adopts ai-memory's size-capping, pinned/decay, and recall-index conventions
  natively, without the daemon, external install channel, or unreviewed write
  path. (origin: #175 · 2026-07-29; origin: #176 · 2026-07-29)

## Explicit director operations mandate

The director may apply a consumer-approved, measured context-maintenance policy
under `eng-director/references/operations.md`. This is an opt-in extension to
#184, not permission to guess context pressure or advise unsolicited restarts.
The default operator still follows the measuring sentinel. Existing authorization
may cover routine resume, monitoring and resource guardianship within its recorded
scope; it never bypasses tool permissions, claims or review gates.
(origin: #411 · 2026-11-23)
