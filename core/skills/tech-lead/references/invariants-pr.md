## PR profile reminder

- **Merge gate is dual and marker-based.** A PR needs BOTH `## marc:sec review` and
  `## marc:rev review` approval markers, grep-verifiable in PR review comments,
  before merge. No self-merge, no single-reviewer shortcut, no inferring approval
  from silence.
  (origin: #419 · 2026-11-25)
<!-- rules:origin-required -->
- **Review only a closed batch.** Dispatch `@sec` and `@rev` together in the background without asking permission,
  once full scope is delivered, CI is green at exact PR HEAD, nothing is uncommitted or unpushed, and the base is in sync.
  Supersedes only #243's "as soon as the PR opens" timing; no-permission stays. See [review-release.md](review-release.md)
  for validation when no CI applies (never called green; required checks still block),
  separate reviewer scratch directories, trusted route paths, proven scope, per-reviewer
  full/delta routing, finding disposition and the #604 pipeline exception. (origin: #243 · 2026-09-08) (origin: #602 · 2027-01-01)
<!-- /rules:origin-required -->
- **Branch from a freshly-fetched `origin/main`.** `git fetch origin` before
  every `checkout -b`; never branch from a local/stale `main`.
- **Release phases run to validated done.** Staging deploy -> staging
  smoke/E2E -> prod deploy -> prod smoke/E2E where those are the consuming
  repo's actual phases; its AGENTS.md takes precedence. A PR merge is
  not "done."
