# `docs/marc/` — durable team artifacts (PEF)

This folder is the mARC team's **persistent workspace** for durable artifacts:
the compiled outputs of specialist work that the team must find again later,
versioned with the code instead of buried in issue threads. It implements the
file-write policy (PEF) decided in
[issue #46](https://github.com/NexaDuo/mARC/issues/46), based on the
`@research` brief there (ADR canon: keep decision records in source control).

## ⚠️ PUBLIC — this folder is a website

**Everything in `docs/` — including this folder — is served publicly by GitHub
Pages (marc.nexaduo.com). Every file here is public web content by
construction, on push, immediately.** This trade-off was accepted knowingly in
#46. Therefore:

- **Nothing sensitive ever goes here.** No secrets, tokens, hostnames of
  private systems, personal data, unpublished vulnerability details, or any
  consumer-repo context. If in doubt, it stays in the issue comment.
- Treat writing a file here as publishing it on the open web, because it is.

## What belongs here

- **Research briefs** — the cited evidence briefs `@research` posts on issues.
- **Security reports** — durable `@sec` review summaries worth keeping
  (sanitized: findings already fixed, no live exploit detail).
- **Decision records** — ADR-style records of operator/user decisions.
- **Advisory findings (#171)** — one short public-safe file per formal PR
  ADVISE finding, covering the finding, affected repo file, risk, reviewed SHA,
  and a tracked issue when work remains. Update the entry via a reviewed PR when
  that issue closes.

## What does NOT belong here

- Ephemeral discussion, status updates, back-and-forth — that stays in issue
  comments (their natural home).
- Anything sensitive (see the warning above).
- Process lessons for agents — those go to `AGENTS.md`, not here.

## Naming convention

```
YYYY-MM-DD-<type>-<slug>.md
```

- `YYYY-MM-DD` — the date the artifact was produced (not landed).
- `<type>` — one of `brief` (research brief), `secreport` (security report),
  `decision` (decision record), or `advisory` (PR review finding).
- `<slug>` — short kebab-case topic.

Example: `2026-07-06-brief-team-artifacts-file-write-policy.md`.

Superseded artifacts are kept and marked superseded, never deleted (ADR
practice).

## Artifacts

- [2026-07-06-brief-team-artifacts-file-write-policy.md](2026-07-06-brief-team-artifacts-file-write-policy.md) — the `@research` brief behind this folder's own PEF policy (#46).
- [2026-07-06-decision-team-config-toml.md](2026-07-06-decision-team-config-toml.md) — decision record: per-repo team binding moves from `team.config` to `team.toml` (#51).
- [2026-07-21-brief-agy-marketplace-clone-free-install.md](2026-07-21-brief-agy-marketplace-clone-free-install.md) — research brief: no clone-free `agy` (Antigravity) marketplace install exists (#151).
- [2026-07-21-brief-loop-engineering-guardrails.md](2026-07-21-brief-loop-engineering-guardrails.md) — research brief on loop-engineering guardrails (#154).
- [2026-07-24-decision-distribution-channel-marketplace-only.md](2026-07-24-decision-distribution-channel-marketplace-only.md) — decision record: the Claude Code plugin marketplace remains mARC's only supported install channel; `skills.sh`, `npx claude-plugins`, and a self-owned `npx` installer considered and rejected (#159, #160, #161); the self-owned option is partially superseded by #424.
- [2026-07-29-decision-ai-memory-rejected.md](2026-07-29-decision-ai-memory-rejected.md) — decision record: mARC does not adopt `akitaonrails/ai-memory` (install-channel conflict, no PR-review gate on its writes); three of its conventions tracked separately as a follow-up (#175, #176).
- [2026-08-12-decision-context-advisory-retired.md](2026-08-12-decision-context-advisory-retired.md) — decision record: the token sentinel's context-size advisory is retired (not fixed) — Claude Code's own harness already auto-compacts against the real per-model window; the runaway-loop (#71) and model-switch (#73) guards survive (#181).
- [2026-08-12-brief-harness-context-management.md](2026-08-12-brief-harness-context-management.md) — research brief: how Claude Code, Antigravity (`agy`) and Copilot CLI each handle context windows and auto-compaction natively. Claude Code and Copilot CLI have confirmed native mechanisms; Antigravity's could not be confirmed from primary sources, which is the gap tracked in #186 (#181).
- [2026-08-24-brief-agy-context-compaction.md](2026-08-24-brief-agy-context-compaction.md) — research brief: Google Antigravity (`agy`) context compaction & harness parity findings (#186).
- [2026-08-25-decision-cross-harness-dispatch-direction.md](2026-08-25-decision-cross-harness-dispatch-direction.md) — decision record: no nested cross-harness dispatch bridge in either direction; harnesses stay board-mediated peers. Both CLIs are capable callees, but neither vendor can supervise the other's process (no completion notification, no cost observability), and the `@sec`/`@rev` gate is already vendor-agnostic (#202).
- [2026-08-25-brief-concurrent-operator-coordination.md](2026-08-25-brief-concurrent-operator-coordination.md) — research brief: external prior art for coordinating concurrent operators against one clone. Verdict CONFIRM — GitHub's GraphQL exposes no optimistic-concurrency field on issue/Projects v2 mutations (verified against the live schema), so the `board.py::set_status` last-write-wins window is knowingly accepted rather than fixed; claim-field-plus-human-discipline is what comparable systems use at this scale (#205, implemented in `AGENTS.md` via #206).
- [2026-09-08-brief-ai-memory-2-evaluation.md](2026-09-08-brief-ai-memory-2-evaluation.md) — research brief: architectural evaluation of `akitaonrails/ai-memory` 2.0 (OKF, in-process Candle embeddings, single-writer serialization, baton passing, and typed relations). Verdict CONFIRM: reaffirm #175 rejection of mandatory daemon dependency; borrow OKF frontmatter, static CI typed relation checks, and slot/baton conventions.
- [2026-09-08-decision-ai-memory-2-reaffirmation.md](2026-09-08-decision-ai-memory-2-reaffirmation.md) — decision record: reaffirmation of Decision #175 — mARC does not adopt `akitaonrails/ai-memory` 2.0 as a dependency; adopt zero-dependency conventions natively.
- [2026-10-04-brief-hook-architecture.md](2026-10-04-brief-hook-architecture.md) — research brief: hook-resolution architectures in other CLI plugin systems (#343). Superseded by the decision record below.
- [2026-10-08-decision-review-token-efficiency.md](2026-10-08-decision-review-token-efficiency.md) — decision record: review and dispatch token efficiency (conditional optional review passes, compact handoffs, git-computed re-review deltas).
- [2026-10-18-decision-agy-hook-dispatcher.md](2026-10-18-decision-agy-hook-dispatcher.md) — decision record: Antigravity hooks run as `bash hooks/agy-hook.sh <id> <Event>`, a dispatcher that follows the host contract probed on agy 1.3.5/1.3.2: `cmd /c`/`sh -c`, cwd = plugin root, no `AGY_*` env, workspace in stdin, JSON on stdout (#343, PR #363).
- [2026-11-23-decision-team-coordination-contract.md](2026-11-23-decision-team-coordination-contract.md) — engineering-director proposal: operational recovery, delegated authority and minimal contracts; live adapter capabilities require validation (#411).

- [2026-11-25-decision-npx-launcher.md](2026-11-25-decision-npx-launcher.md) — accepted release-bound npx launcher, native flows refined by P1–P4 probes, publication trust model and #161 partial supersession (#424).
- [2026-11-25-brief-director-contact-adapters.md](2026-11-25-brief-director-contact-adapters.md) — research brief: how each harness reaches or resumes a session, and harness-neutral fallbacks; basis of the director's contact-adapter model (#433).
- [2026-11-25-brief-codex-app-server-steer.md](2026-11-25-brief-codex-app-server-steer.md) — brief: a second Codex app-server client can steer a running turn (director live test plus local schema check); transport, auth and local-injection caveats; basis of the `app-server-steer` contact adapter (#444).
- [2027-01-02-advisory-home-inside-checkout.md](2027-01-02-advisory-home-inside-checkout.md) — advisory SEC-1 (PR #610): HOME inside a checkout lifts the checkout refusal.
- [2027-01-02-advisory-project-without-git.md](2027-01-02-advisory-project-without-git.md) — advisory SEC-2 (PR #610): a project without `.git` is protected only at its start directory.
- [2027-01-02-advisory-python-file-symlink.md](2027-01-02-advisory-python-file-symlink.md) — advisory SEC-3 (PR #610): a `python3` file symlink is judged by its own location.
- [2027-01-02-advisory-guard-dirname-from-path.md](2027-01-02-advisory-guard-dirname-from-path.md) — advisory SEC-4 (PR #610): the guard locates itself with `dirname` from PATH.
- [2027-01-02-advisory-store-only-python.md](2027-01-02-advisory-store-only-python.md) — advisory REV-3 (PR #610): Store-only Python users lose the non-guard hooks.
- [2027-01-02-advisory-antigravity-workspace-python.md](2027-01-02-advisory-antigravity-workspace-python.md) — advisory SEC-8 (PR #610): Antigravity hooks cannot recognise a Python inside the workspace.
- [2027-01-02-advisory-hard-linked-python.md](2027-01-02-advisory-hard-linked-python.md) — advisory SEC-9 (PR #610): a hard link to a Python of the checkout is not recognised.
- [2027-01-02-advisory-linked-python-other-causes.md](2027-01-02-advisory-linked-python-other-causes.md) — advisory SEC-10 and REV-9 (PR #610): the file link refusal has gaps.
- [2027-01-02-advisory-wrapper-or-other-checkout.md](2027-01-02-advisory-wrapper-or-other-checkout.md) — advisory SEC-11 (PR #610): a wrapper script or another checkout is not recognised.
- [2027-01-02-advisory-relative-entry-stops-hooks.md](2027-01-02-advisory-relative-entry-stops-hooks.md) — advisory REV-10 (PR #610): a local `python3` can stop the other hooks.
- [2027-01-02-advisory-guard-message-wording.md](2027-01-02-advisory-guard-message-wording.md) — advisory REV-11 (PR #610): the guard message assumes a shortcut.

## Landing process (write policy)

- `@sec` and `@research` are **strictly read-only / comment-only**. They never
  write files here — their deliverable is the issue comment. No write
  carve-outs for read-only agents (OWASP LLM06 least-privilege; see the #46
  brief).
- The **operator (`@techlead`) materializes** the artifact: copies the issue
  comment into a file here (attributing the producing specialist and linking
  the motivating issue) and lands it **via a reviewed PR** — never a direct
  commit.
