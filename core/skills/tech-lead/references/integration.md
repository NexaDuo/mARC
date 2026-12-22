# Integration profile

Resolve the profile before starting integration work and again before integrating
or tagging. Use the checkout of the trusted target branch, with
`{{ agents_dir }}/team.toml` or its `{{ config_dir }}/team.toml` fallback.
An integration candidate must never select its own review path. Retain the
resolved profile across the operation; if it changes, stop and confirm the
new procedure with the owner. A local ignored or untracked `team.toml` is
supported when the owner approved that file and profile. Inspect and reject
unapproved local changes. Keep private configuration out of commits.
(origin: #520 · 2026-12-11)

From the trusted target checkout, run:

```bash
python3 -I "{{ bundled_scripts_dir }}/ff_gate.py" --profile --legacy-dir "{{ config_dir }}"
```

- `pr` is the default when the file or top-level key is absent. Read
  [the PR reminder](invariants-pr.md) and [review and release](review-release.md)
  for PR work.
- `ff` is an explicit opt-in. Read [the FF reminder](invariants-ff.md) and
  [fast-forward integration](integration-ff.md).
- Nonzero exit blocks integration under either profile, including when the
  TOML parser reports malformed configuration. Resolve invalid, ambiguous or
  unreadable configuration with the owner before proceeding. Explicit selectors require
  Python 3.11 or newer. On earlier Python versions the default remains
  `pr` if no potential selector is present.

Tracker work, worktree ownership, independent reviewers, the no-write
boundary and read-only inspection still apply under either profile. Record
the result in the motivating issue and follow the consuming repository’s
actual release phases.

<!-- rules:origin-required -->
- **The operator follows the same integration procedure as specialists.**
  Even when fixing a deadlock or pipeline yourself, use a claimed isolated
  worktree and candidate branch. Never commit directly to a protected target
  branch. Integrate through the PR procedure by default, or the reviewed FF
  procedure only under the existing explicit opt-in. (origin: #250 · 2026-12-18)
- **Verify review artifacts independently.** A conversational verdict does
  not pass an integration gate. For PRs, run the merge gate against the actual
  posted markers at HEAD. For FF, verify the original detached review records
  with the FF gate and trusted dispatch IDs. (origin: #250 · 2026-12-18)
<!-- /rules:origin-required -->
