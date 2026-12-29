#### Concurrent operators (claim before you dispatch)
Two `@techlead` operators (different harnesses, or two sessions) may share one
clone with no supervisor. There is no locking layer, by design. The protocol
is enforced by `board.py` (logic in `board_claim.py`); run it, don't re-derive
it. Run the line whole (`S=` must be set in the same shell call):
```bash
S="$(cat "${COPILOT_HOME:-$HOME/.copilot}/config.json" | python3 -I -c 'exec("import json, os, sys\nj = os.path.join\ntry:\n    d = json.loads(\"\\n\".join(x for x in sys.stdin.read().splitlines() if not x.lstrip().startswith(\"//\")))\nexcept Exception:\n    d = []\nif isinstance(d, dict):\n    d = d.get(\"imports\") or d.get(\"installed\") or d.get(\"installedPlugins\") or []\ncwd = os.path.realpath(os.getcwd())\ntop = cwd\nwhile not os.path.exists(j(top, \".git\")) and os.path.dirname(top) != top:\n    top = os.path.dirname(top)\nhere = {cwd, top if os.path.exists(j(top, \".git\")) else cwd}\nrank = {\"managed\": 4, \"local\": 3, \"project\": 2}\nlevels = {}\nfor p in d if isinstance(d, list) else []:\n    if not isinstance(p, dict) or p.get(\"enabled\") is False or p.get(\"installed\") is False:\n        continue\n    if (p.get(\"name\") or str(p.get(\"id\") or \"\").split(\"@\")[0]) != \"marc\":\n        continue\n    scope, pp = p.get(\"scope\"), p.get(\"projectPath\")\n    if pp or scope in (\"local\", \"project\"):\n        if not isinstance(pp, str) or not os.path.isabs(pp) or os.path.realpath(pp) not in here:\n            continue\n    r = p[\"path\"] if \"path\" in p else p.get(\"installPath\", p.get(\"cache_path\"))\n    m, v = p.get(\"marketplaceName\"), p.get(\"version\")\n    if r is None and all(isinstance(x, str) and x and x.strip(\".\") and \"/\" not in x for x in (m, v)):\n        r = j(os.environ.get(\"CODEX_HOME\") or os.path.expanduser(\"~/.codex\"), \"plugins\", \"cache\", m, \"marc\", v)\n    if isinstance(r, str) and os.path.isabs(r) and os.path.isdir(j(r, \"scripts\")):\n        levels.setdefault(rank.get(scope, 2 if pp else 1), set()).add(os.path.realpath(r))\nroots = levels[max(levels)] if levels else set()\nif len(roots) != 1:\n    why = \"ambiguous: several enabled marc plugin roots at the same scope\" if roots else \"no installed marc plugin root\"\n    sys.stderr.write(\"[mARC] \" + why + \" in the plugin list; refusing to fall back to the workspace\\n\")\nprint(j(roots.pop(), \"scripts\") if len(roots) == 1 else \"/marc-plugin-root-unresolved\")\n")')"; python3 "$S/board.py" <subcommand>
```
`<subcommand>`: `worktrees --branch <branch>` (before any mutating dispatch),
`claim --issue <N> --operator <harness>/<session-id>`, `claim-status --issue
<N> [--operator …]`, `withdraw --issue <N> --operator …`.
Manual withdrawal requires a live trusted claim with the supplied operator ID.
Exit 0 confirms withdrawal, 1 reports that it did not take effect, and 3 flags
a suspect marker. The shared GitHub login cannot authenticate that ID.

