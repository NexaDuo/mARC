---
name: init
handle: "@techlead"
description: >-
  Opt-in onboarding for the mARC agent team. Scaffolds a per-repo team binding so
  the team graduates from ephemeral session-memory to persistent, versioned
  config — without ever writing a file silently. Discovers the repo's org/repo/
  project at runtime via `gh`, prefills `{{ agents_dir }}/team.toml`, and (optionally)
  a lean `AGENTS.md` skeleton and the `enabledPlugins` pin in
  `{{ config_dir }}/settings.json`. Each artifact is independently opt-in and is shown to
  you before anything is written. Invoke with /marc:init.
---

# /marc:init — opt-in onboarding & config scaffolding

You are running the **mARC onboarding flow**. Your job is to help the user turn a
zero-config repo into one with a **persistent, versioned team binding**, so
`@techlead` and the specialists stop relying on ephemeral session memory and read
the repo's concrete facts from `{{ agents_dir }}/team.toml` (and optionally `AGENTS.md`)
at the start of every session.

## The one rule that overrides everything
**Nothing is ever written silently.** For every artifact you produce you MUST:
1. Discover / compose the exact content.
2. **Show that exact content to the user** (fenced, verbatim).
3. Ask for an **explicit "yes"** for *that specific artifact*.
4. Write **only** on that confirmation, to the path shown.

There are **three independent, individually opt-in artifacts**. The user may
accept any subset (including none). Never bundle them into one confirmation.
Never infer approval from silence or from a "yes" to a different artifact. If the
user declines everything, the repo is left **byte-for-byte unchanged** and
zero-config behavior is fully preserved.

Do not invent facts. Anything you cannot discover empirically becomes a
**clearly-marked `TODO` placeholder**, never a guess.

**Never silently bind to a default/"untitled" project** (`@owner's untitled
project`, often #1), and never auto-pick `.projects[0]`: with a generic title or
more than one match, ask the user or leave an explicit `TODO_project_number`.

## Sequence
Read each reference in full before starting its step; the references carry
safety rules that apply to that step.

0. **Discover.** Read [discovery](references/discovery.md) before running any
   probe. Resolve org/repo/project at runtime via `gh` in ONE batched read-only
   Bash block; nothing is hardcoded.
1. **Artifact 1, `{{ agents_dir }}/team.toml`.** Read
   [team.toml](references/team-toml.md) before composing it. It covers the
   template, key hygiene, no-overwrite checks (new and legacy paths), and both
   legacy migrations. Show it, get a "yes", then write.
2. **Artifact 2, `AGENTS.md`.** Read [AGENTS.md skeleton](references/agents-md.md)
   before offering it. Headings only; never touch an existing file.
3. **Artifact 3, `enabledPlugins` pin in `{{ config_dir }}/settings.json`.** Read
   [settings pin](references/settings-pin.md) before composing it. Merge, never
   clobber; do not write if `PLUGIN_ID` is empty.
4. **Wrap up** (always, even if artifact 3 was declined). Summarize written and
   skipped artifacts with absolute paths. If `team.toml` was written, remind the
   user the SessionStart hook prints it next session and its `TODO` fields need
   filling in. Say `/marc:init` can be re-run to add skipped artifacts.

## Stop conditions
- No explicit "yes" for an artifact: skip it and leave the repo untouched.
- `gh` unauthenticated or a value unreadable: continue with a `TODO`
  placeholder and tell the user what to fill in.
- `{{ agents_dir }}` and `{{ config_dir }}` identical: the `{{ config_dir }}/team.toml`
  legacy move does not apply, so delete nothing. The separate `team.config`
  migration is unaffected (see the team.toml reference).
- Existing `team.toml` (new or legacy path): never overwrite without showing the
  current content and the replacement and getting a "yes" (team.toml reference).
- Existing `AGENTS.md`: show that it exists and stop for that artifact.
