#!/usr/bin/env python3
"""Self-test for the warn-only PostToolUse token-guard hook (origin: #71, #73).

Stdlib only (no pytest); run directly:  python3 test_token_sentinel.py

Synthesizes fake transcript fixtures (NO real paths / names / session ids) and
drives `token_sentinel.py --hook` as a subprocess exactly the way Claude Code
would.

Runaway-loop guard (#71):
  * the advisory fires ONCE when a turn first crosses the premium-tier (Opus,
    and since #383 Fable) threshold, and is
    debounced (silent) on the next tool call in the same band;
  * it re-arms and fires again at the 2N band;
  * it does NOT fire below the threshold;
  * it fires for a Fable turn (#383: the @sec/@rev gate tier);
  * it does NOT fire for a Sonnet-only or Haiku-only turn, however long;
  * the emitted payload is NON-BLOCKING (no `decision`, correct hookEventName);
  * the hook ALWAYS exits 0, including on empty / garbage stdin.

Model-switch guard (#73):
  (a) a MAIN-thread A->B switch WITH the cache-write spike warns exactly once;
  (b) steady-state same-model turns never warn;
  (c) a subagent/sidechain running a DIFFERENT model never warns (the
      false-positive trap: separate context + cache, marked `isSidechain`);
  (d) the initial model of a session is never treated as a switch;
  (e) the hook ALWAYS exits 0.

A third guard — context-size / per-turn-token (origin: #81, window-aware
#178, fail-closed #181) — used to be covered here. It was RETIRED at #181 /
2026-08-12 (see docs/marc/2026-08-12-decision-context-advisory-retired.md):
Claude Code's own harness already knows the real per-model context window,
warns on it, and auto-compacts by default, so a guard that could only guess
the window and never act was strictly worse. Its tests are removed with it.
This file keeps explicit regression coverage that the #71 and #73 guards,
which do NOT depend on the context window, still fire correctly on their own
conditions now that the third guard's plumbing (env-var window, headroom
gate, `max_context` snapshot, its own debounce-state kind) is gone.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from unittest.mock import patch

HERE = os.path.dirname(os.path.abspath(__file__))
SENTINEL = os.path.join(HERE, "token_sentinel.py")
THRESHOLD = 5  # small, so fixtures stay tiny
OPUS = "claude-opus-4-8-20260101"
SONNET = "claude-sonnet-4-5-20250101"
FABLE = "claude-fable-5-2-20261109"
HAIKU = "claude-haiku-5-5-20261007"

_failures: list[str] = []


def check(cond: bool, msg: str) -> None:
    print(("PASS" if cond else "FAIL") + f": {msg}")
    if not cond:
        _failures.append(msg)


def write_transcript(dirpath: str, name: str, model: str, tool_calls: int) -> str:
    """One real user turn followed by `tool_calls` assistant tool-call requests."""
    path = os.path.join(dirpath, name)
    lines = [{"type": "user", "message": {"role": "user", "content": "do a thing"}}]
    for i in range(tool_calls):
        lines.append({
            "type": "assistant",
            "message": {
                "role": "assistant",
                "model": model,
                "content": [{"type": "tool_use", "id": f"t{i}", "name": "Bash", "input": {}}],
                "usage": {"input_tokens": 10, "cache_read_input_tokens": 0,
                          "cache_creation_input_tokens": 0},
            },
        })
    with open(path, "w", encoding="utf-8") as fh:
        for rec in lines:
            fh.write(json.dumps(rec) + "\n")
    return path


SPIKE_CW = 130_000   # full re-cache write of a big context (above the 20K floor)
STEADY_CR = 130_000  # steady state: cache_read dominates
STEADY_CW = 200      # steady state: tiny incremental write


def write_multiturn(dirpath: str, name: str, turns: list[dict]) -> str:
    """Write a synthetic transcript from a list of turn specs.

    Each turn spec is a dict:
      model      model id for the turn's assistant messages
      cw, cr     cache_creation / cache_read on the turn's FIRST assistant msg
      calls      number of assistant tool-call requests (default 1)
      sidechain  if True, mark the user + assistant records `isSidechain: True`
                 (a subagent turn — must be invisible to the switch guard)
    """
    path = os.path.join(dirpath, name)
    lines: list[dict] = []
    for t in turns:
        side = bool(t.get("sidechain"))
        user = {"type": "user", "message": {"role": "user", "content": "go"}}
        if side:
            user["isSidechain"] = True
        lines.append(user)
        for i in range(t.get("calls", 1)):
            usage = {
                "input_tokens": 10,
                "cache_read_input_tokens": t.get("cr", 0) if i == 0 else 0,
                "cache_creation_input_tokens": t.get("cw", 0) if i == 0 else 0,
            }
            rec = {
                "type": "assistant",
                "message": {
                    "role": "assistant",
                    "model": t["model"],
                    "content": [{"type": "tool_use", "id": f"t{i}",
                                 "name": "Bash", "input": {}}],
                    "usage": usage,
                },
            }
            if side:
                rec["isSidechain"] = True
            lines.append(rec)
    with open(path, "w", encoding="utf-8") as fh:
        for rec in lines:
            fh.write(json.dumps(rec) + "\n")
    return path


def write_mixed_turn(dirpath: str, name: str, main_model: str, main_tokens: int,
                     side_model: str, side_tokens: int) -> str:
    """One real user turn containing ONE main-thread assistant tool-call
    request (small context) followed DIRECTLY by ONE sidechain/subagent
    assistant request (large context) — no intervening `type: user` record in
    between, so both land in the SAME analyzed turn (mirrors a Task-tool
    subagent dispatch happening inside the current turn). Confirms sidechain
    usage still counts toward the turn's cost totals (e.g. `raw_tokens`) even
    though it runs on a separate context/cache (origin: #178 follow-up).
    """
    path = os.path.join(dirpath, name)
    lines = [
        {"type": "user", "message": {"role": "user", "content": "do a thing"}},
        {
            "type": "assistant",
            "message": {
                "role": "assistant",
                "model": main_model,
                "content": [{"type": "tool_use", "id": "m0", "name": "Bash", "input": {}}],
                "usage": {"input_tokens": main_tokens, "cache_read_input_tokens": 0,
                          "cache_creation_input_tokens": 0},
            },
        },
        {
            "type": "assistant",
            "isSidechain": True,
            "message": {
                "role": "assistant",
                "model": side_model,
                "content": [{"type": "tool_use", "id": "s0", "name": "Task", "input": {}}],
                "usage": {"input_tokens": side_tokens, "cache_read_input_tokens": 0,
                          "cache_creation_input_tokens": 0},
            },
        },
    ]
    with open(path, "w", encoding="utf-8") as fh:
        for rec in lines:
            fh.write(json.dumps(rec) + "\n")
    return path


def run_hook(env_tmp: str, transcript_path: str | None, session_id: str,
             stdin_override: str | None = None,
             extra_env: dict | None = None) -> tuple[int, str]:
    env = dict(os.environ)
    env["TMPDIR"] = env_tmp                       # isolate the debounce state dir
    env["MARC_TOKEN_GUARD_THRESHOLD"] = str(THRESHOLD)
    if extra_env:
        env.update({k: str(v) for k, v in extra_env.items()})
    if stdin_override is not None:
        stdin_text = stdin_override
    else:
        stdin_text = json.dumps({"transcript_path": transcript_path,
                                 "session_id": session_id})
    proc = subprocess.run(
        [sys.executable, SENTINEL, "--hook", "--harness", "claude-code"],
        input=stdin_text, capture_output=True, text=True, env=env,
    )
    return proc.returncode, proc.stdout


def parse_advisory(stdout: str) -> dict:
    data = json.loads(stdout)
    check(data.get("hookSpecificOutput", {}).get("hookEventName") == "PostToolUse",
          "advisory hookEventName is PostToolUse")
    check(bool(data.get("hookSpecificOutput", {}).get("additionalContext")),
          "advisory carries non-empty additionalContext")
    check("decision" not in data,
          "advisory has NO top-level 'decision' key (non-blocking)")
    return data



def test_codex_session_guard():
    """Exercise the compiled hook contract using only numeric rollout metadata."""
    from pathlib import Path
    import codex_token_guard as guard

    if guard.fcntl is None:
        return
    # Numeric fields captured from an actual Codex rollout at the first
    # request above 100k input. No messages, identifiers or tool data copied.
    usage = {"type": "event_msg", "payload": {"type": "token_count", "info": {
        "total_token_usage": {"input_tokens": 2169019, "cached_input_tokens": 2081516},
        "last_token_usage": {"input_tokens": 101301, "cached_input_tokens": 98788},
        "model_context_window": 475000,
    }}}
    # Captured from a real request whose token_count arrived after PostToolUse.
    native = {"type": "token_usage_record", "payload": {
        "usage": {"input_tokens": 16799, "cached_input_tokens": 13568},
        "thread_token_usage": {"input_tokens": 16799, "cached_input_tokens": 13568},
    }}
    check(guard._usage(json.dumps(native).encode()) == (16799, 13568, 16799),
          "Codex guard accepts the native pre-hook numeric record")
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        home = root / "codex"
        sessions = home / "sessions" / "2026" / "12" / "28"
        sessions.mkdir(parents=True)
        temp = root / "state"
        temp.mkdir()
        repo = root / "repo"
        (repo / ".agents").mkdir(parents=True)
        session = "12345678-abcd-1234-abcd-123456789abc"
        path = sessions / f"rollout-2026-12-28T12-00-00-{session}.jsonl"
        info = usage["payload"]["info"]
        peak = info["last_token_usage"]["input_tokens"]
        info["last_token_usage"]["input_tokens"] = 99_999
        path.write_text(json.dumps(usage) + "\n")
        info["last_token_usage"]["input_tokens"] = peak
        event = {"session_id": session, "transcript_path": str(path),
                 "hook_event_name": "PostToolUse", "cwd": str(repo)}
        env = dict(os.environ, CODEX_HOME=str(home), TMPDIR=str(temp))
        script = Path(__file__).with_name("codex_token_guard.py")

        def run(**fields):
            response = subprocess.run([sys.executable, "-I", str(script)],
                                      input=json.dumps(dict(event, **fields)),
                                      capture_output=True, text=True, env=env, timeout=10)
            check(response.returncode == 0, "Codex token guard is advisory-only")
            return response.stdout

        check(run() == "", "Codex cumulative input above threshold is insufficient without a peak")
        state_file = temp / f"marc-codex-guard-{os.getuid()}" / f"{session}.json"
        check(json.loads(state_file.read_text())["offset"] == path.stat().st_size,
              "Codex guard checkpoints the consumed rollout prefix")
        suffix = json.dumps(usage)
        with path.open("a") as handle:
            handle.write(suffix[:len(suffix) // 2])
        check(run() == "", "Codex guard waits for a complete appended JSONL record")
        with path.open("a") as handle:
            handle.write(suffix[len(suffix) // 2:] + "\n")
        config = repo / ".agents" / "team.toml"
        if guard.tomllib is not None:
            config.write_text("[token_guard]\ncodex_peak_input_tokens=110000\n")
            check(run() == "", "per-repo Codex peak override takes precedence")
            config.write_text("[token_guard]\ncodex_peak_input_tokens=100000\n")
        from unittest.mock import patch
        with patch.object(guard, "tomllib", None):
            check(guard._session_threshold(event) == 100_000,
                  "the Codex guard uses its default in Python without tomllib")
        advice = json.loads(run())
        message = advice["systemMessage"]
        check("2,169,019" in message and "2,081,516" in message and "101,301" in message
              and "next work-item boundary" in message and "continue" not in advice,
              "Codex warning reports cumulative input, cache and peak with boundary advice")
        check(run() == "", "Codex warning appears at most once for a session")
        auth = home / "auth.json"
        auth.write_text(json.dumps(usage) + "\n")
        alternate = "12345678-abcd-1234-abcd-123456789abd"
        alias = sessions / f"rollout-2026-12-28T12-00-00-{alternate}.jsonl"
        alias.symlink_to(auth)
        check(run(session_id=alternate, transcript_path=str(auth)) == ""
              and run(session_id=alternate, transcript_path=str(alias)) == "",
              "Codex guard rejects out-of-tree and symlink paths without an advisory")
        outside = root / "outside"
        outside.mkdir()
        (outside / alias.name).write_text(suffix + "\n")
        shadow = sessions / "outside-link"
        shadow.symlink_to(outside, target_is_directory=True)
        check(run(session_id=alternate, transcript_path=str(shadow / alias.name)) == "",
              "Codex guard rejects symlinked intermediate rollout directories")
        long_path = sessions / alias.name.replace(alternate, "12345678-abcd-1234-abcd-123456789abe")
        with long_path.open("wb") as handle:
            handle.write(suffix.encode() + b"\n")
            handle.truncate(2 * guard.SCAN_BYTES)
        check("101,301" in run(session_id="12345678-abcd-1234-abcd-123456789abe",
                               transcript_path=str(long_path)),
              "Codex guard emits after the observed crossing with more than one scan window left")
        backlog_session = "12345678-abcd-1234-abcd-123456789ac0"
        backlog = sessions / path.name.replace(session, backlog_session)
        with backlog.open("wb") as handle:
            handle.seek(guard.SCAN_BYTES + 5)
            handle.write(b"\n" + suffix.encode() + b"\n")
        check("101,301" in run(session_id=backlog_session, transcript_path=str(backlog)),
              "Codex guard reaches a crossing beyond the first scan window on the same hook")
        split_session = "12345678-abcd-1234-abcd-123456789ac2"
        split_path = sessions / path.name.replace(session, split_session)
        with split_path.open("wb") as handle:
            handle.seek(guard.SCAN_BYTES - len(suffix) // 2)
            handle.write(b"\n" + suffix.encode() + b"\n")
        check("101,301" in run(session_id=split_session, transcript_path=str(split_path)),
              "Codex guard rereads a complete usage record split across file chunks")
        busy_session = "12345678-abcd-1234-abcd-123456789abf"
        busy_path = sessions / long_path.name.replace("12345678-abcd-1234-abcd-123456789abe", busy_session)
        lock = state_file.parent / f"{busy_session}.lock"
        lock.touch(mode=0o600)
        busy_path.write_text("")
        with lock.open("rb") as owner:
            guard.fcntl.flock(owner, guard.fcntl.LOCK_EX)
            busy_path.write_text(suffix + "\n")
            payload = dict(event, session_id=busy_session, transcript_path=str(busy_path),
                           tool_response="x" * (guard.HOOK_BYTES + 256 * 1024))
            with subprocess.Popen([sys.executable, "-I", str(script)],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  env=env, text=True) as process:
                import threading
                release = threading.Timer(0.15, guard.fcntl.flock, args=(owner, guard.fcntl.LOCK_UN))
                release.start()
                try:
                    process.stdin.write(json.dumps(payload))
                    process.stdin.close()
                    process.stdin = None
                    output, _ = process.communicate(timeout=10)
                finally:
                    release.join()
            check(process.returncode == 0 and "101,301" in output,
                  "Codex hook waits through lock contention and accepts oversized tool output")
        moved = state_file.parent.with_name("moved-checkpoint")
        state_file.parent.rename(moved)
        state_file.parent.symlink_to(moved, target_is_directory=True)
        new_session = "12345678-abcd-1234-abcd-123456789ac1"
        valid_path = sessions / path.name.replace(session, new_session)
        valid_path.write_text(suffix + "\n")
        check(run(session_id=new_session, transcript_path=str(valid_path)) == ""
              and not list(moved.glob(f"{new_session}.*")),
              "Codex hook refuses a symlinked checkpoint directory for a valid rollout")




def main() -> int:
    with tempfile.TemporaryDirectory() as work:
        fixtures = os.path.join(work, "fixtures")
        state_tmp = os.path.join(work, "state")
        os.makedirs(fixtures)
        os.makedirs(state_tmp)

        # 1. Below threshold on Opus -> silent.
        below = write_transcript(fixtures, "below.jsonl", OPUS, THRESHOLD - 1)
        rc, out = run_hook(state_tmp, below, "sess-below")
        check(rc == 0, "below-threshold: exit 0")
        check(out.strip() == "", "below-threshold: no advisory emitted")

        # 2. Crossing N -> fires once; same band next call -> debounced silent.
        at_n = write_transcript(fixtures, "at_n.jsonl", OPUS, THRESHOLD)
        rc, out = run_hook(state_tmp, at_n, "sess-cross")
        check(rc == 0, "crossing N: exit 0")
        check(out.strip() != "", "crossing N: advisory fires once")
        if out.strip():
            parse_advisory(out)

        past_n = write_transcript(fixtures, "past_n.jsonl", OPUS, THRESHOLD + 1)
        rc, out = run_hook(state_tmp, past_n, "sess-cross")  # same session -> debounce
        check(rc == 0, "same band (N+1): exit 0")
        check(out.strip() == "", "same band (N+1): debounced, no second advisory")

        # 3. Re-arms and fires again at the 2N band.
        at_2n = write_transcript(fixtures, "at_2n.jsonl", OPUS, 2 * THRESHOLD)
        rc, out = run_hook(state_tmp, at_2n, "sess-cross")  # same session
        check(rc == 0, "2N band: exit 0")
        check(out.strip() != "", "2N band: advisory re-arms and fires again")

        # 4. Sonnet-only turn, well past threshold -> never fires.
        sonnet = write_transcript(fixtures, "sonnet.jsonl", SONNET, 3 * THRESHOLD)
        rc, out = run_hook(state_tmp, sonnet, "sess-sonnet")
        check(rc == 0, "sonnet-only: exit 0")
        check(out.strip() == "", "sonnet-only: no advisory (premium-tier-only guard)")

        # 4b. Fable turn crossing N -> fires (#383: gates run on fable).
        fable = write_transcript(fixtures, "fable.jsonl", FABLE, THRESHOLD)
        rc, out = run_hook(state_tmp, fable, "sess-fable")
        check(rc == 0, "fable crossing N: exit 0")
        check(out.strip() != "", "fable crossing N: advisory fires (premium tier)")
        if out.strip():
            data = parse_advisory(out)
            check("Sonnet" in data.get("systemMessage", ""),
                  "fable advisory still points to the cheaper Sonnet tier")

        # 4c. Haiku-only turn, well past threshold -> never fires.
        haiku = write_transcript(fixtures, "haiku.jsonl", HAIKU, 3 * THRESHOLD)
        rc, out = run_hook(state_tmp, haiku, "sess-haiku")
        check(rc == 0, "haiku-only: exit 0")
        check(out.strip() == "", "haiku-only: no advisory (premium-tier-only guard)")

        # 5. Robustness: garbage stdin, empty stdin, missing transcript -> exit 0, silent.
        rc, out = run_hook(state_tmp, None, "sess-x", stdin_override="not json {{{")
        check(rc == 0 and out.strip() == "", "garbage stdin: exit 0, silent")
        rc, out = run_hook(state_tmp, None, "sess-x", stdin_override="")
        check(rc == 0 and out.strip() == "", "empty stdin: exit 0, silent")
        rc, out = run_hook(state_tmp, os.path.join(fixtures, "nope.jsonl"), "sess-x")
        check(rc == 0 and out.strip() == "", "missing transcript: exit 0, silent")

        # ---- Model-switch guard (origin: #73) -----------------------------

        # (a) MAIN-thread A->B switch WITH cache-write spike -> warns once.
        switch = write_multiturn(fixtures, "switch.jsonl", [
            {"model": SONNET, "cw": STEADY_CW, "cr": STEADY_CR},   # baseline A
            {"model": OPUS, "cw": SPIKE_CW, "cr": 0},              # switch to B (spike)
        ])
        rc, out = run_hook(state_tmp, switch, "sess-switch")
        check(rc == 0, "switch A->B: exit 0")
        check(out.strip() != "", "switch A->B with spike: warns")
        if out.strip():
            data = parse_advisory(out)
            ctx = data.get("hookSpecificOutput", {}).get("additionalContext", "")
            check("model-switch" in ctx and SONNET in ctx and OPUS in ctx,
                  "switch advisory names the A->B switch")

        # ... and is debounced: another tool call in the SAME switch turn -> silent.
        switch2 = write_multiturn(fixtures, "switch2.jsonl", [
            {"model": SONNET, "cw": STEADY_CW, "cr": STEADY_CR},
            {"model": OPUS, "cw": SPIKE_CW, "cr": 0, "calls": 2},
        ])
        rc, out = run_hook(state_tmp, switch2, "sess-switch")  # same session
        check(rc == 0, "switch debounce: exit 0")
        check(out.strip() == "", "switch A->B: warns exactly once (debounced)")

        # (b) steady-state same-model turns -> no warn.
        steady = write_multiturn(fixtures, "steady.jsonl", [
            {"model": OPUS, "cw": STEADY_CW, "cr": STEADY_CR},
            {"model": OPUS, "cw": STEADY_CW, "cr": STEADY_CR},
        ])
        rc, out = run_hook(state_tmp, steady, "sess-steady")
        check(rc == 0, "steady-state: exit 0")
        check(out.strip() == "", "steady-state same-model: no warn")

        # (c) FALSE-POSITIVE TRAP: subagent/sidechain on a different model, with
        #     its own cache-write spike, must NOT warn — the operator's main
        #     thread stayed on one model the whole time.
        subagent = write_multiturn(fixtures, "subagent.jsonl", [
            {"model": OPUS, "cw": STEADY_CW, "cr": STEADY_CR},           # main A
            {"model": SONNET, "cw": SPIKE_CW, "cr": 0, "sidechain": True},  # subagent B (spike)
            {"model": OPUS, "cw": STEADY_CW, "cr": STEADY_CR},           # main A continues
        ])
        rc, out = run_hook(state_tmp, subagent, "sess-subagent")
        check(rc == 0, "subagent different model: exit 0")
        check(out.strip() == "",
              "subagent/sidechain different model: NO warn (false-positive trap)")

        # (d) initial model only -> no warn (first model is never a switch).
        initial = write_multiturn(fixtures, "initial.jsonl", [
            {"model": OPUS, "cw": SPIKE_CW, "cr": 0},  # even with a spike, no prior
        ])
        rc, out = run_hook(state_tmp, initial, "sess-initial")
        check(rc == 0, "initial model: exit 0")
        check(out.strip() == "", "initial model only: no warn")

        # (a') a real switch whose re-cache write is BELOW the floor -> no warn
        #      (guards against noise; steady-state cache-read stays dominant).
        tiny = write_multiturn(fixtures, "tiny.jsonl", [
            {"model": SONNET, "cw": STEADY_CW, "cr": STEADY_CR},
            {"model": OPUS, "cw": STEADY_CW, "cr": STEADY_CR},  # switch but no spike
        ])
        rc, out = run_hook(state_tmp, tiny, "sess-tiny")
        check(rc == 0, "sub-floor switch: exit 0")
        check(out.strip() == "", "switch without cache-write spike: no warn")

        # ---- Sidechain cost accounting (origin: #178 follow-up) ------------
        #
        # A large subagent/sidechain request must still be counted in the
        # turn's COST totals (raw_tokens), even though it runs on a separate
        # context/cache from the operator's main thread. Driven through the
        # real manual-CLI subprocess path (same script, non-hook mode).
        MAIN_CTX = 500
        SIDE_CTX = 2_000_000
        mixed = write_mixed_turn(fixtures, "mixed_sidechain.jsonl",
                                 SONNET, MAIN_CTX, SONNET, SIDE_CTX)
        cli = subprocess.run(
            [sys.executable, SENTINEL, mixed, "--tokens", "1", "--calls", "1",
             "--harness", "claude-code"],
            capture_output=True, text=True,
        )
        check(cli.returncode in (0, 1), "manual CLI on mixed transcript: runs cleanly")
        check(f"raw tokens: {MAIN_CTX + SIDE_CTX}" in cli.stdout,
              "sidechain usage is still counted in the turn's raw-token cost total")

        # ---- Retired context-size guard: regression coverage for the two ----
        # guards that survive it (origin: #181 / 2026-08-12). The removed
        # guard's own tests (band derivation, headroom gate, fail-closed
        # window handling) are removed with it; what remains is proof that
        # #71 and #73, which never depended on the context window, still fire
        # correctly now that the third guard's plumbing is gone.
        runaway_survives = write_transcript(fixtures, "runaway_survives.jsonl",
                                            OPUS, THRESHOLD)
        rc, out = run_hook(state_tmp, runaway_survives, "sess-retired-runaway")
        check(rc == 0, "call-count guard after guard-3 removal: exit 0")
        check(out.strip() != "",
              "#71 call-count guard still fires after the context-size guard "
              "was retired")
        if out.strip():
            data = parse_advisory(out)
            ctx = data.get("hookSpecificOutput", {}).get("additionalContext", "")
            check("Runaway-loop" in ctx,
                  "the advisory is the call-count guard, not a stray "
                  "context-size one (which no longer exists)")

        switch_survives = write_multiturn(fixtures, "switch_survives.jsonl", [
            {"model": SONNET, "cw": STEADY_CW, "cr": STEADY_CR},
            {"model": OPUS, "cw": SPIKE_CW, "cr": 0},
        ])
        rc, out = run_hook(state_tmp, switch_survives, "sess-retired-switch")
        check(rc == 0, "model-switch guard after guard-3 removal: exit 0")
        check(out.strip() != "",
              "#73 model-switch guard still fires after the context-size "
              "guard was retired")
        if out.strip():
            data = parse_advisory(out)
            ctx = data.get("hookSpecificOutput", {}).get("additionalContext", "")
            check("model-switch" in ctx and SONNET in ctx and OPUS in ctx,
                  "the advisory is the model-switch guard, not a stray "
                  "context-size one (which no longer exists)")

    # --- #402: cache writes weighted per TTL (1.25x 5m, 2x 1h), sidechain bucket
    sys.path.insert(0, HERE)
    import token_sentinel as ts
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "cw.jsonl")
        recs = [
            {"type": "user", "message": {"role": "user", "content": "go"}},
            {"type": "assistant", "message": {"model": OPUS, "content": [], "usage": {
                "input_tokens": 10, "cache_read_input_tokens": 1000,
                "cache_creation_input_tokens": 100_000,
                "cache_creation": {"ephemeral_5m_input_tokens": 40_000,
                                   "ephemeral_1h_input_tokens": 60_000}}}},
            {"type": "assistant", "isSidechain": True, "message": {
                "model": SONNET, "content": [], "usage": {
                    "input_tokens": 0, "cache_read_input_tokens": 0,
                    "cache_creation_input_tokens": 8_000}}},  # aggregate only
        ]
        with open(path, "w", encoding="utf-8") as fh:
            for r in recs:
                fh.write(json.dumps(r) + "\n")
        t = ts.analyze(path)[0]
        main_cw = 40_000 * 1.25 + 60_000 * 2.0   # 170_000
        side_cw = 8_000 * 1.25                   # fallback 10_000
        check(t["cache_write_weighted"] == main_cw + side_cw,
              f"cache_write_weighted applies per-TTL + fallback ({t['cache_write_weighted']})")
        check(t["sc_cache_write"] == 8_000 and t["sc_cache_write_weighted"] == side_cw,
              "sidechain cache-write is its own bucket")
        check(t["cache_write_tokens"] == 108_000, "raw cache_write_tokens unchanged")
        check(t["tokens"] == 10 + 100_000 + 8_000 + 70_000 + 2_000 + 100,
              f"weighted = fresh + cache-write premium + 0.1*cache_read ({t['tokens']})")

    # --- #402 REV-1: real on-disk layout, subagents/ siblings of the main file
    with tempfile.TemporaryDirectory() as td:
        main_path = os.path.join(td, "sess1.jsonl")
        os.makedirs(os.path.join(td, "sess1", "subagents"))
        def asst(ts, cw5=0, cw1=0, side=False):
            r = {"type": "assistant", "timestamp": ts, "message": {
                "model": SONNET, "content": [], "usage": {
                    "input_tokens": 0, "cache_creation_input_tokens": cw5 + cw1,
                    "cache_creation": {"ephemeral_5m_input_tokens": cw5,
                                       "ephemeral_1h_input_tokens": cw1}}}}
            if side:
                r["isSidechain"] = True
            return r
        def usr(ts):
            return {"type": "user", "timestamp": ts, "message": {"role": "user", "content": "go"}}
        with open(main_path, "w", encoding="utf-8") as fh:
            for r in [usr("2026-01-01T00:00:00Z"), asst("2026-01-01T00:00:01Z", cw1=1000),
                      usr("2026-01-01T00:10:00Z"), asst("2026-01-01T00:10:01Z", cw1=500)]:
                fh.write(json.dumps(r) + "\n")
        with open(os.path.join(td, "sess1", "subagents", "agent-a.jsonl"), "w", encoding="utf-8") as fh:
            for r in [asst("2026-01-01T00:00:30Z", cw5=4000, side=True),
                      asst("2026-01-01T00:10:30Z", cw5=800, side=True),
                      {"type": "assistant", "message": {"usage": {"input_tokens": float("nan"),
                          "output_tokens": "9", "cache_creation_input_tokens": -5}}}]:
                fh.write(json.dumps(r) + "\n")
        base = ts.analyze(main_path)
        check(all(t["sc_cache_write"] == 0 for t in base),
              "analyze() default ignores subagent files (PostToolUse guard path unchanged)")
        a = ts.analyze(main_path, include_subagents=True)
        b = ts.analyze(main_path, include_subagents=True)
        check(a == b, "analyze with subagents is deterministic (backfill idempotent)")
        check([t["sc_cache_write"] for t in a] == [4000, 800],
              f"subagent files attributed to the right turns ({[t['sc_cache_write'] for t in a]})")
        check([t["cache_write_weighted"] for t in a] == [2000 + 5000, 1000 + 1000],
              "main + subagent cache-write weighted once each (no double count)")
        check([t["cache_write_tokens"] for t in a] == [5000, 1300],
              "raw cache_write_tokens = main + subagent, counted once")
        check(a[0]["calls"] == base[0]["calls"] and a[0]["main_model"] == base[0]["main_model"],
              "subagent files never touch calls/main-thread fields")
    check(ts._safe_int(float("inf")) == 0 and ts._safe_int(-3) == 0 and ts._safe_int("7") == 0
          and ts._safe_int(True) == 0 and ts._safe_int(7.9) == 7,
          "_safe_int: non-finite/negative/str/bool -> 0, float truncates")

    # --- #402 REV-7: usage shared by records with one message.id counts once
    with tempfile.TemporaryDirectory() as td:
        mp = os.path.join(td, "s.jsonl")
        os.makedirs(os.path.join(td, "s", "subagents"))
        def rec(mid, cw, tool=False, output=0):
            m = {"model": SONNET, "usage": {"cache_creation_input_tokens": cw, "output_tokens": output},
                 "content": [{"type": "tool_use", "id": "t", "name": "Bash", "input": {}}] if tool else []}
            if mid:
                m["id"] = mid
            return {"type": "assistant", "timestamp": "2026-01-01T00:00:01Z", "message": m}
        with open(mp, "w", encoding="utf-8") as fh:
            for r in [{"type": "user", "timestamp": "2026-01-01T00:00:00Z",
                       "message": {"content": "go"}},
                      rec("a", 100, True, 4), rec("a", 90, True, 10), rec(None, 10, output=2), rec(None, 10, output=3)]:
                fh.write(json.dumps(r) + "\n")
        with open(os.path.join(td, "s", "subagents", "agent-1.jsonl"), "w", encoding="utf-8") as fh:
            fh.write(json.dumps(rec("a", 100, output=15)) + "\n" + json.dumps(rec("b", 50, output=6)) + "\n")
        t = ts.analyze(mp, include_subagents=True)[0]
        check(t["cache_write_tokens"] == 100 + 10 + 10 + 50,
              f"duplicate message.id usage summed once, id-less counted each ({t['cache_write_tokens']})")
        check(t["calls"] == 2, "tool_use calls still counted per record")
        check(t["output_tokens"] == 26, "streamed duplicates use per-field maxima across files")
        # Malformed main records must not drop telemetry for the rest of the transcript.
        with open(mp, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"type": "assistant", "message": "bad"}) + "\n")
            fh.write(json.dumps(rec("c", 1, output=7)) + "\n")
        try:
            repaired = ts.analyze(mp, include_subagents=True)[0]
            check(repaired["output_tokens"] == 33, "malformed main message skipped")
        except (AttributeError, TypeError):
            check(False, "malformed main message skipped")

    # #406: file cap uses on-disk bytes and rejects already oversized files,
    # even when their first record would otherwise fit.
    with tempfile.TemporaryDirectory() as td:
        mp = os.path.join(td, "safe.jsonl")
        subdir = os.path.join(td, "safe", "subagents")
        os.makedirs(subdir)
        with open(mp, "w", encoding="utf-8") as fh:
            fh.write(json.dumps({"type": "user", "message": {"content": "go"}}) + "\n")
        sample = json.dumps({"type": "assistant", "message": {
            "usage": {"output_tokens": 5}, "content": "é" * 80}},
            ensure_ascii=False).encode("utf-8") + b"\n"
        sub = os.path.join(subdir, "agent-a.jsonl")
        with open(sub, "wb") as fh:
            fh.write(sample + b" " * 100)
        with patch.object(ts, "MAX_SUBAGENT_FILE_BYTES", len(sample)):
            check(ts.analyze(mp, include_subagents=True)[0]["output_tokens"] == 0,
                  "oversized subagent file skipped before reading")
        with open(sub, "wb") as fh:
            fh.write(sample)
        with patch.object(ts, "MAX_SUBAGENT_FILE_BYTES", len(sample) - 1):
            check(ts.analyze(mp, include_subagents=True)[0]["output_tokens"] == 0,
                  "subagent cap counts UTF-8 bytes")
        with patch.object(ts, "MAX_SUBAGENT_FILE_BYTES", len(sample)):
            check(ts.analyze(mp, include_subagents=True)[0]["output_tokens"] == 5,
                  "subagent at byte cap is read")
        # Simulate a producer growing the file immediately after fstat:
        # the read cap must still apply, including to a single very long line.
        real_fstat = os.fstat
        with open(sub, "wb") as fh:
            fh.write(b"")
        def grow_after_fstat(fd):
            st = real_fstat(fd)
            with open(sub, "ab") as fh:
                fh.write(sample + sample)
            return st
        with patch.object(ts.os, "fstat", side_effect=grow_after_fstat):
            with patch.object(ts, "MAX_SUBAGENT_FILE_BYTES", len(sample)):
                check(ts.analyze(mp, include_subagents=True)[0]["output_tokens"] == 5,
                      "growing subagent file read remains byte bounded")
        if hasattr(os, "O_NOFOLLOW") and hasattr(os, "mkfifo"):
            real_open = os.open
            target = os.path.join(td, "target")
            with open(target, "wb") as fh:
                fh.write(sample)
            def swap_at_open(path, flags, *args, **kwargs):
                if path == sub:
                    os.unlink(sub)
                    os.symlink(target, sub)
                    check(bool(flags & os.O_NOFOLLOW) and bool(flags & os.O_NONBLOCK),
                          "open uses NOFOLLOW and NONBLOCK")
                return real_open(path, flags, *args, **kwargs)
            with patch.object(ts.os, "open", side_effect=swap_at_open):
                check(ts.analyze(mp, include_subagents=True)[0]["output_tokens"] == 0,
                      "symlink swap between lstat and open rejected")
            os.unlink(sub)
            with open(sub, "wb") as fh:
                fh.write(sample)
            def fifo_at_open(path, flags, *args, **kwargs):
                if path == sub:
                    os.unlink(sub)
                    os.mkfifo(sub)
                return real_open(path, flags, *args, **kwargs)
            with patch.object(ts.os, "open", side_effect=fifo_at_open):
                check(ts.analyze(mp, include_subagents=True)[0]["output_tokens"] == 0,
                      "FIFO swap between lstat and open rejected without blocking")

    # #76: manual reports require an explicit input, and oversized JSONL is skipped.
    manual = subprocess.run([sys.executable, SENTINEL, "--harness", "claude-code"],
                            capture_output=True, text=True)
    check(manual.returncode == 2 and not manual.stdout and "explicit" in manual.stderr,
          "manual diagnostics require an explicit session path")
    with tempfile.TemporaryDirectory() as td:
        transcript = os.path.join(td, "bounded.jsonl")
        with open(transcript, "wb") as fh:
            fh.write(b"x" * 140000 + b"\n")
            fh.write(b'{"type":"user","message":{"content":"after"}}\n')
        with patch.object(ts, "MAX_TRANSCRIPT_LINE_CHARS", 128):
            check([turn["prompt"] for turn in ts.analyze(transcript)] == ["after"],
                  "oversized record discarded without losing the next record")
        with open(transcript, "wb") as fh:
            fh.write(b'{"type":"user","message":{"content":"one"}}\r'
                     b'{"type":"user","message":{"content":"two"}}\r')
        check([turn["prompt"] for turn in ts.analyze(transcript)] == ["one", "two"],
              "bounded reader preserves universal newline handling")
        with open(transcript, "wb") as fh:
            fh.write(b"1234\r\n12345\n1234")
        with patch.object(ts, "MAX_TRANSCRIPT_LINE_CHARS", 4):
            check(list(ts.transcript_lines(transcript)) == ["1234\n", "1234"],
                  "record cap is independent of line termination")
        with patch.object(ts.tempfile, "gettempdir", return_value=td):
            state = ts._state_path("session")
            if hasattr(os, "getuid"):
                check(os.stat(os.path.dirname(state)).st_mode & 0o777 == 0o700,
                      "debounce directory is private per uid")
                os.chmod(os.path.dirname(state), 0o755)
                check(ts.should_warn(model=OPUS, count=25, threshold=25,
                                     turn_index=0, session_key="session"),
                      "runaway warning survives an unsafe debounce directory")
                check(ts.should_warn_switch(session_key="session", turn_index=0,
                                            from_model=OPUS, to_model=SONNET),
                      "switch warning survives an unsafe debounce directory")
                check(not os.listdir(os.path.dirname(state)),
                      "unsafe debounce directory receives no writes")
                os.chmod(os.path.dirname(state), 0o500)
                check(ts.should_warn(model=OPUS, count=25, threshold=25,
                                     turn_index=0, session_key="session"),
                      "read-only debounce directory preserves warnings")
                with tempfile.TemporaryDirectory(dir=td) as unsafe_parent:
                    os.chmod(unsafe_parent, 0o777)
                    nested = os.path.join(unsafe_parent, "private")
                    os.mkdir(nested, mode=0o700)
                    with patch.object(ts.tempfile, "gettempdir", return_value=nested):
                        check(ts.should_warn(model=OPUS, count=25, threshold=25,
                                             turn_index=0, session_key="session"),
                              "unsafe shared temp parent preserves the advisory")
                        check(not os.listdir(nested),
                              "private temp parent under an unsafe ancestor gets no state directory")

    # --- #386 REV-2: an unsupported harness is a silent no-op hook / CLI exit 2
    for label, argv, want_rc in (
            ("hook", ["--hook", "--harness", "codex"], 0),
            ("cli", ["--harness", "codex"], 2)):
        r = subprocess.run([sys.executable, SENTINEL] + argv, input="{}",
                           capture_output=True, text=True)
        check(r.returncode == want_rc and r.stdout == ""
              and "unavailable" in r.stderr,
              f"--harness codex ({label}): exit {want_rc}, empty stdout, "
              f"'unavailable' on stderr")

    test_codex_session_guard()

    if _failures:
        print(f"\n{len(_failures)} FAILURE(S):")
        for m in _failures:
            print(f"  - {m}")
        return 1
    print("\nAll token-guard self-tests passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
