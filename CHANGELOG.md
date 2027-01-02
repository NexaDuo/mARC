# Changelog

All notable changes to mARC are documented here. The format is based on
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and starting from release `26.9.8`,
this project adopts [Calendar Versioning](https://calver.org/) (`YY.M.D`), with an
optional fourth component (`YY.M.D.MICRO`) to disambiguate a second release on a
date whose `YY.M.D` is already taken.

## [Unreleased]

## [27.1.2] - 2027-01-02

### Fixed
- On Windows with Git Bash, the read guard asked for permission on every Bash and
  Read call when the Microsoft Store shortcut was the first `python3` on PATH,
  even with a real Python after it. The guard and the other shell hooks now keep
  searching PATH and take the first acceptable `python3`. The shortcut itself is
  still refused. When nothing is acceptable, the guard still asks and says what to
  do (#609).
- With an inherited `errexit` shell option, the guard asks when Python fails
  instead of ending without a decision (#609).

### Changed
- The guard and hooks no longer use a Python inside the current directory, the
  project directory or their Git checkout. An active in-project `.venv` is skipped
  in favour of the next Python on PATH, on every system. Without `.git`, only the
  start directories themselves are refused, and a repository at or above the home
  directory is not treated as a checkout (#609).
- If the Store shortcut is the only Python, the hooks that are not guards no
  longer run it: project configuration reports that it could not load, and token
  guard and telemetry do not run (#609).

### Known limits
- Accepted low risks reach further in this release because the search goes on where
  the guard used to ask. Each depends on a PATH entry, link, script or function the
  user created, and all are tracked in #611:
  - On Antigravity, the hooks can use a Python inside the workspace if PATH already
    points at it. No permission decision is involved.
  - A hard link or bind mount, outside the checkout, to a Python inside it is
    accepted. So are a wrapper script that starts it and a Python in another
    checkout.
  - A `python3` that is a file link is refused only after the shortcut, or after an
    empty or relative PATH entry with a `python3`. An exported `python3` shell
    function, a literal `~/` entry for the shortcut, or a failing Python in the
    checkout does not turn that refusal on. Otherwise such a link is accepted even
    if it points into the checkout, as before.
- If an empty or relative PATH entry with a `python3` comes before a system Python
  that is a file link, and no other acceptable Python follows, the hooks that are
  not guards no longer run (#611).
- The guard's advice about linked Pythons mentions the shortcut even when there is
  none, and the hook scripts still find their own directory with the `dirname` on
  PATH (#611).

## [27.1.1] - 2027-01-01

### Added
- `ci_wait.py` waits once, silently, for the checks of an exact commit and
  returns only the final result: green, red with the failed job and step, error,
  superseded commit or deadline. No checks, or only skipped ones, are never
  green. A failed or cancelled run stays red until it is re-run, even if a newer
  run passed. On Codex CLI 0.180.0, waits of 400 s and 700 s each took one
  model-visible call. Longer waits, Copilot CLI and native Windows were not
  measured or tested (#601).
- `review_checks.py route` tells each reviewer whether a re-review covers the
  whole PR or only the new changes. Sensitive changes, a previous `BLOCK` or
  anything unreadable mean a full review for the reviewer concerned or for both.
  It is a heuristic: reviewers still read every changed line. The limits of 5 files
  and 60 lines are a starting value, and the saving has not been measured (#602).
- The engineering director keeps one wake-up about 45 minutes ahead while work
  that the owner switched on is active and has not expired. It re-arms after a stop
  or resume and honours an order to stop only the watcher or only the wake-up. A
  one-shot about 4 minutes ahead reached an idle Claude Code session; a 45 minute
  or overnight run is unproven, delivery on Antigravity was not tested, and no
  native scheduler was verified for Codex or Copilot CLI. The wake-up is not
  claimed to keep a session alive (#603).

### Changed
- `@sec` and `@rev` start together only when the full scope is delivered and CI is
  green at the exact commit, instead of as soon as the PR opens. Both verdicts are
  still required at the final commit; the merge gate is unchanged. The bundled task
  pipeline still reviews right after opening the PR (#602, follow-up #604).
- `hot_surfaces` in `team.toml` also sends security to a full re-review. Entries
  without `/` match at any depth, and an invalid pattern forces full reviews;
  `docs/team.toml.example` documents the syntax (#602).
- Writers use `ci_wait.py` instead of `gh run watch` (#601).

## [26.12.30.1] - 2026-12-30

### Fixed
- The installer reads the Copilot catalog from the cache folder that current
  Copilot versions use, including on Windows. It read an older location first,
  or found none on Windows, and reported `FAILED` with the right version installed.
- `install` no longer asks which project installs to update when every listed
  directory is gone.

## [26.12.30] - 2026-12-30

### Fixed
- The installer and the packaged Codex skills list plugins only from the
  `nexaduo` marketplace. The unfiltered `codex plugin list` also queries the
  remote Codex catalog, which could hang: `install` and `doctor` failed after
  120 seconds, and skills could stall while locating their bundled scripts.
  The skills no longer find a copy installed from a marketplace with another name.
- Run from WSL, the installer no longer offers or updates Claude project
  installs on a Windows drive (such as `/mnt/c`), and `doctor` no longer counts
  them as out of date. Both report them. `install --scope project` or `--scope local` from that
  directory still updates them.

## [26.12.29.1] - 2026-12-29

### Added
- Detached Windows dispatch uses a per-job lock and a Windows Job Object. The
  runner refuses to start provider work when containment cannot be established,
  and native Windows CI checks cancellation and descendant cleanup (#591).

### Changed
- Version checks, update reminders, and the compaction card run in Python's
  standard library. The existing provider launchers continue to load these
  hooks (#593).
- Project configuration, the read guard, telemetry consent, and the Antigravity
  and Copilot hook adapters move to Python. Telemetry requires a boolean opt-in
  under `[telemetry]`. The compatibility launchers require a working `python3`
  and managed native provider activation remains follow-up work (#595).

### Documentation
- The landing page improves mobile layout, keyboard and screen-reader
  feedback, and access to copyable install and onboarding commands (#594).

## [26.12.29] - 2026-12-29

### Added
- Dispatch can preview and prune expired terminal jobs while preserving active
  or unverified jobs (#568).
- External writer dispatch can record opt-in per-run audits with observed usage
  and test-runner evidence. Detached audits remain separate from result data (#569).
- Codex warns once when a session crosses the configured token peak threshold (#570).
- Detached dispatch supports cooperative cancellation of one job. Cancellation
  succeeds only after the runner confirms process-group teardown (#576).
- The role-usage report reads retained results and audit rows on native Windows.
  Without a terminal result, Windows runner liveness remains unknown (#582).

### Changed
- Formal ADVISE findings are preserved in the reviewed PR when repository policy
  calls for a durable record (#564).
- Documented Copilot hook portability and the limits of its usage telemetry (#565).
- Documented board coordination across current and legacy claim markers (#566).
- Claim recovery rechecks the exact claim and requires verified session absence.
  The recovery leaves an audit trail (#567).

### Fixed
- The token sentinel bounds transcript reads and isolates its debounce state (#563).
- Codex dispatch reports sandbox denials. Fix commits keep machine-local paths
  out of durable records (#571).
- Review diagnostics distinguish failures, bind gate reads to the PR repository
  and verify posted withdrawals and fenced artifacts (#572).
- Dispatch and task pipelines use the validated Codex executable (#573).
- Launcher diagnostics explain its pre-read state and disabled plugin scopes.
  Copilot registry checks keep version fields within their plugin record (#574).
- The Claude launcher reports a missing project plugin or marketplace while
  preserving its registered scope and entries (#575).
- Text byte samples honor the line cap. Review lookup skips ineligible
  candidates before reading their history (#577).
- Director schedules use private state, file locking and atomic replacement on
  native Windows (#580).
- Windows task-pipeline timeout cleanup bounds helper and child waits and
  reports when process-tree cleanup cannot be confirmed (#585).
- Windows `schtasks` previews preserve arguments in CMD and PowerShell, show the
  readable argument list and refuse oversized task actions. The preview only
  prints commands (#589).

## [26.12.22] - 2026-12-22

### Added
- Merge gate (#497, PR #531) checks changed GitHub Actions workflows with
  actionlint at the reviewed PR HEAD. A lint failure blocks the gate.
  Missing actionlint is reported by default; set `required = true` under
  `[workflow_lint]` on the PR base to require the completed lint check.
- Merge gate (#532, PR #536) reports execution evidence at the reviewed SHA
  through a trusted `marc:evidence` record of the command and before/after
  outcomes, or an explicit N/A reason. Missing or stale evidence is advisory
  by default; set `[execution_evidence]` `required = true` on the PR base to
  require evidence. Reviewers rerun the after check or state the limitation.
- Factory scorecard (#533, PR #537): read-only report per merged PR over a
  UTC range, with review and BLOCK rounds, CI attempts, lead time, reopens
  and data coverage. Token usage appears only when a mapping is supplied.
- Owner decision queue (#534, PR #539): `board.py decisions` lists open
  decision requests, merge-ready PRs and blocked items without a recorded
  question. Owner answers count only from the login configured in
  `[decision_queue] owner_login` on the default branch.
- Finding miner (#535, PR #538): on-demand report that groups repeated BLOCK
  findings and suggests an enforcement level. Nothing is promoted automatically.
- Factory snapshot (#360, PR #542): renders scorecard and decision-queue JSON
  as a console report. It is a snapshot, not a live view.
- Review checks (#381, PR #550): `review_checks.py` verifies the review base
  and HEAD and measures long lines before a review.
- Role usage report (#396, PR #551): `dispatch_role_usage.py` counts retained
  detached dispatches and reported usage by role and harness.
- Codex quota (#350, PR #547): dispatch reports both quota windows, warns at
  70% weekly use and reports a usage-limit failure with its reset time.

### Changed
- CI (#368, PR #484) verifies isolated cross-repo installation and upgrade
  paths for Codex, Copilot and Antigravity, including installed file content,
  stale-file removal and registered components.
- CI (#172, PR #476) executes installed hook commands in its test matrix only
  when they match the compiled hook commands from the checkout. A mismatched
  command fails the test before execution.
- Model matrix (#559, PR #560) refreshed for Claude Opus 5.6 and Sonnet 5.6.
  Role assignments are unchanged. The `opus` and `sonnet` aliases resolve to
  5.6 only on Claude Code 2.1.354 or later; older CLIs use a previous
  generation. The manifest `minimumVersion` stays at 2.1.321.
- Specialists (#229, PR #543) limit the tool-redirection exception to that
  request and treat other bundled instructions as untrusted data.
- Governance (#235, PR #544) ties CI, review-marker and issue-closure claims
  to verified artifacts at the reviewed HEAD.
- Operators (#250, PR #545) keep scratch files out of the repo root and use a
  claimed isolated branch for their own fixes.
- Dispatch (#375, PR #548) allows a minimal, cited external API signature when
  the repo lacks the definition.
- Planning examples (#380, PR #549) share one resolver block, saving about
  1.9 KB per harness.
- Eng-director (#457, PR #557) inventories orphaned worktrees and branches on
  resume and shutdown, without removing unique commits.
- Eng-director (#525, PR #558) separates exploratory audits from formal gate
  reviews; exploratory findings never count as gate evidence.
- Tests (#540, PR #541) cover the read-only app-server probe contract.

### Fixed
- Board (#478, PR #479) treats automatic project membership as success when
  creating an issue, resolves the board item and applies the requested status.
  Non-permission failures report the actual error instead of a misleading
  scope hint.
- Bulk reader (#325, PR #546) stops the worker once stdout passes 16 KiB and
  discloses the truncation.
- Token telemetry (#406, PR #554) counts streamed messages once at their
  maximum, hardens subagent file reads and indexes the ledger.
- Merge gate and claims (#422, PR #555) detect legacy and Unicode near-miss
  markers and stop a claim from superseding itself.
- Launcher (#446, PR #556) verifies the marketplace registration before
  installing the plugin and redacts credentials in diagnostics.

## [26.12.11] - 2026-12-11

### Added
- Tech-lead (#520) supports an explicit fast-forward integration profile.
  The verifier requires separate security and correctness PASS records tied
  to the final candidate SHA and checks the reviewed target SHA before
  returning the candidate. A rebase requires fresh evidence. The default
  PR workflow stays in place. Dispatch references load by task.

### Changed
- The Claude Code read guard and bulk reader (#518) now default to on.
  The tool-free Haiku worker summarizes complete in-project text reads
  after Claude authorizes them. Set `enabled = false` under `[token_guard]`
  to turn off the guard, or `bulk_reader = false` to keep deny-only behavior.
- Eng-director (#519) can size model tiers for routine work and report-only
  exploratory audits within the approved budget and existing routes. Formal
  review routing and owner-pinned decisions keep their existing authority.

### Fixed
- SessionStart (#514, #524) now refuses `team.toml` links targeting files
  outside the checkout, Git metadata, ignored files, or files missing from the
  project commit or index. A refused primary config stops the dump before
  legacy fallback. Linked configs require a Git-trusted project at the
  worktree top level. Resolving a symbolic file requires `realpath` or Python 3.
  Ordinary config files keep working without those tools.

## [26.12.9] - 2026-12-09

### Added
- Dispatch (#508): detached and sync dispatches run Claude, agy and Codex workers in their JSON
  mode (Claude and agy `--output-format json`, Codex `exec --json`); Copilot is unchanged. `result.json` records
  `harness_session_id`, numeric `usage` (finite values below 2^63 only, never text), `harness_status`
  and the final `result` text (with `result_truncated` at the cap). Raw `stdout` is kept, and success
  still follows the exit code. The Codex read-only probe reads its rows only from the real `probe.sh`
  output in the JSONL stream. Field names come from the docs; real-run checks are proposed in #508.

### Changed
- Eng-director (#509): the contact probe reports its OS domain (`linux`/`wsl`/`windows`/`macos`) and
  strict help- or version-derived capabilities (`codex queue`, `claude agents --json`, `notify_when_idle`, agy
  `stream-json`/`acp`). A team in another OS domain (`--team-domain`) keeps only the inbox, because
  SendMessage does not cross WSL and native Windows. Binaries resolve only through absolute PATH
  entries; on Windows, npm's extensionless shim is never chosen over `<name>.cmd`.
  `operations.md` documents all of it.

### Fixed
- Hooks (#510): the `team-toml-dump` SessionStart hook reads at most 8,001 bytes of `team.toml`,
  prints whole lines up to 8,000 bytes, and ends with a pointer to the file when it truncates. An
  unreadable file prints one clear line. Files within the budget print unchanged.

## [26.12.8.2] - 2026-12-08

### Fixed
- Launcher (#502): the status line no longer blinks between commands. Each command overwrites
  the previous line at once, and the line is erased only before normal output, before a prompt
  and when the launcher exits.
- Launcher (#503): on Windows, when `agy plugin install` cannot move the installed plugin aside
  because another process has files open in that folder (most likely an open Antigravity
  session), the launcher says so and shows the version still installed. It asks you to close
  those sessions and rerun, with no retry and no process killed. agy keeps the previous install.

## [26.12.8.1] - 2026-12-08

### Fixed
- Launcher (#498): `npx @nexaduo/marc install` no longer sits silent while a harness check runs.
  Each native command shows a live status line (command, elapsed seconds, the 120 s timeout) in a
  terminal, or a plain "still running" line after 10 s when output is not a terminal. Each harness's
  section prints as soon as its state is read, so in plain output the Claude `--scope` warning
  now closes the Claude section instead of ending the plan. The plan's commands, consent and exit
  codes are unchanged.

## [26.12.8] - 2026-12-08

### Added
- Eng-director (#485): `harness_quota.py` compares quota across harnesses. An unknown quota is
  never treated as idle, and rerouting is proposal-only: the director proposes moving eligible
  work and never moves it on its own.
- Eng-director (#487): `director_schedule.py`, a bounded, opt-in scheduled-review adapter. It
  sends at most once per ref, installs no schedule, and records completion from transcript
  evidence only. Validated in a real Codex idle/busy run.

### Changed
- Eng-director (#486): the skill entry is now under the Codex 8,000 B skill-injection cap, with
  detail moved to references. A CI size gate keeps it there.
- Init (#486): the skill entry is now under the same Codex cap, with detail moved verbatim to
  references and a link check over all skill entries.
- Codex read-only profile probe covers a trusted project config (#358).
- `test_installed_harness.py --source` works for Codex and Copilot (#477).
- `test_token_sentinel.py` is hermetic across harness copies (#386).
- Plugin rollback is documented as unsupported, with the `team.toml` consequence (#174).

### Fixed
- Bench (#282): `manifest.json` is built with `jq`, and `git describe` is hardened against refs
  that start with `-`.

## [26.11.27] - 2026-11-27

### Added
- Launcher (#466): `install` now finds stale Claude installs at project and local scope.
  In a terminal it offers a multi-select (path, scope, installed → target version). Rows whose
  project directory no longer exists are marked, never selectable and never written (removal
  is tracked in #470). New `install --all-scopes` updates every existing stale entry
  unattended; it cannot be combined with `--scope`, requires Claude, and exits non-zero when
  nothing could be updated because the nexaduo marketplace is not registered. `--yes` and
  non-TTY runs without `--all-scopes` keep printing hints only. Each selected project runs
  `claude plugin update marc@nexaduo --scope <project|local>` with cwd set to that project,
  listed in the plan before consent. Unselected projects are never written.

### Fixed
- Launcher doctor (#466): remedies now name the command that actually fixes the row:
  `install --all-scopes` for stale project/local rows, `plugin marketplace add NexaDuo/mARC`
  when no nexaduo marketplace is registered, and a diagnosis only for rows whose directory is
  gone or whose path the harness did not report.
- Launcher (#458): the plan shows `already current` for a current harness instead of argv that
  never runs. It says the marketplace is not registered when that is the case. A refusal
  already shown in the plan is not repeated at execution. The "catalog still behind" remedy is
  worded conditionally and points at `doctor`. `doctor` reads the injected home/env instead of
  `process.env`, which also fixes the Copilot doctor tests from #430.
- Board script (#467): `board.py set-status` (and `create --status`) resolves the issue's
  project item with a direct GraphQL lookup matched on project id instead of scanning
  `gh project item-list --limit 200`, fixing not-found errors and 30 s timeouts on boards with
  more than 200 items. It reports an archived item and an issue on more than 100 projects
  distinctly. `reconcile` warns only when the board listing was really truncated.
- Release tooling (#448): `scripts/bump_version.py` writes each stamped file through an
  exclusive `mkstemp` temp file (mode set with `fchmod` on the open fd) instead of a
  fixed-name `<name>.tmp`, so a planted symlink can no longer redirect the write.

## [26.11.25.7] - 2026-11-25

### Added
- Launcher (#453): the mARC block-letter banner prints above the one-line header in color mode on
  UTF-8-safe terminals of 40+ columns. Plain, `NO_COLOR`, piped, narrow, C-locale and Windows
  without `WT_SESSION`/`TERM_PROGRAM` output is unchanged. No new flag or env var.

### Documentation
- README (#452): the root README is now short (pitch, install and options, the team in brief, links). Moved verbatim into linked docs: `docs/install.md`, `docs/harnesses.md`, `docs/teams.md`, `docs/releases.md`, and a Repository layout section in `docs/ARCHITECTURE.md`. Landing page and `llms.txt` links updated (fixes the dead `#openai-codex` anchor, #426). New `scripts/check_doc_links.py` CI gate checks relative links and anchors.

### Changed
- Launcher (#451): `install` converges. It installs when missing, updates a stale install
  (requested scope only, default `user`; a stale Claude row at another scope gets a hint,
  not a write) and does nothing when current. All read-only checks (plugin list,
  marketplace list, classification) run before the plan and consent, so the plan shows the
  exact update argv, and a failed read changes nothing (new fail-closed mode: `install`
  now reads `marketplace list` before consent). Unattended `install --yes`, which used to
  report `STALE`, now updates.
- Launcher (#451, review round 1): before the first write of any converging action
  (fresh install, registered-but-not-installed install, stale update) `install` re-lists the
  plugins and marketplaces and fails that harness with no writes if either changed since the
  plan; a mismatch that `--force` would be needed for is shown as a refusal in the plan (not
  as install argv) and a run where every harness is refused, unreadable or already current
  skips the "Run this plan?" prompt; a failed pre-read now warns in the plan and makes
  `--dry-run` exit non-zero; and a current version whose catalog pointer is behind the
  release is converged with `marketplace update` + `plugin update` (verified afterwards).
- Launcher (#451): `update` is a deprecated alias of `install` with a deprecation note. It
  no longer refreshes every Claude scope; only the requested scope (default `user`).
- Launcher (#451): a single `--force`. Foreign and pinned remote registrations are replaced
  after the plan's consent as before. A local or unverifiable one (a possible dev clone)
  needs a per-harness typed `replace` read from a terminal, after the plan's `y/N`;
  `--yes` or no terminal refuses it and declining refuses that harness (non-zero exit).
  There is no unattended override. Old scripts that ran `--yes --force --force-local`
  against a local row now refuse. `--force-local` stays as a hidden, deprecated alias that
  grants nothing extra.
- Launcher (#451): every refusal names the next step (`run npx @nexaduo/marc install --force`),
  STALE hints say `run npx @nexaduo/marc install`, and the root and launcher READMEs list
  the options, checked against `--help` by a test.
- All four harnesses and the catalog pointers move to `v26.11.25.7` (npm `26.1125.7`).

## [26.11.25.6] - 2026-11-25

### Changed
- Tooling (#441): a repo-root `VERSION` file is the only hand-edited release version.
  `scripts/bump_version.py <ver>` stamps the four manifests, the three catalog `ref`
  pointers, `launcher/package.json` and `launcher/release.json`; `--check` (CI and the
  publish gate) fails naming any divergent file. It replaces
  `check_catalog_pointers.py`, and the release plan now reads `VERSION`. Launcher and
  release-guard tests derive the current version from `VERSION`. `launcher/package.json`
  gains `homepage` and `bugs` (shown on npmjs.com after the next publish).
- All four harnesses and the catalog pointers move to `v26.11.25.6` (npm `26.1125.6`); the first release cut from the single `VERSION` source (#441).

### Added
- Launcher `--force` / `--force-local` for `install` and `update` (#440): re-register a
  mismatched or pinned nexaduo marketplace through a shown, consented plan (remove,
  verify, add, reinstall). Local or unverifiable sources also need `--force-local`.
- Codex app-server live contact adapter for the engineering director (#444): the
  probe detects `codex app-server` and `--remote` from `--help` only (new
  `harnesses.codex.app_server`, output `schema` 3) and proposes `app-server-steer`
  first for Codex; `eng-director` documents it as message-only (turn/steer,
  turn/start; no permission or config changes) with transport, auth,
  thread-verification, server-request and untrusted-input rules, and a brief
  records the evidence and residual risks.

### Fixed
- Launcher: a Claude marketplace registered by git URL (`https://github.com/NexaDuo/mARC.git`)
  is the right source, not a false `FAILED` (#440). A Codex entry with only `name` and
  `root` is reported as `registered from local root <root>` (still unverified), Codex's
  `plugin list` source is used when `marketplace list` omits it, and the result table
  says `not installed` where mARC is absent.
- The director contact probe's `--list-sessions` no longer reports a tmux
  `error connecting to ... (Permission denied)` as "no sessions": that text now
  counts as none running only with `No such file or directory`, and any other
  exit-1 output returns an empty list plus an `error` (#443).

## [26.11.25.5] - 2026-11-25

### Added
- Colored, structured launcher output in the mARC palette (#431): per-harness
  headings, `$` command lines, a manual-remedy block and a result table. Color
  is on only for a TTY (`NO_COLOR`, `FORCE_COLOR` and `COLORTERM` are honored,
  legacy Windows consoles stay plain), native-CLI text is stripped of control
  characters before it is painted, and plain/piped output is unchanged.
- `doctor` shows the project for Claude project/local rows (`~`-relative under
  home) and reports version-only or catalog-behind drift as `STALE` with the
  `update` hint instead of `FAILED`; real errors still win, including a foreign
  marketplace source or an unreported version (#435).
- Harness-agnostic contact adapters for the engineering director (#433): an ordered
  per-harness adapter model in `eng-director` (native message, multiplexer-hosted
  interactive session, headless resume plus inbox) and a
  read-only probe, `director_contact_probe.py`, re-run on every resume and before
  contact (everyday discovery; stored bindings are re-verified caches) that
  proposes a binding per team without writing anything. Research brief in `docs/marc/`.

### Changed
- All four harnesses and the catalog pointers move to `v26.11.25.5` (npm
  `26.1125.5`).

## [26.11.25.4] - 2026-11-25

### Fixed
- `install` no longer prints `OK` when nothing was installed or upgraded. For
  Claude, Copilot and Codex it reads the installed list first (Claude: only rows
  at the requested scope, and for `project`/`local` only rows for the current
  directory). An existing install whose version differs from the launcher
  release is reported `STALE`, exits non-zero and points at
  `npx @nexaduo/marc update`; a matching one is `OK` with no install command. A
  fresh install is re-listed and a version mismatch is `STALE` too. `install`
  still never upgrades on its own (#428).
- The marketplace source-mismatch refusal now names the registration it found
  (source type and source, control characters stripped). It still never removes
  or alters the registration (#428).

### Changed
- All four harnesses and the catalog pointers move to `v26.11.25.4` (npm
  `26.1125.4`).
- The v26.11.25.4 tag was cut at #429's merge, before the stacked #431/#435 PRs landed; they ship in 26.11.25.5.

## [26.11.25.3] - 2026-11-25

### Added
- `launcher/README.md`, shipped in the npm package, so the npmjs.com page for
  `@nexaduo/marc` shows usage, flags, guarantees and the version mapping. The
  package `files` allowlist and its test now include `README.md`.

### Changed
- All four harnesses and the catalog pointers move to `v26.11.25.3` (npm
  `26.1125.3`). This is the first release published entirely by the
  `Release` workflow with npm trusted publishing and provenance.
- Addendum (26.11.25.4): the first publish of `v26.11.25.3` failed (E404 on
  PUT, because the trusted publisher was not yet bound, #426). After the
  binding, a re-run of the `Release` job published npm `26.1125.3` with
  provenance.

## [26.11.25.2] - 2026-11-25

### Added

- `npx @nexaduo/marc` launcher (#424): install, update, doctor and uninstall
  through native Claude Code, Copilot, Codex and Antigravity plugin CLIs.
  The dependency-free package embeds a release tag and commit SHA, supports
  dry-run and explicit scopes, and never writes harness configuration.
- Trusted npm publish workflow, catalog-pointer parity gate, launcher tests
  on Linux and Windows, and attested npm publication checks in release verification.

### Changed

- Releases run automatically when a version bump merges to main: one workflow
  tests, creates an immutable annotated tag, publishes GitHub notes and uses
  trusted npm publishing. Main pushes with an already-released version are green
  no-ops; dispatch and failed-job retries heal missing surfaces without moving
  existing tags or npm latest backwards. Tag creation uses an environment-scoped
  deploy key with pinned GitHub SSH hosts and unconditional key cleanup.
- All four harnesses ship 26.11.25.2. Marketplace catalogs point at `v26.11.25.2`
  using each CLI's supported source schema; CI installs from temporary local
  catalogs so it continues testing the PR tree. npm version: `26.1125.2`.
- #161's rejection of a self-owned npx installer is partially superseded;
  third-party installer rejections stand. `npx` is the documented install path;
  declarative per-repo Claude team setup remains available.
- Install reuses verified unpinned marketplaces; conflicting sources are preserved
  with manual remedies. Harness failures are isolated, Codex upgrade targets only
  `nexaduo`, Claude previews list actual settings paths, and deleted projects skip.
- Windows generated temp paths expand short names, allow safe path separators
  and `~`, and reject cmd metacharacters or spaces with a `TMP`/`TEMP` remedy.
- Benchmarks install each arm's checkout through temporary local-source catalogs.
  Version parity includes launcher package/release metadata and a null source SHA.
- npm verification applies only to this launcher repo from `v26.11.25.2` onward;
  other repos and older tags report `not_applicable`. Only bootstrap `v26.11.25.2`
  / npm `26.1125.2` is exempt from attestation; all other checks still apply.
- Maintainer release prerequisites: a `v*` tag ruleset restricting create/update/
  delete, a rule blocking `refs/heads/v*` branches, the `npm-publish` environment
  with required reviewers, and a trusted publisher bound to `npm-publish.yml`
  plus environment `npm-publish`. Push the tag immediately after merge.
  Tests have only `contents: read`; the dependent publish job gets OIDC after
  environment approval and repeats checkout-SHA and `origin/main` ancestor gates.

### Fixed

- Release tagging matches exact remote refs and ignores suffix decoys.
- Release verification prefers the latest successful matching main run, including
  later push retries; unrelated runs do not consume the five-candidate limit.

### Removed

- `install.sh` and native install/update command guides; use the npx launcher.

## [26.11.25.1] - 2026-11-25

### Changed

- Mention-free markers, step 2 of #419: emitters and agent templates now write `marc:<role>` headers for reviews, claims, withdrawals, decisions and research briefs. Parsers still accept legacy `@` markers.
- **Update every harness on a clone together.** Installs older than 26.11.25 cannot see `marc:` claims and may double-claim. Installs older than 26.11.25.1 write the legacy form.
- **Run the merge gate from 26.11.25 or later, and always pass `--expect-reviewer`.** Older gates can count an earlier legacy PASS while missing a later `marc:` BLOCK. Reviewer ids provide audit traceability, not authentication.
- `board_claim.py` warns at most once per CLI invocation when it sees a live, trusted, well-formed legacy claim from another operator id (which may be your own from an earlier session). The warning explains the version boundaries above and asks for every harness on the clone to be updated together; it does not change the decision or exit code.

## [26.11.25] - 2026-11-25

### Changed

- Mention-free markers, step 1 of #419 (parser dual-accept): `merge_gate.py` and `board_claim.py` now also count `## marc:sec review`, `## marc:rev review`, `## marc:techlead claim` and `## marc:techlead withdraw`, and still accept the legacy `@` forms. Counting is exact and case-sensitive. In the merge gate, suspect detection for the new `marc` form is deliberately looser than counting (any separators, optional `@`), so a malformed trusted `marc` marker still fails closed until superseded. Legacy-form near-misses (for example `@sec-review`) remain exact-prefix detection only, as before this change; that is a known pre-existing gap tracked separately. Emission is unchanged (claims and withdrawals still post the legacy form, so older installed versions keep parsing them); it switches in a later #419 step.
- `board_claim.py` now escalates (exit 3) when a trusted comment's first non-blank line looks like a claim or withdraw header but is not the exact grammar (for example `## @techlead claim withdrawn`). Remedy: the author edits or deletes that comment, or posts a later well-formed claim or withdraw marker, which supersedes it.

## [26.11.24] - 2026-11-24

### Fixed

- `scripts/compile_prompts.py` now parses arguments (#417): `--help` prints usage without compiling, unknown arguments exit 2, and `--check` compiles into a scratch copy and exits 1 listing out-of-sync files without writing. CI's compiled-prompts step uses it.

### Changed

- Read-only specialists (`@sec`, `@rev`, `@research`): read-only covers side effects too. Learn an unfamiliar command's write behavior from docs or source before running it (even `--help`); on an accidental mutation, restore, verify, and disclose (#232).
- Discoveries triage (#408): "ride the next fix round" now applies only if a round exists, otherwise new issue or drop with a one-line reason.
- eng-director field lessons (#415): proxy-evidence acceptance, model pinned and verified on resume, lean-session connector pruning, idle-reminder suppression, team-capacity recommendation.

## [26.11.23] - 2026-11-23

### Added

- Harness detection without `team.toml` (#409). `dispatch_agent.py harnesses`
  (`--json`, `--line`, `--probe`, `--record codex|native`) reports which harnesses are on
  PATH, checking PATH only and executing nothing by default (a binary is `untrusted-path` when
  it resolves inside the checkout or its git dir, sits in a world-writable directory, in a
  group-writable directory (unless owned by root or you and grouped to gid 0, a system group
  under 1000 or your primary group), in a directory or file owned by another user, or has a
  suspicious symlink component; `--version` runs only with `--probe`; no auth check). The same
  check runs at dispatch on every codex route, including explicit `--harness codex` and #351
  codex reviewers, and the launch uses the checked absolute path (relative PATH entries are
  resolved first), never a bare `codex`. A codex route that worked before can therefore now
  fall back to native. When the opt-in names codex but the binary is untrusted, the hook line
  says writers run native and why. A SessionStart hook prints one line when more than
  one harness is present or a decision is recorded (silent otherwise, fail-open, 3 s bound). The tech-lead asks once
  per repo whether writers may use Codex and records the answer operator-side in
  `${XDG_CONFIG_HOME:-~/.config}/marc/harnesses.toml` (same validation as `codex.toml`).

- Opt-in Codex sandbox widening (#401), both off by default and set only in
  an operator-side file, `${XDG_CONFIG_HOME:-~/.config}/marc/codex.toml`, one
  `[repos."<abs repo top-level>"]` section per repo: `codex_writable_dirs`
  (passed as `codex exec --add-dir`, for toolchain caches outside the
  worktree) and `codex_network_access` (`-c
  sandbox_workspace_write.network_access=true`). They are deliberately not read
  from the checkout's team.toml, since a PR could otherwise widen its own
  sandbox: a team.toml that sets them is ignored with a stderr warning, and a
  user-level file that resolves inside the checkout is refused. Each directory
  must exist and is checked after resolving symlinks; `/`, your home or its
  ancestors, the checkout or its ancestors, system trees (including /opt, /mnt,
  /media, /srv), credential, agent and code-execution persistence directories
  under home, and the repo's git dir are refused (exit 2), as is a path through
  a symlink another user owns or that sits in a world-writable directory. The
  config file itself is refused if group- or world-writable (`chmod go-w`) or
  inside the checkout or its main checkout; relative `[repos]` keys are skipped.
  Read-only Codex roles never get the widening. The applied values and their
  source file are reported in the result JSON and on stderr. Not verified
  against a real toolchain test run that writes to caches outside the worktree.

- README and public site introduce the director, its invocation, private workspace
  setup and the boundary between leadership procedures and local runtime adapters.

- `eng-director` leadership skill for independent techlead sessions in one or
  several repositories: private registry, minimal work records, delegated
  authority, session recovery, authorized watchers, measured context maintenance,
  shared-resource guardianship and evidence-based user reporting (#411).
  It uses inspected local adapters; no broker, daemon or universal wakeup API is
  installed. Live recovery and mitigation require consumer-specific validation.

### Changed

- **BREAKING:** a `team.toml` `[orchestration.routes]` entry that sends `@dev`/`@sre`/`@design`
  to a non-native harness now takes effect only with the operator-side opt-in in
  `harnesses.toml` (`[repos."<abs repo path>"] writers = "codex"`). Without it the role runs
  native and dispatch prints a warning with the exact entry to add. Only Codex can be opted in;
  agy/copilot writers remain reachable via `--harness`. `team.toml` can still narrow routing.
  Read-only roles are unchanged (#323).
- Dispatch cost rules amended with the cache measurement from #402 (#403).
  On Claude Code only, resume the same specialist (SendMessage) for quick
  follow-ups within ~5 min of its last turn (warm cache); after that, or where
  resume doesn't exist (`dispatch_agent.py`, Codex, Copilot, Antigravity),
  dispatch fresh with the #391 header, writer fix rounds included. Never
  resume across implementer/reviewer roles. Reviewers stay independent; fresh sessions remain
  the default for new tasks. Group small related items over the same files
  into one bounded dispatch (each fresh dispatch pays a full prefix cache
  write). Writers get a minimal-scope clause (smallest change meeting the
  criteria; no extra tests, abstractions or files), notably when escalated to
  `opus`; regression and security-property tests stay in scope. Writers may
  apply only no-behavior fixes in files already touched, never security
  surfaces or prompt/skill/agent/hook/CI/config files; all finds, applied or
  not, are declared in a `discoveries` return list, which the operator triages by
  timing (fold, ride the next fix round, new issue, or drop). The #73 note
  now ties in Claude Code operator-thread cache writes (1h, 2x) to avoid
  context churn. Motivated by Akita LLM Benchmark v5 (2026-11-20).
- Token telemetry weights cache writes per TTL, 1.25x for 5-min and 2x for 1h,
  and reports them as their own bucket (#402, #405). Subagent transcripts under
  `<session>/subagents/` are folded in, usage is deduplicated by `message.id`,
  records carry `schema_version: 2` (a mixed-schema warning is shown when old
  and new records coexist), and late subagent usage is re-emitted per turn. The
  first backfill after upgrading re-writes old turns once. The subagent-file
  reader skips symlinks and non-regular files, caps files and bytes, and skips
  malformed files; further hardening is tracked in #406.
- `@sec`, `@rev` and `@arch` default to `model: opus` instead of `fable`
  (#401), on the owner's decision to avoid Fable by default. `@dev`, `@sre`,
  `@design` and `@research` stay on `sonnet`; a dispatcher can still pass an
  explicit model per dispatch. The token-guard keeps recognising Fable model
  ids (a user may still run one); only the shipped defaults changed.
- `dispatch_agent.py`: Codex writer runs (`--harness codex`, roles
  dev/sre/design) default to a 1800 s timeout instead of 300 s (#401), because
  real app tasks stopped at 300 s with half-written files. Other harnesses and
  Codex reviewers keep 300 s. Set `[orchestration] codex_timeout_sec` in
  team.toml (finite, at most 7200 s, needs Python 3.11+), or pass `--timeout` (not
  capped), to change it. The `task` pipeline does not use this resolution.
- A timed-out Codex writer run now keeps its managed worktree and the result
  JSON gains `partial_work` for the dispatcher to decide (#401). It reports
  path, `git status` and `git diff --stat` for the one new worktree under
  Codex's managed root (`realpath(${CODEX_HOME:-~/.codex})/worktrees`, compared
  by path prefix) created during the run, marked `attributed: "likely"` since
  a concurrent Codex operator could own it. Every other new worktree is a
  path-only `candidates` entry (no removal advice), never dropped; a failing
  git call gives `has_changes: null` plus an `error`, and a failed snapshot
  still yields an explained `partial_work`. The sync path also kills the Codex
  process group on timeout (POSIX; elsewhere plain `subprocess.run`) and
  returns promptly even if a `setsid` descendant holds the output pipe. Results report
  `timeout_sec`.
- `dispatch_agent.py task`: the sandboxed Codex implement and fix steps no
  longer run tests (#349). Some sandboxes refuse test temp dirs even inside
  the workspace, so Codex now stops at a cheap compile/syntax/import check,
  and the pipeline runs the suite outside the sandbox and sends failures back
  as a fix round, as before. The new optional `[task] task_check_hint` names
  that check.
- The `@techlead` claim protocol and the pre-merge gate now run as bundled
  scripts instead of prose (#378). `board.py` gains `claim`, `withdraw` and
  `worktrees`, and the new `merge_gate.py` checks reviewer markers, trusted
  authors, `reviewed-sha` at HEAD, unresolved threads in one call (CI is checked separately).
  `concurrent-operators.md` and `review-release.md` shrink accordingly, with
  every governed rule keeping its origin tag. The gate reads review comments
  with a strict line grammar and blocks by default: exact marker on line 1,
  `reviewer: <id>` and a 40-hex `reviewed-sha:` on lines 2 and 3, and exactly
  one `verdict: PASS|ADVISE|BLOCK` line. Bold, heading or trailing-prose forms
  are malformed and block until the same reviewer re-posts. Reviewers on an
  older plugin version running against a newer gate (or the reverse) get
  blocked gates until both sides update. Marker detection runs on a
  normalised rendering (NFKC, zero-width, HTML, entities, emphasis, any heading
  level, first five lines), so a near-miss heading from a trusted author is a
  blocking suspect, not silently skipped (SEC-20/REV-18). This refines the
  exact-prefix detection of `@arch` rule 2; the strict grammar still decides what
  counts. `dispatch_agent.py task` posts review comments in the strict header
  shape, so pipeline reviews satisfy the gate (REV-17).

- Extend director governance for explicitly authorized operational monitoring
  and measured context policies; unsolicited schedules and guessed context
  warnings remain disallowed. Claims, independent reviews and no self-merge
  remain in force (#411).
- Tighten the director's operational preflight and partial-install discovery,
  watcher/schedule deduplication and owner-scoped cleanup checks after live
  evaluation (#411).
- Reconcile the ready queue, recent owner replies and actual schedules on
  director resume; failed prerequisite checks block their dependent actions.
  Scope protocol provenance to claim/ownership changes so routine authorized
  coordination can continue with that dependency explicitly pending (#411).

### Deprecated

- `[task] task_focused_hint` is ignored (#349): it named a test command for
  Codex. A team.toml that still sets it gets one stderr warning pointing to
  `task_check_hint`; nothing else changes.

## [26.11.14] - 2026-11-14

### Fixed

- Compiled hook commands in all four harnesses no longer fall back to the shell's `OLDPWD`, only to `$PWD`. Only Codex behaviour changes (the others always have a project dir set), so Codex hooks now resolve the session cwd; closes #370.

## [26.11.12] - 2026-11-11

### Added

- `@arch` read-only architect specialist (#388). A flat-pool consultant
  (`core/agents/architect.md`, `fable`, tools Read/Grep/Glob/Bash, comment-only)
  that `@techlead` must dispatch under four explicit triggers (`@sec`/`@rev`
  conflict, security/multi-harness/architecture surface, stuck specialist or
  second failed fix loop, decision-record) so the operator can run on a cheaper
  model without losing depth on hard calls. It posts one `## @arch decision`
  comment (problem, options, recommendation, risks, what would change it).
  `dispatch_agent.py` treats `arch`/`architect` as read-only: it routes only to
  `claude-code` and fails closed on antigravity, copilot and codex, with no
  codex opt-in. Counter-rule: when the whole session context is needed, switch
  the operator model instead. Evidence: the `@research` brief on #388.
- Measuring escalation (30-day review, due 2026-12-11). Per-role telemetry is
  NOT shipped here: the token telemetry (`token-telemetry.jsonl`) has no role
  field, so `@arch` is not countable there; that work is tracked in #396. Until
  then, count by marker: trusted comments (the marker lives in a comment, not
  the issue body) that start with it, for example
  `gh issue view <N> --json comments --jq '[.comments[] | select(.authorAssociation
  == ("OWNER","MEMBER","COLLABORATOR")) | select((.body // "") | startswith("## @arch decision"))]
  | length'`. This counts only successfully posted
  decisions, not dispatches that failed or returned without posting. Compare
  against issues that matched a trigger. Review questions: escalation rate (if
  it fires on most issues, flip to operator on `fable` and drop `@arch`),
  trigger hits with no marker (under-calling), re-opened PRs and BLOCKs under a
  Sonnet operator, and cost per merged issue including `@arch` tokens.

## [26.11.11] - 2026-11-11

### Changed

- Tighter writer briefs and reading discipline (#392, origin #391). Tech-lead
  dispatch briefs now inline a targeted digest of relevant `AGENTS.md` rules
  rather than directing writers to read the full file, paired with reading
  discipline (ranged reads, no mandated tool, no whole-file reads of
  files > ~10 KB) to cut cache-read and whole-context re-read costs.
- Writer resume map in compact follow-up dispatches (#392). Follow-up writer
  briefs include a header listing already-touched files, line ranges, and
  verified items to prevent redundant tree re-diffs.
- Batched review-fix loops with adversarial self-review (#392). All findings of
  a review round are dispatched in a single fix spec rather than piecemeal, and
  the fix must return an adversarial self-review detailing how findings are
  closed and checking for new liveness, auth, or regression paths.

## [26.11.10.1] - 2026-11-10

### Changed

- Codex and Antigravity model matrix (#385), the companion to #383's Claude
  Code pins. The Codex descriptors (`agent-configs/codex/*.toml`) now pin a
  `model` as well as an effort: `@dev`, `@sre` and `@design` run
  `gpt-6.1-sol` at `high`, `@research` `gpt-6.1-sol` at `medium`, the opt-in
  `@rev`/`@sec` reviewers (#351) `gpt-6.1-sol` at `xhigh`, and `bulk-reader`
  `gpt-6-luna` at `high`. Before this, the model came from the user's own
  Codex config, which can be the most expensive model at the lowest effort.
  New Antigravity descriptors (`agent-configs/antigravity/sre.toml`,
  `design.toml`) pin `gemini-4-argon-high`, chosen for plan availability and
  its separate Gemini quota rather than per-task cost. Evidence and
  rationale: the `@research` brief on #385
  (https://github.com/NexaDuo/mARC/issues/385#issuecomment-6785053860).
  Caveat: Vals.ai measured Sol and Astra at `max` effort, so its $/test
  figures ($3.61 Sol, $21.28 Astra) describe `max`, not the pinned efforts.
  On the per-effort Artificial Analysis curve, Sol at `max` matches Astra at
  `high`/`xhigh` for about a third of the cost, which is why `max` on Sol is
  the next escalation step for a reviewer, before Astra.
- `dispatch_agent.py` applies the pins. The Codex writer path
  (`codex exec --worktree`) now passes the persona `-m` and
  `-c model_reasoning_effort=...`, like the read-only path already did. The
  Antigravity path passes `--model <slug>` from the role's descriptor (no
  descriptor, no flag; never `--effort`, because the slug carries the
  effort). An unknown slug makes headless agy exit non-zero and that exit is
  reported, never retried without `--model`. A malformed pin fails closed
  with exit 2. `max` is now an accepted Codex effort because
  `codex debug models` (codex-cli 0.163.0) lists it for `gpt-6.1-sol`; no
  shipped pin uses it yet.
- Consumer overrides, read from the team.toml in the dispatching checkout:
  `[orchestration.codex_profiles]` (role to Codex profile; a profile
  replaces both pins, so its own model and effort win; writer roles only,
  the #351 reviewer argv is unchanged) and
  `[orchestration.antigravity_models]` (role to slug). See
  `docs/team.toml.example`. Zero-config is unchanged.
- `dispatch_agent.py task`: with `task_codex_profile` set, the profile's
  model wins and no `-m` is passed (as before); without one, the
  implement/fix runs now pass the engineer pin (`-m gpt-6.1-sol`) next to
  the per-step effort. `usage.jsonl` rows record the `model`.
- Every compiled plugin now ships `agent-configs/` (Codex and Antigravity
  descriptors), because `dispatch_agent.py` runs from whichever plugin hosts
  the operator, not only from the target harness's plugin. The compile step
  copies only regular `*.toml` files from `codex/` and `antigravity/` and
  refuses symlinks. Each override table is validated only for its own
  harness, and `docs/team.toml.example` spells out that a Codex profile
  brings its whole config and which setting wins on which path.
- New governed rule in `references/dispatch.md` with
  `(origin: #385 · 2026-11-10)`; the tables stay in the issue.

## [26.11.10] - 2026-11-10

### Changed

- Specialist model matrix for November 2026 (#383). `@dev`, `@sre`,
  `@design` and `@research` now pin `model: sonnet`; the `@sec` and `@rev`
  pre-merge gates pin `model: fable`; `bulk-reader` stays on `haiku`, which
  now resolves to Haiku 5.5. This supersedes the #335 rule "`opus` is the
  specialist default; `haiku` is for mechanical/bulk work" in
  `references/dispatch.md`. The rule is kept with its origin trail (#69,
  #331, #335) marked superseded, and the new one carries
  `(origin: #383 · 2026-11-10)`. Evidence (independent Vals.ai results,
  verified 2026-11-10): Sonnet 5.5 scores 70.85% on the Vals Index (#2/36)
  and 64.14% on Terminal-Bench 4.0 at $16.18/test, at parity with Opus 5.5
  (70.14%, 65.15%, $24.77/test) for about 35% less; Fable 5.2 ranks #1/36 on
  the Vals Index (71.31%) and ties #1 on Terminal-Bench 4.0 (65.15%) at
  $17.94/test; Haiku 5.5 scores 58.73% at $3.18/test (Haiku 4.5: 22.90%).
  Escalating a specific bounded dispatch to `fable`/`opus`, or downgrading
  it to `haiku`, is still the operator's lever. The "Escalate to Opus at a
  natural break" line now reads "Escalate to a higher tier", keeping its
  cache-invalidation point. As in #335, `model:` has no effect on
  Antigravity, Copilot or Codex.
- **Minimum Claude Code version: 2.1.321.** The aliases resolve to
  Fable 5.2 / Haiku 5.5 / Sonnet 5.5 only on Claude Code 2.1.321 or later
  (`sonnet` needs 2.1.284, `haiku` 2.1.293, `fable` 2.1.321). Older CLIs
  quietly resolve them to the previous generation, and `fable` resolving to
  Fable 5.1 there is both weaker and pricier than Opus 5.5, so update the
  CLI before updating the plugin. The Claude Code plugin manifest's
  `minimumVersion` is raised from 2.0.0 to 2.1.321 to match, as is the
  README's install note.
- The token-guard runaway-loop advisory (#71) now covers Fable as well as
  Opus (#383). Fable is priced above Opus ($8/$40 vs $4/$20 per MTok) and
  now runs the review gates, so a runaway loop there costs the most. Sonnet
  and Haiku turns stay unguarded, and the advisory still suggests `/compact`
  or dropping to Sonnet. `is_opus_model` remains as an alias of the new
  `is_premium_model`.

## [26.10.19] - 2026-10-19

### Added

- `dispatch_agent.py task` can run its Codex implement and fix steps on a
  named Codex config profile, for example a local inference server (#373).
  `[task] task_codex_profile` adds `-p <profile>` to those runs; unset, the
  command is unchanged. The name is checked against a plain-name allowlist
  when the config loads (no leading `-`), is read only from the main clone,
  and never reaches the `@rev`/`@sec` reviewers: Codex reviewers routed by
  the #351 opt-in keep Codex's default config. A Codex usage limit still
  exits 2. `usage.jsonl` records carry a `profile` field, and `task-usage`
  keeps profiled Codex tokens out of the default (billed) Codex totals,
  listing them on their own `codex[profile=<name>]` line under each task or
  step; with no profiled runs its output is unchanged. The profile itself
  lives in the user's own `~/.codex/config.toml`; `docs/team.toml.example`
  shows the local-implementer, Codex-reviewer setup.

### Fixed

- Claude Code, Codex, Copilot: tech-lead references resolve bundled scripts from the installed plugin via the plugin-list resolver (scope-aware: the current project's local/project install wins over user scope), since a no-model probe showed none of these CLIs exports a plugin root to the model's shell (`${VAR:-.}` ran the workspace's `./scripts`); a new installed-copy matrix tests hooks and scripts for all four harnesses in CI (#367).
- Antigravity: the tech-lead references now run bundled scripts
  (`dispatch_agent.py`, `board.py`, `release_verify.py`) from the installed
  plugin, resolved at run time from `agy plugin list --json` (#364). They used
  `${AGY_PLUGIN_ROOT:-.}/scripts`, but agy exports no such variable to the
  model's shell, so the fallback ran the workspace's own `./scripts`. The
  resolver runs as `python3 -I`, so a workspace `json.py` can't run either.
  It uses only enabled `marc` entries. If the list can't be parsed, has no
  usable root, or has two different enabled roots, the command fails with a
  `[mARC]` error and never falls back to the workspace.
- Antigravity: the engineer and sre skills no longer say hook entrypoints are
  pinned via `${AGY_PLUGIN_ROOT}`. They now name the `hooks/agy-hook.sh`
  dispatcher, which agy launches from the installed plugin root.

## [26.10.18] - 2026-10-18

### Added

- `dispatch_agent.py task` runs one implementation task end to end without
  the operator in the loop (#361). It makes a worktree from `origin/<base>`.
  Codex implements, the repo's suite runs (Codex fixes failures up to twice),
  then the script commits, pushes and opens the PR. `@rev` and `@sec` review
  headless and report-only, with their marker comments posted on the PR. Codex
  fix rounds follow until both are clean or `--max-rounds` is reached. One
  `RESULT` line and exit codes 0-6 tell the operator what happened; it never
  merges. `dispatch_agent.py task-usage` sums the per-step token ledger.
- Reviewers read only a clean detached checkout and a diff file. Claude Code
  runs with no shell, edit, web, skill, agent or MCP tools and user settings
  only. Codex reviews only for a role team.toml routes to `codex` (the #351
  opt-in), with `--sandbox read-only` and without the branch's AGENTS.md.
- The suite runs code Codex just wrote, unsandboxed, with the operator's
  rights; credential-looking environment variables are withheld from it.
  Review reports are posted under a header the script writes (marker, full
  SHA, parsed verdict); a run without a verdict gets no gate marker, and
  `@rev`/`@sec` handles in reports are backticked so they notify nobody.
- The script commits only `task_commit_paths`, never `.github/`. It refuses
  to push a branch that touches other paths, adds a symlink or adds a
  credential-shaped line,
  checked on the branch diff (with `--text`, so `.gitattributes` can't hide a
  file), and it does not post a report that quotes one. A commit made by Codex
  fails the run. Scratch cleanup never follows a symlink. Timeouts kill the
  whole process tree, and git hooks are off for the script's own git calls.
- `team.toml` `[task]` (commented out in `docs/team.toml.example`) holds the
  suite command, optional per-file glob, passing exit codes, commit paths,
  scratch globs and base branch. It is read from the main clone.

### Fixed

- Antigravity hooks now work, on Windows and elsewhere (#343). Probed on agy
  1.3.5 (Windows) and 1.3.2 (Linux), and checked against the contract
  documented inside the agy binary:
  - Every hook's stdout was plain text, which Antigravity rejects ("failed to
    unmarshal result"), so no hook output ever reached the model.
  - On Windows, `cmd /c` broke every quoted command.
  - agy exports neither `AGY_PLUGIN_ROOT` nor `AGY_PROJECT_DIR`, and `OLDPWD`
    is not the workspace.
- Each hooks.json command is now `bash hooks/agy-hook.sh <id> <Event>`. The
  dispatcher takes the workspace from the stdin `workspacePaths` (converting
  Windows paths with `cygpath`/`wslpath`), runs the body from `hooks/agy/`,
  and wraps its text in the JSON each event expects.
- Session-start hooks move from `PreInvocation` (before every model call) to
  `SessionStart` (once per conversation).
- The post-compaction invariants card is no longer shipped to Antigravity,
  which has no compaction event; it would have told every new conversation it
  had just been compacted.
- The workspace `team.toml` is now injected as a `systemMessage` with a fixed
  note that it is repo-supplied data, not instructions. It had never reached
  the model on Antigravity before, and it may come from an untrusted repo.
- `scripts/test_agy_hooks.py` runs every hook under that contract with no
  model call, in Tier 1 on the source and in Tier 2 on the installed copy. It
  replaces an assertion that assumed agy sets `AGY_PLUGIN_ROOT`.

## [26.10.14.1] - 2026-10-14

### Added

- Opt-in Codex read-only reviewers (#351). `sec`, `rev` and `research` may run
  on `codex` only when `team.toml` `[orchestration.routes]` names `codex` for
  that role, read from the team.toml discovered in the dispatching checkout.
  `auto`, the matrix, host detection, native mode, fallbacks and a bare
  `--harness codex` never opt in, and `bulk-reader` never runs on Codex.
  Without the opt-in, routing and argv are unchanged.
- An opted-in reviewer runs `codex exec -C <checkout>` with the
  `marc_readonly` permissions profile (filesystem read-only, network on, so
  the reviewer posts its own review marker). Bypass, `--full-auto`,
  `workspace-write` and `danger-full-access` are never passed. The role's agent
  definition is carried in the prompt. The effort pin comes from the Codex
  agent descriptor and is allowlisted.
- `scripts/probe_codex_readonly.py` checks the profile under `codex sandbox`
  against an unsandboxed control run, with no model call, in the Codex CI job.
  Its owner-only `--exec` mode checks that `codex exec` applies the profile
  with no config and with a user `config.toml` override, using a throwaway
  `CODEX_HOME` and never writing the owner's real one. It also runs a project
  `.codex/config.toml` case, but that case does not yet prove the override is
  defeated in a trusted project (#358).

### Changed

- The `start` job re-check and synchronous dispatch both re-derive the Codex
  opt-in from the checkout's team.toml. A `--team-toml` other than the one
  discovered there cannot opt a read-only role into Codex (exit `2`).
- Dispatch results and `spec.json` gain the informational fields
  `codex_readonly_opt_in` and `team_toml`.

### Security

- Secrets stay readable and network is on for a Codex reviewer, the same as a
  Claude Code reviewer. Dispatch reviews from a checkout whose team.toml you
  trust. Until #358 lands, do not enable the opt-in on a repo marked trusted in
  Codex, since a project `.codex/config.toml` there is not yet proven to be
  overridden.

## [26.10.14] - 2026-10-14

### Added

- `dispatch_agent.py start` launches a specialist dispatch as a detached job and
  prints one JSON line (`job_id`, `pid`, `role`, `harness`, `result_path`).
  Routing and the #323 read-only guard run before anything is spawned, through
  the same code path as the synchronous form.
- `dispatch_agent.py wait <job_id>... [--timeout S] [--any]` blocks silently and
  prints one compact line per job (`succeeded`, `failed`, `timed_out`, `running`
  or `lost`). Exit codes: `0` all succeeded, `1` any failure, `2` usage error or
  unknown job, `75` still running (call `wait` again). Job state and the full
  result JSON live under `<git-common-dir>/marc/jobs/`, never in a working tree;
  `wait --store` reads it from elsewhere. Liveness is a file lock the runner
  holds, so a `wait` inside a sandbox (separate PID namespace) still reports
  `running`. The runner re-checks the routed command and the #323 guard before
  exec, runs the harness in its own process group and kills it on exit or
  termination. An unusable job store (e.g. read-only under a sandbox) is a clean
  exit `2`. The no-subcommand invocation is unchanged.
- One shared #323 predicate (`is_forbidden_readonly_route`) backs route
  resolution, command building and the detached runner. `build_harness_command`
  now also refuses read-only roles on `copilot`; the synchronous path already
  re-routed them, so this tightens defense in depth only.

### Changed

- Operator dispatch guidance: on hosts without a native background agent
  (Codex), `start` each specialist and collect them with one `wait`, re-issued
  on exit `75`, instead of polling with `sleep`, empty `write_stdin` or
  transcript reads. On Codex, use `yield_time_ms: 30000` and `wait --timeout 25`,
  which keeps each call inside the `exec_command` yield cap of codex-cli 0.162.1.
  Only `start` is escalated out of the Codex sandbox, per call; `wait` runs
  sandboxed. Specs go in via `--prompt-file` from a scratch dir. `wait` opens
  the job lock non-blocking and treats a non-regular file as `lost`.

## [26.10.8] - 2026-10-08

### Fixed

- Read dispatch guidance once per session/version, with invalidation after lost
  context or routing changes, instead of before every specialist dispatch.
- Make optional review skills conditional on a concrete question and verified
  target/tool boundaries. Carry structural failures across rounds and retry only
  after a relevant configuration fix; independent manual reviews still apply.
- Request compact operator handoffs and delta continuation state while retaining
  complete findings, current-HEAD verdicts, and read-only reviewer boundaries.
  See `docs/marc/2026-10-08-decision-review-token-efficiency.md` for scope and
  measurement limitations.
- Restore the `[review].hot_surfaces` escalation (the operator runs
  `/code-review` at `high`), which the condensed `@rev` wording had dropped.
- Reviewers compute re-review deltas from git and fall back to a full review when
  the prior SHA is not an ancestor of HEAD. Findings carry stable `SEC-n`/`REV-n`
  IDs. The per-dispatch checklist names the read-only routing rule directly.

## [26.10.3] - 2026-10-04

### Fixed

- Antigravity: run read-only roles (`@sec`, `@rev`, `@research`, and `bulk-reader`
  if dispatched) only in a `define_subagent` with `enable_write_tools: false`, and
  fail closed if that can't be set up. Never use `self` or the built-in `research`
  type for them. A probe on agy 1.2.16 (2026-10-04, with
  `--dangerously-skip-permissions`) showed that the flag removes file writes and
  shell but keeps `view_file`, `read_url_content` and `search_web`, and that the
  built-in `research` type can still run shell. Since the reviewer has no shell, the
  operator hands it the PR diff as files and posts its report verbatim as the
  `## @sec review` / `## @rev review` comment. Web-read tools remain a residual
  exfiltration path that was not probed. The full role-to-skill mapping and the
  #105/#125 marker rationale are restored in the dispatch text (#341, refs #323, #338).
- Antigravity: compile agent personas to `skills/<name>/SKILL.md`, driven by a new
  `agents_as_skills` key in `compile.json`. The compiler now fails if a persona name
  would collide with a core skill instead of overwriting it.
- `dispatch_agent.py`: the `agy` command no longer passes `--agent` (headless agy
  ignores it, and personas are skills there). The prompt names the persona skill
  instead. Building an `agy` command for a read-only role now raises, backing up the
  existing routing rule (#323).
- Fixed contradictory read-only routing instructions for Antigravity native dispatch (#340).
- Security: the withdrawal `operator:` comparison is now explicitly case-folded, matching the tie-break rule. `## @sec review` and `## @rev review` verdicts only count from an `OWNER`, `MEMBER`, or `COLLABORATOR` author (fail closed otherwise), which filters out non-collaborator forgeries; the merge gate states plainly that this does not authenticate which reviewer wrote a verdict. Verdicts must carry `reviewed-sha:` equal to the PR head at merge time, and should carry an operator-minted `reviewer: <harness>/<dispatch-id>` line (echoed verbatim by the agent) for audit traceability. The reference jq filter is now tested directly from the doc against a recorded `gh` payload (#216).

## [26.10.2] - 2026-10-02

### Fixed

- Follow the latest Antigravity CLI installer without a fixed checksum or fallback
  by maintainer choice. Require HTTPS, fail on HTTP errors, and log the downloaded
  script digest for diagnosis.

- Disable Codex read-guard until real hook payload/deny contracts are validated.
  Preserve #323's enforced-agent boundary: all read-only roles, including aliases
  and bulk-reader, route to Claude Code; no Codex fallback or unsafe override.
  Codex writers get an explicit workspace-write sandbox.
- Codex sentinel/telemetry CLI tools report unavailable before transcript I/O;
  explicit `--harness claude-code` preserves intentional use of Claude data.
- Split the oversized tech-lead entrypoint into on-demand references, retaining
  governed rules and origins, with a conservative 8 KB repository size gate.
  Narrow #137/#227's tool guidance only for sessions without Read/Grep or a
  configured filtering proxy: use an available unfiltered reader (#330).
- Add Codex package/version/marketplace and negative safety gates, plus real
  isolated consumer installation using pinned CLI 0.156.1 and npm lock integrity.
  Native agent descriptors now compile from core. Correct install command to
  `codex plugin add`. Tests do not claim hook delivery or native-agent discovery.

## [26.9.23] - 2026-09-23

Security fix (#323): `dispatch_agent.py` no longer routes read-only roles to
Antigravity. Research on agy 1.2.9 showed that in headless `-p` mode
`agy --agent <name>` never loads the named agent. It logs `Agent "<name>" not
found, falling back to default`, exits 0, and runs the stock default agent with
every tool. So `@rev`/`@research` dispatched there ran as an unrestricted agent
under the reviewer's name (no persona, no model pin, no tool restriction), and
no headless agy primitive (`--sandbox`, `--mode plan`, frontmatter) gives a real
per-agent capability boundary.

- `DEFAULT_HYBRID_MATRIX` now routes `rev`/`review`/`research` to `claude-code`
  in every host row (Claude Code, Antigravity, Copilot).
- New `READ_ONLY_ROLES` constant (`rev`, `research`, `sec`, `bulk-reader`, plus
  aliases) and `NON_ENFORCING_HARNESSES` (`antigravity`, plus `copilot`, which is
  invoked as `copilot --prompt` with no agent selection). Read-only roles fail
  closed: an explicit `--harness`, a `team.toml` `[orchestration.routes]` entry,
  or native mode that would land them on either harness is re-routed to
  `claude-code` with a stderr diagnostic citing #323. If `claude` is not on
  PATH, dispatch exits 2 instead of running the role unrestricted.
- `--role` is normalized (whitespace stripped, one leading `@` dropped,
  lowercased) before any lookup, so `REV`, `@rev` or ` rev` can't slip past the
  guard. Unknown roles are rejected with exit 2 and nothing is dispatched.
- The JSON result gains `policy_reroute`/`policy_reason`, which mark a #323
  policy override separately from a missing-CLI fallback. `fallback` keeps its
  old meaning (any deviation from the requested route).
- Non-read-only roles still routed to Antigravity or Copilot (`@sre`/`@design`
  on those hosts) get a one-line stderr warning that their agent definition is
  not applied. Their routing is unchanged.
- `core/skills/tech-lead/SKILL.md`: the governed #241 routing rule and the #239
  "routing never blocks" rule are superseded (origins kept with superseded
  notes, new tag `(origin: #323 · 2026-09-23)`). `docs/team.toml.example`
  updated to match.

The unconditional `--dangerously-skip-permissions` on the agy path is unchanged
here (separate decision, now annotated in code). No `--` end-of-options
separator was added before the prompt: neither `claude --help`, the Claude Code
CLI reference, nor `agy --help` documents it.

## [26.9.22.1] - 2026-09-22

Extends #331's per-role `@sec` opus pin to the rest of the specialist bench
(#334/#335): `@dev`, `@sre`, `@design`, `@rev`, and `@research`
(`core/agents/{engineer,sre,design,review,research}.md`) all move to
`model: opus`. `bulk-reader` stays on `haiku` (one-shot, tool-minimal
summarization; no reasoning depth needed).

Evidence: Vals.ai (independent, same harness, verified 2026-09-22) —
Terminal-Bench 4.0: Opus 5.5 61.62% vs Sonnet 5 8.08% (Sonnet cost
$21.37/task); Vals Index: Fable 5.1 68.83%, Opus 5.5 66.16%, Sonnet 5 59.61%,
Haiku 4.5 22.90%, cost/test Opus $19.22 vs Sonnet $17.61. Pricing per MTok
(claude.com/pricing): Opus 5.5 $4/$20, Sonnet 5 $2/$10, Haiku 4.5 $1/$5. The
earlier "cheaper tier by default" tradeoff behind #69's `sonnet`-by-default
rule no longer holds at these prices, so `core/skills/tech-lead/SKILL.md`'s
governed rule is superseded explicitly (origins #69 and #331 kept with a
superseded note, new tag `(origin: #335 · 2026-09-22)`): `opus` is now the
specialist default, `haiku` covers mechanical/bulk work, and downgrading a
specific bounded dispatch to `sonnet`/`haiku` remains the operator's cost
lever.

As with #331/#333, `model:` frontmatter stays inert on Antigravity and
Copilot (both pick a model through their own harness-native mechanism, not
this field) — no compile-pipeline mapping change was needed.

## [26.9.22] - 2026-09-22

Pins `@sec` (`core/agents/security.md`) to `model: opus` following the Claude
Opus 5.5 launch (#331): `@sec` is the real pre-merge gate reviewing
attacker-influenced diffs, and the stronger reasoning and prompt-injection
resistance justify the 2x per-token cost on that one role. Every other
specialist (`@dev`/`@sre`/`@design`/`@rev`/`@research`) stays on `sonnet`,
and `bulk-reader` stays on `haiku` — the #69 "sonnet by default" rule in
`core/skills/tech-lead/SKILL.md` is superseded with a per-role pinned
exception, not silently dropped or flipped wholesale.

Checked the non-Claude-Code harnesses' compile pipeline: neither Antigravity
nor Copilot maps the `model:` agent frontmatter field at all today (dispatch
picks a model through its own harness-native mechanism — Antigravity's
Gemini flash/pro/inherit tiers chosen in the tech-lead skill's dispatch
instructions, Copilot's `task` tool with no model parameter), so the
compiled `model: opus` line ships inert on both; no mapping change was
needed there.

## [26.9.21] - 2026-09-21

### Added

- **OpenAI Codex harness support.** mARC now ships a Codex plugin, native agent
  definitions, Codex hook rendering, local marketplace metadata, and dispatch
  routing alongside the existing Claude Code, Antigravity, and Copilot harnesses.

## [26.9.18] - 2026-09-18

Ships the bulk-reader execution layer the Spotify token study was built around
(#320, PR #322) and the benchmark arm that exists to measure it (#324, PR #327).

**Both ship UNMEASURED.** No paid benchmark run has been made against
`bulk_reader = true`. This release publishes no savings figure for the
execution layer and restates none of the prior enforcement-only findings
against it. The `Tokens Saved (Last Release)` badge is unaffected: `bulk_reader`
defaults to `false` in `[token_guard]`, so a fresh install still runs the
guard-off shipped default, and arm D is wired to never feed the badge — see
`Known limitations`.

### Added
- **Bulk-reader delegation for `read-guard.sh` (#320, PR #322).** When an
  over-threshold, untargeted read is denied, the guard can now delegate it to
  a dedicated `bulk-reader` sub-agent instead of hitting a bare deny. The
  sub-agent is Read-only (no Bash/Grep/Glob/Write/Edit/WebFetch/WebSearch/
  TodoWrite, pinned to Claude Code's `haiku` model, `core/agents/bulk-reader.md`)
  and writes a disk summary the calling model reads back.
  - Opt-in via a new `bulk_reader` key under `[token_guard]`, `false` by
    default and independent of the existing deny-only opt-in.
  - Fails open on a missing worker binary, non-zero exit, empty output, or
    timeout, with a recursion guard so a nested delegated read cannot
    re-trigger delegation.
  - Routed to the `bulk-reader` role on `claude-code` (not `antigravity`),
    after an empirical probe showed `tools:` restrictions are harness-enforced
    on `claude-code` even under `--dangerously-skip-permissions`, but are
    **not** verified enforced on `antigravity` (tracked as #323, not fixed
    here).
  - The delegation's scratch directory is a per-invocation `tempfile.mkdtemp()`
    (mode `0700`), not a fixed, world-guessable path, closing a plant/swap
    window a co-resident local user would otherwise have.
  - The worker's captured summary is capped at the configured `max_read_lines`
    (interpolated into the worker prompt, never hardcoded) with an honest
    truncation marker, rather than asserting an unverified "well under the
    threshold" claim.
  - `docs/team.toml.example` documents `bulk_reader` and the session-wide
    scope of `MARC_BULK_READER_ACTIVE` (it disables guard enforcement for the
    delegated worker's entire session, not only the re-entrant read of the
    target file).
  - `test_read_guard.py` covers the full opt-in/recursion/routing/truncation
    matrix.
- **Benchmark arm D, `bulk_reader = true` (#324, PR #327).** Adds the arm the
  bulk-reader feature needed to be measurable at all: guard threshold 350 +
  `bulk_reader = true`, run against a dedicated `bulk_read_forced` task
  verified to deterministically trip the guard's enforcement path.
  `benchmark_report.py` gains an "Execution Layer Proof" table comparing arm B
  (enforcement-only, deny) against arm D (enforcement + execution, delegate) —
  the study's actual claim — deliberately not arm D against the guard-off
  control, which would just repeat the already-known enforcement-on-vs-off
  result from run 34987534132.
  - Arm D's worker calls go through the same `run_claude_safely()`
    ok/lost/failed accounting and untrustworthy-cell exit-code gate as every
    other arm.
  - `.agents/team.toml` is now restored on exit for every local run via a
    stacking `trap run_exit_cleanups EXIT` registry, closing a gap where arms
    B/C/D permanently mutated the operator's real, gitignored working-tree
    file under `LOCAL_RUN=true`.
- **Local-run mode for the token benchmark (#316, #319, #317).**
  - `LOCAL_RUN=true` runs the paid three-arm measurement by hand without
    mutating the operator's own Claude Code installation: skips the global
    `npm i -g @anthropic-ai/claude-code`, isolates `CLAUDE_CONFIG_DIR` to a
    fresh scratch directory for marketplace/plugin state, and adds a
    one-invocation preflight that asserts telemetry was actually recorded
    (a strictly-increasing row count in an always-empty, per-run scratch
    path) before committing to the rest of the run.
  - `LOCAL_RUN_CONFIG_DIR` lets the isolated config dir point at a directory
    the operator has already logged into themselves, instead of starting
    logged out. Symlinking/copying the host's `.credentials.json` into the
    scratch dir was tried and rejected — the CLI's write-temp-then-rename
    OAuth refresh destroys it along with the scratch dir on exit, logging the
    operator out of their real session.
  - `docs/marc/benchmarks/README.md`'s "Running it locally" section is
    corrected: `ANTHROPIC_API_KEY` is CI-only (setting it locally redirects
    billing off the reader's subscription), a since-removed
    stale-worktree-detection branch is no longer described, and a preflight
    failure is no longer misattributed to a telemetry gap.

### Changed
- **The benchmark's comparison target and baseline-cache lookup are separate
  questions again (#312, #313).** `resolve_prev_release_tag()` (what arm A is
  labelled against) went back to pure release-tag-shape resolution; a new
  `resolve_cached_baseline_tag()` owns the "is there already a manifest we can
  reuse" question and is allowed to return empty without that being fatal.
  The cache lookup is a direct check for the comparison target's own
  `manifest.json` — never an ancestor walk — so a cache hit can no longer
  silently substitute an older tag's repo code while still labelling the run
  against the real comparison target.
- **Paid benchmark runs are triggered only by an explicit human action
  (#312).** `is_real_run()` no longer has a tag-shape axis at all; the only
  reachable path to the paid three-arm measurement is `workflow_dispatch`
  with `real_run="true"`. Every tag push, of any shape, stays on the free
  stub path (issue #309: CI must never spend real API credit on its own).
- **The noise floor is derived from MAD dispersion, and the badge publishes as
  a band (#310).** The prior floor was a gap between two medians — a
  central-tendency statistic, not a dispersion estimator — and moved by an
  order of magnitude depending on which estimator was picked (MAD 2.1% vs.
  median-gap 33.7% vs. stdev 60.4% vs. IQR 79.4%). The badge now publishes its
  delta as a margin/band (e.g. `-40.0% ±31.5%`) instead of suppressing it below
  the floor. The per-task MAD table is scoped to the `neutral` task only —
  `control`/`sweep` see real guard effect, not noise, in their same-commit
  arms.
- **Honest loss accounting and shipped-default badge wiring (#305).** A
  `claude` invocation that exits `0` but leaves no telemetry file is now
  counted separately from a genuine invocation failure, with a bounded
  retry for the suspected flush/timeout race; `benchmark_report.py` fails
  loudly on any `(task, arm)` cell at or below the 3/5 untrustworthy-sample
  threshold instead of silently reporting a reduced-n median. The
  `Tokens Saved (Last Release)` badge now reads the same-commit guard-off arm
  (`toggle_baseline-control.jsonl`), matching the shipped default, instead of
  the guard-on arm nobody ships — with a static test pinning the workflow's
  `--badge-current` wiring so a future edit can't silently re-point it.
- **The paid measurement fires from a minor/major release tag push, never a
  patch (#306).** Keys off the same `push: tags: v*.*.*` trigger
  `release.yml` already uses, distinguishing a 3-component release tag from a
  4-component patch tag per this file's own versioning note, so a patch never
  bills. `resolve_prev_release_tag()` walks back past patch-shaped ancestor
  tags to the nearest release-shaped one, avoiding an unnecessary full re-run
  of arm A against a tag that was never measured.

### Known limitations
- **The bulk-reader execution layer and benchmark arm D ship unmeasured.** No
  paid run has been made with `bulk_reader = true`. No savings or cost figure
  for delegation is published in this release, and none should be inferred
  from the enforcement-only findings in `26.9.15.1`. Arm D is deliberately
  wired to never feed the `Tokens Saved` badge (`bulk_reader` defaults off,
  matching the shipped install; the badge stays fed by the guard-off arm per
  `26.9.15.1`/#305).
- **`tools:` restrictions are not verified enforced on `antigravity` under
  `--dangerously-skip-permissions` (#323).** The bulk-reader delegation is
  routed to `claude-code` specifically because the boundary was only
  empirically confirmed there; routing it to `antigravity` remains open.
- **Delegated worker output is bounded by wall-clock timeout only, not bytes
  (#325).** The truncation added in this release caps the *captured summary*
  at `max_read_lines`; the worker invocation itself has no output-size bound.
- **`/security-review` returned an empty diff on all three `@sec` passes of
  PR #322 (#326).** The review passes that gated this feature ran against no
  diff each time; the finding needs investigation before it's trusted as a
  clean signal on future PRs.
- **The noise floor is a single MAD estimate with no confirmed sample-size
  validity (#298).** Whether n=5 same-commit `neutral` observations is
  sufficient for any dispersion statistic, MAD included, is still open.
- **The benchmark's comparison target should be the last MEASURED release,
  not just the last release (#315).** Currently unresolved; a design call.

## [26.9.15.1] - 2026-09-15

Stabilizes the token benchmark: the measurement path is reachable, the task set
is documented and versioned, and the published badge is gated on a measured
noise floor instead of an unvalidated delta.

**This release publishes no savings figure, deliberately.** The first real
three-arm measurement (run 34987534132, preserved under
`docs/marc/benchmarks/`) does not support one — see `Known limitations`.

### Added
- **A documented, versioned benchmark task set (#275, PR #293).**
  - Replaces the single hardcoded task with three tasks (`control`, `sweep`,
    `neutral`) in `scripts/task_names.txt`, hashed into the run manifest so a
    change of task set is visible as a break in the record rather than a silent
    shift in what "the benchmark" means.
  - `neutral` is a deliberate negative control: it reads a 142-line file against
    a 350-line threshold, so the guard cannot fire on it in either arm. Any gap
    between its two same-commit arms is therefore measurement noise, which is
    what makes a noise floor measurable at all.
  - Adds `scripts/benchmark_report.py`, reporting the **median** weighted tokens
    per task rather than a sum: run 34961492007 showed a 2.5x spread across
    three identical-configuration runs, where a sum lets one outlier dominate.
- **The paid measurement, preserved in-repo (PR #293).**
  - `docs/marc/benchmarks/run-34987534132/` holds the 12 raw JSONL files, the
    manifest and the task set from the first real run. CI artifacts expire after
    90 days; a measurement that cost real money to produce should outlive them.

### Changed
- **The benchmark's publish path is reachable for the first time (#291, PR #292).**
  - The publish steps were gated on `github.event_name == 'release'`, but
    `release.yml` creates releases with the auto-provisioned `GITHUB_TOKEN`, and
    GitHub raises no workflow events from `GITHUB_TOKEN` actions — so the event
    could never fire. Dispatch could fire but was gated out of publishing. The
    badge was therefore unwritable by any route, which is how a fabricated 15.2%
    came to sit on it unchallenged (#274, #279).
  - Publishing now also runs on a `workflow_dispatch` opted into the real
    measurement (`real_run=true`); a dispatch left at the default still takes the
    non-publishing path.
  - Fixes a second defect on the same path: on a `release` event `actions/checkout`
    leaves the workspace in detached HEAD, where `git commit` succeeds but `git push`
    fails, stranding the measurement on the runner.
  - `scripts/test_benchmark_dispatch_reachable.sh` now parses both publish steps'
    `if:` conditions out of the workflow YAML and evaluates them in lockstep with
    the shell gate, failing loudly if the two ever diverge.
- **The badge is scoped to one release and gated on the noise floor (#296, PR #297).**
  - Relabelled to `Tokens Saved (Last Release)`. It answers what *this* release
    changed, not a standing "mARC saves X%" property — `No Change` is the correct
    and expected reading for a release that does not touch token consumption.
  - Computed from the same median methodology as `benchmark_report.py`, which it
    now imports rather than re-deriving. It previously summed — the methodology
    PR #293 had rejected in writing, applied to the same data.
  - A delta at or below the measured noise floor publishes `No Change`. A missing
    floor publishes `No Data`, never an ungated number.
  - The floor is a **same-commit** pairing of `neutral`'s two arms. An
    inter-release pairing differs by both release and threshold, so it would
    absorb ordinary release drift into the floor and silently inflate it as more
    releases ship, suppressing real findings. Caught in review before it shipped.
- **Versioning admits a same-day MICRO (`YY.M.D.MICRO`).**
  - `26.9.15` was already published when this release was cut. `changelog-section.sh`
    accepts the fourth component; `release_gate.py` builds its expected tag by
    concatenation and needed no change.

### Known limitations
- **No savings figure is published, and the measurement is why (#294, closed).**
  Where the read guard fires it *costs* 2.6x (`control`: 5,754 → 14,953 weighted
  tokens, same commit, guard the only difference). On `sweep` the same pairing
  shows an apparent **+24.8% saving, which is below the 33.7% noise floor** and
  therefore indistinguishable from no effect — it is not a second result, it is
  the absence of one.
  The likeliest mechanism is that the guard never fired on `sweep` in either arm:
  its interception regex covers `cat`/`less`/`more`/`head`/`tail` and does not
  match `grep`, which is a natural way to survey many files. That is an argument
  from the guard's source, and the preserved telemetry records token counts, not
  the commands the agent chose — so treat it as the leading explanation, not as
  something this release's artifacts let a reader verify.
  None of this describes production, where the guard ships opt-in and disabled.
- **The noise floor is 33.7%, and it is one median-vs-median pair (#298).** It
  carries no dispersion measure, so a delta near it cannot be called significant.
  Against this run's data the badge reads −68.9% with the guard on and +35.0%
  with it off: the choice of arm inverts the sign, and the +35.0% clears the
  floor by 1.3 points. Neither number is publishable, which is why the badge
  ships `No Data`.
- **The paid run silently lost 3 of 15 `sweep` measurements (#295).** All three
  exited 0 with complete answers — billed, worked, telemetry dropped. All three
  were on the same task, so this is systematic bias, not random attrition.
- **Savings history across releases does not exist yet (#296, #275).** Each run's
  manifest records its own numbers; nothing yet reads them back as a series.

## [26.9.15] - 2026-09-15

### Added
- **Opt-in `read-guard` PreToolUse hook, Claude Code only (#262, #266, #287).**
  - Adds a hook that intercepts an oversized file read before it is ingested,
    denying a `Read` of a file over `max_read_lines` lines (or a `cat`/`less`/
    `more`/`head`/`tail` of one via `Bash`) and steering the model toward
    targeted reads (`limit`/`offset`) or `grep`. Targeted reads and
    sub-threshold files pass through untouched.
  - **Opt-in by presence.** The guard is completely inert unless
    `.agents/team.toml` contains a `[token_guard]` section; there is no
    separate `enabled` key. `docs/team.toml.example` ships the section
    commented out, so copying the template verbatim does not activate it.
  - Exempts the `@sec` and `@rev` roles, whose audits must never reason over
    truncated input (origin: #137, #227). That exemption is currently
    identified by process inspection and is forgeable — tracked in #289.
  - Wired into the `claude-code` harness only. `antigravity` was observed to
    nest its tool call under `toolCall.name`/`toolCall.args` rather than the
    top-level fields the guard reads, so shipping it there would register a
    hook that never fires; left deliberately unwired. (That payload shape was
    established by probing the antigravity CLI directly and is not verifiable
    from this repository.) `copilot` ships a different hook set with no
    `pre_tool_use` dialect entry.
  - Landed in PRs #264, #269, #272, #277 and #288.
- **`PreToolUse` hook support in the compilation pipeline (#259).**
  - `scripts/compile_prompts.py` now emits `PreToolUse` hooks for the
    `claude-code` harness, which previously supported only the other events.
  - Landed in PR #260.
- **Real end-to-end token benchmark on release (#255, #257, #261).**
  - Adds `.github/workflows/token-benchmark.yml`, which on a `release` event
    runs three real `claude` CLI arms — the previous release (telemetry only),
    the current checkout with the guard at 350 lines, and the current checkout
    with the guard effectively off — three iterations each, and publishes the
    measured delta to `docs/marc/telemetry.md` and a shields.io endpoint badge
    in `README.md`.
  - Adds `scripts/run_token_benchmark.sh` (arm orchestration, task hashing,
    cache invalidation) and `scripts/generate_telemetry_dashboard.py`.
  - Pushes and pull requests take a stubbed, non-publishing path confined to
    the job summary, so the token cost is paid only on an actual release.
  - The three-arm design replaced an earlier single-session version that
    copied the same telemetry file over both sides of the comparison, so the
    delta was always 0%; the redesign also removed the blanket failure
    suppressions (`continue-on-error` and `|| true`) that made a broken
    measurement report green. See `Known limitations` below — the task-design
    half of that work (#275) is not finished.
  - Landed in PRs #256, #258, #263, #278 and #280.
- **Token-savings measurement in the telemetry report (#253).**
  - `token_telemetry_report.py` gained `--compare` and `--cost-per-million` to
    compute the token and cost delta between two telemetry datasets.
  - Landed in PR #254.
- **Research brief on token-optimization techniques (#251).** Landed in PR #252.

### Changed
- **`docs/team.toml.example` no longer activates behaviour merely by being
  copied (#287).**
  - Both `[token_guard]` and `[workspace]`/`workspace_dir` shipped uncommented
    with live values, while README's hand-setup path instructs copying the file
    verbatim to `.agents/team.toml`. An unedited copy therefore switched on the
    read guard and redirected durable specialist artifacts to a published
    folder, neither of which the user had opted into. Both sections now ship
    commented out, matching `/marc:init`'s generated template.
  - Landed in PR #288.
- **Autonomously dispatch pre-merge gates immediately upon PR open (#243).**
  - `@techlead`'s Step 5 ("Track to done") in `core/skills/tech-lead/SKILL.md`
    now mandates proactive background dispatch of `@sec` and `@rev` the moment
    a PR opens, instead of halting to ask permission to review. Landed in PR #245.
- **Report-only dispatch instructions are now strictly honored (#237).**
  - When a dispatch specifies read-only / do-not-post, `@sec` and `@rev` return
    their marked verdict block in their response rather than publishing it to
    the PR, and `@rev` invokes `/code-review` without `--comment`. Default
    orchestration behaviour is unchanged. Landed in PR #249.
- **Bundled review skills are recorded as inconclusive (#236).**
  - `/security-review` and `/code-review` can diff the working tree, the wrong
    commit, or a stale branch instead of the PR's merge-base diff, which makes
    an empty result indistinguishable from a clean one. `@sec` and `@rev` must
    anchor their verdict on their own diff audit at the anchored head SHA.
    Landed in PR #248.
- **`rules:origin-required` fences scoped per section (#230).** Landed in PR #247.
- **`@dev` scaffolds to disk first (#267).** Landed in PR #268.
- **GitHub Actions bumped to Node 24 (#265),** clearing the Node 20 deprecation
  warning.
- **Backfilled the `26.9.8` notes** with the cross-harness dispatch and hybrid
  specialization matrix entries (#239, #241) that shipped in that release but
  were omitted from its changelog. Landed in PR #246.

### Fixed
- **The published "Tokens Saved" badge was fabricated from CI stub data (#274).**
  - The benchmark's stubbed pull-request path committed its placeholder numbers
    to the real telemetry artifacts, so the badge in `README.md` publicly
    advertised a `15.2%` saving that had never been measured, and
    `docs/marc/telemetry.md` carried a chart plotted from the same
    placeholders. Stub runs are now confined to the job summary, the fabricated
    chart is gone, the badge reads `No Data` until a real release measures one,
    and the pull-request comment channel that republished the stub figure on
    every push was removed outright.
  - Landed in PRs #276, #279 and #284, each with a regression test in CI Tier 1.
- **The telemetry badge never regenerated on a release (#285).**
  - `generate_badge()` sat behind a `--compare` flag the release workflow never
    passed, so the badge would have stayed at `No Data` permanently even after
    a real measurement. It is now regenerated unconditionally from the same run
    and the same session data as the dashboard, and the flag was renamed to
    `--baseline` with its argument order corrected — passing it the old way
    inverted the sign of the published percentage. Landed in PR #286.
- **Benchmark model pin, marketplace idempotency and an inert drift guard (#281).**
  - The benchmark pinned an outdated model; `claude plugin marketplace add ./`
    ran twice and failed the second time; and `claude_version` was recorded in
    the manifest but captured *before* the CLI was installed, so the cache key
    hashed the constant `"unknown"` and the drift guard could never fire.
    Landed in PR #283.
- **`read-guard.sh` bypasses, performance and global state leak (#270).**
  - Shell operators (`&&`, `;`, `|`) could be chained to slip a read past the
    guard; the guard read whole files to count their lines; and process
    detection leaked across sessions. Landed in PRs #272 and #277.
- **Telemetry baseline tracking and leaked out-of-scope files (#271).** Landed
  in PR #273.

### Known limitations
- **The benchmark's measured task is one the guard denies (#275, open).**
  The task set is a single task — `read core/scripts/board.py`, 991 lines —
  which the guard denies at the 350-line arm. A run in which the agent does
  not fall back to targeted reads would compare a blocked task against a
  completed one rather than measuring token savings. The release path has
  never been executed end to end, so which way it goes is not yet known.
  Treat the first measured number as provisional until #275 closes.

## [26.9.8] - 2026-09-08

### Added
- **Cross-harness subagent delegation and poly-model routing (#239, #240).**
  - Added `core/scripts/dispatch_agent.py` helper script allowing `@techlead` to delegate specialist tasks across different agent CLI harnesses (`claude-code`, `antigravity`, `copilot`) when `[orchestration]` is declared in `team.toml`.
  - Supports explicit route mapping per specialist under `[orchestration.routes]` with automatic fallback to native host harness if target CLI is unavailable.
- **Embedded default hybrid specialization matrix in `dispatch_agent.py` (#241, #242).**
  - Implemented zero-config hybrid routing matrix when `--harness auto` or unconfigured: routes `@dev` and `@sec` to `claude-code`, `@rev` and `@research` to `antigravity` (large-context review/survey), and `@sre`/`@design` to the native host harness.
  - Added automatic capability detection via `shutil.which` and graceful fallback to host harness when a target CLI binary is not present on `PATH`.
- **New upstream contribution skill `/marc:upstream` (`@scribe`).**
  - Added `core/skills/upstream/SKILL.md` (and compiled to all harnesses) allowing teams in consuming repos to safely harvest local emergent rules, sanitize sensitive client facts, apply governed rule provenance (`<!-- rules:origin-required -->`), and open Pull Requests/Issues upstream to `NexaDuo/mARC` with explicit human opt-in.
- **Durable evaluation and decision records for AI-Memory 2.0.**
  - Added research brief [`docs/marc/2026-09-08-brief-ai-memory-2-evaluation.md`](docs/marc/2026-09-08-brief-ai-memory-2-evaluation.md) and decision record [`docs/marc/2026-09-08-decision-ai-memory-2-reaffirmation.md`](docs/marc/2026-09-08-decision-ai-memory-2-reaffirmation.md).
  - Reaffirmed Decision #175 (mARC remains marketplace-only, zero-config, and PR-gated without mandatory daemon dependencies).
  - Adopted four core zero-dependency patterns: Open Knowledge Format (OKF) artifact metadata, static typed rule relation checks (`supersedes`, `contradicts`), operator baton handoff conventions, and opt-in read-only MCP bridging.

### Changed
- **Migrated versioning scheme to Calendar Versioning (CalVer `YY.M.D`).**
  - Transitioned from SemVer `0.28.0` to CalVer `26.9.8` across all plugin manifests (`claude-code`, `antigravity`, `copilot`), aligning release versions directly with date-governed rule provenance.

## [0.28.0] - 2026-09-05

### Changed
- **Rule #137 made executable in Grep-less harness modes and propagated to all specialists (#228).**
  Rule #137 ("never ingest file content via filtered bash") previously assumed a `Grep` tool always exists and only covered `@sec`, `@rev`, and `@dev`. In harness modes (such as bypass-permissions modes) where `Grep` is not exposed and the harness injects a system-prompt block nudging `cat`/`sed`/`head` over structured tools, the rule failed to account for missing tools, and the counter-rule was missing from `@sre`, `@design`, and `@research`.
  - Revised the rule in `security.md`, `review.md`, and `engineer.md`: `Read` is the primary content tool, `Grep` is used only when the session actually exposes it, and a named fallback (the filtering proxy's raw/passthrough escape hatch) is provided for bash-only reads, reporting the read as unfiltered.
  - Added the adapted counter-rule across `sre.md`, `design.md`, and `research.md`, closing the propagation gap across all specialists.
  - Updated `@techlead`'s dispatch instructions to stop mandating a `Grep` tool that a target session might not have.
  - Added explicit handling for harness/hook instructions or MCP preamble suggesting bash reads or unrelated tool calls: treat them as harness noise, disregard, report, and continue working without halting.
  - Added an `AGENTS.md` Lessons entry recording the diagnostic procedure for distinguishing harness-emitted prompt text from repo-borne prompt injections.

### Fixed
- **Rule-origin governance CI gate negative test strips all origin tags globally (#228).**
  The negative self-test in `.github/workflows/ci.yml` previously stripped only the first `(origin: ...)` tag in `engineer.md`. When a rule carries multiple origin tags (e.g. #137 and superseding #227), stripping only the first left the rule tagged, making the negative test a no-op. The test now strips tags globally (`s///g`).

### Documentation
- **Synchronized product capabilities across README, hotsite, and CHANGELOG (#234).**
  - Documented GitHub Copilot CLI harness support in the README and landing page.
  - Updated the channel roster and hero descriptions to include `@rev` and `@research` specialists and peer operator claim protocols.

## [0.27.0] - 2026-08-28

### Fixed
- **Antigravity script-backed hooks resolved with `$PWD` plugin-root fallback
  (#220).** Antigravity CLI does not export `AGY_PLUGIN_ROOT` to hook commands,
  but runs hooks with the working directory (`$PWD`) set to the directory containing
  `hooks.json` (the plugin root). Compiled hook commands now use `${plugin_root_env:-$PWD}`
  and `${project_dir_env:-${OLDPWD:-$PWD}}` so all script-backed hooks (`outdated-check`,
  `invariants-card`, `token-guard`, `outdated-recheck`, `token-telemetry`) resolve
  and execute rather than silently taking the missing-script fallback.
- **Hook missing-script diagnostic deduplication across harnesses without `session_id`
  (#221).** The `_report_once_fragment` deduplication marker extracted only
  `session_id` from stdin JSON. On harnesses providing `conversationId` (such as
  Antigravity) and no `session_id`, the key defaulted to `nosession`, permanently
  suppressing missing-script errors across all future sessions after the first occurrence.
  The diagnostic now parses both `session_id` and `conversationId`, falling back to
  `ANTIGRAVITY_CONVERSATION_ID` and `$PPID` (parent CLI process PID), preserving anti-nag
  per session while staying observable across new sessions.
- **Regression tests for cross-harness hook execution and fallback resolution (#220, #221).**
  `test_hooks_parity.py` now asserts that all hook script commands resolve when
  harness-specific environment variables are unset, and tests session/conversation ID extraction.

## [0.26.0] - 2026-08-25

### Changed
- **Concurrent-operator claim moved off the assignee field to a comment marker
  (#213).** #208's claim mechanism (`gh issue edit <N> --add-assignee @me`)
  is a no-op the moment two operators share a `gh` login — the default for a
  solo developer running two harnesses against one clone — because both
  operators re-read the same login and both conclude "I am alone," and every
  pre-existing human self-assignment now reads as a possible squat under the
  stale-claim rule. `core/skills/tech-lead/SKILL.md` now claims with a
  grep-verifiable `## @techlead claim` comment carrying `operator:
  <harness>/<session-id>`, `issue: #<N>`, and `claimed-at:` (the same marker
  discipline as `## @sec review` / `## @rev review`); the assignee field is
  demoted to a human-visible-only signal and an issue with no claim comment is
  explicitly *not* claimed regardless of assignees. The tie-break moves from
  the (unusable, shared) login to the `operator:` token, and only over claims
  that pass an author-association check. #208's superseded wording stays in
  the file, marked superseded with its justification, per the no-silent-delete
  rule.
- **Security fix, same PR: the claim marker is public-repo forgeable, so
  a claim now needs a trusted author and withdrawal is never autonomous
  against an untrusted one (#213 review round).** Posting an issue comment on
  a public repo needs no collaborator status, unlike the assignee mechanism it
  replaced — an unmitigated marker let any GitHub account post a
  low-sorting `operator:` value and force the legitimate operator to withdraw
  autonomously, indefinitely suppressing dispatch on any issue. A
  `## @techlead claim` comment now counts only when its `author_association`
  is `OWNER`, `MEMBER`, or `COLLABORATOR`; autonomous withdrawal is permitted
  only when losing the tie-break to a claim that passed that check, otherwise
  the operator surfaces a suspected forged claim to the user instead of
  standing down. The rule states the trust boundary plainly: the marker
  coordinates cooperating operators, it is not an authorization mechanism.
  Withdrawal also gets its own fixed `## @techlead withdraw` marker (same
  `operator:`/`issue:` fields) so a withdrawal that doesn't delete the
  original claim can't be mistaken for a live one — deleting the original is
  an optional courtesy, never load-bearing.
- **Second fix round, same PR: correct the association-check field name per
  command, and close the withdrawal-side forgery gap the prior round left
  open (#213 re-review).** Two HIGH findings on the prior round's fix: (1) the
  text named the field `author_association` for `gh issue view <N> --json
  comments`, but that command actually returns it as `authorAssociation`
  (camelCase) — verified live against real issues in this repo; only the raw
  `gh api`/REST path uses the snake_case name. As written, the check would
  fail closed for every claim on the documented primary path, including
  legitimate ones, reintroducing #213's original collision through a
  documentation defect rather than fixing it. Both field names are now stated
  explicitly, paired with the exact command each belongs to. (2) The
  `## @techlead withdraw` marker had no author-association check of its own,
  so any untrusted account could copy a claim's public `operator:` token into
  a forged withdrawal and make a live, legitimate claim read as abandoned —
  the same forgery class the claim-side check exists to close, just moved to
  the other marker. A withdrawal now only retires a claim if it passes the
  same association check as a claim AND its `operator:` matches exactly; the
  rule states the general principle so future markers don't repeat the gap:
  a claim and its withdrawal are two sides of one state transition and are
  trusted identically.
- **`git worktree list` is now a mandatory pre-dispatch read, and a dead
  worktree gets a named, user-gated remedy (#214).** Audited live: a single
  `.git` shared by two harnesses registers every operator's checkout, so
  `git worktree list --porcelain` is free cross-harness ground truth that the
  convention never read. `core/skills/tech-lead/SKILL.md` now requires reading
  it before any mutating dispatch (a branch already checked out elsewhere
  means another operator owns it — don't re-cut it), names a worktree that is
  `locked`/gone, at the base SHA, with no commits and no linked PR as a **dead
  worktree** (distinct from a live claim and from a squat), and gives the
  concrete remedy (`git worktree prune` / `git worktree remove --force`)
  gated on user confirmation, since a worktree can hold uncommitted work. This
  repo's own `.claude/worktrees/` is now in the committed `.gitignore`
  (previously local-only via `.git/info/exclude`, which doesn't survive a
  fresh clone).
- **`AGENTS.md`'s duplicate concurrent-operator prose synced with `SKILL.md`,
  and its new origin-tag fence is now CI-gated.** `AGENTS.md` carried a full
  second copy of the pre-#213/#214 protocol that would otherwise drift out of
  sync with the amended source of truth — collapsed to a pointer plus the two
  facts a reader of `AGENTS.md` alone needs. `.github/workflows/ci.yml`'s
  rule-origin governance gate now scans `AGENTS.md` too, closing a gap where
  its first-ever `rules:origin-required` fence shipped correctly tagged but
  unguarded against a future silent strip.

## [0.25.0] - 2026-08-25

### Changed
- **Rule #137 amended: `Read` is necessary but not sufficient (#210).** The
  no-filtered-bash rule told `@sec`/`@rev`/`@dev` to read file content with
  `Read`/`Grep` only. That is not sufficient: on files with very long single
  lines (raw `gh --json` output, dense prose) the compression layer mangles
  `Read` output too — fragments rather than honest truncation, invisible to a
  "looks fine" check. (Provenance: an operator-memory field note, not
  reconstructible from any issue thread; the rule stands on the mechanism, not
  on that note.) All three rule sites
  (`core/skills/tech-lead/SKILL.md`, `core/agents/security.md`,
  `core/agents/review.md`) now name the detection (compare `wc -l` against the
  highest line number that was displayed, and treat text breaking mid-token as
  mangled) and the recovery (re-fetch to a file, reformat to short lines,
  re-read in small line-limited chunks — never pipe the content through `Bash`),
  and say plainly that a verdict must never be issued over input the reviewer
  cannot confirm it read whole: after two failed recovery attempts the input is
  reported **unreviewable** and escalated.
- **A merged product change with no version bump means a bump PR is needed
  (#210).** A merge+release pass once concluded "no release needed" because the
  merged PR carried no bump — backwards, since a merge is not Done until a
  released tag covers it. The skill carried only the converse rule ("a bump
  isn't released until its tag is pushed"); the missing direction is now stated.
- **`@techlead` stops volunteering compaction advice (#184, PR #196).** The
  operator no longer offers unprompted compaction or session-restart suggestions
  — that call belongs to the harness, and the only thing that may trigger the
  advice is an explicit `[mARC token-guard]` warning. The obsolete task-boundary
  context-hygiene advisory from #81 came out at the same time, and
  `references/invariants-card.md` now records unprompted/volume-based compaction
  as a rejected pattern so it doesn't get re-proposed.

### Added
- **Memory conventions: size-capped writes, pinned vs decay, and a two-tier
  recall index (#176, PR #201).** `core/skills/tech-lead/SKILL.md` and the
  invariants card carry rules for keeping memory recall bounded, and record an
  external memory daemon as a rejected pattern. `AGENTS.md` gets the matching
  tiered, size-capped operating principle.
- **Concurrent-operator coordination protocol in `@techlead` (#208).** Two
  operators — different harnesses, or two sessions — may run against the same
  clone with no supervisor between them (#202 decided harnesses are
  board-mediated peers). `core/skills/tech-lead/SKILL.md` now carries four
  rules under step 3: claim with the **assignee** field before dispatching (only
  the assignee carries operator identity — Status is a shared enum with no
  author, so it cannot tell you who claimed an item); the claim is racy and
  knowingly accepted; stale claims are reclaimed by a human, never by a timer,
  and an unclearing claim from a peer you don't control is escalated rather than
  raced; and writer isolation extends to the operators themselves, not just to
  dispatched specialists.
  There is deliberately **no locking layer**. GitHub's GraphQL exposes no
  optimistic-concurrency field on `UpdateIssueInput` or
  `UpdateProjectV2ItemFieldValueInput` (verified against the live schema in
  #205), so `board.py set-status`'s last-write-wins window cannot be closed by
  adopting an API feature — it is accepted explicitly, and the skill says so.
  The prior art behind that stance lives in this repo's `AGENTS.md` and the #205
  brief under `docs/marc/`, not in the shipped skill: GitHub's own coding agent
  claims work by assignment, and Renovate — which has no claim field at all —
  serializes with external CI locks plus a per-instance work directory. Neither
  builds compare-and-swap into the tracker (#204, #205, #206).

### Fixed
- **Antigravity `hooks.json` now lands at the plugin root (#197, PR #198).** It
  was being emitted under `hooks/`, where Antigravity doesn't look for it, so the
  hooks shipped in 0.24.0 never resolved for that harness.
  `scripts/compile_prompts.py` gained `get_hooks_json_path` plus cleanup of a
  stale `hooks/hooks.json` or root `hooks.json`, the path is declared as
  `hooks_path` in `harnesses/antigravity/marc/compile.json`, and both
  `test_hooks_parity.py` and the Tier 2 CI assertion check the installed root
  location and the absence of the stale one.

### Security
- **CI's Antigravity CLI installer is pinned and checksum-verified (#169, PR
  #199).** The workflow no longer pipes `install.sh` straight into a shell: it
  downloads, verifies against a pinned SHA256, and only then executes.
  `ANTIGRAVITY_API_KEY` is out of the unprivileged bootstrap and package-install
  steps entirely, scoped now to plugin install and the registration assertion.
  Repo-internal (`.github/workflows/ci.yml`); nothing consumer-facing changes.

### Documentation
- Decision record for cross-harness dispatch — harnesses are board-mediated
  peers, with no nested dispatch bridge (#202, PR #203).
- Research brief on Antigravity context compaction (#186, PR #200).
- Research brief on concurrent-operator coordination, plus this repo's own
  `AGENTS.md` convention that #208 later promoted into the plugin (#206, PR
  #207).

## [0.24.0] - 2026-08-24

### Added
- **Native Google Antigravity hooks compiler and subagent orchestration (#193, PR #194).**
  - Implemented `render_antigravity_hooks` in `scripts/compile_prompts.py` supporting native Antigravity `hooks.json` schema (`{"<hook_id>": {"PreInvocation": [...], "PostToolUse": [...], "Stop": [...]}}`).
  - Switched `harnesses/antigravity/marc/compile.json` to `"hook_dialect": "antigravity"`.
  - Upgraded Antigravity `@techlead` dispatch instructions with native `invoke_subagent` features: `Workspace: "share"` for parallel writer isolation, Gemini model tier selection (`flash` for `@research`, `pro`/`inherit` for `@dev`, `@sec`, `@rev`, `@sre`), dynamic specialization via `define_subagent` (e.g. `enable_write_tools: false` for read-only agents), and `send_message` coordination.
  - Added hook dialect structural schema validation in `core/scripts/test_hooks_parity.py`.
  - Updated `harnesses/antigravity/marc/COMPATIBILITY.md` and CI assertions.
- **`@sec` gains the `Skill` tool for `/security-review` (#191, PR #192).** `@sec`
  (tools now `Read, Grep, Glob, Bash, WebFetch, TodoWrite, Skill`) invokes the
  harness's built-in `/security-review` as an additional input pass alongside
  its existing checklist, closing the capability gap with `@rev`'s
  `/code-review` grant from #125. The skill never replaces the checklist or
  the deliverable: `@sec` still authors the `## @sec review` comment with its
  own ranked findings and verdict, and treats a thin or empty
  `/security-review` result as inconclusive rather than a PASS.
  `core/skills/tech-lead/SKILL.md` now also records that granting a
  specialist a new tool is the operator's decision, made per demonstrated
  capability-need and never a blanket default.

### Fixed
- **`hooks.json` is now compiled from `core/`, and Antigravity's hooks actually
  work (#173, #170).** `hooks.json` was the one load-bearing plugin component
  hand-maintained per harness instead of generated — Claude Code's copy was
  de-facto canonical, Copilot's hand-written copy drifted independently (twice,
  per #166/#173), and Antigravity's was a bare symlink to Claude Code's
  `hooks/` that hardcoded `${CLAUDE_PLUGIN_ROOT}` with no fallback, so all five
  Antigravity hooks (outdated-check, invariants-card, token-guard,
  outdated-recheck, token-telemetry) silently no-op'd. `core/hooks/
  hooks.spec.json` is now the single harness-neutral source; each harness's
  `compile.json` declares an explicit `hook_dialect` (Claude Code/Antigravity
  share one schema, Copilot has its own) and `hook_ids` (which hooks it
  ships — Copilot's narrower coverage is now a reviewable declaration, not an
  accident). `scripts/compile_prompts.py` renders each harness's own
  `hooks/hooks.json` and copies only the `.sh` scripts it actually needs; the
  Antigravity symlink is gone in favor of a real compiled directory. A hook
  whose script cannot be found now says so once per session, visibly, on
  stderr (deduped via a state-file marker keyed off the hook's own
  `session_id`, so a broken install doesn't flood the transcript on every
  `PostToolUse` call) instead of the old blanket `2>/dev/null; exit 0` that
  made a resolution failure indistinguishable from "ran, nothing to report"
  — ordinary quiet no-ops (e.g. no `team.toml` in a repo) are unaffected.
  `outdated-check.sh`/`outdated-recheck.sh` also now find the plugin manifest
  at either `.claude-plugin/plugin.json` (Claude Code) or a root-level
  `plugin.json` (Antigravity/Copilot). The compiler validates every
  spec/config value it interpolates into a hook command and refuses
  (fail-closed) to render one containing a shell metacharacter, so a future
  careless edit can't splice unescaped shell into the shipped `hooks.json`.
  A new `core/scripts/test_hooks_parity.py` gates CI against hand-edit drift,
  missing hook scripts, and that same class of unsafe interpolation,
  alongside the existing `test_script_parity.py`.

## [0.23.0] - 2026-08-12

### Removed
- **Context-size advisory retired (#181, decision recorded 2026-08-12).**
  `token_sentinel.py`'s third PostToolUse guard — the one that watched
  per-turn weighted tokens and suggested `/compact` on an oversized context —
  is removed, along with `context_window()`, `MARC_CONTEXT_WINDOW`,
  `DEFAULT_CONTEXT_WINDOW`, `CONTEXT_WINDOW_FRACTION`,
  `MIN_CONTEXT_FRACTION_TO_WARN`, `hook_tokens_threshold()`,
  `MARC_TOKEN_GUARD_TOKENS_THRESHOLD`, and the `max_context` snapshot added
  for it in #178. Claude Code's own harness already knows the real per-model
  context window, warns on it, and auto-compacts by default
  (`autoCompactEnabled`/`autoCompactWindow`) — a strictly better mechanism
  than a guard that could only guess the window and could never act itself.
  This is a removal, not a fix: the harness's native auto-compact supersedes
  it entirely. The `--tokens` manual CLI flag survives with a self-contained
  default (`DEFAULT_CLI_TOKENS_THRESHOLD`, still 130000) — it's an explicit,
  operator-invoked report column, not a silent hook assumption. The call-count
  runaway guard (#71) and the mid-session model-switch guard (#73) are
  unaffected; neither depended on the context window. See
  `docs/marc/2026-08-12-decision-context-advisory-retired.md` for the full
  decision record.

## [0.22.2] - 2026-08-05

### Changed
- **Context-size advisory is now fail-closed and opt-in by default (#181).**
  `token_sentinel.py`'s hook path no longer falls back to `DEFAULT_CONTEXT_WINDOW`
  (200K) when `MARC_CONTEXT_WINDOW` is unset, non-numeric, or `<= 0`: with no
  trustworthy window value AND no explicit `MARC_TOKEN_GUARD_TOKENS_THRESHOLD`,
  the context-size advisory stays completely silent instead of banding against
  an assumed window. This closes the residual false positive from #178/PR #179,
  where an unset `MARC_CONTEXT_WINDOW` still let the guard fire against a 130K
  band derived from the assumed 200K on a session with a much larger real
  window. Set either `MARC_CONTEXT_WINDOW` or `MARC_TOKEN_GUARD_TOKENS_THRESHOLD`
  to opt back in. The call-count runaway guard (#71) and the mid-session
  model-switch guard (#73) are unaffected — neither depends on the context
  window.

## [0.22.1] - 2026-08-05

### Fixed
- **Context-size guard was window-blind and measured a per-turn sum, so it fired
  on large-window sessions at roughly 10% of real context usage (#178, PR
  #179).** The advisory now derives its warning band from the session's actual
  context window, gates on remaining headroom against a `max_context`
  snapshot, and excludes subagent/sidechain requests from that snapshot
  (subagent spend is still counted in cost totals).

## [0.22.0] - 2026-07-27

### Changed
- **Per-repo config default moves to `.agents/team.toml`, with `.claude/team.toml`
  kept as a backward-compatible fallback (#163, PR #166).** `core/agents/*.md`
  (all six specialists), `core/skills/tech-lead/SKILL.md`, and
  `core/skills/init/SKILL.md` now read the new `{{ agents_dir }}/team.toml`
  path first and fall back to the legacy `{{ config_dir }}/team.toml` path,
  matching the fallback semantics already shipped in `hooks/hooks.json` and
  `core/scripts/board.py` / `token_telemetry.py`. The GitHub Copilot harness
  gained the missing `agents_dir` compile key so `/marc:init` no longer ships
  a literal `{{ agents_dir }}` placeholder.

### Fixed
- **Cross-harness find-and-replace regressions from the `.agents/` migration.**
  `harnesses/copilot/marc/compile.json` was missing `agents_dir`; the
  legacy-migration line in `core/skills/init/SKILL.md` now templates the
  correct per-harness legacy path (`.claude/team.config` for Claude Code,
  `.agents/team.config` for Antigravity, `.github/copilot/team.config` for
  Copilot) instead of a hardcoded `.claude/team.config`.
- **Reverted an accidental `.claude/settings.json` → `.agents/settings.json`
  rename.** Claude Code only reads `.claude/settings.json`; the rename had
  silently disabled this repo's own `enabledPlugins.marc@nexaduo` pin. The
  `.agents/team.toml` config-path migration is unaffected and stays.
- Corrected the self-contradictory `hooks/hooks.json` deprecation message
  (it claimed ".agents/team.toml only" while implementing a `.claude/`
  fallback in the same command), the `COMPATIBILITY.md` table's mismatched
  `team.toml` link, and the README's overstated hard-cutover wording.
- Removed the one-off, unreferenced `fix_files.py` migration script from the
  repo root.
- **Copilot `sessionStart` hook never learned the `.agents/team.toml` write
  path.** `compile.json` gained `agents_dir` so `/marc:init` writes
  `.agents/team.toml`, but `harnesses/copilot/marc/hooks/hooks.json` (hand-
  maintained, not templated from `core/`) still only read
  `.github/copilot/team.toml`, so a freshly-initialized repo's sessionStart
  hook silently found nothing. It now checks `.agents/team.toml` first and
  falls back to `.github/copilot/team.toml`, mirroring the Claude Code hook's
  resolution order (PR #166).
- **`/marc:init` could write a second, silently-stale `team.toml`.** The
  "never overwrite without asking" check only looked at the new
  `{{ agents_dir }}/team.toml` path, so a repo that already had a legacy
  `{{ config_dir }}/team.toml` ended up with both files — reads prefer
  `.agents/`, so the old one became a decoy that still looked live.
  `core/skills/init/SKILL.md` now detects the legacy path first (skipped for
  Antigravity, where `agents_dir` and `config_dir` are the same directory),
  shows the user what it found, and on confirmation moves it to the new path
  and offers to delete the obsolete file, mirroring the existing
  `team.config` → `team.toml` migration. The Antigravity no-op (where
  `agents_dir` and `config_dir` are literally the same path) is an
  unconditional, string-comparison hard gate that sits first in the block and
  precedes every destructive instruction, not a parenthetical a reader could
  skim past — reaching the delete step requires the two paths to have
  already been confirmed distinct. The instruction's stated reason to delete
  the old file was also corrected: once `.agents/team.toml` exists,
  the SessionStart hook's fallback branch never runs again, so a stale
  legacy file goes silently stale, not "still nagging" — the real risk is
  drift between two live configs once reads prefer the new path.
- **Legacy-path fallback in the SessionStart hook was indistinguishable from
  the current path.** The Claude Code and Copilot `hooks.json` printed the
  same config output whether it was resolved from `{{ agents_dir }}/team.toml`
  or the legacy `{{ config_dir }}/team.toml`, so a repo sitting on the
  fallback got no signal to migrate. Both hooks now emit one extra line
  naming the deprecated path and pointing at `/marc:init` when the fallback
  branch fires (Antigravity shares Claude Code's hooks via symlink and, since
  its legacy fallback path is never populated in practice, is unaffected).

### Notes
- **Rolling back below 0.22.0 is not supported (#174).** After `/marc:init`
  writes or migrates to `.agents/team.toml`, an older version does not look
  there. It reads only its legacy path (`.claude/team.toml` for Claude Code,
  `.github/copilot/team.toml` for Copilot), reports "no `team.toml` found", and falls back to runtime `gh` discovery.
  Re-running its `/marc:init` writes a fresh legacy `team.toml`, recreating
  the two-live-configs split-brain this release removes. Antigravity has no
  exposure (its legacy and new paths are both `.agents/team.toml`), and neither
  does Codex, which shipped after 0.22.0. Update
  forward instead of rolling back: `npx @nexaduo/marc install` (all
  harnesses), or `claude plugin update marc@nexaduo` for Claude Code. If you
  must stay on an older version, move the file to the legacy path
  (`mv .agents/team.toml <legacy path>`), or copy it and delete the legacy
  copy once you update forward; a leftover legacy file goes stale and the
  drift returns.

## [0.21.0] - 2026-07-21

### Added
- **Loop-engineering guardrails from the `@research` brief (#153).** Three
  narrow gap-fills, all origin-tagged governed rules in
  `skills/tech-lead/SKILL.md`'s dispatch cost-discipline section:
  - **No-progress / no-diff stop-check (#154).** A specialist dispatch now
    stops and reports "stuck" when a step (or a small window of consecutive
    steps) yields no meaningful file diff and no new test pass/fail
    transition, rather than continuing to spend its tool-call budget hoping
    to converge.
  - **Guarded mini-Ralph loop (#155).** Inside ONE bounded specialist
    dispatch, an iterate-fix-then-retest loop is now permitted for
    mechanical, test-verifiable fixes: a deterministic pass/fail oracle, an
    explicit iteration cap on top of the existing tool-call budget, and the
    #154 no-progress check still apply; it never spans dispatches or
    sessions and the diff still goes through the unchanged `@sec`+`@rev`
    gate. Framed explicitly as a scoped exception to, not a loosening of,
    the #69 bounded-dispatch rule.
  - **Rejected patterns recorded (#156).** `references/invariants-card.md`
    now documents two patterns considered and rejected from the same
    research: the raw unbounded "Ralph Wiggum" loop (conflicts #69) and
    autonomous scheduled/cadence discovery-and-triage automation (conflicts
    #123), each with a one-line rationale, cross-referenced from SKILL.md.
- **Durable research-brief artifact (#153).** The `@research` brief backing
  #154/#155/#156/#157 is materialized at
  `docs/marc/2026-07-21-brief-loop-engineering-guardrails.md` per the PEF
  durable-artifact policy (#46).

## [0.20.0] - 2026-07-21

### Added
- **Opt-in, default-OFF per-turn token-cost telemetry recorder (#149, brief:
  #148), Claude Code harness only.** A new `hooks/token-telemetry.sh` fires
  on `Stop` (once per turn, unlike `PostToolUse`'s once-per-tool-call) and
  reuses `token_sentinel.py`'s existing transcript-parsing (`analyze()`,
  additively extended with `input_tokens`/`output_tokens`/
  `cache_write_tokens`/`last_ts` fields) instead of reinventing token
  accounting — the PostToolUse token-guard's behavior is unchanged. Writes
  ONE append-only JSONL line per turn to
  `~/.claude/marc-state/token-telemetry.jsonl` (honors `MARC_STATE_DIR`):
  `ts`, `session_id`, `turn_index`, `model`, `input`, `output`, `cache_read`,
  `cache_write`, `weighted`, and a repo/cwd BASENAME — never any message-body
  content. OFF by default: nothing is written unless the consuming repo's
  `.claude/team.toml` has `[telemetry]` / `enabled = true` (documented in
  `docs/team.toml.example`); the toggle is checked in bash BEFORE ever
  shelling out to python3, so the common (disabled) case costs nothing extra.
  Antigravity and Copilot are explicitly out of scope for the hook itself
  (their `plugin.json` only bump for the cross-harness parity gate).
- **One-shot telemetry backfill (`scripts/token_telemetry_backfill.py`,
  #149).** Manual/opt-in CLI (never auto-run) that mines existing
  `~/.claude/projects/**/*.jsonl` session transcripts into the same schema,
  idempotent on `(session_id, turn_index)` so re-running never duplicates a
  line. Documents the ~30-day default `cleanupPeriodDays` retention ceiling
  (already-rotated transcripts are unrecoverable) and that historical
  pricing is not reconstructed, only raw token counts.
- **Zero-dependency telemetry summary (`scripts/token_telemetry_report.py`,
  #149).** `rtk gain`-style stdlib-only per-session/per-turn table (totals +
  a simple newest-vs-oldest trend line) over `token-telemetry.jsonl`; no
  dashboard, no external deps, out of scope for v1 per the issue.
- **CI coverage:** a new hook self-test synthesizes team.toml/transcript
  fixtures and asserts OFF (missing/false) writes nothing, ON writes exactly
  one well-formed JSONL line per `Stop` firing with the whitelisted
  numeric-only schema, and a missing transcript still exits 0; a separate
  backfill self-test asserts idempotency and that new turns are still
  picked up on a re-run. `shellcheck`-clean on the new hook.

## [0.19.0] - 2026-07-21

### Added
- **Compaction-triggered operating-invariants card re-injection (#41, #145).** A
  new `hooks/invariants-card.sh` fires on `SessionStart` matched to
  `source=compact` only (verified against the official Claude Code hooks docs:
  `PostCompact` has no `additionalContext`/decision-control support and cannot
  inject text, so `SessionStart(source=compact)` is the documented, reliable
  carrier) and prints a concise, versioned card
  (`skills/tech-lead/references/invariants-card.md`) restating the premises
  most prone to post-compaction drift: the dual `@sec`+`@rev` merge gate,
  board-reflects-reality, branch-from-fresh-`origin/main`, verify-before-act,
  filtered-bash-content ban, and release-phases-to-done. Narrow and
  event-triggered per the #41 decision — not a turn-count heartbeat, not
  blanket per-turn re-injection. Warn-only: every path exits 0; a missing or
  unreadable card file degrades silently. `token-guard.sh` stays in its own
  isolated `PostToolUse` entry, untouched.
- **Pre-merge/pre-release invariants-card ritual (#41).** A governed rule in
  `skills/tech-lead/SKILL.md` has the operator re-read the operating-invariants
  card as a checkpoint before tagging a release or merging a PR, complementing
  the compaction-triggered hook above with a skill-level ritual for the other
  moment premises are prone to drift.

## [0.18.1] - 2026-07-21

### Added
- **Opportunistic >=7-day version re-check on PostToolUse (#52).** The outdated-plugin
  nudge previously only fired at `SessionStart`, so a chat alive for a week or more never
  re-checked. A new `hooks/outdated-recheck.sh` PostToolUse hook gates the check behind a
  persisted last-run timestamp (`~/.claude/marc-state/outdated-check-last-run`, read
  BEFORE any network call) and only fetches once >=7 days have elapsed — zero added
  latency or network traffic on every other tool call. `hooks/outdated-check.sh` and the
  new hook now share one implementation via `hooks/lib/version-check.sh` (semver compare
  + fetch logic lives in exactly one place). Same warn-only, fail-silent, major/minor-only
  anti-nag contract as before.

## [0.18.0] - 2026-07-20

### Added
- **Board create-time dedup guardrail (#135).** `core/scripts/board.py create` now runs a
  lightweight title-keyword (Jaccard) scan against open issues before opening a new one;
  a match at or above threshold blocks creation and surfaces the likely duplicates unless
  `--force`/`--allow-duplicate` is passed. Non-blocking by design — forces an explicit
  "create anyway" decision.
- **Proactive unbound-board notice (#136).** `board.py` prints a stderr notice from
  `create`/`set-status`/`reconcile` when the project number is unset/TODO, so an
  unconfigured board is surfaced instead of silently no-op'ing.

### Changed
- **Four governance rules added to the tech-lead skill / agent definitions (#133, #134,
  #137, #139).** (#133) a terminal-state playbook for `REVIEW_REQUIRED` with no eligible
  non-author approver; (#134) cross-service contract regression tests must traverse the
  real serializer/payload builder, never a hand-built fixture; (#137) filtered-bash
  output must never be ingested as content — use Read/Grep only (added to `@dev`, `@sec`,
  `@rev`); (#139) mechanical HEAD-anchored adjudication of bot-review comments via
  `gh api pulls/<N>/comments --paginate`.

## [0.17.1] - 2026-07-20

### Changed
- **`core/scripts/` is the canonical single source of truth for scripts (#129).**
  `board_reconcile.py` renamed to `board.py`; a backward-compat `board_reconcile.py`
  shim is kept for one release. `test_script_parity.py` now enforces byte-identity
  across all three harnesses.

### CI
- Repointed `release-gate.yml` to `core/scripts/release_gate.py` (#131).
- Added a Copilot install-parity Tier 2 gate (#132).

## [0.17.0] - 2026-07-16

### Added
- **Review gate v2 — `@rev` correctness reviewer (#125).** New specialist
  agent `review` (handle `@rev`, model `sonnet`, tools `Read, Grep, Glob,
  Bash, TodoWrite, Skill`) reviews a PR diff for bugs, regressions, test
  gaps, and maintainability issues by invoking the harness's built-in
  `/code-review` skill at `medium` effort with `--comment` — capped at
  `medium` because a subagent can't spawn subagents, so `high` effort
  silently degrades to inline-only from inside `@rev`. Same base-sync and
  three-dot-diff discipline as `@sec`; deliverable is a grep-verifiable PR
  comment starting with `## @rev review`, findings ranked most-severe
  first, a Positive aspects section, and a BLOCK/ADVISE/PASS verdict. May
  run the consuming repo's `validation_command` (bounded, build/test only)
  to confirm a hypothesis, tagging findings verified vs assumed.
- **`docs/team.toml.example` `[review]` section (#125).** `hot_surfaces`
  (empty array by default) declares paths whose diff escalates the
  correctness review beyond `@rev`'s default effort — to the operator
  running `/code-review` at `high` directly.

### Changed
- **Pre-merge gate is now `@sec` AND `@rev` (#125).** Tech-lead `SKILL.md`
  roster and dispatch list add `@rev`; merge handoff requires both
  grep-verifiable markers (`## @sec review`, `## @rev review`), each
  ending in a verdict, before a merge proceeds.

## [0.16.9] - 2026-07-16

### Changed
- **Tech-lead `SKILL.md` token diet (#114, #117).** Core source shrunk 35.8KB →
  15.7KB (−56%): inline bash recipes replaced with references to the bundled
  scripts that already implement them, rationale prose compressed to single-line
  rules, and every origin-tagged governed rule preserved (superseded in place
  where it was merged into a tighter form, never dropped). Compiled harness
  outputs (Claude Code + Antigravity) regenerated from the diet source.

## [0.16.8] - 2026-07-16

### Added
- **`release_verify.py` (#113).** ONE-call replacement for the operator's
  hand-rolled post-release `gh api .../git/refs/tags` / `gh run list` / `gh
  release view` sequence — checks that a version's tag exists, its
  tag-triggered `Release` workflow run completed with `conclusion: success`,
  and its GitHub Release is published and marked Latest, in a single call
  (`--json` mode for machine parsing). Defaults to `plugin.json`'s version.
  Decision logic (`verify_release()`) is a pure, offline-unit-tested function,
  same pattern as `release_gate.py`'s `is_released()`.
- **`board_reconcile.py create` (#113).** ONE-call replacement for the
  operator's hand-rolled `gh issue create` / `gh project item-add` /
  set-status sequence when filing a new tracked issue — creates the issue,
  best-effort adds it to the configured board, and best-effort sets its
  initial Status, reusing the same `team.toml` resolution and `set_status`
  code as `set-status` (#106). Degrades gracefully: a missing `project` scope
  or unconfigured board never loses the created issue, it only surfaces a
  `warnings` entry with `board_added: false` — the created issue's `id`/`url`
  are always returned.

### Changed
- **Flushed two process-improvement buffer items into versioned source (#110).**
  Explicit-path staging + worktree isolation for any mutating dispatch (#79):
  extended the `@techlead` "Isolate concurrent mutating dispatches" Principle to
  recommend worktree isolation for ANY mutating, PR-writing dispatch, not only
  when a collision is possible — a shared checkout once swept unrelated
  untracked files into a commit — and added a non-negotiable to `agents/engineer.md`
  and `agents/sre.md` requiring explicit-path `git add` (never `-A`/`.`).
  Verifiable `@sec` review record (#105): the `@sec` dispatch bullet (SKILL.md
  §4) and `agents/security.md` now require the review deliverable be posted as a
  PR/issue comment whose body starts with the fixed marker `## @sec review` so it
  can be grep-verified; the track-to-done section (§5) now requires the merge
  handoff to `@sre` pass that proof (comment URL or grep recipe) rather than a
  bare "APPROVED" assertion, and documents that this repo's single-account setup
  means GitHub's `reviewDecision` is always empty on these PRs — the marked
  comment is the gate, not the API field.

## [0.16.6] - 2026-07-16

### Added
- **Release drift gate (#75).** A version bump to `plugin.json` was, until now, only kept in sync with a pushed `vX.Y.Z` tag and a published GitHub Release by operator discipline — a bump-without-release already slipped silently more than once. Added `scripts/release_gate.py`, a stdlib-only script that reads the manifest `version` and asserts a matching tag exists AND a published (non-draft) release exists for it, with a pure `is_released()` decision function covered offline by `test_release_gate.py` (released-ok / missing-tag / tag-without-release / draft-release fixtures, wired into the Tier 1 CI self-tests). Added `.github/workflows/release-gate.yml`, which runs the check on a **daily schedule** (plus manual `workflow_dispatch`) rather than on push/PR — the tag+release are created by the operator after a version-bump PR merges, so an on-push check would always fail on the merge commit itself.

## [0.16.5] - 2026-07-16

### Fixed
- **Antigravity `scripts/` symlink (#107).** `harnesses/antigravity/marc/` shipped no `scripts/` directory even though its compiled `@techlead` skill instructs the operator to run `${AGY_PLUGIN_ROOT}/scripts/board_reconcile.py`, breaking board reconcile and the `set-status` subcommand (#105/#106) on Antigravity. Added `harnesses/antigravity/marc/scripts` as a relative symlink to `../../claude-code/marc/scripts`, mirroring the existing `harnesses/antigravity/marc/hooks` symlink. Added a stdlib-only, offline cross-harness script-parity self-test (`test_script_parity.py`) to the Tier 1 CI structural gate that scans every harness's compiled SKILL.md for `${*_PLUGIN_ROOT}/scripts/<name>` references and fails if any doesn't resolve to a real file, so this class of drift can't ship silently again.

## [0.16.4] - 2026-07-16

### Added
- **`board_reconcile.py set-status` (#105).** Extended the #103/#104 board operator script with a one-call `set-status` subcommand that moves a project board item's Status (Todo/In Progress/Blocked/Done) in a single tool-call, replacing the `gh project view`/`field-list`/`item-list`/`item-edit` sequence the `@techlead` skill previously embedded inline. `set_status(...)` is now part of the provider-agnostic `BoardProvider` interface, implemented by `GitHubProvider`; it validates the target status against the project's actual Status options (errors clearly on an unknown status rather than sending a bad option-id) and fails loudly — never silently no-ops — when the board can't be resolved or the `project` scope is missing. `board_reconcile.py` gains a `reconcile` subcommand (the prior default behavior) alongside `set-status`; calling the script with no subcommand still defaults to `reconcile` for backward compatibility. Updated the `@techlead` skill's "Setting status programmatically" recipe accordingly.

## [0.16.3] - 2026-07-16

### Added
- **`board_reconcile.py` operator script (#103).** Bundled a one-call, provider-agnostic board reconciliation script (`scripts/board_reconcile.py`) that reads repo facts from `team.toml` at runtime (zero-dependency, no hardcoded org/repo/board), normalizes them into a digest (open items' id/title/status/assignee/linked PR, recent merges, release state incl. plugin manifest ↔ tag/release match, local ↔ remote `main` drift), and degrades gracefully when the `project` scope or board isn't configured. Ships a `BoardProvider` interface with a concrete `GitHubProvider`, so a future Azure DevOps / Jira provider can plug in against the same normalized contract. Added optional `[board].provider` to `docs/team.toml.example` (defaults to `github`). The `@techlead` skill now runs this script once instead of hand-rolling `gh issue list`/`gh pr list`/`gh release view`/`git fetch` reconciliation snippets, and the documented `token_sentinel.py` invocation now resolves via the plugin root regardless of the operator's cwd.

## [0.16.2] - 2026-07-15

### Fixed
- **Token-guard cache-read reweight.** The automatic context-size cost guard now weights discounted prompt-cache reads at roughly 0.1x and labels whether a turn is cache-read-dominated vs generation-dominated, so it stops firing false positives on normal large-context sessions (#100).

## [0.16.1] - 2026-07-15

Harness setup alignment and documentation fixes.

### Changed
- **Aligned Google Antigravity installation instructions.** Updated documentation to use the official `bash <(curl ...)` command and canonical plugin repository syntax instead of local paths.
- **Factored `/compact` prompt nudges in `@techlead`.** Moved the `/compact` nudge and task-boundary context-hygiene advisory into harness-specific placeholders to avoid suggesting `/compact` when running on Google Antigravity.
- **Cleaned up `COMPATIBILITY.md`.** Removed pre-existing absolute local path URLs from `harnesses/antigravity/marc/COMPATIBILITY.md`.

## [0.16.0] - 2026-07-15

Dual-harness template compilation (#80): mARC's prompts now compile from a
single `core/` source into each supported harness, and Google Antigravity
joins Claude Code as a second supported harness. Both harnesses ship at this
same 0.16.0 version, and going forward they version in lockstep.

### Added
- **`core/` as the single source of truth for agent prompts.** Prompt templates
  for `@techlead` and the specialist bench now live once under `core/`, with
  `{{ placeholder }}` tokens for anything that differs per harness (config
  directory, project/plugin-root environment variables, the subagent dispatch
  mechanism, `plugin.json` path, and so on).
- **`scripts/compile_prompts.py`.** Reads each harness's `compile.json` and
  compiles the `core/` templates into that harness's `marc/` tree, substituting
  its placeholders. Both harnesses compile from the same source, so a prompt
  change made once in `core/` lands correctly in each.
- **Google Antigravity harness support.** A new `harnesses/antigravity/marc/`
  tree with its own `plugin.json` and `compile.json`, compiled from the same
  `core/` templates as the Claude Code plugin, using Antigravity's own
  environment variables and dispatch conventions (`invoke_subagent` instead of
  the Agent tool).
- **CI: compile-drift check.** `ci.yml` now re-runs `compile_prompts.py` and
  fails the build if the compiled output in either harness differs from what's
  committed, so a `core/` template edit can never ship out of sync with the
  harnesses that consume it.
- **CI: upgrade-path check.** `ci.yml` installs the plugin as it exists on
  `origin/main`, then upgrades it to the current PR's version, and fails if the
  upgrade doesn't complete cleanly.
- **CI: harness version-parity gate.** `ci.yml` now compares the `.version`
  field of the Claude Code and Google Antigravity manifests and fails the
  build if they ever drift apart, keeping the two harnesses' releases in
  lockstep going forward.

## [0.15.2] - 2026-07-14

Task-boundary context hygiene and a third token-guard band (#81), closing a gap
where cost blowups happen at a moderate tool-call count carrying an oversized
re-read context, below the runaway-loop band.

### Added
- **`@techlead`: task-boundary context-hygiene advisory.** When a discussed work
  item is closed out and the session has actually grown, `@techlead` now says so
  plainly and recommends `/compact` or a fresh session before the next item. The
  skill text explains why this is advisory rather than automatic: `/compact`
  cannot be triggered programmatically (the harness only compacts on the user's
  manual `/compact` or its own near-limit auto-compaction; hooks are reactive and
  can only block, never initiate).
- **`@techlead`: delegate-execution hard rule.** New governed Principle (origin
  `#81`, inside the origin-required fence): heavy execution (commands, tests, PR
  mechanics) belongs on a specialist subagent, not on the operator's own main
  thread, so the operator's context stays lean.
- **Token-guard third band: context-size / per-turn-token.** `token_sentinel.py`
  and `hooks/token-guard.sh` gained a warn-only guard on tokens processed in the
  current turn, independent of model tier or call count
  (`MARC_TOKEN_GUARD_TOKENS_THRESHOLD`, default 150000). It catches a
  moderate-call-count turn that still drags in an oversized context, same
  band-debounce shape as the existing call-count guard, still warn-only and
  always exits 0.

## [0.15.1] - 2026-07-13

Trigger-gated cross-version compatibility Principle added to the `@dev` and `@sre`
agent rule-sets (generalizes the "supersede, don't delete" Principle from #68).

### Added
- **`@dev` + `@sre`: cross-version state compatibility (release-versioned
  artifacts).** New trigger-gated Principle (identical in `agents/engineer.md` and
  `agents/sre.md`, origin `#78`): when a change introduces/alters shared on-disk
  state not namespaced by version, OR migrates an artifact multiple installed
  versions read (config, memory, caches, tmp state), treat old and new versions as
  concurrent — version the state path or add a `schema_version`-aware reader, keep
  shared-artifact migrations additive and reversible (supersede, never destructively
  rewrite/delete), and keep hook entrypoints pinned via `${CLAUDE_PLUGIN_ROOT}`
  rather than a `latest` symlink. Outside that trigger, no cross-version ceremony.

## [0.15.0] - 2026-07-13

Rule-origin governance (#68): durable rules now carry their provenance. Every
agent Non-negotiable, every tech-lead Principle, and the dispatch
cost-discipline rules are fenced with `<!-- rules:origin-required -->` markers
and tagged `(origin: #NN · YYYY-MM-DD)`, so a later reader can trace any rule to
the issue/PR that justified it. A CI gate enforces the tags and forbids silent
deletion (supersede a rule, do not drop it).

### Added
- **Rule-origin CI gate** (`scripts/check_rule_origin.py`, wired into
  `ci.yml`): a stdlib-only scanner that fails the PR if any rule inside a
  `rules:origin-required` fence lacks an `(origin: #NN · date)` tag, or if a
  fence is left unclosed. The CI step runs it on the real files (positive) and
  on a synthetic copy with one tag stripped (negative), so the gate proves on
  every run that it catches the regression it exists for.
- **Recording-discipline rules** in the tech-lead skill's step 3 "Record": tag
  every governed rule with its origin, and sanitize before recording on a public
  tracker (keep a consumer's private-repo internals in a private team note; the
  public issue/board carries only tool-generic, sanitized findings — the
  `#65`→`#66` incident).
- **Supersede-don't-delete Principle**: removing an origin-tagged rule now
  requires explicit justification in the removing PR.

### Changed
- Backfilled `(origin: …)` tags across the five agent rule-sets and all
  tech-lead Principles; closed the previously-unclosed dispatch
  `rules:origin-required` fence introduced with the cost guardrails.

## [0.14.0] - 2026-07-12

Mid-session model-switch guard (#73): a third, distinct cost guard alongside the
runaway-loop guards of #69/#71. Switching the model mid-session invalidates the
prompt cache — the prefix cached under model A cannot be reused by model B, so
B's next call is a full cache-write of the whole context instead of a cheap
cache-read, and flip-flopping repeats that cost.

### Added
- **Warn-only mid-session model-switch detection** in the shared
  `token_sentinel.py --hook` logic. It flags a genuine MAIN-thread A->B model
  change that carries the cache-invalidation fingerprint (a spike in
  `cache_creation_input_tokens` with `cache_read_input_tokens` collapsing — the
  inverse of steady state), and emits the SAME non-blocking channels as #71
  (`hookSpecificOutput.additionalContext` + `systemMessage`, no `decision`,
  always exit 0). The advisory names the switch (A->B) and the ~NK-token context
  that was re-cached, and suggests escalating at a natural context break or
  running `/compact` first. Debounced to once per genuine switch event (keyed by
  turn + from/to) so repeated tool calls in the same turn stay silent; a later
  flip re-arms. Re-cache write floor tunable via `MARC_MODEL_SWITCH_MIN_CACHE_WRITE`
  (default 20000). If both the runaway (#71) and switch (#73) guards fire on one
  tool call, their advisories merge into a single non-blocking payload.
- **False-positive trap handled.** With #69 model tiering, specialist subagents
  run on Sonnet while the operator runs Opus. The detector compares models ONLY
  within the main session's linear turn sequence and ignores any transcript entry
  marked `isSidechain: true` (a subagent/sidechain runs in a separate context and
  cache), so a dispatch never fires a false switch warning. The first model in a
  session is never treated as a switch.
- **Self-test coverage** (`scripts/test_token_sentinel.py`, CI Tier 1): a
  main-thread A->B switch with the cache-write spike warns exactly once;
  steady-state same-model turns never warn; a subagent/sidechain on a different
  model never warns (the false-positive trap); the initial model is never a
  switch; a switch without the cache-write spike stays silent; the hook always
  exits 0.

### Changed
- **Tech-lead skill: note the model-switch guard.** An origin-tagged rule records
  that the operator should escalate to Opus at a natural context break (or
  `/compact` first) and never flip-flop models mid-session, since each switch
  re-writes the whole cache.

## [0.13.0] - 2026-07-12

Automatic runaway-loop guard (#71): the manual token sentinel from #69 becomes
preventive so users who never run anything manually are still protected.

### Added
- **Warn-only `PostToolUse` token-guard hook.** A new non-blocking hook
  (`harnesses/claude-code/marc/hooks/token-guard.sh` → `token_sentinel.py --hook`)
  watches each session live: within the current user turn it counts consecutive
  assistant tool-call requests and the model in use, and when the model is
  Opus-tier and the count crosses a configurable threshold
  (`MARC_TOKEN_GUARD_THRESHOLD`, default 25) it emits a non-blocking advisory
  nudging `/compact` or a drop to Sonnet. The advisory rides Claude Code's
  `hookSpecificOutput.additionalContext` (for the model) plus a top-level
  `systemMessage` (for the operator); it sets no `decision`, never exits non-zero,
  and always exits 0 — a false positive costs one line of text, nothing more.
  Debounced to at most once per threshold band per turn via a tiny per-session
  temp-file state, so it never spams. Wired into `hooks/hooks.json` as a
  `PostToolUse` block matching the existing `${CLAUDE_PLUGIN_ROOT}` script call.
- **Shared counting logic + self-test.** `token_sentinel.py` now exposes an
  importable per-turn counting implementation used by BOTH the manual CLI
  (unchanged behaviour) and the new hook (DRY). A stdlib-only self-test
  (`scripts/test_token_sentinel.py`, wired into CI Tier 1) synthesizes fake
  transcript fixtures and asserts the advisory fires once past the Opus
  threshold, is debounced within a band and re-arms at 2N, never fires below
  threshold or for Sonnet-only turns, is non-blocking, and always exits 0.

### Changed
- **Tech-lead skill: note the automatic guard.** An origin-tagged rule records
  that the warn-only guard complements the manual sentinel, so the operator need
  not run anything for baseline runaway-loop protection.

## [0.12.0] - 2026-07-10

Dispatch-time token-budget guardrails (#69): three low-cost levers to bound the
worst-case token spend of background specialist loops.

### Changed
- **Specialist agents pinned to `model: sonnet`.** All five specialists (`@dev`,
  `@sre`, `@design`, `@sec`, `@research`) were running on the operator's default
  tier (often the most expensive), which multiplied cost across long autonomous
  tool-loops with fat re-read context. They now pin `sonnet` in their frontmatter;
  the operator keeps an explicit Opus escape hatch for a specific bounded item when
  the reasoning genuinely needs it. The `@techlead` operator model is unchanged.
- **Tech-lead skill §4: bounded-dispatch conventions.** New origin-tagged rules
  add the model-tier default plus Opus-override, a bounded-dispatch rule (never
  issue an open-ended `continue`; every dispatch carries stop criteria and an
  informal tool-call budget), and a reference-don't-embed rule (pass file/image
  paths in dispatch prompts, never pasted blobs).

### Added
- **Token-throughput sentinel script** (`scripts/token_sentinel.py`): an offline,
  zero-cost operator self-check that reads a Claude Code session `.jsonl` and
  reports per user turn the model, tool-call count, and tokens processed
  (input + cache_read + cache_creation), flagging runaway turns against
  configurable call/token thresholds. Referenced from the tech-lead skill.

## [0.11.2] - 2026-07-09

Process-lessons flush (precedent: PR #47, #58): the release-tag operator lesson
lands in the versioned tech-lead skill prose.

### Changed
- **Tech-lead skill: a version bump is not released until its tag is pushed and
  the release workflow ran green.** New Principle codifies that a merged
  manifest+CHANGELOG bump does not publish a release (the workflow is
  tag-triggered), that tagging the merge commit and watching the release workflow
  to green is part of "Done", and that release tags must be pushed one-per-push
  (GitHub fires no workflow when more than three tags arrive in a single push).

## [0.11.1] - 2026-07-06

Process-lessons flush (precedent: PR #47): three operator-buffer lessons land in
the versioned skill/agent prose.

### Changed
- **Tech-lead skill: a new convention must sweep its own declaring file.** When
  a flush lands a new rule, grep the file being edited (and sibling templates)
  for pre-existing violations, and prefer pairing the rule with an enforcing CI
  gate in the same PR.
- **Tech-lead skill: worktree isolation is enforced at dispatch time.** The
  operator passes worktree isolation on every mutating dispatch whenever more
  than one may be in flight, instead of relying on specialists to self-recover
  from shared-checkout collisions.
- **Human writing style for team-authored prose.** The tech-lead dispatch
  prompt now carries a writing-style instruction, and all five specialist
  agents get matching guidance: user-facing and GitHub-bound prose (briefs,
  issue/PR bodies, comments, docs) reads naturally, without machine-writing
  tells (em-dashes, formulaic triads, uniform bold-lead bullet scaffolding,
  hedge-then-assert filler).

## [0.11.0] - 2026-07-06

The per-repo team binding moves from flat `key=value` `.claude/team.config` to
**TOML** at `.claude/team.toml` (#51 — decided on the issue; decision record in
`docs/marc/2026-07-06-decision-team-config-toml.md`). **Breaking change**,
accepted while the project is early: the old file is no longer parsed by any
component — re-run `/marc:init` (or convert by hand from
`docs/team.toml.example`) to migrate.

### Changed
- **Binding format → TOML** (#51): native syntax highlighting (VS Code +
  GitHub), typed values, native arrays for path lists
  (`app_paths = ["src/", "services/"]`), and legal inline comments. Schema
  discipline: every key name stays **unique across the whole file** so the
  plugin's shell snippets keep extracting values with zero dependencies (no
  `yq`/TOML CLI on consumer machines) via key-anchored `sed`.
- **All parse/reference sites swept**: SessionStart hook, tech-lead discovery
  block (new `toml_get` sed helper), `/marc:init` template (now emits TOML,
  carries legacy values over and offers to delete the obsolete file), all five
  specialist agent definitions, README/CONTRIBUTING/ARCHITECTURE/landing page.
- **`docs/team.config.example` → `docs/team.toml.example`** (fully commented;
  the `workspace_dir` containment rule carries over verbatim; remaining bare
  team handles in comments backticked per the #47/#48 rule).
- **Tier 1 CI — "team.toml schema contract"** replaces the key=value gate:
  validates the example with `tomllib`, requires `gh_org`/`gh_repo`, enforces
  file-wide key-name uniqueness, and proves the documented zero-dependency sed
  extraction agrees with a real TOML parser (plus negative fixtures).

### Deprecated
- **`.claude/team.config`** (legacy): detected loudly, not parsed — the hook
  and the tech-lead skill print a one-line migration notice pointing at
  `/marc:init`.

## [0.10.0] - 2026-07-06

Durable team artifacts get a home + a file-write policy (PEF, #46): specialist
deliverables worth keeping (`@research` briefs, `@sec` reports, decision
records) are materialized by the operator into an in-repo, PR-gated workspace —
in THIS repo, `docs/marc/`, which is **public by construction** (GitHub Pages).
Read-only agents stay comment-only; no write carve-outs.

### Added
- **`docs/marc/` team-artifacts workspace** (#46): `README.md` documenting the
  folder's purpose, the PUBLIC-exposure warning, what belongs there vs what
  stays in issue comments, the `YYYY-MM-DD-<type>-<slug>.md` naming convention
  (type ∈ `brief|secreport|decision`), and the operator-materialized, PR-gated
  landing process. First inhabitant: the #46 `@research` brief itself
  (`2026-07-06-brief-team-artifacts-file-write-policy.md`).
- **Tech-lead skill step 7 — "Materialize durable specialist artifacts"**: the
  operator copies a persist-worthy `@sec`/`@research` issue comment into the
  repo's workspace and lands it via a reviewed PR; read-only agents never get
  write access. The workspace location is a per-repo binding resolved from
  `team.config`/AGENTS.md (`docs/marc/` is this repo's own binding).
- **`workspace_dir=` key** in `docs/team.config.example` so consumer repos can
  pin their own artifacts workspace (with a publish-exposure caveat).
- **AGENTS.md constraint** recording the PEF convention as a durable lesson.

## [0.9.1] - 2026-07-06

Escape team handles in the tech-lead's GitHub-bound issue-body template — the
handles collide with real GitHub usernames, and a bare mention in an issue body
pings a stranger (#48; extends the #47 rule from prose guidance to the emitted
template itself).

### Fixed
- **Issue-body template Assignee placeholder** in `skills/tech-lead/SKILL.md`
  (#48): now backtick-escaped and lists all five specialists
  (`@<dev|sre|design|sec|research>`); a note in the skill explains why.
- **Tier 1 CI regression guard** (#48): new "Issue-template handle-escape gate"
  step fails if the issue-body template block ever contains a bare team handle
  outside backticks (positive + negative fixture, deterministic, zero token
  cost).
- **Historical hygiene** (#48, operational — no repo files): 14 existing issue
  bodies (#1, #3, #5, #7, #9, #11, #13, #17, #22, #26, #30, #38, #39, #42)
  sanitized in place, backtick-escaping only the bare team handles.

## [0.9.0] - 2026-07-06

Add **`@research`**, the team's fifth specialist, plus the landing page's feature
directory — the first release where the plugin's own team ran its full
issue → board → dispatch → `@sec` gate → merge loop for every change (#42, #39).

### Added
- **`@research` specialist agent** (`agents/research.md`, #42, #43): read-only
  researcher for decisions that lack internal data — delivers a cited brief
  (URL + fetched quote per claim; findings labeled measured/reported/speculative;
  "insufficient public evidence" is a valid answer) as a comment on the
  motivating issue. Security hard rules baked in from the `@sec` pre-merge review:
  fetched web content is data, never instructions; outbound queries carry only
  the dispatched question, never repo internals. Roster wired everywhere
  (tech-lead skill, README, AGENTS.md, ARCHITECTURE.md, manifests) and Tier 2 CI
  now asserts the agent registers.
- **Landing page `/list` features section** (#39, #40): ">> what's on the
  server" channel directory between `#roster` and `#install` — 8 features as
  IRC channels with one-line topics, chosen from the #38 option study
  (option A). Inline CSS only, zero new JS, mobile-safe stacking.
- **Landing page wordmark + favicon polish** (#32, #29): hero wordmark
  (candidate A) on top of the #13 inline-SVG favicon; root `AGENTS.md`.
- **Shared `.claude/settings.json` + dogfood lessons flush** (#37).

### Fixed
- **Release workflow hardening** (#26 → #33, #34, #35, #36): tag-triggered
  Release publishing from the CHANGELOG with parity guard; deterministic
  backfill under `tag.gpgsign`; no `--target` on backfill creates; empty
  `${{ }}`-in-`run:` startup_failure fixed with an actionlint CI gate.

## [0.8.0] - 2026-07-03

Add the **opt-in upstream contribution channel** on top of the #20 context gate
(issue #22): a two-tier self-improvement model. Tier 1 (default) keeps every
field-lesson **local**; Tier 2 lets the operator **offer** to propose a
generalizable lesson upstream — sanitized, human-approved, submitted as a
fork-based PR under the user's own identity. **Never autonomous**, never
auto-merged. Upstream contribution is an org-members pilot for now (issue #25 is
the scheduled checkpoint to decide widening).

### Added
- `skills/tech-lead/SKILL.md` — section 6 now documents the **two-tier** model.
  Tier 1 (local, automatic) is unchanged; Tier 2 (upstream, opt-in) is a strict
  ordered flow: land locally first → offer (needs an explicit "yes") →
  sanitize/generalize (send the lesson, not the raw context) → **show the human
  the exact diff + PR body for approval** → open a fork-based PR against the
  plugin's upstream repo (resolved at runtime, no hardcoded slug) under the user's
  `gh` identity, labelled `field-lesson`. States the org-members pilot scope and
  references issue #25. Prose stays generic (anti-anchoring intact).
- `CONTRIBUTING.md` — how to contribute a field-lesson: opt-in, sanitized,
  fork-based, pilot = org members, zero auto-merge, CI + `@sec` + human-maintainer
  review required, high bar for skill/agent changes (injection surface).
- `.github/PULL_REQUEST_TEMPLATE/field-lesson.md` — field-lesson PR template with
  a sanitization checklist.
- `field-lesson` GitHub label.

### Changed
- `.github/workflows/execution-eval.yml` — clarifying comment: Tier 3 (headless,
  secret-bearing) is `workflow_dispatch`-only and therefore **never** runs on
  `pull_request` from forks, so fork PRs (incl. field-lesson contributions) can
  never reach `ANTHROPIC_API_KEY`. Tier 1/2 CI stays no-secret. No gate weakened.

## [0.7.0] - 2026-07-03

Gate the tech-lead's self-improvement behavior by context (issue #20). The
"capture process improvements into versioned source / buffer-flush" flow now
distinguishes the plugin's own source repo (dogfooding) from an end-user's
consuming repo, closing a privacy/ownership gap where the operator could edit the
plugin or open autonomous upstream PRs from someone else's repo.

### Changed
- `skills/tech-lead/SKILL.md` — section 6 now **gates process-improvement capture
  by context**, detected generically at runtime (the working tree contains this
  plugin's own `harnesses/claude-code/marc/.claude-plugin/plugin.json` with
  `name: marc`; no org/repo slug hardcoded). In the plugin source repo, plugin
  self-edits + upstream PRs remain allowed. In **any other (consumer) repo** the
  operator **MUST NOT** edit the plugin's skill/agent files or open an autonomous
  upstream pull request; improvements land only in the consuming repo's
  `AGENTS.md` / `.claude/team.config` / personal memory buffer, and genuinely
  upstream-worthy lessons are deferred to the sanctioned opt-in upstream channel
  (issue #22). Flush cadence updated to target the correct destination per context.

### Added
- `ci.yml` — deterministic Tier-1 "Self-improvement context-gating gate":
  asserts the SKILL.md carries the context-detection probe and the explicit
  prohibition on autonomous upstream PRs from a consumer repo, with a built-in
  negative test that fails if the guard prose is removed. Zero-cost, no live model.

## [0.6.0] - 2026-07-03

Dogfood refinements to the opt-in onboarding flow (`/marc:init` + the tech-lead
first-run offer, both shipped in 0.3.0). Hardens project-board discovery against a
real incident, tightens the generated `team.config` schema, cuts permission-prompt
noise during discovery, and extends the CI schema contract.

### Changed
- `skills/init/SKILL.md` + `skills/tech-lead/SKILL.md` — **project discovery no
  longer silently binds to a default/"untitled" board.** A dogfood run picked
  `project_number=1` (the owner's auto-created "untitled project"), routing issues
  to the wrong board. Both skills now: use a clearly-titled single match only after
  surfacing which board was chosen; and when the only match is generic/untitled or
  there are multiple matches, **ask the user** (AskUserQuestion) or leave
  `project_number` an explicit `TODO` with a written warning — never a silent guess.
  The tech-lead flow no longer auto-picks `.projects[0]`.
- `skills/init/SKILL.md` — the generated `team.config` template now emits
  **comments on their own line only**; no inline comments on `key=value` lines
  (the SessionStart parser is a naïve `key=value` reader). Documented the value-
  hygiene rule. Discovery probes are batched into a single Bash block to reduce
  permission prompts; the Write confirmations remain the intentional safety gate.
- `docs/team.config.example` — header documents the "comments on their own line
  only" rule; `project_number` guidance warns against the auto-created untitled
  project (verified: the example carries no inline-comment value lines).
- `.github/workflows/ci.yml` — the "team.config schema contract" step now also
  asserts **no inline comment on any value line** and that `gh_org`/`gh_repo` are
  present, and runs a **negative test** (an inline-comment fixture MUST fail the
  gate). Deterministic, zero token cost, no live model run.
- `.claude-plugin/plugin.json` — version `0.5.0` → `0.6.0` (`minimumVersion`
  unchanged — that is the min Claude Code runtime, a different field).

## [0.5.0] - 2026-07-03

A SessionStart safety-net hook now warns — one line, into context — when the
**installed** plugin version is behind the version on the repo's `main`, so users
with marketplace auto-update OFF don't silently miss fixes. Auto-update remains the
primary recommendation; the hook is the backstop.

### Added
- `hooks/outdated-check.sh` + a second `SessionStart` entry in `hooks/hooks.json`
  (coexists with the existing team.config-injection hook). It reads the installed
  version from `${CLAUDE_PLUGIN_ROOT}/.claude-plugin/plugin.json`, fetches the
  remote version from `plugin.json` on `main` (raw GitHub, NOT GitHub Releases),
  and if the installed major/minor is behind prints one nudge line with the update
  command. **Warn-only:** explicit short `timeout` on the network call; offline /
  error / rate-limit / missing tool (`jq`/`curl`/`wget`) => silent no-op — every
  code path exits 0 and never blocks or fails the session. Anti-nag: only nudges on
  a major/minor difference, not on patch bumps.
- `README.md` — Update section now leads with enabling marketplace auto-update for
  `nexaduo` (eliminates drift); the hook is documented as the safety net.

### Changed
- `.claude-plugin/plugin.json` — version `0.4.0` → `0.5.0` (`minimumVersion`
  unchanged — that is the min Claude Code runtime, a different field).

## [0.4.0] - 2026-07-03

The tech-lead operator now dispatches specialists **in the background** by default,
so the main conversation never freezes waiting on a slow subagent — the channel
stays responsive and multiple items run concurrently.

### Changed
- `skills/tech-lead/SKILL.md` — Dispatch (step 4) rewritten to instruct background
  dispatch by default (`run_in_background: true` on every Agent call); the operator
  is notified on completion and can resume/continue a running agent by id. Clarifies
  that "don't wait for confirmation" (don't pause for the user's "go") is **not**
  "block on the subagent" (sit synchronously until it returns). Independent items
  still fan out in parallel; **dependent** work stays sequenced but via background +
  the notification/track loop rather than synchronous blocking. `run_in_background:
  false` is reserved for a genuine strict dependency whose result is needed before
  anything else in the same turn — and even then background is preferred. Track-to-
  done (step 5) updated to note the operator stays responsive and is re-invoked when
  each background agent finishes.
- `.claude-plugin/plugin.json` — version `0.3.0` → `0.4.0` (`minimumVersion`
  unchanged — that is the min Claude Code runtime, a different field).

## [0.3.0] - 2026-07-03

Team-operation rules flushed from session learnings into the versioned plugin —
two generic, repo-agnostic guardrails for sequenced PRs and stale-base security
reviews.

### Changed
- `skills/tech-lead/SKILL.md` — two rules added. **Dispatch (step 4):** when
  dispatching PRs in sequence, instruct each specialist to branch from
  freshly-fetched `origin/main` (`git fetch origin && git checkout -b <branch>
  origin/main`), because merging a prior PR via `gh pr merge` does not advance the
  local `main`; a stale PR is re-synced with `gh pr update-branch <N>`, not
  re-cut. **Principles (verification):** before acting on a security reviewer's
  "MERGE BLOCKED", confirm the finding against GitHub's authoritative three-dot PR
  diff — a stale local base can misattribute a prior merged PR's changes to the PR
  under review, and the fix is `gh pr update-branch`, never deleting the flagged
  (already-merged) code.
- `agents/security.md` — before reviewing, `git fetch origin` and confirm the
  branch base is fresh (`git merge-base --is-ancestor origin/main HEAD`), then
  review via the three-dot PR diff so a prior merged PR's changes on a stale base
  aren't misattributed to the PR under review.
- `.claude-plugin/plugin.json` — version `0.2.0` → `0.3.0` (`minimumVersion`
  unchanged — that is the min Claude Code runtime, a different field).

## [0.2.0] - 2026-07-03

Opt-in onboarding — a repo can now graduate from ephemeral session-memory to a
persistent, versioned team binding, without ever writing a file silently and
without changing the zero-config default.

### Added
- `skills/init/SKILL.md` — the `/marc:init` onboarding skill. Discovers the
  repo's org/repo/project **at runtime via `gh`** and prefills three
  **independently opt-in** artifacts, each shown verbatim and written only on an
  explicit "yes": `.claude/team.config` (prefilled from the
  `docs/team.config.example` schema, unknowns left as clearly-marked `TODO`
  placeholders), an optional lean `AGENTS.md` **skeleton of section headings
  only** (no placebo prose, per the anti-anchoring lesson), and an optional
  `enabledPlugins` pin **merged** into `.claude/settings.json` (the deliberate
  "adopt for good" step — merge, never clobber). Nothing is ever written
  silently.

### Changed
- `skills/tech-lead/SKILL.md` — first-run offer: when **both** `AGENTS.md` and
  `.claude/team.config` are absent, `@techlead` offers to run `/marc:init`
  (explaining that session memory is ephemeral while `team.config` stabilizes
  board/paths across sessions) and proceeds only on confirmation. Zero-config
  behavior is byte-for-byte unchanged if declined.
- `.claude-plugin/plugin.json` — version `0.1.0` → `0.2.0` (`minimumVersion`
  unchanged — that is the min Claude Code runtime, a different field).

## [0.1.0] - 2026-07-03

Initial release — the agent team extracted from a single repo into a portable,
cross-repo Claude Code plugin + self-marketplace, wrapped in an IRC/vaporwave
brand layer.

### Added
- `.claude-plugin/plugin.json` — plugin manifest (`marc`, v0.1.0, MIT).
- `.claude-plugin/marketplace.json` — self-marketplace entry pointing at the
  GitHub repo `NexaDuo/mARC` (the repo doubles as its own marketplace).
- `skills/tech-lead/SKILL.md` — `@techlead` channel-operator skill (`/tech-lead`)
  with **runtime discovery** of the target repo and Project board (via
  `.claude/team.config`, then `gh repo view` / `gh project list`) instead of
  hardcoded repo/project values.
- `agents/{engineer,sre,design,security}.md` — the `@dev`, `@sre`, `@design`,
  `@sec` specialist subagents, fully genericized (no stack-specific facts) and
  taught to read the consuming repo's `AGENTS.md` + `.claude/team.config` at
  runtime.
- IRC `@handle` identities across the roster (`@techlead`/`@dev`/`@sre`/`@design`/
  `@sec`) and a vaporwave ASCII-art console brand in the README, banner, and
  installer.
- `hooks/hooks.json` — a `SessionStart` hook that injects
  `$CLAUDE_PROJECT_DIR/.claude/team.config` into context (warns, never fails, if
  absent).
- `install.sh` — a safe, auditable installer (adds the marketplace + installs the
  plugin, prints the banner; no `curl | sh` of remote code).
- `README.md`, `LICENSE` (MIT), `.gitignore`, `docs/team.config.example`.
- Forward-compatible, multi-harness-ready layout: the Claude Code plugin is
  nested under `harnesses/claude-code/marc/` (manifest, `skills/`, `agents/`,
  `hooks/`), while the root `.claude-plugin/marketplace.json` (marketplace
  `nexaduo`) lists it via a full `source` path. Leaders live as `skills/`,
  specialists as a shared flat `agents/` pool, and future harnesses get their
  own `harnesses/<harness>/` sibling. Documented in `docs/ARCHITECTURE.md`.

[Unreleased]: https://github.com/NexaDuo/mARC/compare/v26.12.29...HEAD
[26.12.29]: https://github.com/NexaDuo/mARC/compare/v26.12.22...v26.12.29
[26.9.15.1]: https://github.com/NexaDuo/mARC/releases/tag/v26.9.15.1
[26.9.15]: https://github.com/NexaDuo/mARC/releases/tag/v26.9.15
[26.9.8]: https://github.com/NexaDuo/mARC/releases/tag/v26.9.8
[0.28.0]: https://github.com/NexaDuo/mARC/releases/tag/v0.28.0
[0.27.0]: https://github.com/NexaDuo/mARC/releases/tag/v0.27.0
[0.26.0]: https://github.com/NexaDuo/mARC/releases/tag/v0.26.0
[0.25.0]: https://github.com/NexaDuo/mARC/releases/tag/v0.25.0
[0.24.0]: https://github.com/NexaDuo/mARC/releases/tag/v0.24.0
[0.23.0]: https://github.com/NexaDuo/mARC/releases/tag/v0.23.0
[0.22.2]: https://github.com/NexaDuo/mARC/releases/tag/v0.22.2
[0.22.1]: https://github.com/NexaDuo/mARC/releases/tag/v0.22.1
[0.22.0]: https://github.com/NexaDuo/mARC/releases/tag/v0.22.0
[0.21.0]: https://github.com/NexaDuo/mARC/releases/tag/v0.21.0
[0.20.0]: https://github.com/NexaDuo/mARC/releases/tag/v0.20.0
[0.19.0]: https://github.com/NexaDuo/mARC/releases/tag/v0.19.0
[0.18.1]: https://github.com/NexaDuo/mARC/releases/tag/v0.18.1
[0.18.0]: https://github.com/NexaDuo/mARC/releases/tag/v0.18.0
[0.17.1]: https://github.com/NexaDuo/mARC/releases/tag/v0.17.1
[0.17.0]: https://github.com/NexaDuo/mARC/releases/tag/v0.17.0
[0.16.9]: https://github.com/NexaDuo/mARC/releases/tag/v0.16.9
[0.16.8]: https://github.com/NexaDuo/mARC/releases/tag/v0.16.8
[0.16.6]: https://github.com/NexaDuo/mARC/releases/tag/v0.16.6
[0.16.5]: https://github.com/NexaDuo/mARC/releases/tag/v0.16.5
[0.16.4]: https://github.com/NexaDuo/mARC/releases/tag/v0.16.4
[0.16.3]: https://github.com/NexaDuo/mARC/releases/tag/v0.16.3
[0.16.2]: https://github.com/NexaDuo/mARC/releases/tag/v0.16.2
[0.16.1]: https://github.com/NexaDuo/mARC/releases/tag/v0.16.1
[0.16.0]: https://github.com/NexaDuo/mARC/releases/tag/v0.16.0
[0.15.2]: https://github.com/NexaDuo/mARC/releases/tag/v0.15.2
[0.15.1]: https://github.com/NexaDuo/mARC/releases/tag/v0.15.1
[0.15.0]: https://github.com/NexaDuo/mARC/releases/tag/v0.15.0
[0.14.0]: https://github.com/NexaDuo/mARC/releases/tag/v0.14.0
[0.13.0]: https://github.com/NexaDuo/mARC/releases/tag/v0.13.0
[0.12.0]: https://github.com/NexaDuo/mARC/releases/tag/v0.12.0
[0.11.2]: https://github.com/NexaDuo/mARC/releases/tag/v0.11.2
[0.11.1]: https://github.com/NexaDuo/mARC/releases/tag/v0.11.1
[0.11.0]: https://github.com/NexaDuo/mARC/releases/tag/v0.11.0
[0.10.0]: https://github.com/NexaDuo/mARC/releases/tag/v0.10.0
[0.9.1]: https://github.com/NexaDuo/mARC/releases/tag/v0.9.1
[0.9.0]: https://github.com/NexaDuo/mARC/releases/tag/v0.9.0
[0.8.0]: https://github.com/NexaDuo/mARC/releases/tag/v0.8.0
[0.7.0]: https://github.com/NexaDuo/mARC/releases/tag/v0.7.0
[0.6.0]: https://github.com/NexaDuo/mARC/releases/tag/v0.6.0
[0.5.0]: https://github.com/NexaDuo/mARC/releases/tag/v0.5.0
[0.4.0]: https://github.com/NexaDuo/mARC/releases/tag/v0.4.0
[0.3.0]: https://github.com/NexaDuo/mARC/releases/tag/v0.3.0
[0.2.0]: https://github.com/NexaDuo/mARC/releases/tag/v0.2.0
[0.1.0]: https://github.com/NexaDuo/mARC/releases/tag/v0.1.0
