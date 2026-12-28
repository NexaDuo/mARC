#!/usr/bin/env python3
"""Token-throughput sentinel for Claude Code session logs.

Offline operator self-check: no network, zero token/dollar cost. Reads a Claude
Code session `.jsonl` and reports, per user turn, the model used, the number of
assistant tool calls, and the cost-weighted tokens processed (fresh input at
full rate, cache-write tokens at 1.25x/2x per TTL, cache-read tokens
discounted, origin: #100, #402),
flagging turns that look runaway so the operator can tighten model tiering and
dispatch bounds.

Two modes share ONE counting implementation (DRY):

  * MANUAL CLI (default) — the operator diagnostic added in #69. Prints a
    per-turn table. Unchanged behaviour.
        python3 token_sentinel.py [SESSION.jsonl] [--calls N] [--tokens N]

  * PostToolUse HOOK (`--hook`, origin: #71, #73) — warn-only, non-blocking
    automatic guards. Reads the hook's stdin JSON, inspects `transcript_path`,
    and may emit a non-blocking advisory (Claude Code
    `hookSpecificOutput.additionalContext` + a top-level `systemMessage`). It
    NEVER blocks, denies, or aborts a tool call, and ALWAYS exits 0. Two guards:
      - runaway-loop (#71; tier scope widened at #383): the CURRENT turn is on
        a premium tier (Opus or Fable) AND has crossed a consecutive-tool-call
        threshold -> suggest `/compact` or a Sonnet drop.
      - model-switch (#73): a genuine MAIN-thread mid-session model switch
        (A->B) carrying the cache-invalidation fingerprint (cache-write spike,
        cache-read collapse) -> note the context was re-cached and suggest
        switching at a natural break / `/compact`. Subagent/sidechain model
        differences (`isSidechain`) are ignored — separate context and cache.

    A third guard, context-size (#81, fail-closed #181), was RETIRED (#181 /
    2026-08-12): Claude Code's own harness already knows the real context
    window per model, warns on it natively, and auto-compacts by default
    (`autoCompactEnabled`/`autoCompactWindow`) — a strictly better mechanism
    than a guard that could only guess the window and could never act. See
    docs/marc/2026-08-12-decision-context-advisory-retired.md.
        <hook-json-on-stdin> | python3 token_sentinel.py --hook

Usage (CLI):
    python3 token_sentinel.py [SESSION.jsonl]
      SESSION.jsonl   explicit path to a session log; if omitted, the newest
                      `.jsonl` for the current working directory's project under
                      ~/.claude/projects/<encoded>/ is used.

    Thresholds (override with flags; the CLI reads only these flags, not the
    env var below — that applies to the `--hook` path):
      --calls N       flag a turn with more than N assistant tool calls  (default 25)
      --tokens N      flag a turn processing more than N tokens           (default 130000,
                      a manual diagnostic default, self-contained — no context-window
                      derivation; see DEFAULT_CLI_TOKENS_THRESHOLD)

    Env vars (`--hook` path only; NOT read by the manual CLI's --tokens/--calls flags):
      MARC_TOKEN_GUARD_THRESHOLD          call-count band (default 25) -- unrelated
                                          to the context window; always active.

The per-turn token metric sums, over every assistant message in the turn,
`usage.input_tokens + usage.cache_read_input_tokens +
usage.cache_creation_input_tokens`. A "turn" is the span of assistant activity
following one real user message (tool-result feedback messages are not new turns).
"""
from __future__ import annotations

import argparse
import glob
import hashlib
import json
import math
import os
import re
import stat
import sys
import tempfile
from contextlib import nullcontext

# --- Automatic-guard tuning (origin: #71) ----------------------------------
# Consecutive assistant tool-call API requests within one user turn that trip
# the premium-tier (Opus/Fable) runaway advisory. Override with the env var; a turn that reaches N
# warns once, then again at 2N, 3N, ... (band debounce). Kept in lockstep with
# the manual CLI's default --calls so the two views agree on "runaway".
DEFAULT_HOOK_THRESHOLD = 25
HOOK_THRESHOLD_ENV = "MARC_TOKEN_GUARD_THRESHOLD"

