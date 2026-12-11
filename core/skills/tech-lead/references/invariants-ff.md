## Fast-forward profile reminder

- **Validate both detached reviews for the final commit.** Run
  [the FF gate](integration-ff.md) in the trusted target checkout with the
  candidate worktree, both role-specific PASS records and the original
  dispatch IDs. A rewrite requires fresh reviews. Integrate only the verified
  SHA using an authorized serial fast-forward, then validate the target.
  (origin: #520 · 2026-12-11)
- **Release phases run to validated done.** Follow the consuming repo’s actual
  phases and validate them to terminal state.
