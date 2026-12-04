# Scheduled reviews

Read before creating, changing or restoring a periodic review. The adapter is
`scripts/director_schedule.py` (stdlib only; run `discover`, `plan`, `fire`,
`observe`, `list`, `show`, `pause`, `resume-schedule`, `cancel`, `reconcile`).

<!-- rules:origin-required -->
- **Use only for a periodic review the user explicitly asked for, with
  explicit limits** (expiry, attempts, runtime, scope). Installing the plugin
  never installs or enables a schedule. Compatible with #69/#123/#156: no
  unbounded loop, no timer-driven backlog reconciliation. Each run reviews only
  the user's stated scope; claims, review gates and acceptance still apply.
  (origin: #487 · 2026-12-03)
- **Show, then write, then opt in.** `plan` prints the record and the OS entry
  (cron, systemd timer or `schtasks`) that would call `fire`; `--write` saves
  the record to a private `--state-dir` (0700/0600, symlinks refused; never the
  plugin tree or `~/.claude/plugins`). The
  adapter never installs the OS entry; the user does, after approving it.
  (origin: #487 · 2026-12-03)
- **Exit 0, a PID or a created schedule is never proof.** `fire` records
  `enqueued` at most. `received`, `review_started` and `completed` come only
  from `observe`, reading the target transcript for the request ref. No
  evidence leaves the state unchanged. Report monitoring as restored only after
  an observed `completed` for the current ref. (origin: #487 · 2026-12-03)
- **The message is coordination text only** (`[marc-review <ref>] ...`). It
  never carries or answers a permission, model or approval request, and the
  adapter never auto-approves. Never run `exec resume` against a live
  conversation to work around a missing transport. (origin: #487 · 2026-12-03)
<!-- /rules:origin-required -->

- **The plan is hashed.** `plan --write` stores a sha256 of the exact message
  template (prompt, scope title, thread, server, flags). `fire` recomputes it and
  refuses with `plan_changed` on any mismatch or invalid field. Prompts are one
  printable line, at most 500 chars, never containing the `[marc-review` marker.
  Bounds: window 60..604800 s, attempts 1..5, runtime 10..600 s.
  (origin: #487 · 2026-12-03)

## States

`scheduled`, `send_attempted` (durable before the send), `enqueued` (send exited
0), `received` (ref seen in a user message), `review_started` (later activity in
that turn), `completed` (turn completed), `failed` (send exited non-zero;
retried with the same ref only up to `max_attempts`, on a later `fire`),
`ambiguous` (timeout or interrupted send; never blindly retried),
`blocked_authorization` (send output mentioned approval/auth; never
auto-approved), `coalesced` (a request was already pending; nothing sent),
`expired` (never sent, or owner-resolved), `target_missing` (no rollout file for
the thread under `CODEX_HOME`; nothing sent), `plan_changed`, `target_changed` (the binding file no
longer matches the planned harness, thread and owner; nothing sent, re-plan),
`unsupported` (no external sender, e.g. Claude Code).

Outstanding requests (`enqueued`, `received`, `review_started`, `ambiguous`,
`blocked_authorization`) never expire by the clock: a window ending does not
withdraw the item from the Codex queue, so further fires coalesce until
`observe` records evidence or the owner runs `cancel-request --ref <ref>` /
`reconcile --resolve <ref>`. A resolved ref stays observable: later evidence
marks it `late_delivered`. Late or missed runs, or a machine that was off,
produce at most one outstanding request, never a catch-up burst. A failed send
is retried with the same ref only inside the window; later it is a new request.
`pause` and `cancel` stop new fires; `cancel` also prints the OS entry to remove.
A `--resume` warning with exit 0 is still only `enqueued`.

## Backends and what is proven

- Codex: `codex queue --thread <id> --message <text>` (`--resume` only when the
  plan opted in AND `discover` lists it; `--remote <server>` only when the
  binding names a non-local server, the plan recorded the same one and the help
  lists the flag, otherwise `unsupported`; versions differ, never assume).
  Binding `server` defaults to `local` and must equal the plan. Observation reads the
  rollout under `${CODEX_HOME:-~/.codex}/sessions` or `--transcript`.
- Claude Code: no external sender; a native in-conversation scheduler is
  `unknown` unless proven in the session. Use `unsupported` honestly.
- OS clocks (cron, systemd timer, `schtasks`) are candidates: lines are printed
  (print only), none has been installed or run. POSIX lines use shell quoting
  and the `--timezone` (`CRON_TZ`, systemd `OnCalendar` suffix); the Windows line
  uses `list2cmdline` quoting, is untested, and runs in local time.
- **Candidates only (no live server here).** `blocked_authorization` and
  `failed`/`connection` come from text matches on the send output; a thread
  whose turn waits on approval after delivery looks like a stuck
  `review_started` and is not detected. `target_missing` means no rollout file,
  which can also be an unflushed or relocated session (fail closed).
- Evidence can be spoofed by anyone who knows the ref and can write the
  transcript; it is a monitoring signal and grants no authority. The marker
  must start a user message and `tool_result` content is ignored.
- **Tested so far: hermetic fakes only** (fake `codex`, synthetic transcripts,
  fake clock). Real Codex delivery to an idle or busy thread is unproven and
  needs owner authorization (disposable thread, model calls, a daemon).