# --- Context-size advisory — RETIRED (origin: #81, #100, #178, #181; retired
# by the decision at #181 / 2026-08-12) --------------------------------------
# A third PostToolUse guard used to watch weighted tokens-processed per turn,
# independent of call count, and suggest `/compact` when a turn's context grew
# large. It is removed: Claude Code's own harness already knows the real
# context window per model, warns on it natively, and auto-compacts by default
# (`autoCompactEnabled`/`autoCompactWindow`) — a strictly better mechanism than
# a guard that could only guess the window (via MARC_CONTEXT_WINDOW) and could
# never act. See docs/marc/2026-08-12-decision-context-advisory-retired.md for
# the full record. `CACHE_READ_WEIGHT` below is kept: it still feeds the
# weighted-token measure used by cost accumulators / telemetry, which survive.
CACHE_READ_WEIGHT = 0.1  # cache_read_input_tokens counted at ~1/10th rate; tune here only.
# Cache WRITES bill above base input (origin: #402): 1.25x for the 5-minute TTL,
# 2x for the 1-hour TTL. Claude Code transcripts expose the split as
# usage.cache_creation.ephemeral_{5m,1h}_input_tokens. When only the aggregate
# `cache_creation_input_tokens` exists, fall back to the 5m weight (the lower
# bound: never overstates spend on an unknown TTL).
CACHE_WRITE_WEIGHT_5M = 1.25
CACHE_WRITE_WEIGHT_1H = 2.0
CACHE_WRITE_WEIGHT_FALLBACK = CACHE_WRITE_WEIGHT_5M

# The manual CLI's `--tokens` diagnostic default. Self-contained (no
# context-window derivation, no env var) — it is an explicit, operator-invoked
# report column, not a silent hook assumption, so a fixed documented default
# is fine here even though the hook-side context-size guard it used to share a
# default with (DEFAULT_HOOK_TOKENS_THRESHOLD) is gone. The number itself
# used to be derived from that guard's window calibration (0.65 x a 200K
# window); the guard and that calibration are both gone (#181), so this is
# now just an unanchored, hand-picked default for a manual report column —
# do not go looking for a derivation to update, there isn't one anymore.
DEFAULT_CLI_TOKENS_THRESHOLD = 130_000

# --- Mid-session model-switch guard (origin: #73) --------------------------
# Switching the model mid-session invalidates the prompt cache: the prefix
# cached under model A cannot be reused by model B, so B's first call is a full
# cache-WRITE of the whole context (a spike in cache_creation_input_tokens) with
# cache_read_input_tokens collapsing to ~0 — the inverse of the steady state,
# where cache_read dominates. We only warn on a genuine MAIN-thread A->B switch
# that carries that cache-write fingerprint; a switch whose re-cache write is
# below this floor is too small to be worth a nudge. Override with the env var.
DEFAULT_SWITCH_MIN_CACHE_WRITE = 20_000
SWITCH_MIN_CACHE_WRITE_ENV = "MARC_MODEL_SWITCH_MIN_CACHE_WRITE"


def encoded_project_dir(cwd: str) -> str:
    """Mirror Claude Code's project-dir encoding: non-alphanumerics -> '-'."""
    return re.sub(r"[^A-Za-z0-9]", "-", os.path.abspath(cwd))


def newest_session_log(cwd: str):
    """Return the path label and owned open stream for an implicit transcript."""
    root = os.path.join(os.path.expanduser("~"), ".claude", "projects")
    project = os.path.join(root, encoded_project_dir(cwd))
    dir_fd = None
    fd = None
    try:
        directory = os.lstat(project)
        if not stat.S_ISDIR(directory.st_mode):
            return None
        if os.name == "posix":
            dir_fd = os.open(project, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            if not os.path.samestat(directory, os.fstat(dir_fd)):
                return None
        with os.scandir(dir_fd if dir_fd is not None else project) as entries:
            newest = None
            for entry in entries:
                if not entry.name.endswith(".jsonl"):
                    continue
                info = entry.stat(follow_symlinks=False)
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                    continue
                if newest is None or info.st_mtime_ns > newest[1].st_mtime_ns:
                    newest = entry.name, info
        if newest is None:
            return None
        name, expected = newest
        path = os.path.join(project, name)
        flags = (os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
                 | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0))
        fd = os.open(name, flags, dir_fd=dir_fd) if dir_fd is not None else os.open(path, flags)
        actual = os.fstat(fd)
        if (not stat.S_ISREG(actual.st_mode) or actual.st_nlink != 1
                or not os.path.samestat(expected, actual)):
            return None
        if dir_fd is None:
            current_dir = os.lstat(project)
            if (not stat.S_ISDIR(current_dir.st_mode)
                    or not os.path.samestat(directory, current_dir)):
                return None
        stream = os.fdopen(fd, "rb")
        fd = None
        return path, stream
    except OSError:
        return None
    finally:
        if fd is not None:
            os.close(fd)
        if dir_fd is not None:
            os.close(dir_fd)


def is_real_user_turn(rec: dict) -> bool:
    """A real user turn is a user message whose content is not tool-result feedback."""
    if rec.get("type") != "user":
        return False
    msg = rec.get("message") or {}
    content = msg.get("content")
    if isinstance(content, list):
        # If every block is a tool_result, this is loop feedback, not a new turn.
        types = {b.get("type") for b in content if isinstance(b, dict)}
        if types and types <= {"tool_result"}:
            return False
    return True


