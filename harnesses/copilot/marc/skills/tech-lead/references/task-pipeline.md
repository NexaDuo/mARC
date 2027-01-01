#### Task pipeline: Codex implements, headless reviews, fix rounds
This procedure applies to the `pr` profile.

<!-- rules:origin-required -->
**Known exception to [Review only a closed batch](review-release.md).** The bundled task pipeline still reviews right after opening the PR and reviews in full each round; follow-up #604. (origin: #602 · 2027-01-01)
<!-- /rules:origin-required -->

For an implementation task Codex can do alone, hand the whole loop to one
command instead of driving each round from this session (each round you drive
reloads diffs, test output and reports into your context):
```bash
python3 "$(cat "${COPILOT_HOME:-$HOME/.copilot}/config.json" | python3 -I -c 'exec("import json, os, sys\nj = os.path.join\ntry:\n    d = json.loads(\"\\n\".join(x for x in sys.stdin.read().splitlines() if not x.lstrip().startswith(\"//\")))\nexcept Exception:\n    d = []\nif isinstance(d, dict):\n    d = d.get(\"imports\") or d.get(\"installed\") or d.get(\"installedPlugins\") or []\ncwd = os.path.realpath(os.getcwd())\ntop = cwd\nwhile not os.path.exists(j(top, \".git\")) and os.path.dirname(top) != top:\n    top = os.path.dirname(top)\nhere = {cwd, top if os.path.exists(j(top, \".git\")) else cwd}\nrank = {\"managed\": 4, \"local\": 3, \"project\": 2}\nlevels = {}\nfor p in d if isinstance(d, list) else []:\n    if not isinstance(p, dict) or p.get(\"enabled\") is False or p.get(\"installed\") is False:\n        continue\n    if (p.get(\"name\") or str(p.get(\"id\") or \"\").split(\"@\")[0]) != \"marc\":\n        continue\n    scope, pp = p.get(\"scope\"), p.get(\"projectPath\")\n    if pp or scope in (\"local\", \"project\"):\n        if not isinstance(pp, str) or not os.path.isabs(pp) or os.path.realpath(pp) not in here:\n            continue\n    r = p[\"path\"] if \"path\" in p else p.get(\"installPath\", p.get(\"cache_path\"))\n    m, v = p.get(\"marketplaceName\"), p.get(\"version\")\n    if r is None and all(isinstance(x, str) and x and x.strip(\".\") and \"/\" not in x for x in (m, v)):\n        r = j(os.environ.get(\"CODEX_HOME\") or os.path.expanduser(\"~/.codex\"), \"plugins\", \"cache\", m, \"marc\", v)\n    if isinstance(r, str) and os.path.isabs(r) and os.path.isdir(j(r, \"scripts\")):\n        levels.setdefault(rank.get(scope, 2 if pp else 1), set()).add(os.path.realpath(r))\nroots = levels[max(levels)] if levels else set()\nif len(roots) != 1:\n    why = \"ambiguous: several enabled marc plugin roots at the same scope\" if roots else \"no installed marc plugin root\"\n    sys.stderr.write(\"[mARC] \" + why + \" in the plugin list; refusing to fall back to the workspace\\n\")\nprint(j(roots.pop(), \"scripts\") if len(roots) == 1 else \"/marc-plugin-root-unresolved\")\n")')/dispatch_agent.py" task <name> <branch> \
  --prompt <scratch>/spec.md --title <scratch>/title.txt \
  --body <scratch>/body.md --commit-msg <scratch>/msg.txt
```
Run it from the consuming repo's clone, in the background. It makes a worktree
from a fresh `origin/<base>`. Codex implements, then the repo's suite runs, and
Codex fixes failures up to twice. Then it commits, pushes and opens the PR.
`@rev` and `@sec` review headless and report-only, and their reports are posted
on the PR with the `## marc:rev review` / `## marc:sec review` markers
(origin: #419 · 2026-11-25). The caller captures a SHA-bound CI snapshot for
each review round; reviewers identify it as supplied. The operator verifies
the posted markers and re-queries CI before merge, including attempt history
when investigating reruns. (origin: #235 · 2026-12-18) Any high or medium finding gets a Codex fix round, then the suite and both reviews run again, up to
`--max-rounds` (default 3). It never merges. Read only its last line,
`RESULT <name> exit=<n> pr=#<n> sha=<sha> rev=... sec=... run_dir=...`:
`0` both reviews clean (the merge gate is still the user's); `1` findings left
after the rounds, so read the PR reports and rerun with `--fix <findings.md>` or
hand it to `@dev`; `2` Codex usage limit, so rerun later (finished steps are not
redone); `3` the suite still fails, see `<run_dir>/<name>-tests.txt`; `4` a
reviewer gave no verdict line; `5` nothing to commit; `6` any other error, named
in `error=`. `dispatch_agent.py task-usage` sums the token ledger per task.
It needs `team.toml` `[task]` `task_suite_cmd` (or `[validation]
validation_command`); see `docs/team.toml.example`. The suite runs code Codex
just wrote (from a spec that may carry injected text) outside any sandbox, with
your rights; credential-looking environment variables are withheld, your files
are not. Use it only in repos where you would run that code yourself. A Codex
reviewer (the #351 opt-in) can read the whole disk, and its report is posted
publicly behind only a narrow credential pattern; prefer the Claude reviewer.
