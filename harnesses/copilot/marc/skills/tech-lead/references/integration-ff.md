# Fast-forward integration

Use only for the explicit `ff` [integration profile](integration.md). Follow
the consuming repository’s authorization and validation requirements and
serialize operations on the target branch. In a separate claimed worktree,
base the candidate on the freshly synchronized trusted target. Rebase as
needed and validate before dispatching reviews. Keep the target and candidate
SHAs in the handoff. A changed candidate commit requires both reviews again,
even if the patch is unchanged.

## Review records

Dispatch independent, verified no-write `@sec` and `@rev` reviewers on the
final candidate. Each prompt includes the exact target and candidate SHAs,
the reviewer ID you minted for that dispatch, a tool budget and a stop rule.
Ask for findings on the pinned `git diff <target-sha>...<candidate-sha>` and
this final three-line evidence block. The correctness record uses `@rev` and
its own reviewer ID. If a read-only dispatcher also requires a last-line
`verdict:` for its transport, keep that line separate from the evidence.

```text
Reviewed: @sec=PASS
Reviewed-SHA: <full lowercase candidate commit SHA>
Reviewer: <harness>/<dispatch-id>
```

An unresolved finding may yield `ADVISE` or `BLOCK`. Only two `PASS` records
permit fast-forward. Resolve findings and re-dispatch as needed. Keep the
original responses and copy each terminal record verbatim to its own ASCII
file (LF, optional final LF) in operator-controlled scratch outside the
candidate. Retain the dispatch IDs independently of the records and use
different IDs for the two dispatches. The operator must validate provenance
and independence from trusted dispatch results and may never self-approve.
The verifier binds text to role, dispatch and commit; it does not authenticate
the reviewer. Keep the audit evidence at the repository’s approved destination.

The record is detached because putting it into the reviewed commit would
change that commit’s SHA. Do not amend the candidate to add review trailers.
(origin: #520 · 2026-12-11)

## Verify and integrate

Run the offline verifier from the trusted target checkout, using the
installed plugin and your recorded paths and IDs:

```bash
python3 -I "$(cat "${COPILOT_HOME:-$HOME/.copilot}/config.json" | python3 -I -c 'exec("import json, os, sys\nj = os.path.join\ntry:\n    d = json.loads(\"\\n\".join(x for x in sys.stdin.read().splitlines() if not x.lstrip().startswith(\"//\")))\nexcept Exception:\n    d = []\nif isinstance(d, dict):\n    d = d.get(\"imports\") or d.get(\"installed\") or d.get(\"installedPlugins\") or []\ncwd = os.path.realpath(os.getcwd())\ntop = cwd\nwhile not os.path.exists(j(top, \".git\")) and os.path.dirname(top) != top:\n    top = os.path.dirname(top)\nhere = {cwd, top if os.path.exists(j(top, \".git\")) else cwd}\nrank = {\"managed\": 4, \"local\": 3, \"project\": 2}\nlevels = {}\nfor p in d if isinstance(d, list) else []:\n    if not isinstance(p, dict) or p.get(\"enabled\") is False or p.get(\"installed\") is False:\n        continue\n    if (p.get(\"name\") or str(p.get(\"id\") or \"\").split(\"@\")[0]) != \"marc\":\n        continue\n    scope, pp = p.get(\"scope\"), p.get(\"projectPath\")\n    if pp or scope in (\"local\", \"project\"):\n        if not isinstance(pp, str) or not os.path.isabs(pp) or os.path.realpath(pp) not in here:\n            continue\n    r = p[\"path\"] if \"path\" in p else p.get(\"installPath\", p.get(\"cache_path\"))\n    m, v = p.get(\"marketplaceName\"), p.get(\"version\")\n    if r is None and all(isinstance(x, str) and x and x.strip(\".\") and \"/\" not in x for x in (m, v)):\n        r = j(os.environ.get(\"CODEX_HOME\") or os.path.expanduser(\"~/.codex\"), \"plugins\", \"cache\", m, \"marc\", v)\n    if isinstance(r, str) and os.path.isabs(r) and os.path.isdir(j(r, \"scripts\")):\n        levels.setdefault(rank.get(scope, 2 if pp else 1), set()).add(os.path.realpath(r))\nroots = levels[max(levels)] if levels else set()\nif len(roots) != 1:\n    why = \"ambiguous: several enabled marc plugin roots at the same scope\" if roots else \"no installed marc plugin root\"\n    sys.stderr.write(\"[mARC] \" + why + \" in the plugin list; refusing to fall back to the workspace\\n\")\nprint(j(roots.pop(), \"scripts\") if len(roots) == 1 else \"/marc-plugin-root-unresolved\")\n")')/ff_gate.py" --legacy-dir ".github/copilot" \
  --candidate <candidate-worktree> --expect-target <reviewed-target-full-sha> \
  --sec-evidence <sec-record> --expect-sec <sec-dispatch-id-with-harness> \
  --rev-evidence <rev-record> --expect-rev <rev-dispatch-id-with-harness>
```

Only exit 0 prints a full candidate SHA. The verifier requires the target
checkout to be on a named branch with a clean tracked worktree and index.
Verify any ignored or untracked `team.toml` is owner-approved before using it.
The verifier checks the selected
profile and pins both candidate and target. It matches both records to the
candidate’s HEAD and requires the target HEAD to equal the full target SHA
from the review handoff and be an ancestor of the candidate. It makes no changes to the repository. Immediately before
integration confirm the target branch is still checked out, tracked files are clean and HEAD is at
the target SHA reviewed. Repeat the gate and compare the pinned candidate
SHA if either checkout may have moved. If the target moved, stop, synchronize,
validate and review the final candidate for the new target.

With the repository’s authorization, advance the checked-out target from a
normal shell without Git checkout or object-store overrides such as
`GIT_DIR` or `GIT_WORK_TREE`. Use the exact output SHA:

```bash
GIT_GRAFT_FILE="$(python3 -I -c 'import os; print(os.devnull)')" \
  git --no-replace-objects merge --ff-only <verified-full-sha>
```

Verify the resulting target HEAD, run the repository’s required checks, and
record the target SHA, validation and evidence before marking work complete. (origin: #520 · 2026-12-11)
