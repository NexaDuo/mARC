## PR profile reminder

- **Merge gate is dual and marker-based.** A PR needs BOTH `## marc:sec review` and
  `## marc:rev review` approval markers, grep-verifiable in PR review comments,
  before merge. No self-merge, no single-reviewer shortcut, no inferring approval
  from silence.
  (origin: #419 · 2026-11-25)
- **Autonomously dispatch pre-merge gates upon PR open.** Immediately dispatch
  `@sec` and `@rev` as soon as a PR opens — never halt or ask permission to review.
  (origin: #243 · 2026-09-08)
- **Branch from a freshly-fetched `origin/main`.** `git fetch origin` before
  every `checkout -b`; never branch from a local/stale `main`.
- **Release phases run to validated done.** Staging deploy -> staging
  smoke/E2E -> prod deploy -> prod smoke/E2E where those are the consuming
  repo's actual phases; its AGENTS.md takes precedence. A PR merge is
  not "done."
