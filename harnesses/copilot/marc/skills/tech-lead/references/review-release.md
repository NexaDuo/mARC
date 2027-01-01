### 5. Track to done (PR profile)

Use this procedure for the `pr` [integration profile](integration.md). Never self-merge.

Summarize: demand → issue/board link → specialist → status. Dispatches run in
the background — stay responsive, resume an agent by its id for the next
dependency-chain stage. Relay PR links and CI/deploy status as specialists
report; keep board `Status` in sync. Review only a closed batch, as defined
below, and follow the repo's release phases to validated success.

For each re-review, send the prior reviewed SHA, last full review SHA, current HEAD, unresolved
finding IDs (`SEC-n`/`REV-n`), and any structurally failed optional pass from the prior
handoff. Request the [compact return](dispatch.md#compact-return-and-continuation); inspect report
sections on demand. Both independent verdicts must still cover current HEAD.
Do not repeat an inconclusive optional pass merely because a new round started.
When `@rev` reports a diff touching `team.toml`'s `[review].hot_surfaces`, run
`/code-review` at `high` yourself; a subagent cannot. (origin: #125 · 2026-07-16)

**Merge gate, at every push and before any merge** (run the line whole):
```bash
S="$(cat "${COPILOT_HOME:-$HOME/.copilot}/config.json" | python3 -I -c 'exec("import json, os, sys\nj = os.path.join\ntry:\n    d = json.loads(\"\\n\".join(x for x in sys.stdin.read().splitlines() if not x.lstrip().startswith(\"//\")))\nexcept Exception:\n    d = []\nif isinstance(d, dict):\n    d = d.get(\"imports\") or d.get(\"installed\") or d.get(\"installedPlugins\") or []\ncwd = os.path.realpath(os.getcwd())\ntop = cwd\nwhile not os.path.exists(j(top, \".git\")) and os.path.dirname(top) != top:\n    top = os.path.dirname(top)\nhere = {cwd, top if os.path.exists(j(top, \".git\")) else cwd}\nrank = {\"managed\": 4, \"local\": 3, \"project\": 2}\nlevels = {}\nfor p in d if isinstance(d, list) else []:\n    if not isinstance(p, dict) or p.get(\"enabled\") is False or p.get(\"installed\") is False:\n        continue\n    if (p.get(\"name\") or str(p.get(\"id\") or \"\").split(\"@\")[0]) != \"marc\":\n        continue\n    scope, pp = p.get(\"scope\"), p.get(\"projectPath\")\n    if pp or scope in (\"local\", \"project\"):\n        if not isinstance(pp, str) or not os.path.isabs(pp) or os.path.realpath(pp) not in here:\n            continue\n    r = p[\"path\"] if \"path\" in p else p.get(\"installPath\", p.get(\"cache_path\"))\n    m, v = p.get(\"marketplaceName\"), p.get(\"version\")\n    if r is None and all(isinstance(x, str) and x and x.strip(\".\") and \"/\" not in x for x in (m, v)):\n        r = j(os.environ.get(\"CODEX_HOME\") or os.path.expanduser(\"~/.codex\"), \"plugins\", \"cache\", m, \"marc\", v)\n    if isinstance(r, str) and os.path.isabs(r) and os.path.isdir(j(r, \"scripts\")):\n        levels.setdefault(rank.get(scope, 2 if pp else 1), set()).add(os.path.realpath(r))\nroots = levels[max(levels)] if levels else set()\nif len(roots) != 1:\n    why = \"ambiguous: several enabled marc plugin roots at the same scope\" if roots else \"no installed marc plugin root\"\n    sys.stderr.write(\"[mARC] \" + why + \" in the plugin list; refusing to fall back to the workspace\\n\")\nprint(j(roots.pop(), \"scripts\") if len(roots) == 1 else \"/marc-plugin-root-unresolved\")\n")')"; python3 "$S/merge_gate.py" --pr <N> --expect-reviewer sec=<id> --expect-reviewer rev=<id>
```
Exit `0` passes, `1` blocked (fix printed), `2` unreadable (never a pass).
It does not cover CI or `mergeStateStatus`: check CI separately.

For a task-pipeline review use the exact `reviewer:` shown in its comment
(`task-pipeline/<codex|claude-code-headless>-<sec|rev>-<12-char SHA>`)
in `--expect-reviewer`. When an authorized merge is ready, pass
`--match-head-commit <reviewed-full-sha>` to `gh pr merge` along with the
repository's merge method.

The suspicion check can flag a trusted comment that starts with a quoted
review heading or a status line beginning with a reviewer handle. Use
ordinary prose before mentioning the heading, and have the reviewer post
a fresh strict marker if a comment was flagged. Keep exactly one plain
verdict line. Labels embedded in numbered prose, HTML, or a line without
the literal label separator can fall outside candidate detection. A later
counted review supersedes an earlier suspect of the same kind, including a
different reviewer's BLOCK. A later suspect still blocks. The gate cannot
authenticate the reviewer within a shared GitHub login. (origin: #400 · 2026-12-28)

**Did a version bump ship** (tag, workflow, release)? Same line,
`release_verify.py --json` in place of `merge_gate.py …`; non-zero = NOT
verified, read which check failed.

**Merge handoff requires the proof, not the assertion** — pass the verifiable
`@sec` record (the `## marc:sec review` comment URL), never a bare "APPROVED" from
memory. This repo's PR author can't self-approve, so `reviewDecision` is
always empty; that's expected, don't re-block on it. (origin: #105 · 2026-07-16) (origin: #419 · 2026-11-25)

<!-- rules:origin-required -->
- **Review only a closed batch.** Dispatch `@sec` and `@rev` together, in the
  background, without asking permission, once ALL hold: the issue's full scope
  is delivered, CI is green at the exact PR HEAD, nothing is uncommitted or
  unpushed, and the base is already in sync. A later base merge forces full
  reviews. This supersedes only the "as soon as the PR opens" timing of #243;
  its no-permission rule stays. If the repo has no CI, say so in the dispatch
  and run its validation command at that SHA. If CI exists but has no workflow
  runs for this PR, confirm from the workflow triggers that none applies,
  state that in the dispatch and run the validation command at that SHA.
  Neither case is called green; missing required checks still block merge.
  "No checks found" is never read as green. Done means merged and validated.
  Give parallel reviewers on one machine separate scratch directories in their dispatches.
  (origin: #243 · 2026-09-08) (origin: #602 · 2027-01-01)
- **Route re-review after corrections and validation at HEAD.** Run
  `python3 "$(cat "${COPILOT_HOME:-$HOME/.copilot}/config.json" | python3 -I -c 'exec("import json, os, sys\nj = os.path.join\ntry:\n    d = json.loads(\"\\n\".join(x for x in sys.stdin.read().splitlines() if not x.lstrip().startswith(\"//\")))\nexcept Exception:\n    d = []\nif isinstance(d, dict):\n    d = d.get(\"imports\") or d.get(\"installed\") or d.get(\"installedPlugins\") or []\ncwd = os.path.realpath(os.getcwd())\ntop = cwd\nwhile not os.path.exists(j(top, \".git\")) and os.path.dirname(top) != top:\n    top = os.path.dirname(top)\nhere = {cwd, top if os.path.exists(j(top, \".git\")) else cwd}\nrank = {\"managed\": 4, \"local\": 3, \"project\": 2}\nlevels = {}\nfor p in d if isinstance(d, list) else []:\n    if not isinstance(p, dict) or p.get(\"enabled\") is False or p.get(\"installed\") is False:\n        continue\n    if (p.get(\"name\") or str(p.get(\"id\") or \"\").split(\"@\")[0]) != \"marc\":\n        continue\n    scope, pp = p.get(\"scope\"), p.get(\"projectPath\")\n    if pp or scope in (\"local\", \"project\"):\n        if not isinstance(pp, str) or not os.path.isabs(pp) or os.path.realpath(pp) not in here:\n            continue\n    r = p[\"path\"] if \"path\" in p else p.get(\"installPath\", p.get(\"cache_path\"))\n    m, v = p.get(\"marketplaceName\"), p.get(\"version\")\n    if r is None and all(isinstance(x, str) and x and x.strip(\".\") and \"/\" not in x for x in (m, v)):\n        r = j(os.environ.get(\"CODEX_HOME\") or os.path.expanduser(\"~/.codex\"), \"plugins\", \"cache\", m, \"marc\", v)\n    if isinstance(r, str) and os.path.isabs(r) and os.path.isdir(j(r, \"scripts\")):\n        levels.setdefault(rank.get(scope, 2 if pp else 1), set()).add(os.path.realpath(r))\nroots = levels[max(levels)] if levels else set()\nif len(roots) != 1:\n    why = \"ambiguous: several enabled marc plugin roots at the same scope\" if roots else \"no installed marc plugin root\"\n    sys.stderr.write(\"[mARC] \" + why + \" in the plugin list; refusing to fall back to the workspace\\n\")\nprint(j(roots.pop(), \"scripts\") if len(roots) == 1 else \"/marc-plugin-root-unresolved\")\n")')/review_checks.py" route --base-ref <ref>
  --base-sha <sha> --head-sha <sha> --sec-full <sha> --sec-last <sha>
  --sec-verdict <PASS|ADVISE|BLOCK> --rev-full <sha> --rev-last <sha>
  --rev-verdict <PASS|ADVISE|BLOCK>` from the installed plugin copy or the
  trusted base, never the PR's own copy. Give each re-review dispatch the
  absolute path of that trusted `review_checks.py` and its routing inputs.
  Take earlier SHAs from that reviewer kind's trusted posted markers, never
  memory. A marker without a `scope:` line does not prove a full review:
  use full for that reviewer and do not run `route` for it with a guessed SHA.
  If either input pair lacks proven scope, skip routing and dispatch both in full.
  Each reviewer verifies its own marker and reruns `route` when its scope is
  proven. `full` means the whole PR diff; for `delta`, the reviewer computes
  `<last reviewed>..HEAD` itself, checks it against the full PR diff and
  revalidates open findings. Small means at most 5 changed files and 60 added
  plus deleted lines since that reviewer's last full review. Only groups of
  at most 6 files with the same basename and identical added and removed
  sequences count once as mirrors; every path is checked for sensitivity.
  Non-small means full for that reviewer; sensitive means full for security
  in its own range; a prior BLOCK forces that reviewer full. Any inspection
  failure forces both full. `route` is a heuristic floor: it can miss a
  sensitive change in ordinary code, a delta review still reads every changed
  line, and the reviewer expands to full when in doubt. Both always post a NEW
  marker with a new reviewer id at the exact final SHA. Never reuse an older
  verdict. On line 4, state `scope: full` or
  `scope: delta since <sha>; last full <sha>`. The merge gate is unchanged and
  does not check this line; it is for audit. Rounds stop when both verdicts at
  exact HEAD are PASS or ADVISE and every finding is fixed, recorded under the
  repository's ADVISE policy, or declined with a stated reason. Low findings
  alone do not start another round. The bundled task pipeline is a known
  exception: it still reviews right after opening the PR and reviews in full
  each round; follow-up #604. (origin: #602 · 2027-01-01)
- **The pre-merge gate is `@sec` AND `@rev` AND bots-adjudicated-at-HEAD;
  `merge_gate.py` enforces it.** Both `## marc:sec review` / `## marc:rev review`
  markers (legacy `@` forms are still accepted for now; new comments use `marc:`),
  from a trusted author (association missing/untrusted fails closed),
  with `reviewed-sha:` equal to the current HEAD and a verdict; BLOCK from
  either blocks. The gate parses a strict header (exact marker, `reviewer:`
  and 40-hex `reviewed-sha:` lines) and exactly one `verdict: PASS|ADVISE|BLOCK`
  line; a trusted marker it cannot fully read blocks until the same reviewer
  re-posts (the operator never edits a review to make it parse). Trust boundary: the association check filters
  non-collaborator forgeries, it does not authenticate the reviewer. Mint a
  unique `reviewer: <harness>/<dispatch-id>` per dispatch and pass it as
  `--expect-reviewer` (MUST: audit traceability, not authentication). (origin: #419 · 2026-11-25)
  Unresolved inline review threads block too ("CI green" is not permission):
  per thread, verify the fix, reply citing the commit (or a stated won't-fix
  justification), resolve; repeat at every push.
  (origin: #125 · 2026-07-16) (origin: #139 · 2026-07-20) (origin: #216 · 2026-10-03)
  (origin: #378 · 2026-11-14) (origin: #419 · 2026-11-25)
- **Follow the repository's ADVISE disposition policy.** Keep the SHA-bound
  review comment as gate input. Where repository policy requires a durable
  artifact, the operator records the finding, affected file, risk and SHA
  actually reviewed, using the repository's designated artifact location.
  Follow its issue policy for remaining work. Sanitize both artifacts and
  follow-up issues before publishing, and escalate before publication if a
  safe record is unavailable. Recheck both independent reviews on any new
  HEAD created by recording findings. (origin: #171 · 2026-12-21)
- **Verify review delivery and CI against the candidate.** Check that each
  marker is present on the PR and bound to HEAD using the merge gate.
  A returned report alone is not delivery; materialize report-only verdicts
  verbatim and verify their posted markers. Require reviewers to cite the
  CI snapshot at that SHA, with run/check IDs, conclusion and pending jobs.
  Supply the snapshot to reviewers with no network access. Examine relevant
  attempt history when investigating reruns and re-query CI immediately before
  merge, even for the same SHA. Missing, failed or unfinished required checks
  block integration. (origin: #235 · 2026-12-18)
- **Check issue closures against the squash contents.** Before merge, inspect
  the PR body and the entire branch commit-body list
  (`git log <base>..HEAD --format='%B'`). A closing-keyword search is a
  heuristic; inspect colon-separated and cross-repository references too.
  When repointing a PR, arrange to correct stale closing references in commit
  bodies through the authorized branch workflow before merge. If rewriting
  is not authorized, stop for the owner. Immediately after merge, verify the
  intended issues' actual states. (origin: #235 · 2026-12-18)
- **Protect resources shared with self-hosted CI.** Check active job ownership
  before device, emulator, container or port interaction on the runner host.
  Select the resource by explicit identifier and defer if ownership cannot
  be verified. Include this constraint in affected specialist dispatches.
  (origin: #235 · 2026-12-18)
- **Batch review findings into one fix spec with adversarial self-review.**
  Wait for both verdicts, then send ALL findings from both in one fix spec.
  Include ADVISE records (#171) and low findings worth fixing in that same
  commit round, because any commit moves HEAD and invalidates both verdicts.
  This supersedes #391's batching procedure with the explicit wait for both
  verdicts and one correction round. The fix dispatch must return an adversarial self-review: whether
  each finding is closed and what new liveness, auth, or regression paths the
  fix might open. (origin: #391 · 2026-11-11) (origin: #602 · 2027-01-01)
- **Re-read the operating-invariants card before tagging or merging.** Treat
  `invariants-card.md` as a checkpoint at that
  moment, not just a post-compaction reminder. (origin: #41 · 2026-07-21)
<!-- /rules:origin-required -->

**Terminal-state playbook: `REVIEW_REQUIRED` with no eligible non-author
approver** (`merge_gate.py` reports it as a blocker; no push fixes it).
<!-- rules:origin-required -->
- **Detect this early, not at merge time:** run the gate right after opening
  the PR or dispatching reviews. (origin: #133 · 2026-07-20)
- **Escalate with a named ask, never a vague "blocked":** request a specific
  human (`gh pr edit <N> --add-reviewer <user>`) or state the exact action, and
  set the board item to **Blocked** with that ask. (origin: #133 · 2026-07-20)
- **`--admin` override policy.** `gh pr merge --admin` needs explicit,
  in-the-moment human authorization for this PR, never a standing default;
  record who authorized it and why. (origin: #133 · 2026-07-20)
<!-- /rules:origin-required -->