def _safe_int(v) -> int:
    """Finite, non-negative int; anything else (str, bool, NaN, inf, negative,
    None) becomes 0 (origin: #402 SEC-1: transcript usage is untrusted input)."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return 0
    if isinstance(v, float) and not math.isfinite(v):
        return 0
    return max(int(v), 0)


def usage_tokens(usage: dict) -> int:
    """Flat (unweighted) raw sum, kept for diagnostic display only. The
    weighted measure (`weighted_usage_tokens`) feeds the CLI/telemetry; the hook
    bands use call counts, not token sums."""
    return (
        _safe_int(usage.get("input_tokens"))
        + _safe_int(usage.get("cache_read_input_tokens"))
        + _safe_int(usage.get("cache_creation_input_tokens"))
    )


def usage_components(usage: dict) -> tuple[int, int]:
    """Split one usage dict into (fresh, cache_read) token counts.

    `fresh` = input_tokens + cache_creation_input_tokens as RAW counts. Cache
    writes do NOT bill at full rate: see `cache_write_weighted` for the
    TTL-weighted figure (origin: #402).
    `cache_read` = cache_read_input_tokens: a discounted re-read of tokens
    already cached (origin: #100 — see CACHE_READ_WEIGHT above).
    """
    fresh = (
        _safe_int(usage.get("input_tokens"))
        + _safe_int(usage.get("cache_creation_input_tokens"))
    )
    cache_read = _safe_int(usage.get("cache_read_input_tokens"))
    return fresh, cache_read


def cache_write_weighted(usage: dict) -> int:
    """Cache-write tokens weighted by TTL (origin: #402): 5m x1.25, 1h x2.
    Uses the `cache_creation` split when present; any aggregate remainder (or
    an aggregate-only record) takes CACHE_WRITE_WEIGHT_FALLBACK."""
    total = _safe_int(usage.get("cache_creation_input_tokens"))
    cc = usage.get("cache_creation")
    if not isinstance(cc, dict):
        return round(total * CACHE_WRITE_WEIGHT_FALLBACK)
    m5 = _safe_int(cc.get("ephemeral_5m_input_tokens"))
    h1 = _safe_int(cc.get("ephemeral_1h_input_tokens"))
    rest = max(total - m5 - h1, 0)
    return round(m5 * CACHE_WRITE_WEIGHT_5M + h1 * CACHE_WRITE_WEIGHT_1H
                 + rest * CACHE_WRITE_WEIGHT_FALLBACK)


def weighted_usage_tokens(fresh: int, cache_read: int, cache_write_premium: int = 0) -> int:
    """Cost-weighted token measure: fresh tokens at full rate, cache-read
    tokens discounted by CACHE_READ_WEIGHT (origin: #100), plus
    `cache_write_premium` = the extra cost of cache writes above full rate
    (`cache_write_weighted(usage) - cache_creation_input_tokens`, origin: #402;
    `fresh` already counts those tokens once at 1x). Feeds the manual CLI
    `--tokens` diagnostic and telemetry, not the hook bands (calls only).
    """
    return fresh + cache_write_premium + round(cache_read * CACHE_READ_WEIGHT)


def dominant_token_type(fresh: int, cache_read: int) -> str:
    """Label for the advisory/report: which token type actually drove this
    turn's size, so an operator or a manual audit can tell a cheap cache-read
    re-read (false-positive shape) from a real generation/cache-creation spike
    (genuine-cost shape) at a glance (origin: #100).
    """
    return "cache-read-dominated" if cache_read > fresh else "generation-dominated"


def count_tool_calls(content) -> int:
    if not isinstance(content, list):
        return 0
    return sum(1 for b in content if isinstance(b, dict) and b.get("type") == "tool_use")


def user_text(rec: dict) -> str:
    msg = rec.get("message") or {}
    content = msg.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = [b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text"]
        return " ".join(p for p in parts if p)
    return ""


# Subagent-folder read limits (origin: #402 SEC-3): transcripts are untrusted
# input, so bound the work one session can cost a hook. 500 files covers any
# realistic session; 64 MiB per file is far above a real transcript.
MAX_SUBAGENT_FILES = 500
MAX_SUBAGENT_FILE_BYTES = 64 * 1024 * 1024
MAX_TRANSCRIPT_LINE_BYTES = 64 * 1024 * 1024


def transcript_lines(path: str, stream=None):
    """Yield complete bounded JSONL records, discarding oversized lines."""
    with (open(path, "rb") if stream is None else nullcontext(stream)) as fh:
        while line := fh.readline(MAX_TRANSCRIPT_LINE_BYTES + 1):
            if len(line) <= MAX_TRANSCRIPT_LINE_BYTES:
                yield line
                continue
            while line and not line.endswith(b"\n"):
                line = fh.readline(64 * 1024)



def analyze(path: str, include_subagents: bool = False, *, stream=None):
    """Fold a session .jsonl into per-turn stats. Shared by the CLI and the hook.

    Each turn dict carries:
      prompt    first 60 chars of the user prompt (diagnostic only)
      model     last model seen in the turn ("-" if none)
      calls     total `tool_use` blocks across the turn's assistant messages
      requests  assistant API requests in the turn that made >=1 tool call
      tokens    weighted usage tokens across the turn's assistant messages
                (origin: #100, #402 — input at full rate, cache writes at
                1.25x/2x per TTL, cache-read tokens discounted by
                CACHE_READ_WEIGHT; feeds the manual CLI `--tokens` column and
                telemetry, not the hook bands)
      raw_tokens     flat (unweighted) sum, same as pre-#100 `tokens` — kept
                     for diagnostic display
      fresh_tokens   summed input + cache_creation tokens as RAW counts (the
                     cache-write premium is NOT in here; see `tokens`)
      cache_read_tokens  summed cache_read tokens (discounted)
      output_tokens  summed assistant output tokens (origin: #149 — not used
                     by any guard band above; additive field for the opt-in
                     token-telemetry recorder, which needs input/output/
                     cache-read/cache-write split separately, not just the
                     guard's folded weighted/fresh measures)
      input_tokens   summed raw `input_tokens` only (excludes cache_creation;
                     `fresh_tokens` above still folds the two together for the
                     guard band — this is a separate additive field, #149)
      cache_write_tokens  summed `cache_creation_input_tokens` only (same
                          split rationale as `input_tokens`, #149)
      cache_write_weighted  cache_write_tokens weighted by TTL (1.25x/2x, #402)
      sc_cache_write / sc_cache_write_weighted  the same two figures restricted
                     to sidechain (subagent) usage: in-file `isSidechain`
                     records (older layout) plus, when `include_subagents`,
                     `<session>/subagents/agent-*.jsonl` (current layout).
                     Subagent-file usage is folded into the cost accumulators
                     above but never into calls/model/last_ts or the
                     main-thread fields, and is attributed to the turn whose
                     start timestamp precedes it (#402)
      last_ts        ISO timestamp of the last assistant message seen in the
                     turn ("" if none) — additive field, origin: #149

    Plus MAIN-THREAD-only fields for the model-switch guard (origin: #73), which
    deliberately EXCLUDE subagent/sidechain assistant messages (`isSidechain` is
    true): a specialist subagent runs on a different model in a SEPARATE context
    and cache, so its model choice is never a mid-session switch of the operator's
    thread. Counting it would fire a false warning on every dispatch.
      main_model  last model seen in a NON-sidechain assistant message ("-" none)
      cw          cache_creation_input_tokens of the FIRST main-thread assistant
                  message of the turn (the re-cache write, captured once)
      cr          cache_read_input_tokens of that same first main-thread message
    """
    turns: list[dict] = []
    current: dict | None = None

    def new_turn(prompt: str) -> dict:
        t = {"prompt": prompt, "model": "-", "calls": 0, "requests": 0,
             "tokens": 0, "raw_tokens": 0, "fresh_tokens": 0, "cache_read_tokens": 0,
             "output_tokens": 0, "input_tokens": 0, "cache_write_tokens": 0, "last_ts": "", "start_ts": "",
             "cache_write_weighted": 0, "sc_cache_write": 0, "sc_cache_write_weighted": 0,
             "main_model": "-", "cw": 0, "cr": 0,
             "_main_seen": False}
        turns.append(t)
        return t

    def add_usage(turn: dict, usage: dict, sidechain: bool) -> None:
        turn["raw_tokens"] += usage_tokens(usage)
        fresh, cache_read = usage_components(usage)
        turn["fresh_tokens"] += fresh
        turn["cache_read_tokens"] += cache_read
        cw_raw = _safe_int(usage.get("cache_creation_input_tokens"))
        cw_w = cache_write_weighted(usage)
        turn["tokens"] += weighted_usage_tokens(fresh, cache_read, cw_w - cw_raw)
        turn["cache_write_weighted"] += cw_w
        if sidechain:
            turn["sc_cache_write"] += cw_raw
            turn["sc_cache_write_weighted"] += cw_w
        turn["output_tokens"] += _safe_int(usage.get("output_tokens"))
        turn["input_tokens"] += _safe_int(usage.get("input_tokens"))
        turn["cache_write_tokens"] += cw_raw

    # A streamed message can repeat with progressively larger usage counters.
    # Keep its original turn/sidechain attribution and independent field maxima.
    # Defer accumulation for identified messages so cache TTL weighting/rounding
    # is applied exactly once to the final combined usage.
    messages: dict[str, tuple[dict, dict, bool]] = {}
    fields = ("input_tokens", "output_tokens", "cache_read_input_tokens",
              "cache_creation_input_tokens")
    ttl_fields = ("ephemeral_5m_input_tokens", "ephemeral_1h_input_tokens")

    def collect_usage(turn: dict, msg: dict, sidechain: bool) -> None:
        usage = msg.get("usage")
        if not isinstance(usage, dict):
            return
        mid = msg.get("id")
        if not isinstance(mid, str) or not mid:
            add_usage(turn, usage, sidechain)
            return
        if mid not in messages:
            messages[mid] = (turn, {}, sidechain)
        combined = messages[mid][1]
        for field in fields:
            combined[field] = max(combined.get(field, 0), _safe_int(usage.get(field)))
        ttl = usage.get("cache_creation")
        if isinstance(ttl, dict):
            combined_ttl = combined.setdefault("cache_creation", {})
            for field in ttl_fields:
                combined_ttl[field] = max(combined_ttl.get(field, 0), _safe_int(ttl.get(field)))

    for line in transcript_lines(path, stream):
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            continue
        if not isinstance(rec, dict):
            continue
        if rec.get("type") in ("user", "assistant") and not isinstance(rec.get("message"), dict):
            continue
        if is_real_user_turn(rec):
            current = new_turn(user_text(rec)[:60] or "(non-text prompt)")
            uts = rec.get("timestamp")
            if isinstance(uts, str):
                current["start_ts"] = uts
            continue
        if rec.get("type") == "assistant":
            if current is None:
                current = new_turn("(pre-first-user)")
            msg = rec.get("message") or {}
            model = msg.get("model")
            if model:
                current["model"] = model
            n_calls = count_tool_calls(msg.get("content"))
            current["calls"] += n_calls
            if n_calls:
                current["requests"] += 1
            usage = msg.get("usage")
            # Cost accumulators include both main-thread and sidechain spend.
            collect_usage(current, msg, rec.get("isSidechain") is True)
            ts = rec.get("timestamp")
            if isinstance(ts, str) and ts:
                current["last_ts"] = ts
            # Main-thread-only tracking (origin: #73): ignore subagent/
            # sidechain messages entirely for main_model, cw, and cr — a
            # specialist subagent runs on a different model in a SEPARATE
            # context and cache, so it must never look like a mid-session
            # switch of the operator's own thread.
            if rec.get("isSidechain") is True:
                continue
            if model:
                current["main_model"] = model
            if not current["_main_seen"] and isinstance(usage, dict):
                current["_main_seen"] = True
                current["cw"] = _safe_int(usage.get("cache_creation_input_tokens"))
                current["cr"] = _safe_int(usage.get("cache_read_input_tokens"))
    if include_subagents and turns:
        # Current Claude Code layout: subagent transcripts are siblings of the
        # main file at <dir>/<session-id>/subagents/agent-*.jsonl, NOT in-file
        # isSidechain records, so the two sources never overlap (#402 REV-1).
        sub_dir = os.path.join(glob.escape(os.path.splitext(path)[0]), "subagents")
        subs = sorted(glob.glob(os.path.join(sub_dir, "agent-*.jsonl")))
        for sub in subs[:MAX_SUBAGENT_FILES]:
            try:
                # Verify the opened descriptor, not just the path. Nonblocking
                # prevents a swapped FIFO from hanging the hook before fstat.
                before = os.lstat(sub)
                if not stat.S_ISREG(before.st_mode):
                    continue
                flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
                fd = os.open(sub, flags)
                try:
                    opened = os.fstat(fd)
                    if (not stat.S_ISREG(opened.st_mode)
                            or (opened.st_dev, opened.st_ino) != (before.st_dev, before.st_ino)
                            or opened.st_size > MAX_SUBAGENT_FILE_BYTES):
                        continue
                    fh = os.fdopen(fd, "rb")
                    fd = None  # ownership transferred to fh
                finally:
                    if fd is not None:
                        os.close(fd)
                with fh:
                    remaining = MAX_SUBAGENT_FILE_BYTES
                    while remaining:
                        line = fh.readline(remaining + 1)
                        if not line or len(line) > remaining:
                            break
                        remaining -= len(line)
                        try:
                            rec = json.loads(line.decode("utf-8"))
                        except (json.JSONDecodeError, UnicodeDecodeError):
                            continue
                        if not isinstance(rec, dict) or rec.get("type") != "assistant":
                            continue
                        msg = rec.get("message")
                        if not isinstance(msg, dict):
                            continue
                        # Attribute to the latest turn that started at/before
                        # this record (ISO-8601 UTC strings sort chronologically);
                        # no timestamp -> the last turn.
                        ts = rec.get("timestamp")
                        target = turns[-1]
                        if isinstance(ts, str) and ts:
                            target = turns[0]
                            for t in turns:
                                if t["start_ts"] and t["start_ts"] <= ts:
                                    target = t
                        collect_usage(target, msg, True)
            except (OSError, ValueError):  # incl. UnicodeDecodeError: skip this file only
                continue
    for turn, usage, sidechain in messages.values():
        add_usage(turn, usage, sidechain)
    return turns


# --- Automatic PostToolUse guard (origin: #71) ------------------------------

# Model families the runaway guard watches (origin: #71, widened at #383 ·
# 2026-11-10). Fable is priced above Opus ($8/$40 vs $4/$20 per MTok) and now
# runs the @sec/@rev gates, so a runaway loop on it is the costliest case.
# Sonnet (the specialist default) and Haiku stay unguarded: they are the
# cheaper tiers the advisory points to.
PREMIUM_MODEL_FAMILIES = ("opus", "fable")


def is_premium_model(model: str) -> bool:
    """True for an Opus- or Fable-tier model id; the guard only warns on those."""
    lowered = (model or "").lower()
    return any(family in lowered for family in PREMIUM_MODEL_FAMILIES)


# Back-compat alias for callers that imported the pre-#383 name.
is_opus_model = is_premium_model


def hook_threshold() -> int:
    raw = os.environ.get(HOOK_THRESHOLD_ENV, "")
    try:
        val = int(raw)
    except (TypeError, ValueError):
        return DEFAULT_HOOK_THRESHOLD
    return val if val > 0 else DEFAULT_HOOK_THRESHOLD


def _state_path(session_key: str, kind: str = "") -> str:
    """Per-session debounce file under the system temp dir (no real paths leak).

    `kind` namespaces independent guards into separate files so the runaway
    guard (#71) and the model-switch guard (#73) never clobber each other's
    debounce state. `kind=""` preserves #71's original filename exactly.
    """
    digest = hashlib.sha256(session_key.encode("utf-8")).hexdigest()[:16]
    uid = os.getuid() if hasattr(os, "getuid") else None
    dirname = f"marc-token-guard-{uid}" if uid is not None else "marc-token-guard-private"
    state_dir = os.path.join(tempfile.gettempdir(), dirname)
    os.makedirs(state_dir, mode=0o700, exist_ok=True)
    info = os.lstat(state_dir)
    if not stat.S_ISDIR(info.st_mode) or (
        uid is not None and (info.st_uid != uid or info.st_mode & 0o077)
    ):
        raise OSError("unsafe token guard state directory")
    suffix = f"-{kind}" if kind else ""
    return os.path.join(state_dir, f"{digest}{suffix}.json")


def _load_state(path: str) -> dict:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _save_state(path: str, state: dict) -> None:
    try:
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(state, fh)
    except OSError:
        pass  # warn-only: never fail a tool call over a state-file write.


def should_warn(*, model: str, count: int, threshold: int, turn_index: int,
                session_key: str) -> bool:
    """Debounced band check: warn once per threshold band (N, 2N, ...) per turn.

    Hooks are stateless per invocation, so the "already warned this band?"
    memory lives in a tiny per-session temp file keyed by session + turn. A new
    turn (fresh turn_index) starts a clean band, so the guard re-arms naturally.
    """
    if not is_premium_model(model):
        return False
    band = count // threshold  # 0 below N, 1 in [N,2N), 2 in [2N,3N), ...
    if band < 1:
        return False
    try:
        state_path = _state_path(session_key)
    except OSError:
        # Still warn when the private debounce cache is unavailable.
        return True
    state = _load_state(state_path)
    same_turn = state.get("turn") == turn_index
    warned_band = state.get("band", 0) if same_turn else 0
    if band <= warned_band:
        return False
    _save_state(state_path, {"turn": turn_index, "band": band})
    return True


def build_advisory(*, model: str, count: int, threshold: int) -> dict:
    """Non-blocking PostToolUse payload (Claude Code output contract).

    `hookSpecificOutput.additionalContext` reaches the model as a system
    reminder next to the tool result; the top-level `systemMessage` shows the
    operator a one-line heads-up. NEITHER blocks: no `decision`, no exit 2.
    """
    advice = (
        f"[mARC token-guard] Runaway-loop guard: this turn has made {count} "
        f"consecutive tool calls on a premium-tier (Opus/Fable) model "
        f"({model}), past the "
        f"{threshold}-call threshold. This is advisory only — nothing was "
        f"blocked. Consider `/compact` to shrink context, or dropping to a "
        f"Sonnet-tier model for the rest of this loop to bound token spend."
    )
    return {
        "systemMessage": (
            f"[mARC] token-guard: {count} consecutive premium-tier tool calls "
            f"this turn "
            f"(>{threshold}). Advisory only. Consider /compact or Sonnet."
        ),
        "hookSpecificOutput": {
            "hookEventName": "PostToolUse",
            "additionalContext": advice,
        },
    }


# --- Mid-session model-switch guard (origin: #73) ---------------------------

def switch_min_cache_write() -> int:
    raw = os.environ.get(SWITCH_MIN_CACHE_WRITE_ENV, "")
    try:
        val = int(raw)
    except (TypeError, ValueError):
        return DEFAULT_SWITCH_MIN_CACHE_WRITE
    return val if val > 0 else DEFAULT_SWITCH_MIN_CACHE_WRITE


def is_cache_invalidation(cw: int, cr: int, floor: int) -> bool:
    """Cache-invalidation fingerprint: a cache-WRITE spike with cache-READ
    collapsed. Steady state is the inverse (cache_read dominates, tiny write).
    The absolute floor keeps small turns from tripping the guard.
    """
    return cw >= floor and cw > cr


def detect_switch(turns: list[dict], floor: int):
    """Return (from_model, to_model, turn_index, cw) for a genuine MAIN-thread
    mid-session model switch at the latest main-thread turn, else None.

    Only turns with a main-thread model (`main_model != "-"`) are considered, so
    subagent/sidechain activity is invisible here. The FIRST such turn is the
    baseline (never a switch). A switch is the latest main-thread turn whose
    model differs from the previous main-thread turn AND whose first main-thread
    call carries the cache-invalidation fingerprint.
    """
    main_turns = [
        (i, t) for i, t in enumerate(turns)
        if t.get("main_model", "-") != "-"
    ]
    if len(main_turns) < 2:
        return None  # first model in a session is not a switch
    (cur_i, cur), (_, prev) = main_turns[-1], main_turns[-2]
    if cur["main_model"] == prev["main_model"]:
        return None
    if not is_cache_invalidation(cur.get("cw", 0), cur.get("cr", 0), floor):
        return None
    return prev["main_model"], cur["main_model"], cur_i, cur.get("cw", 0)


def should_warn_switch(*, session_key: str, turn_index: int,
                       from_model: str, to_model: str) -> bool:
    """Debounce: warn ONCE per genuine switch event. A switch event is keyed by
    its turn index plus the (from -> to) pair, so a later flip (B->A, or a new
    A->B at a new turn) re-arms and warns again, but repeated tool calls within
    the same switch turn stay silent.
    """
    try:
        path = _state_path(session_key, kind="switch")
    except OSError:
        # Still warn when the private debounce cache is unavailable.
        return True
    state = _load_state(path)
    if (state.get("turn") == turn_index
            and state.get("from") == from_model
            and state.get("to") == to_model):
        return False
    _save_state(path, {"turn": turn_index, "from": from_model, "to": to_model})
    return True


def build_switch_advisory(*, from_model: str, to_model: str, cw: int) -> dict:
    """Non-blocking PostToolUse payload for a mid-session model switch. Same
    channels as the runaway guard (#71): no `decision`, no exit 2.
    """
    approx_k = max(1, round(cw / 1000))
    advice = (
        f"[mARC model-switch guard] Mid-session model switch detected "
        f"({from_model} -> {to_model}). Switching models invalidates the prompt "
        f"cache: the ~{approx_k}K-token context was just re-cached under the new "
        f"model as a full cache-write instead of a cheap cache-read, and every "
        f"flip repeats that cost. This is advisory only — nothing was blocked. "
        f"Prefer escalating at a natural context break (or `/compact` first), "
        f"and avoid flip-flopping models turn-by-turn."
    )
    return {
        "systemMessage": (
            f"[mARC] model-switch guard: mid-session switch {from_model} -> "
            f"{to_model} re-cached ~{approx_k}K tokens (full cache-write). "
            f"Advisory only. Prefer a natural break or /compact before switching."
        ),
        "hookSpecificOutput": {
            "hookEventName": "PostToolUse",
            "additionalContext": advice,
        },
    }


def _merge_advisories(advisories: list[dict]) -> dict | None:
    """Combine one or more non-blocking payloads into a single PostToolUse
    payload (a hook may only emit one JSON object). A single advisory passes
    through unchanged, so the #71 output contract is byte-for-byte preserved.
    """
    advisories = [a for a in advisories if a]
    if not advisories:
        return None
    if len(advisories) == 1:
        return advisories[0]
    return {
        "systemMessage": "\n".join(a["systemMessage"] for a in advisories),
        "hookSpecificOutput": {
            "hookEventName": "PostToolUse",
            "additionalContext": "\n\n".join(
                a["hookSpecificOutput"]["additionalContext"] for a in advisories
            ),
        },
    }


def run_hook(stdin_text: str) -> int:
    """Warn-only PostToolUse entrypoint. ALWAYS returns 0; never raises out."""
    try:
        payload = json.loads(stdin_text) if stdin_text.strip() else {}
    except json.JSONDecodeError:
        return 0
    if not isinstance(payload, dict):
        return 0

    transcript_path = payload.get("transcript_path")
    if not transcript_path or not os.path.isfile(transcript_path):
        return 0

    try:
        turns = analyze(transcript_path)
    except OSError:
        return 0
    if not turns:
        return 0

    turn_index = len(turns) - 1  # current (last) turn
    current = turns[turn_index]
    model = current.get("model", "-")
    count = current.get("requests", 0)
    threshold = hook_threshold()
    session_key = str(payload.get("session_id") or transcript_path)

    advisories: list[dict] = []

    # Guard 1 (#71, #383): runaway premium-tier (Opus/Fable) tool-loop.
    if should_warn(model=model, count=count, threshold=threshold,
                   turn_index=turn_index, session_key=session_key):
        advisories.append(build_advisory(model=model, count=count,
                                          threshold=threshold))

    # Guard 2 (#73): genuine main-thread mid-session model switch.
    switch = detect_switch(turns, switch_min_cache_write())
    if switch is not None:
        from_model, to_model, switch_turn, cw = switch
        if should_warn_switch(session_key=session_key, turn_index=switch_turn,
                              from_model=from_model, to_model=to_model):
            advisories.append(build_switch_advisory(
                from_model=from_model, to_model=to_model, cw=cw))

    # A third guard (context-size / per-turn-token band, origin: #81, #178,
    # #181) used to run here. RETIRED at #181 / 2026-08-12 — Claude Code's own
    # harness auto-compacts by default against the real per-model window,
    # which this guard could only guess at. See
    # docs/marc/2026-08-12-decision-context-advisory-retired.md.

    merged = _merge_advisories(advisories)
    if merged is not None:
        sys.stdout.write(json.dumps(merged))
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Per-turn token/tool-call sentinel for Claude Code logs.")
    ap.add_argument("session", nargs="?", help="path to a session .jsonl (default: newest for this project)")
    ap.add_argument("--calls", type=int, default=DEFAULT_HOOK_THRESHOLD,
                    help="flag turns above this tool-call count")
    ap.add_argument("--tokens", type=int, default=DEFAULT_CLI_TOKENS_THRESHOLD,
                    help="flag turns above this WEIGHTED token count "
                         "(a manual report column only, origin: #81; "
                         "weighting origin: #100; the hook-side context-size "
                         "guard this used to share a threshold with was "
                         "retired at #181)")
    ap.add_argument("--hook", action="store_true",
                    help="run as a warn-only PostToolUse hook (reads hook JSON on stdin; always exits 0)")
    from telemetry_runtime import add_harness_argument, unsupported_harness
    add_harness_argument(ap)
    args = ap.parse_args(argv)
    if unsupported_harness(args.harness):
        return 0 if args.hook else 2

    if args.hook:
        # Warn-only guard: swallow every unexpected failure and still exit 0.
        try:
            return run_hook(sys.stdin.read())
        except Exception:  # noqa: BLE001 — a hook must never break a tool call.
            return 0

    if args.session:
        path = args.session
        if not os.path.isfile(path):
            print(f"not a file: {path}", file=sys.stderr)
            return 2
        turns = analyze(path)
    else:
        selected = newest_session_log(os.getcwd())
        if selected is None:
            print("no session .jsonl found (pass an explicit path)", file=sys.stderr)
            return 2
        path, stream = selected
        with stream:
            turns = analyze(path, stream=stream)
    print(f"session: {path}")
    print(f"turns:   {len(turns)}   thresholds: >{args.calls} calls, >{args.tokens} weighted "
          f"tokens (manual diagnostic only, origin: #81; the paired hook-side "
          f"context-size guard was retired at #181 — Claude Code auto-compacts "
          f"natively; cache-read weighted {CACHE_READ_WEIGHT}x, origin: #100)\n")
    print(f"{'#':>3}  {'model':<28} {'calls':>6} {'tokens':>12}  {'dominant':<20} {'flag':<14} prompt")
    flagged = 0
    total_tokens = 0
    total_raw_tokens = 0
    for i, t in enumerate(turns, 1):
        total_tokens += t["tokens"]
        total_raw_tokens += t.get("raw_tokens", t["tokens"])
        over_calls = t["calls"] > args.calls
        over_tokens = t["tokens"] > args.tokens
        # Distinct flags so a manual audit can see WHICH signal tripped: a
        # moderate call count with an oversized context (CONTEXT-SIZE) is a
        # different failure mode than a long tool-call loop (RUNAWAY-CALLS).
        if over_calls and over_tokens:
            flag = "RUNAWAY+CTX"
        elif over_calls:
            flag = "RUNAWAY"
        elif over_tokens:
            flag = "CONTEXT-SIZE"
        else:
            flag = ""
        if over_calls or over_tokens:
            flagged += 1
        dominant = dominant_token_type(t.get("fresh_tokens", 0), t.get("cache_read_tokens", 0))
        print(f"{i:>3}  {t['model']:<28} {t['calls']:>6} {t['tokens']:>12}  {dominant:<20} {flag:<14} {t['prompt']}")
    print(f"\nweighted tokens processed: {total_tokens}   raw tokens: {total_raw_tokens}   "
          f"flagged turns: {flagged}")
    return 1 if flagged else 0


if __name__ == "__main__":
    raise SystemExit(main())