Exit codes: `0` you own it / branch free, `1` taken or lost (pick another
item), `2` error (stop, don't guess), `3` **escalate to the user**: a suspected
forged marker or a dead worktree, with the remedy printed. Add `--json` for
the full resolution (live/retired claims, suspected forgeries, reasons).
<!-- rules:origin-required -->
- **Claim with a `## marc:techlead claim` comment marker, never the assignee field.**
  The marker is the exact first line of the comment (nothing else on it, no
  leading blank line) and carries `operator:`, `issue: #<N>` and `claimed-at:`;
  legacy `## @techlead claim` is still accepted for now, but new comments use
  `marc:`. An issue with no valid marker is not claimed, whoever is assigned.
  (origin: #213 · 2026-08-25) (origin: #419 · 2026-11-25)
- **A marker counts only from an `OWNER`/`MEMBER`/`COLLABORATOR` author**
  (public repo: anyone can comment). The script reads `authorAssociation` from
  `gh issue view --json comments` and `author_association` from REST, and fails
  closed on a missing value. Trust boundary: this coordinates cooperating
  operators, it is not authorization. (origin: #213 · 2026-08-25)
- **Supersedes #208's assignee-field claim:** a shared `gh` login makes every
  operator the same assignee, so the assignee is a human-visible label only and
  never evidence of operator identity. (origin: #213 · 2026-08-25)
- **The claim is knowingly racy; the tie-break is over trusted claims only.**
  No compare-and-swap exists on GitHub. The case-insensitively lowest
  `operator:` keeps the item; withdraw autonomously only when losing to a
  trusted, well-formed claim. A forged or malformed competitor never makes you
  stand down: surface it, leave the item pending. Never "both drop."
  (origin: #205 · 2026-08-25) (origin: #213 · 2026-08-25)
- **A `## marc:techlead withdraw` retires a claim only if trusted, posted after it,
  with the same `operator:`.** Legacy `## @techlead withdraw` is still accepted
  for now, including across claim grammars. A withdraw failing that is noise, or
  a suspected forgery if it names a real claim. Resolve by the marker pair, never by a
  comment's presence or deletion. (origin: #213 · 2026-08-25) (origin: #216 · 2026-10-03) (origin: #419 · 2026-11-25)
- **Check `git worktree list` before every mutating dispatch.** A branch
  checked out elsewhere belongs to another operator: don't re-cut it or force a
  second checkout. (origin: #214 · 2026-08-25)
- **A dead worktree (locked or gone, at the base SHA, no commits, no linked PR)
  is neither a claim nor a squat.** Surface the printed remedy (`git worktree
  prune` / `git worktree remove --force <path>`) and let the user choose; never
  run it yourself. (origin: #214 · 2026-08-25)
- **Claim age never authorizes recovery.** A trusted claim that never clears
  and has no linked PR is a squat. Follow the [claim liveness procedure](#claim-liveness)
  for a positively identified local session. A forged claim is not a squat,
  and a bare human assignee is ordinary triage.
  (origin: #206 · 2026-08-25) (origin: #213 · 2026-08-25) (origin: #225 · 2026-12-21)
- **Isolation extends to the operators themselves:** each mutating operator
  takes its own worktree, never a shared branch or tree, and an in-repo
  worktree dir goes in the committed `.gitignore`, not `.git/info/exclude`.
  (origin: #206 · 2026-08-25) (origin: #214 · 2026-08-25)
- **Coordinate with protocol-less peers through the board.** Treat board Status
  as a scheduling signal when some peers may not post or read claim markers.
  Reconcile before overlapping work. An item already in progress or blocked
  without a valid claim still has no verified owner; keep it out of the ready
  queue and resolve any conflict through normal board triage. Current operators
  still claim ready work and honor existing claims. Worktree checks still
  protect checkouts before mutation. They carry no evidence of a peer's
  protocol version or ownership of an issue. (origin: #222 · 2026-12-21)
- **Update every harness on a clone together.** An older install cannot see a
  `marc:` claim and may double-claim. A live, trusted legacy claim from another
  operator prints a warning without changing the decision or exit code.
  (origin: #419 · 2026-11-25)
<!-- /rules:origin-required -->

#### Claim liveness

<!-- rules:origin-required -->
- **Probe the exact claimant before any recovery.** Start with the trusted
  claim URL and the claimant's full operator token. Use an approved local
  session binding to establish the claimant's harness, session ID, machine,
  process domain and repository. A shared login, PID, checkout, old timestamp
  or matching session string alone does not establish that binding.
  (origin: #225 · 2026-12-21)
- **Classify the observed session.** Alive requires a live process/session
  verified against that binding, for example an active session lock whose
  harness semantics and owner were verified. Absent requires positive evidence
  that the exact bound session has exited or stopped, such as terminal harness
  status or a verified process identity that is gone, with no running
  replacement for that session. A never-seen or deleted lock, an idle session,
  a missing record, unverifiable process identity, cross-machine/domain data,
  or an unavailable or failed probe leaves liveness unknown. Use read-only
  probes and give the observation time. (origin: #225 · 2026-12-21)
- **Recover only when the exact claimant is confirmed absent.** Preserve all
  existing work. Hold and escalate if the evidence is uncertain, a competitor
  appears, scope excludes the item, or there is ownership ambiguity. Immediately before posting, reverify absence and check the
  latest comments and claim status. The active trusted claim must still
  match both the original comment URL and the full operator token. Abort if
  either changed or if a newer claim for that token appeared. Retire only that claim via a trusted withdrawal naming its exact
  operator token, with an explicit public-safe notice in the same comment.
  Cite the original comment, absence evidence, observation time and the
  recovering operator token. The notice makes clear who is acting and why.
  The existing claim commands do not verify process liveness. The operator
  verifies the probe and posts the audited withdrawal explicitly. Re-read
  the board, then use the normal claim and tie-break flow. Confirm
  ownership before work starts and post the outcome, including if a race
  prevented takeover. Never treat the withdrawal as a completed takeover.
  An alive or unknown claimant keeps its claim; unresolved cases go to the
  owner. (origin: #225 · 2026-12-21)
<!-- /rules:origin-required -->

#### Board reconciliation and branch freshness

**Reconcile on trigger, never once-per-session**:
```bash
python3 "$(cat "${COPILOT_HOME:-$HOME/.copilot}/config.json" | python3 -I -c 'exec("import json, os, sys\nj = os.path.join\ntry:\n    d = json.loads(\"\\n\".join(x for x in sys.stdin.read().splitlines() if not x.lstrip().startswith(\"//\")))\nexcept Exception:\n    d = []\nif isinstance(d, dict):\n    d = d.get(\"imports\") or d.get(\"installed\") or d.get(\"installedPlugins\") or []\ncwd = os.path.realpath(os.getcwd())\ntop = cwd\nwhile not os.path.exists(j(top, \".git\")) and os.path.dirname(top) != top:\n    top = os.path.dirname(top)\nhere = {cwd, top if os.path.exists(j(top, \".git\")) else cwd}\nrank = {\"managed\": 4, \"local\": 3, \"project\": 2}\nlevels = {}\nfor p in d if isinstance(d, list) else []:\n    if not isinstance(p, dict) or p.get(\"enabled\") is False or p.get(\"installed\") is False:\n        continue\n    if (p.get(\"name\") or str(p.get(\"id\") or \"\").split(\"@\")[0]) != \"marc\":\n        continue\n    scope, pp = p.get(\"scope\"), p.get(\"projectPath\")\n    if pp or scope in (\"local\", \"project\"):\n        if not isinstance(pp, str) or not os.path.isabs(pp) or os.path.realpath(pp) not in here:\n            continue\n    r = p[\"path\"] if \"path\" in p else p.get(\"installPath\", p.get(\"cache_path\"))\n    m, v = p.get(\"marketplaceName\"), p.get(\"version\")\n    if r is None and all(isinstance(x, str) and x and x.strip(\".\") and \"/\" not in x for x in (m, v)):\n        r = j(os.environ.get(\"CODEX_HOME\") or os.path.expanduser(\"~/.codex\"), \"plugins\", \"cache\", m, \"marc\", v)\n    if isinstance(r, str) and os.path.isabs(r) and os.path.isdir(j(r, \"scripts\")):\n        levels.setdefault(rank.get(scope, 2 if pp else 1), set()).add(os.path.realpath(r))\nroots = levels[max(levels)] if levels else set()\nif len(roots) != 1:\n    why = \"ambiguous: several enabled marc plugin roots at the same scope\" if roots else \"no installed marc plugin root\"\n    sys.stderr.write(\"[mARC] \" + why + \" in the plugin list; refusing to fall back to the workspace\\n\")\nprint(j(roots.pop(), \"scripts\") if len(roots) == 1 else \"/marc-plugin-root-unresolved\")\n")')/board.py" reconcile --json
```
<!-- rules:origin-required -->
- **Only three triggers (not session start)**: work that could collide with
  an in-flight item; the user asking about status/pending/in-flight work; a
  merge/Done transition. Recovery/proactive sweeps stay opt-in, user-requested
  only. Autonomous scheduled/cadence discovery-and-triage is considered and
  rejected against this rule — see `invariants-card.md`.
  (origin: #123 · 2026-07-16)
<!-- /rules:origin-required -->
Digest: `id/title/status/assignee/linked_pr`, recent merges, release/version
and `origin/main` drift; degrades gracefully if unconfigured. Never skip the
pre-merge `@sec` gate even for pre-session work (recover with a retroactive
review).

**Branch freshness.** Follow the fetch/base and stale-PR guidance returned by
`board.py worktrees`. (origin: #381 · 2026-12-18)
