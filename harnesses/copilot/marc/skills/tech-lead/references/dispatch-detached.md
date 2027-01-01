#### Detached dispatch: `start`, then one blocking `wait`
When the host has no native background agent (Codex today), don't run the
synchronous form in [dispatch-routing.md](dispatch-routing.md) and then poll it. Start the job, then collect it:
```bash
python3 "$(cat "${COPILOT_HOME:-$HOME/.copilot}/config.json" | python3 -I -c 'exec("import json, os, sys\nj = os.path.join\ntry:\n    d = json.loads(\"\\n\".join(x for x in sys.stdin.read().splitlines() if not x.lstrip().startswith(\"//\")))\nexcept Exception:\n    d = []\nif isinstance(d, dict):\n    d = d.get(\"imports\") or d.get(\"installed\") or d.get(\"installedPlugins\") or []\ncwd = os.path.realpath(os.getcwd())\ntop = cwd\nwhile not os.path.exists(j(top, \".git\")) and os.path.dirname(top) != top:\n    top = os.path.dirname(top)\nhere = {cwd, top if os.path.exists(j(top, \".git\")) else cwd}\nrank = {\"managed\": 4, \"local\": 3, \"project\": 2}\nlevels = {}\nfor p in d if isinstance(d, list) else []:\n    if not isinstance(p, dict) or p.get(\"enabled\") is False or p.get(\"installed\") is False:\n        continue\n    if (p.get(\"name\") or str(p.get(\"id\") or \"\").split(\"@\")[0]) != \"marc\":\n        continue\n    scope, pp = p.get(\"scope\"), p.get(\"projectPath\")\n    if pp or scope in (\"local\", \"project\"):\n        if not isinstance(pp, str) or not os.path.isabs(pp) or os.path.realpath(pp) not in here:\n            continue\n    r = p[\"path\"] if \"path\" in p else p.get(\"installPath\", p.get(\"cache_path\"))\n    m, v = p.get(\"marketplaceName\"), p.get(\"version\")\n    if r is None and all(isinstance(x, str) and x and x.strip(\".\") and \"/\" not in x for x in (m, v)):\n        r = j(os.environ.get(\"CODEX_HOME\") or os.path.expanduser(\"~/.codex\"), \"plugins\", \"cache\", m, \"marc\", v)\n    if isinstance(r, str) and os.path.isabs(r) and os.path.isdir(j(r, \"scripts\")):\n        levels.setdefault(rank.get(scope, 2 if pp else 1), set()).add(os.path.realpath(r))\nroots = levels[max(levels)] if levels else set()\nif len(roots) != 1:\n    why = \"ambiguous: several enabled marc plugin roots at the same scope\" if roots else \"no installed marc plugin root\"\n    sys.stderr.write(\"[mARC] \" + why + \" in the plugin list; refusing to fall back to the workspace\\n\")\nprint(j(roots.pop(), \"scripts\") if len(roots) == 1 else \"/marc-plugin-root-unresolved\")\n")')/dispatch_agent.py" start \
  --role dev --prompt-file <scratch>/spec.md --timeout 3600   # prints {"job_id":...}
python3 "$(cat "${COPILOT_HOME:-$HOME/.copilot}/config.json" | python3 -I -c 'exec("import json, os, sys\nj = os.path.join\ntry:\n    d = json.loads(\"\\n\".join(x for x in sys.stdin.read().splitlines() if not x.lstrip().startswith(\"//\")))\nexcept Exception:\n    d = []\nif isinstance(d, dict):\n    d = d.get(\"imports\") or d.get(\"installed\") or d.get(\"installedPlugins\") or []\ncwd = os.path.realpath(os.getcwd())\ntop = cwd\nwhile not os.path.exists(j(top, \".git\")) and os.path.dirname(top) != top:\n    top = os.path.dirname(top)\nhere = {cwd, top if os.path.exists(j(top, \".git\")) else cwd}\nrank = {\"managed\": 4, \"local\": 3, \"project\": 2}\nlevels = {}\nfor p in d if isinstance(d, list) else []:\n    if not isinstance(p, dict) or p.get(\"enabled\") is False or p.get(\"installed\") is False:\n        continue\n    if (p.get(\"name\") or str(p.get(\"id\") or \"\").split(\"@\")[0]) != \"marc\":\n        continue\n    scope, pp = p.get(\"scope\"), p.get(\"projectPath\")\n    if pp or scope in (\"local\", \"project\"):\n        if not isinstance(pp, str) or not os.path.isabs(pp) or os.path.realpath(pp) not in here:\n            continue\n    r = p[\"path\"] if \"path\" in p else p.get(\"installPath\", p.get(\"cache_path\"))\n    m, v = p.get(\"marketplaceName\"), p.get(\"version\")\n    if r is None and all(isinstance(x, str) and x and x.strip(\".\") and \"/\" not in x for x in (m, v)):\n        r = j(os.environ.get(\"CODEX_HOME\") or os.path.expanduser(\"~/.codex\"), \"plugins\", \"cache\", m, \"marc\", v)\n    if isinstance(r, str) and os.path.isabs(r) and os.path.isdir(j(r, \"scripts\")):\n        levels.setdefault(rank.get(scope, 2 if pp else 1), set()).add(os.path.realpath(r))\nroots = levels[max(levels)] if levels else set()\nif len(roots) != 1:\n    why = \"ambiguous: several enabled marc plugin roots at the same scope\" if roots else \"no installed marc plugin root\"\n    sys.stderr.write(\"[mARC] \" + why + \" in the plugin list; refusing to fall back to the workspace\\n\")\nprint(j(roots.pop(), \"scripts\") if len(roots) == 1 else \"/marc-plugin-root-unresolved\")\n")')/dispatch_agent.py" wait <job_id> --timeout 3600
```
Write the spec to a session scratch dir outside the working tree, mode `0600`, and
pass `--prompt-file`: `--prompt` puts the whole spec in the process list, and a
spec file inside the tree can be committed by accident.

