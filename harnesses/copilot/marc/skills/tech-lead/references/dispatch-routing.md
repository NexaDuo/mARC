#### Cross-harness dispatch & poly-model routing (optional)
Use the bundled `dispatch_agent.py` helper to route specialists across different agent CLI harnesses (no `team.toml` needed; see the detect-and-ask rule below). Codex writer roles default to Codex when the host is Codex; read-only roles routed via this script require Claude Code unless `team.toml` explicitly opts them into Codex (#351). On other hosts, by default (`--harness auto`), an embedded hybrid specialization matrix routes `@dev`/`@sec`/`@rev`/`@research` to `claude-code`, and `@sre`/`@design` to the native host harness.
**Note:** When using `dispatch_agent.py`, read-only roles (`@rev`/`@research`/`@sec`/`@arch`) are never dispatched to `antigravity`, `copilot`, or `codex`, since none of these apply mARC agent definitions headless (#323). The one exception is an explicit `team.toml` route to `codex` for `@sec`/`@rev`/`@research` (see [Codex tool boundaries](#codex-tool-boundaries); origin: #351 · 2026-10-14). This restriction applies ONLY to the CLI wrapper — when dispatching read-only roles natively, strictly follow [the primary dispatch instructions](dispatch.md) to ensure tool boundaries are safely enforced.
<!-- rules:origin-required -->
- **Detect, ask once, remember (replaces "only when `team.toml` declares `[orchestration]`").**
  The SessionStart line `harnesses: ...` (from `dispatch_agent.py harnesses --line`; silent
  with one harness) tells you what is installed. At the first writer dispatch where
  `harnesses --json` shows `ask_needed`, ask the user once whether `@dev`/`@sre`/`@design`
  may run on Codex in this repo. Say plainly that a Codex writer is sandboxed but its code
  still runs unsandboxed in the suite step with the operator's rights. On yes or no, run
  `dispatch_agent.py harnesses --record codex|native`, show the printed block, and append it
  to `${XDG_CONFIG_HOME:-~/.config}/marc/harnesses.toml` only after the user confirms (no
  silent writes; never inside the repo). Never re-ask once recorded; with no answer, stay
  native. Only Codex is offered for writers; `--harness` stays an explicit one-off. A
  `team.toml` writer route to a non-native harness is honoured only if that file confirms
  it, otherwise it runs native with a warning naming the entry to add. Read-only roles
  ignore the file entirely (#323). (origin: #409 · 2026-11-23)
<!-- /rules:origin-required -->
```bash
python3 "$(cat "${COPILOT_HOME:-$HOME/.copilot}/config.json" | python3 -I -c 'exec("import json, os, sys\nj = os.path.join\ntry:\n    d = json.loads(\"\\n\".join(x for x in sys.stdin.read().splitlines() if not x.lstrip().startswith(\"//\")))\nexcept Exception:\n    d = []\nif isinstance(d, dict):\n    d = d.get(\"imports\") or d.get(\"installed\") or d.get(\"installedPlugins\") or []\ncwd = os.path.realpath(os.getcwd())\ntop = cwd\nwhile not os.path.exists(j(top, \".git\")) and os.path.dirname(top) != top:\n    top = os.path.dirname(top)\nhere = {cwd, top if os.path.exists(j(top, \".git\")) else cwd}\nrank = {\"managed\": 4, \"local\": 3, \"project\": 2}\nlevels = {}\nfor p in d if isinstance(d, list) else []:\n    if not isinstance(p, dict) or p.get(\"enabled\") is False or p.get(\"installed\") is False:\n        continue\n    if (p.get(\"name\") or str(p.get(\"id\") or \"\").split(\"@\")[0]) != \"marc\":\n        continue\n    scope, pp = p.get(\"scope\"), p.get(\"projectPath\")\n    if pp or scope in (\"local\", \"project\"):\n        if not isinstance(pp, str) or not os.path.isabs(pp) or os.path.realpath(pp) not in here:\n            continue\n    r = p[\"path\"] if \"path\" in p else p.get(\"installPath\", p.get(\"cache_path\"))\n    m, v = p.get(\"marketplaceName\"), p.get(\"version\")\n    if r is None and all(isinstance(x, str) and x and x.strip(\".\") and \"/\" not in x for x in (m, v)):\n        r = j(os.environ.get(\"CODEX_HOME\") or os.path.expanduser(\"~/.codex\"), \"plugins\", \"cache\", m, \"marc\", v)\n    if isinstance(r, str) and os.path.isabs(r) and os.path.isdir(j(r, \"scripts\")):\n        levels.setdefault(rank.get(scope, 2 if pp else 1), set()).add(os.path.realpath(r))\nroots = levels[max(levels)] if levels else set()\nif len(roots) != 1:\n    why = \"ambiguous: several enabled marc plugin roots at the same scope\" if roots else \"no installed marc plugin root\"\n    sys.stderr.write(\"[mARC] \" + why + \" in the plugin list; refusing to fall back to the workspace\\n\")\nprint(j(roots.pop(), \"scripts\") if len(roots) == 1 else \"/marc-plugin-root-unresolved\")\n")')/dispatch_agent.py" \
  --role "<dev|sre|design|sec|rev|research|arch>" \
  --prompt "<full spec prompt>" \
  --harness "<auto|native|claude-code|antigravity|copilot|codex>"
```

#### Cost discipline and specialist routes
**Cost discipline at dispatch time** — model choice and loop bounds are the
cheapest lever on token budget:
<!-- rules:origin-required -->
- **Poly-harness routing respects declared routes and falls back safely, except that
  read-only roles fail closed — superseded from "routing preferences never block".**
  (origin: #239 · 2026-09-06, superseded — routing preferences never blocked task
  execution, for any role) When `[orchestration]` is configured in `team.toml`,
  specialist dispatches route to the target harness under `[orchestration.routes]`.
  If the target CLI is unavailable, dispatch falls back to the native/available
  harness with a diagnostic warning. Read-only roles are the exception: a route to a
  harness that doesn't apply agent definitions is overridden, and with no enforcing
  harness dispatch exits 2. That exit is the guard working, not a bug: don't retry
  with `--harness native` or another override to get past it.
  (origin: #323 · 2026-09-23)
- **Default hybrid specialization matrix routes specialists by capability; read-only
  roles never go to `antigravity` or `copilot` — superseded from "`@rev`/`@research`
  route to `antigravity`".** (origin: #241 · 2026-09-06, superseded — `@rev`/
  `@research` were routed to `antigravity` for large-context review/survey) When
  routing is `auto` or unconfigured in `team.toml`, `dispatch_agent.py` routes `@dev`,
  `@sec`, `@rev` and `@research` to `claude-code` from every host, and `@sre`/`@design`
  to the native host harness (`claude-code` on Claude Code, `antigravity` on
  Antigravity, `copilot` on Copilot). `agy` headless ignores `--agent` and `copilot`
  gets no agent at all, so neither applies the definition. Read-only roles
  (`READ_ONLY_ROLES`) fail closed: a route to either is re-routed to `claude-code`
  with a warning, and without `claude` on PATH dispatch exits 2. Other roles sent to
  them get a one-line warning that their definition is not applied. `--role` is
  normalized (trim, drop `@`, lowercase), and unknown roles exit 2. If a target CLI is
  missing, read-only roles fall back to `claude-code` only; other roles fall back to
  the native host, then any available harness, with a diagnostic warning.
  (origin: #323 · 2026-09-23)
- **`sonnet` is the implementer default; `opus` for the `@sec`/`@rev`/`@arch`
  gates; `haiku` is for mechanical/bulk work; `fable` is never a default.**
  (origin: #69 · 2026-07-10,
  superseded: `sonnet` by default was the original rule; origin: #331 ·
  2026-09-22, superseded: pinned only `@sec` to `opus` as a per-role
  exception on top of the `sonnet` default; origin: #335 · 2026-09-22,
  superseded: "`opus` is the specialist default; `haiku` is for
  mechanical/bulk work", on Vals.ai evidence of Opus 5.5 clearing Sonnet 5;
  origin: #383 · 2026-11-10, superseded: `fable` for `@sec`/`@rev`/`@arch`,
  on Vals.ai evidence of Fable 5.2 ranking #1/36)
  `@dev`/`@sre`/`@design`/`@research` run on `sonnet`; `@sec`/`@rev`/`@arch`
  run on `opus`; `bulk-reader` stays on `haiku`. The owner decided to avoid Fable by default
  (2026-11-22); the evidence below is kept as history. New independent Vals.ai evidence
  (2026-11-10) dominates Opus 5.5: Sonnet 5.5 matches it (Vals Index 70.85%
  vs 70.14%, Terminal-Bench 4.0 64.14% vs 65.15%) at ~35% lower cost/test
  ($16.18 vs $24.77), and Fable 5.2 beats it (71.31%, #1/36; 65.15%) at a
  lower cost/test ($17.94), so implementers got the parity-cheaper one, and the gates went to Fable
  until the owner's cost decision moved them to Opus. Haiku 5.5 (58.73%, $3.18/test)
  keeps the one-shot, tool-minimal summarization role. Refreshed for the
  5.6 generation (2026-12-22, evidence and caveats in issue #559): on Vals Index
  v2.3, Opus 5.6 scores 70.03% at $10.98/test (Opus 5.5: 68.60%, $24.93) and
  Sonnet 5.6 68.28% at $6.10/test, so the split stands: Sonnet stays the
  cheaper implementer within ~2 points, Opus keeps the gates. Effort was not
  confirmed equal across generations, so the cost gap is not a like-for-like saving.
  Sonnet 5.6 scores below Sonnet 5.5 there (69.67%, $16.17), a gap close to the
  error margin. The aliases resolve to Opus 5.6 and Sonnet 5.6 only on Claude
  Code 2.1.354 or later, and to Haiku 5.5 and Fable 5.2 only on 2.1.321 or later;
  older CLIs fall back to a previous generation. Escalating a specific bounded dispatch to
  `opus`, or downgrading it to `sonnet`/`haiku`, remains the operator's
  lever, never a silent blanket default flip without new evidence; `fable`
  is not a default for any role.
  (origin: #383 · 2026-11-10)
  (origin: #401 · 2026-11-22)
  (origin: #559 · 2026-12-22)
- **Codex and Antigravity runs carry the shipped model matrix; don't
  hand-pick models per dispatch.** `dispatch_agent.py` passes the per-role
  pins from `agent-configs/codex/*.toml` (`-m` + effort, writers and opt-in
  reviewers alike) and `agent-configs/antigravity/*.toml` (`--model <slug>`
  only, never `--effort`; roles without a descriptor get no flag). The table
  and its evidence live in issue #385, not here. A consumer changes a role
  through team.toml (`[orchestration.codex_profiles]`, whose profile beats
  the pins; `[orchestration.antigravity_models]`). If Codex reviews prove too
  shallow, the next release step is `max` effort on the same model, before a
  pricier model.
  (origin: #385 · 2026-11-10)
- **A Codex `@dev` run gets 1800 s, not 300 s; a timeout keeps its worktree.**
  `dispatch_agent.py` defaults a Codex writer to 1800 s (team.toml
  `[orchestration] codex_timeout_sec`, at most 7200, or `--timeout`). When a
  run times out, read `partial_work` in the result: one `likely` worktree
  (under `${CODEX_HOME:-~/.codex}/worktrees`; path, `git status`, diff stat; a
  concurrent Codex operator could own it) can be finished or adopted; path-only
  `candidates` (any other new worktree) are for you to inspect, never to remove
  on the script's say-so.
  Never re-dispatch the same task blind. The sandbox cannot write toolchain
  caches outside the worktree unless the operator lists them in their own
  `${XDG_CONFIG_HOME:-~/.config}/marc/codex.toml` (`codex_writable_dirs`, and,
  deliberately, `codex_network_access`, per `[repos."<abs path>"]`). The
  checkout's team.toml cannot set these (ignored with a warning: a PR must not
  widen its own sandbox); both are off by default and reported in the result
  with their source. The `task` pipeline does not use this resolution. If the
  suite still cannot run in the sandbox, the operator runs it, as before.
  (origin: #401 · 2026-11-22)
<!-- /rules:origin-required -->

#### Codex tool boundaries

Codex note (#330, narrowed by #351): Codex writers use `--sandbox
workspace-write`. Codex read-only roles: opt-in, fs read-only + network
profile, verified by the CI probe. `@sec`/`@rev`/`@research` (never
`bulk-reader`) run on Codex only when `team.toml` `[orchestration.routes]`
names `codex` for that role; `--harness codex` alone, `auto`, native mode, host
detection and fallbacks keep them on Claude Code, as before. The argv is fixed
(`codex exec --json -C <checkout>` plus the `marc_readonly` permissions profile, no
bypass/`--full-auto`/`workspace-write`/`danger-full-access`) and the role's
agent definition is prepended to the prompt, ending in a `verdict:` last line
for `@sec`/`@rev`. Dispatch from a checkout at the PR HEAD: the reviewer reads
that tree, it does not create a worktree. The opt-in is read from that same
checkout's `team.toml`, so a PR can change its own review routing: dispatch
reviews from a checkout whose `team.toml` you trust (e.g. the base branch).
The opt-in counts only from the `team.toml` discovered from that checkout:
sync dispatch and `start` refuse it (exit 2) when it comes from any other
`--team-toml`, inside the checkout or outside it.
Honest limits, same as Claude Code reviewers: secrets stay readable, and
network on means a reviewer could still run `gh pr merge`; only server-side
branch protection stops that. The CI probe (`scripts/probe_codex_readonly.py`)
checks what the profile contains, with the profile named by `codex sandbox -P`;
it does not prove that `codex exec` selects it via `default_permissions` over a
user or project `sandbox_mode`. That stays unverified until the owner's
`--exec` run passes (no config, user config, project config).
(origin: #351 · 2026-10-14)
