# Integration profile

Resolve the profile before starting integration work and again before integrating
or tagging. Use the checkout of the trusted target branch, with
`.agents/team.toml` or its `.github/copilot/team.toml` fallback.
An integration candidate must never select its own review path. Retain the
resolved profile across the operation; if it changes, stop and confirm the
new procedure with the owner. A local ignored or untracked `team.toml` is
supported when the owner approved that file and profile. Inspect and reject
unapproved local changes. Keep private configuration out of commits.
(origin: #520 · 2026-12-11)

From the trusted target checkout, run:

```bash
python3 -I "$(cat "${COPILOT_HOME:-$HOME/.copilot}/config.json" | python3 -I -c 'exec("import json, os, sys\nj = os.path.join\ntry:\n    d = json.loads(\"\\n\".join(x for x in sys.stdin.read().splitlines() if not x.lstrip().startswith(\"//\")))\nexcept Exception:\n    d = []\nif isinstance(d, dict):\n    d = d.get(\"imports\") or d.get(\"installed\") or d.get(\"installedPlugins\") or []\ncwd = os.path.realpath(os.getcwd())\ntop = cwd\nwhile not os.path.exists(j(top, \".git\")) and os.path.dirname(top) != top:\n    top = os.path.dirname(top)\nhere = {cwd, top if os.path.exists(j(top, \".git\")) else cwd}\nrank = {\"managed\": 4, \"local\": 3, \"project\": 2}\nlevels = {}\nfor p in d if isinstance(d, list) else []:\n    if not isinstance(p, dict) or p.get(\"enabled\") is False or p.get(\"installed\") is False:\n        continue\n    if (p.get(\"name\") or str(p.get(\"id\") or \"\").split(\"@\")[0]) != \"marc\":\n        continue\n    scope, pp = p.get(\"scope\"), p.get(\"projectPath\")\n    if pp or scope in (\"local\", \"project\"):\n        if not isinstance(pp, str) or not os.path.isabs(pp) or os.path.realpath(pp) not in here:\n            continue\n    r = p[\"path\"] if \"path\" in p else p.get(\"installPath\", p.get(\"cache_path\"))\n    m, v = p.get(\"marketplaceName\"), p.get(\"version\")\n    if r is None and all(isinstance(x, str) and x and x.strip(\".\") and \"/\" not in x for x in (m, v)):\n        r = j(os.environ.get(\"CODEX_HOME\") or os.path.expanduser(\"~/.codex\"), \"plugins\", \"cache\", m, \"marc\", v)\n    if isinstance(r, str) and os.path.isabs(r) and os.path.isdir(j(r, \"scripts\")):\n        levels.setdefault(rank.get(scope, 2 if pp else 1), set()).add(os.path.realpath(r))\nroots = levels[max(levels)] if levels else set()\nif len(roots) != 1:\n    why = \"ambiguous: several enabled marc plugin roots at the same scope\" if roots else \"no installed marc plugin root\"\n    sys.stderr.write(\"[mARC] \" + why + \" in the plugin list; refusing to fall back to the workspace\\n\")\nprint(j(roots.pop(), \"scripts\") if len(roots) == 1 else \"/marc-plugin-root-unresolved\")\n")')/ff_gate.py" --profile --legacy-dir ".github/copilot"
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
