# Scheduled reviews

Read before creating, changing or restoring a periodic review. The adapter is
`scripts/director_schedule.py` (stdlib only; run `discover`, `plan`, `fire`,
`observe`, `list`, `show`, `pause`, `resume-schedule`, `cancel`, `reconcile`).

<!-- rules:origin-required -->
- **Use only for a periodic review the user explicitly asked for, with
  explicit limits** (expiry, stale_after_windows, runtime, scope). Installing the plugin
  never installs or enables a schedule. Compatible with #69/#123/#156: no
  unbounded loop, no timer-driven backlog reconciliation. Each run reviews only
  the user's stated scope; claims, review gates and acceptance still apply.
  (origin: #487 · 2026-12-03)
- **Show, then write, then opt in.** `plan` prints the record and the OS entry
  (cron, systemd timer or `schtasks`) that would call `fire`; `--write` saves
  the record to a private `--state-dir` (0700/0600, symlinks refused; an existing
  dir must be yours and not group/world-writable; never a plugin root or
  `~/.claude/plugins`). The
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
  template (prompt, scope title, thread, server, owner, flags) plus `expires_at`
  and every bound. `fire` recomputes it and refuses with `plan_changed` on any
  mismatch or invalid field. Prompts are one printable line, at most 500 chars,
  never containing the `[marc-review` marker. Bounds: window 60..604800 s,
  `stale_after_windows` (K) 1..5, runtime 10..600 s.
  (origin: #487 · 2026-12-03)

## States

Each ref gets exactly one exec; a missed delivery is accepted, a duplicate is not.
`fire` sends only when the schedule is `active` and no ref is outstanding. Absence
from the transcript never proves a send did not happen (it can sit in the Codex
queue), so there is no same-ref retry.

| Class | States | Blocks `fire` | `observe` |
|---|---|---|---|
| never sent | `target_changed`, `unsupported`, `target_missing`, `plan_changed`, `not_sent` (codex absent or spawn error; a leftover `scheduled`) | no, next fire uses a fresh ref | ignored |
| outstanding | `enqueued` (exit 0), `unconfirmed` (any non-zero exit, timeout, connection, auth/approval text, a leftover `send_attempted`; the reason is kept in the note), `received`, `review_started` | yes | advances only `enqueued/unconfirmed` > `received` > `review_started` > `completed` |
| final | `completed`, `resolved` (owner `cancel-request --ref` / `reconcile --resolve`, outstanding only), `stale_unconfirmed` (outstanding more than K windows after the send) | no | adds `late_received` / `late_completed` only, never changes the state |

Two consecutive refs going `stale_unconfirmed` with no evidence set the schedule
to `stalled` (no send; shown by `list`/`reconcile`). Late evidence on either ref,
or the owner's `resume-schedule`, clears it; `expires_at` caps it anyway. Late
runs or a machine that was off produce at most one outstanding ref, never a
catch-up burst. `pause` and `cancel` stop new fires; `cancel` also prints the OS
entry to remove. A `--resume` warning with exit 0 is still only `enqueued`.

## Backends and what is proven

- Codex: `codex queue --thread <id> --message <text>` (`--resume` only when the
  plan opted in AND `discover` lists it; versions differ, never assume). The
  thread must be the conversation UUID, matched exactly against the rollout file
  name under `${CODEX_HOME:-~/.codex}/sessions` (or `--transcript`). Local server
  only: `plan` refuses any other `--server`. Remote is a candidate, not supported:
  a remote thread leaves no local transcript, so nothing could ever be observed.
- Claude Code: no external sender; a native in-conversation scheduler is
  `unknown` unless proven in the session. Use `unsupported` honestly.
  <!-- rules:origin-required -->
  See [Director wake-up](operations.md#director-wake-up) for its different purpose of supervising switched-on work rather than delivering scheduled reviews. (origin: #603 · 2027-01-01)
  <!-- /rules:origin-required -->
- OS clocks (cron, systemd timer, `schtasks`) are candidates: lines are printed
  (print only), none has been installed or run. POSIX lines use shell quoting
  and the `--timezone` (`CRON_TZ`, systemd `OnCalendar` suffix); the Windows line
  uses `list2cmdline` quoting, is untested, and runs in local time. `CRON_TZ=`
  changes the zone of every later line in that crontab and is ignored by some
  crons (Debian/Ubuntu); check your cron before relying on it.
- **Candidates only (not exercised by the real run).** The auth and connection notes
  come from text matches on the send output; a thread
  whose turn waits on approval after delivery looks like a stuck
  `review_started` and is not detected. `target_missing` means no rollout file,
  which can also be an unflushed or relocated session (fail closed).
- Evidence can be spoofed by anyone who knows the ref and can write the
  transcript; it is a monitoring signal and grants no authority. The marker
  must start a user message and `tool_result` content is ignored.
- **Tested:** hermetic fakes (fake `codex`, synthetic transcripts, fake
  clock) and one owner-authorized real run (2026-12-08, #487): codex-cli
  0.172.0, local unix-socket daemon, disposable thread. Idle: one `fire`, one
  delivered ref, one completed turn. Busy: no concurrent turn, no
  interruption, delivered after the active turn. Other Codex versions,
  `--resume`, remote servers and the Claude Code transcript path remain
  unproven.