**Codex executable checks.** New jobs pin the checked absolute executable and its file identity.
When a legacy queued job names bare `codex`, the runner resolves it on PATH,
checks it and launches the resulting absolute path. The runner rechecks the
path and available file identity immediately before launch. This check assumes
the trusted installation is stable while the OS opens the executable.
Group-writable paths use local
`SYS_GID_MAX` and `GID_MIN` limits in `/etc/login.defs` when available.
Root and the current user's primary group are the fallback. (origin: #414 · 2026-12-28)


Exit codes of `wait`: `0` every job succeeded; `1` a job `failed`, `timed_out`, `cancelled` or
was `lost` (its runner died without a result), or reported `usage_limit`; `2` usage error, unknown job id or
an unusable job store; `75` the wait timed out and the job is still `running`.
A `usage_limit` line includes `retry_at` (the Codex-reported reset text or null).
Report it and resume only under the approved budget. (origin: #350 · 2026-12-18)
Exit `1` is not always terminal for the batch: other ids can still be `running`,
so check the status lines and keep waiting on those. With `--any`, `wait` exits
`0` as soon as one job has succeeded, even while others run, and re-issuing the
same list returns at once; re-`wait` only the ids still `running`. Read the full
result from `result_path` only when you need it. Job state lives under the clone's
git common dir (`<git-common-dir>/marc/jobs/`), so it is shared by all worktrees
and never dirties `git status`; from outside the clone, pass `wait --store <dir>`
(the directory two levels above `result_path`).

**Sandboxed hosts (Codex):** escalate the `start` call (and the synchronous
form, which also launches another agent CLI), one call at a time: `exec_command`
with `sandbox_permissions: "require_escalated"` and a justification. Under Codex's
`workspace-write` sandbox the git dir is read-only, so a sandboxed `start` exits
`2` with "Read-only file system", and a runner spawned inside the sandbox dies
when the sandbox exits. Run dispatch `wait` sandboxed, without escalation: liveness is a
file lock, not a pid lookup, so it reports `running` correctly from inside the
sandbox. Never persist an approval for a bare `python3` (or `python3 <anything>`)
prefix for `dispatch_agent.py` or `ci_wait.py`, since that allows every Python
command. If a persisted rule is used at all, it names the full
`python3 <plugin-root>/scripts/dispatch_agent.py start` or
`python3 <plugin-root>/scripts/ci_wait.py` prefix, and only when the full script
path is outside every directory the sandbox can write to; otherwise approve each call.
Turning the sandbox off for the whole session is the user's explicit
choice, never a default. Codex refuses escalation under some approval policies
(assumed: `approval_policy = "never"`), and there `start` cannot run.

**Cancel one job on POSIX.** Run
`python3 "$(cat "${COPILOT_HOME:-$HOME/.copilot}/config.json" | python3 -I -c 'exec("import json, os, sys\nj = os.path.join\ntry:\n    d = json.loads(\"\\n\".join(x for x in sys.stdin.read().splitlines() if not x.lstrip().startswith(\"//\")))\nexcept Exception:\n    d = []\nif isinstance(d, dict):\n    d = d.get(\"imports\") or d.get(\"installed\") or d.get(\"installedPlugins\") or []\ncwd = os.path.realpath(os.getcwd())\ntop = cwd\nwhile not os.path.exists(j(top, \".git\")) and os.path.dirname(top) != top:\n    top = os.path.dirname(top)\nhere = {cwd, top if os.path.exists(j(top, \".git\")) else cwd}\nrank = {\"managed\": 4, \"local\": 3, \"project\": 2}\nlevels = {}\nfor p in d if isinstance(d, list) else []:\n    if not isinstance(p, dict) or p.get(\"enabled\") is False or p.get(\"installed\") is False:\n        continue\n    if (p.get(\"name\") or str(p.get(\"id\") or \"\").split(\"@\")[0]) != \"marc\":\n        continue\n    scope, pp = p.get(\"scope\"), p.get(\"projectPath\")\n    if pp or scope in (\"local\", \"project\"):\n        if not isinstance(pp, str) or not os.path.isabs(pp) or os.path.realpath(pp) not in here:\n            continue\n    r = p[\"path\"] if \"path\" in p else p.get(\"installPath\", p.get(\"cache_path\"))\n    m, v = p.get(\"marketplaceName\"), p.get(\"version\")\n    if r is None and all(isinstance(x, str) and x and x.strip(\".\") and \"/\" not in x for x in (m, v)):\n        r = j(os.environ.get(\"CODEX_HOME\") or os.path.expanduser(\"~/.codex\"), \"plugins\", \"cache\", m, \"marc\", v)\n    if isinstance(r, str) and os.path.isabs(r) and os.path.isdir(j(r, \"scripts\")):\n        levels.setdefault(rank.get(scope, 2 if pp else 1), set()).add(os.path.realpath(r))\nroots = levels[max(levels)] if levels else set()\nif len(roots) != 1:\n    why = \"ambiguous: several enabled marc plugin roots at the same scope\" if roots else \"no installed marc plugin root\"\n    sys.stderr.write(\"[mARC] \" + why + \" in the plugin list; refusing to fall back to the workspace\\n\")\nprint(j(roots.pop(), \"scripts\") if len(roots) == 1 else \"/marc-plugin-root-unresolved\")\n")')/dispatch_agent.py" cancel <job_id> --timeout 5`
against the same job store. From outside the clone add `--store <dir>`.
In Codex request the same one-call escalation as `start` when the sandbox
makes the job store read-only. The caller publishes a request and the runner
terminates its own child group with a bounded grace before escalation. Exit
`0` reports a confirmed cancellation or an already terminal result. Exit
`75` indicates cancellation is unconfirmed. If the result says
`request_registered: false`, repeat `cancel` because the request was not
registered. Exit `1` reports a lost job or an unconfirmed failure. If a
registered request remains pending, ask the owner to inspect that job. `wait` returns `1` for `cancelled`; the full result
contains attributable partial work when available. A large legacy result can
report `finished` with its result path when the status cannot be read within
the cancellation command's bound. (origin: #496 · 2026-12-28)

<!-- rules:origin-required -->
- **Collect detached dispatches with `wait`, never with a polling loop.** Fan out
  with several `start` calls, then issue one `wait` over all job ids (`--any` to
  react to the first finisher). On exit `75`, issue the same `wait` again. Do not
  `sleep`, send short repeated empty `write_stdin` polls, run `gh ... --watch`, or read specialist
  transcripts or session logs to check progress: each of those re-sends your
  whole context and yields no information. `--timeout` on `start` bounds the
  specialist's wall clock, not its tokens or tool calls. (origin: #352 · 2026-10-14)
  Superseded only for empty `write_stdin` and the short wait/yield limit:
  one long empty `write_stdin` on a running wait is the cheap form; set the wait's
  `--timeout` to the real deadline and hold it with the exec script below,
  whose yield exceeds that deadline. Start several, one wait, never a polling
  loop. (origin: #601 · 2027-01-01)
<!-- /rules:origin-required -->

#### Waiting for CI or a job: one call

For the exact pushed commit, run once:
```bash
python3 "$(cat "${COPILOT_HOME:-$HOME/.copilot}/config.json" | python3 -I -c 'exec("import json, os, sys\nj = os.path.join\ntry:\n    d = json.loads(\"\\n\".join(x for x in sys.stdin.read().splitlines() if not x.lstrip().startswith(\"//\")))\nexcept Exception:\n    d = []\nif isinstance(d, dict):\n    d = d.get(\"imports\") or d.get(\"installed\") or d.get(\"installedPlugins\") or []\ncwd = os.path.realpath(os.getcwd())\ntop = cwd\nwhile not os.path.exists(j(top, \".git\")) and os.path.dirname(top) != top:\n    top = os.path.dirname(top)\nhere = {cwd, top if os.path.exists(j(top, \".git\")) else cwd}\nrank = {\"managed\": 4, \"local\": 3, \"project\": 2}\nlevels = {}\nfor p in d if isinstance(d, list) else []:\n    if not isinstance(p, dict) or p.get(\"enabled\") is False or p.get(\"installed\") is False:\n        continue\n    if (p.get(\"name\") or str(p.get(\"id\") or \"\").split(\"@\")[0]) != \"marc\":\n        continue\n    scope, pp = p.get(\"scope\"), p.get(\"projectPath\")\n    if pp or scope in (\"local\", \"project\"):\n        if not isinstance(pp, str) or not os.path.isabs(pp) or os.path.realpath(pp) not in here:\n            continue\n    r = p[\"path\"] if \"path\" in p else p.get(\"installPath\", p.get(\"cache_path\"))\n    m, v = p.get(\"marketplaceName\"), p.get(\"version\")\n    if r is None and all(isinstance(x, str) and x and x.strip(\".\") and \"/\" not in x for x in (m, v)):\n        r = j(os.environ.get(\"CODEX_HOME\") or os.path.expanduser(\"~/.codex\"), \"plugins\", \"cache\", m, \"marc\", v)\n    if isinstance(r, str) and os.path.isabs(r) and os.path.isdir(j(r, \"scripts\")):\n        levels.setdefault(rank.get(scope, 2 if pp else 1), set()).add(os.path.realpath(r))\nroots = levels[max(levels)] if levels else set()\nif len(roots) != 1:\n    why = \"ambiguous: several enabled marc plugin roots at the same scope\" if roots else \"no installed marc plugin root\"\n    sys.stderr.write(\"[mARC] \" + why + \" in the plugin list; refusing to fall back to the workspace\\n\")\nprint(j(roots.pop(), \"scripts\") if len(roots) == 1 else \"/marc-plugin-root-unresolved\")\n")')/ci_wait.py" --sha <40-hex> --pr <N> --timeout 1800
```
Optional `--repo owner/name`, `--interval SECONDS` (minimum 5) and `--json`.
Any failed run on the SHA is red, including a scheduled run, a cancellation across events and a run awaiting approval (fork); re-run that job to clear it.
All-skipped exits `2` with "only skipped checks" after the grace and two stable reads.
Silent until the final result: `0` green; `1` red (including merge conflict);
`2` error/usage; `3` SHA superseded (prints the new HEAD); `75` deadline reached
with checks unfinished, including no checks found. For a detached job use
`dispatch_agent.py wait <job_id> --timeout <real-deadline-seconds>` instead.
Both SHA-only and `--pr` waits apply a 60 s registration grace after the first
checks appear, plus two stable reads. Even finished checks take at least about
a minute to return green; a deadline during grace reports "waiting for late checks".
When a writer should wait for its own CI, give it the resolved absolute path of
`ci_wait.py` in the dispatch prompt; agent definitions do not carry it.

Measured 2027-01-01; versions may differ:

| Host | One-call wait behavior and measured cost |
| --- | --- |
| Codex CLI 0.180.0 | `exec_command` returns after at most 30 s; empty `write_stdin` may wait up to 300 s. One `exec` script can hold both in a loop. Commands of 400 s and 700 s each took 1 model-visible call (exec-level yield 600 s and 1860 s); a 100 s command split into separate calls took 2. |
| Claude Code | Run once with the Bash tool's `run_in_background`; exit wakes the session. 1 call plus the wake-up turn. Do not read the output file meanwhile. A foreground call is capped at 600 s. |
| Antigravity 1.6.7 | `run_command` waits at most 10 s, then backgrounds the command and wakes the agent on exit. A 75 s command took 1 call, no status polling. Leave NotificationTimeoutSeconds unset or above the wait's timeout. |
| Copilot CLI | Not measured. |

Codex exec script for `ci_wait.py` (set the exec-level yield above the wait's
own `--timeout`). The two escalation fields below are needed for its network
access; omit them for `dispatch_agent.py wait`, which runs sandboxed:
```js
// @exec: {"yield_time_ms": <wait timeout in ms plus 60000>}
let r = await tools.exec_command({
  cmd: "<ci_wait.py command>", yield_time_ms: 30000,
  sandbox_permissions: "require_escalated", justification: "<why>"
});
while (r.session_id != null) {
  r = await tools.write_stdin({session_id: r.session_id, chars: "", yield_time_ms: 300000});
}
text({output: r.output, exit_code: r.exit_code});
```
Waits longer than 700 s in one call were not measured. If exec yields early,
continue with one long `functions.wait`; expect about one extra turn per yield.
Without the exec script tool: one turn for the first 30 s plus one per 300 s,
so a 15 minute wait costs about 4 turns.

Network: `gh` has no network in the default `workspace-write` sandbox
(measured: connection error). `ci_wait.py` needs the same one-call escalation as
`start`; where escalation is refused, the operator on another host waits.

**Job retention (#356).** Each `start` opportunistically prunes known
terminal job directories with an unlocked job lock and a result older than
seven days. Running, lost and unverifiable jobs stay in the store. Retain
published evidence in the tracker and save any needed local result before
its retention window closes. Local retention does not change published
reviews or evidence. Run `dispatch_agent.py prune --dry-run` to list eligible
job IDs without deleting them, or `dispatch_agent.py prune --older-than DAYS`
to apply a different retention period to the current store. A retention
failure warns on stderr and does not stop dispatch. If final cleanup fails
after the job is removed from the visible store, a hidden retirement directory
can retain the terminal result or lock for manual inspection.
