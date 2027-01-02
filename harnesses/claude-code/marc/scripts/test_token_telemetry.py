#!/usr/bin/env python3
"""Self-test for the opt-in token-telemetry recorder (origin: #149).

Deterministic, offline, zero token cost. Synthesizes fake transcript/team.toml
fixtures (no real paths/names/session ids) and asserts:
  * the toggle is OFF by default (missing team.toml, missing section,
    `enabled = false`, malformed value) -> no telemetry file is created at all.
  * `enabled = true` -> the Stop hook writes EXACTLY one well-formed JSONL
    line for the completed turn, with the whitelisted numeric-only schema
    (no `prompt`/message-body field ever leaks through).
  * a missing/unreadable transcript -> exit 0, no write, even when enabled.
  * the hook always exits 0 (warn-only contract) regardless of outcome.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from unittest.mock import patch

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import token_telemetry as tt  # noqa: E402

_failures: list[str] = []


def check(cond: bool, msg: str) -> None:
    status = "ok" if cond else "FAIL"
    print(f"[{status}] {msg}")
    if not cond:
        _failures.append(msg)


def write_transcript(path: str, turns: list[dict]) -> None:
    """Each turn dict: {"model": ..., "input": N, "output": N, "cache_read": N,
    "cache_write": N}. Writes one user record + one assistant record per turn."""
    with open(path, "w", encoding="utf-8") as fh:
        for i, t in enumerate(turns):
            user_rec = {"type": "user", "message": {"content": f"turn {i} prompt text"}}
            fh.write(json.dumps(user_rec) + "\n")
            assistant_rec = {
                "type": "assistant",
                "timestamp": "2026-07-21T00:00:00.000Z",
                "message": {
                    "model": t["model"],
                    "content": [],
                    "usage": {
                        "input_tokens": t.get("input", 0),
                        "output_tokens": t.get("output", 0),
                        "cache_read_input_tokens": t.get("cache_read", 0),
                        "cache_creation_input_tokens": t.get("cache_write", 0),
                    },
                },
            }
            fh.write(json.dumps(assistant_rec) + "\n")


def write_team_toml(path: str, telemetry_block: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("[github]\ngh_org = \"Test\"\ngh_repo = \"Test/repo\"\n")
        fh.write(telemetry_block)


def run_hook_subprocess(*, project_dir: str, plugin_root: str, state_dir: str,
                         transcript_path: str, session_id: str = "sess-1") -> tuple[int, str]:
    hook = os.path.join(plugin_root, "hooks", "token-telemetry.sh")
    payload = json.dumps({
        "session_id": session_id,
        "cwd": project_dir,
        "transcript_path": transcript_path,
        "hook_event_name": "Stop",
    })
    env = dict(os.environ)
    env["CLAUDE_PROJECT_DIR"] = project_dir
    env["CLAUDE_PLUGIN_ROOT"] = plugin_root
    env["MARC_STATE_DIR"] = state_dir
    proc = subprocess.run(["bash", hook], input=payload, capture_output=True,
                           text=True, env=env, timeout=15)
    return proc.returncode, proc.stdout


def setup_plugin_root(base: str) -> str:
    """Stage a minimal CLAUDE_PLUGIN_ROOT with the real hook + real scripts
    (symlinked-in-spirit via copy, so the test exercises the actual shipped
    files, not a reimplementation)."""
    plugin_root = os.path.join(base, "plugin")
    os.makedirs(os.path.join(plugin_root, "hooks"), exist_ok=True)
    os.makedirs(os.path.join(plugin_root, "scripts"), exist_ok=True)
    repo_root = os.path.dirname(os.path.dirname(HERE))
    with open(os.path.join(plugin_root, "compile.json"), "w", encoding="utf-8") as fh:
        json.dump({"hook_dialect": "claude-code"}, fh)
    hook_src = os.path.join(repo_root, "harnesses", "claude-code", "marc", "hooks",
                             "token-telemetry.sh")
    with open(hook_src, "r", encoding="utf-8") as fh:
        hook_text = fh.read()
    with open(os.path.join(plugin_root, "hooks", "token-telemetry.sh"), "w",
              encoding="utf-8") as fh:
        fh.write(hook_text)
    for name in ("find-python.sh", "hook_support.py", "token_telemetry.py", "token_sentinel.py",
                 "telemetry_runtime.py"):
        with open(os.path.join(HERE, name), "r", encoding="utf-8") as fh:
            content = fh.read()
        with open(os.path.join(plugin_root, "scripts", name), "w", encoding="utf-8") as fh:
            fh.write(content)
    return plugin_root


def main() -> int:
    # --- Unit-level: toggle parsing -----------------------------------------
    check(tt.is_enabled("[telemetry]\nenabled = true\n") is True,
          "is_enabled: 'enabled = true' -> True")
    check(tt.is_enabled("[telemetry]\nenabled = false\n") is False,
          "is_enabled: 'enabled = false' -> False")
    check(tt.is_enabled("[telemetry]\n") is False,
          "is_enabled: missing key -> False")
    check(tt.is_enabled("") is False,
          "is_enabled: empty file -> False")
    check(tt.is_enabled("[telemetry]\nenabled = TRUE\n") is True,
          "is_enabled: value comparison is case-insensitive ('TRUE' also enables)")
    check(tt.is_enabled("[telemetry]\nenabled = yes\n") is False,
          "is_enabled: only 'true' (any case) enables, not 'yes'/other truthy strings")

    # --- Unit-level: record schema whitelist --------------------------------
    turn = {"model": "claude-opus-4-8-20260101", "input_tokens": 100,
            "output_tokens": 50, "cache_read_tokens": 200, "cache_write_tokens": 10,
            "tokens": 121, "cache_write_weighted": 20, "sc_cache_write": 4,
            "sc_cache_write_weighted": 8, "last_ts": "2026-07-21T00:00:00.000Z",
            "prompt": "this is message-body text that must NEVER leak"}
    record = tt.build_record(turn, session_id="sess-abc", turn_index=2, repo="myrepo")
    check("prompt" not in record, "build_record: never forwards the 'prompt' (message-body) field")
    expected_keys = {"ts", "session_id", "turn_index", "model", "input", "output",
                     "cache_read", "cache_write", "weighted", "repo",
                     "cache_write_weighted", "sc_cache_write", "sc_cache_write_weighted",
                     "schema_version"}
    check(set(record.keys()) == expected_keys,
          f"build_record: schema is exactly {sorted(expected_keys)}, got {sorted(record.keys())}")
    check(record["cache_write_weighted"] == 20 and record["sc_cache_write_weighted"] == 8
          and record["sc_cache_write"] == 4, "build_record: carries the cache-write buckets (#402)")
    check(record["input"] == 100 and record["output"] == 50
          and record["cache_read"] == 200 and record["cache_write"] == 10
          and record["weighted"] == 121 and record["session_id"] == "sess-abc"
          and record["turn_index"] == 2 and record["repo"] == "myrepo",
          "build_record: field values map correctly from the analyze() turn dict")

    # --- End-to-end: OFF by default (no team.toml at all) -------------------
    with tempfile.TemporaryDirectory() as base:
        project = os.path.join(base, "proj-off1")
        os.makedirs(project, exist_ok=True)
        state = os.path.join(base, "state-off1")
        plugin_root = setup_plugin_root(base)
        transcript = os.path.join(base, "session.jsonl")
        write_transcript(transcript, [{"model": "claude-sonnet-4-5", "input": 10,
                                        "output": 5, "cache_read": 0, "cache_write": 0}])
        rc, _ = run_hook_subprocess(project_dir=project, plugin_root=plugin_root,
                                     state_dir=state, transcript_path=transcript)
        check(rc == 0, "OFF (no team.toml): hook exits 0")
        check(not os.path.exists(os.path.join(state, "token-telemetry.jsonl")),
              "OFF (no team.toml): no telemetry file written")

    # --- End-to-end: OFF (enabled = false explicitly) ------------------------
    with tempfile.TemporaryDirectory() as base:
        project = os.path.join(base, "proj-off2")
        write_team_toml(os.path.join(project, ".agents", "team.toml"),
                         "\n[telemetry]\nenabled = false\n")
        state = os.path.join(base, "state-off2")
        plugin_root = setup_plugin_root(base)
        transcript = os.path.join(base, "session.jsonl")
        write_transcript(transcript, [{"model": "claude-sonnet-4-5", "input": 10,
                                        "output": 5, "cache_read": 0, "cache_write": 0}])
        rc, _ = run_hook_subprocess(project_dir=project, plugin_root=plugin_root,
                                     state_dir=state, transcript_path=transcript)
        check(rc == 0, "OFF (enabled = false): hook exits 0")
        check(not os.path.exists(os.path.join(state, "token-telemetry.jsonl")),
              "OFF (enabled = false): no telemetry file written")

    # --- End-to-end: ON -> exactly one well-formed JSONL line ---------------
    with tempfile.TemporaryDirectory() as base:
        project = os.path.join(base, "proj-on")
        write_team_toml(os.path.join(project, ".agents", "team.toml"),
                         "\n[telemetry]\nenabled = true\n")
        state = os.path.join(base, "state-on")
        plugin_root = setup_plugin_root(base)
        transcript = os.path.join(base, "session.jsonl")
        write_transcript(transcript, [
            {"model": "claude-opus-4-8-20260101", "input": 1000, "output": 200,
             "cache_read": 500, "cache_write": 0},
            {"model": "claude-opus-4-8-20260101", "input": 300, "output": 100,
             "cache_read": 900, "cache_write": 50},
        ])
        rc, _ = run_hook_subprocess(project_dir=project, plugin_root=plugin_root,
                                     state_dir=state, transcript_path=transcript,
                                     session_id="sess-on-1")
        telemetry_file = os.path.join(state, "token-telemetry.jsonl")
        check(rc == 0, "ON: hook exits 0")
        check(os.path.isfile(telemetry_file), "ON: telemetry file created")
        if os.path.isfile(telemetry_file):
            with open(telemetry_file, "r", encoding="utf-8") as fh:
                lines = [ln for ln in fh.read().splitlines() if ln.strip()]
            check(len(lines) == 1, f"ON: exactly one JSONL line written per Stop firing, got {len(lines)}")
            if lines:
                rec = json.loads(lines[0])  # must parse as valid JSON
                check(set(rec.keys()) == expected_keys,
                      f"ON: written record has the exact schema, got {sorted(rec.keys())}")
                check(rec["session_id"] == "sess-on-1", "ON: session_id round-trips")
                check(rec["turn_index"] == 1, "ON: turn_index is the LAST (just-completed) turn")
                check(rec["input"] == 300 and rec["output"] == 100
                      and rec["cache_read"] == 900 and rec["cache_write"] == 50,
                      "ON: last-turn usage counts round-trip correctly")
                check("prompt" not in rec and "message" not in rec,
                      "ON: no message-body/content field ever written (privacy boundary)")

        # A second Stop firing (simulating turn 3) must APPEND, not overwrite.
        write_transcript(transcript, [
            {"model": "claude-opus-4-8-20260101", "input": 1000, "output": 200,
             "cache_read": 500, "cache_write": 0},
            {"model": "claude-opus-4-8-20260101", "input": 300, "output": 100,
             "cache_read": 900, "cache_write": 50},
            {"model": "claude-opus-4-8-20260101", "input": 10, "output": 10,
             "cache_read": 10, "cache_write": 0},
        ])
        rc2, _ = run_hook_subprocess(project_dir=project, plugin_root=plugin_root,
                                      state_dir=state, transcript_path=transcript,
                                      session_id="sess-on-1")
        check(rc2 == 0, "ON (2nd Stop firing): hook exits 0")
        with open(telemetry_file, "r", encoding="utf-8") as fh:
            lines2 = [ln for ln in fh.read().splitlines() if ln.strip()]
        check(len(lines2) == 2, f"ON: second Stop firing APPENDS a second line, got {len(lines2)}")

    # --- End-to-end: ON (.claude/team.toml fallback) ------------------------
    with tempfile.TemporaryDirectory() as base:
        project = os.path.join(base, "proj-fallback")
        os.makedirs(os.path.join(project, ".claude"), exist_ok=True)
        write_team_toml(os.path.join(project, ".claude", "team.toml"),
                         "\n[telemetry]\nenabled = true\n")
        state = os.path.join(base, "state-fallback")
        plugin_root = setup_plugin_root(base)
        transcript = os.path.join(base, "session.jsonl")
        write_transcript(transcript, [
            {"model": "claude-opus-4-8-20260101", "input": 1000, "output": 200,
             "cache_read": 500, "cache_write": 0},
        ])
        rc, _ = run_hook_subprocess(project_dir=project, plugin_root=plugin_root,
                                     state_dir=state, transcript_path=transcript,
                                     session_id="sess-fallback")
        telemetry_file = os.path.join(state, "token-telemetry.jsonl")
        check(rc == 0, "ON (.claude fallback): hook exits 0")
        check(os.path.isfile(telemetry_file), "ON (.claude fallback): telemetry file created")

    # --- End-to-end: enabled = true but missing transcript -> exit 0, no write
    with tempfile.TemporaryDirectory() as base:
        project = os.path.join(base, "proj-missing")
        write_team_toml(os.path.join(project, ".agents", "team.toml"),
                         "\n[telemetry]\nenabled = true\n")
        state = os.path.join(base, "state-missing")
        plugin_root = setup_plugin_root(base)
        missing_transcript = os.path.join(base, "does-not-exist.jsonl")
        rc, _ = run_hook_subprocess(project_dir=project, plugin_root=plugin_root,
                                     state_dir=state, transcript_path=missing_transcript)
        check(rc == 0, "ON + missing transcript: hook still exits 0")
        check(not os.path.exists(os.path.join(state, "token-telemetry.jsonl")),
              "ON + missing transcript: no telemetry file written")

    # --- #402 REV-1 residual: late subagent usage re-emits earlier turns -----
    with tempfile.TemporaryDirectory() as base:
        project = os.path.join(base, "proj")
        os.makedirs(os.path.join(project, ".agents"))
        write_team_toml(os.path.join(project, ".agents", "team.toml"),
                        "[telemetry]\nenabled = true\n")
        state = os.path.join(base, "state")
        plugin_root = setup_plugin_root(base)
        transcript = os.path.join(base, "sess-late.jsonl")
        def u(ts):
            return {"type": "user", "timestamp": ts, "message": {"content": "go"}}
        def a(ts, mid, cw5=0, cw1=0):
            return {"type": "assistant", "timestamp": ts, "message": {
                "id": mid, "model": "m", "content": [], "usage": {
                    "cache_creation_input_tokens": cw5 + cw1,
                    "cache_creation": {"ephemeral_5m_input_tokens": cw5,
                                       "ephemeral_1h_input_tokens": cw1}}}}
        def put(path, recs, mode="w"):
            with open(path, mode, encoding="utf-8") as fh:
                for r in recs:
                    fh.write(json.dumps(r) + "\n")
        def run():
            return run_hook_subprocess(project_dir=project, plugin_root=plugin_root,
                                       state_dir=state, transcript_path=transcript,
                                       session_id="sess-late")
        tfile = os.path.join(state, "token-telemetry.jsonl")
        def nlines():
            with open(tfile, encoding="utf-8") as fh:
                return len([x for x in fh if x.strip()])
        put(transcript, [u("2026-01-01T00:00:00Z"), a("2026-01-01T00:00:01Z", "m1", cw1=1000)])
        run()
        check(nlines() == 1, "late: first Stop writes turn 0")
        put(transcript, [u("2026-01-01T00:10:00Z"), a("2026-01-01T00:10:01Z", "m2", cw1=500)], "a")
        sub = os.path.join(base, "sess-late", "subagents")
        os.makedirs(sub)
        put(os.path.join(sub, "agent-a.jsonl"), [
            a("2026-01-01T00:00:30Z", "s1", cw5=4000),   # lands AFTER turn 0's Stop
            a("2026-01-01T00:00:30Z", "s1", cw5=4000),   # duplicate message.id
            a("2026-01-01T00:10:30Z", "s2", cw5=800)])
        run()
        n_after = nlines()
        run()
        check(nlines() == n_after, "late: an unchanged re-run appends nothing (idempotent)")
        latest = {}
        with open(tfile, encoding="utf-8") as fh:
            for ln in fh:
                r = json.loads(ln)
                latest[r["turn_index"]] = r
        check(sorted(latest) == [0, 1] and n_after == 3,
              f"late: turn 0 re-emitted + turn 1 written, no unbounded growth (lines={n_after})")
        check(latest[0]["cache_write_weighted"] == 2000 + 5000
              and latest[1]["cache_write_weighted"] == 1000 + 1000,
              "late: deduplicated records equal finished-session totals "
              f"({latest[0]['cache_write_weighted']}, {latest[1]['cache_write_weighted']})")
        # Subagent-file hardening: symlink, non-UTF8, non-dict message are skipped.
        os.symlink(os.path.join(sub, "agent-a.jsonl"), os.path.join(sub, "agent-link.jsonl"))
        with open(os.path.join(sub, "agent-bad.jsonl"), "wb") as fh:
            fh.write(b"\xff\xfe\x00bad\n")
        put(os.path.join(sub, "agent-nodict.jsonl"), [{"type": "assistant", "message": "x"}])
        run()
        check(nlines() == n_after, "late: symlink/bad-bytes/non-dict subagent files change nothing")

    # #406: only this session's indexed rows and new additions are parsed on
    # repeat Stop. Appends from backfill/other sessions are seen, including
    # replacements and a producer's unfinished last line.
    with tempfile.TemporaryDirectory() as base:
        ledger = os.path.join(base, "ledger.jsonl")
        def row(sid, turn, output):
            return {"session_id": sid, "turn_index": turn, "output": output}
        def append(*rows):
            with open(ledger, "a", encoding="utf-8") as fh:
                fh.writelines(json.dumps(r) + "\n" for r in rows)
        first = row("active", 0, 1)
        append(first, *(row("other", i, i) for i in range(1000)))
        key = ("active", 0)
        check(tt.latest_session_records("active", ledger) == {key: first},
              "session index builds from old JSONL and ignores unrelated rows")
        changed = row("active", 0, 12)
        append(row("other", 1001, 8), changed)
        with patch.object(tt.json, "loads", wraps=json.loads) as loads:
            records = tt.latest_session_records("active", ledger)
            check(records == {key: changed} and loads.call_count < 10,
                  "repeat Stop reads indexed session and appended rows only")
        tail = row("active", 1, 3)
        tail_bytes = json.dumps(tail).encode()
        with open(ledger, "ab") as fh:
            fh.write(tail_bytes[:10])
        check(tt.latest_session_records("active", ledger) == {key: changed},
              "partial appended row does not advance index")
        with open(ledger, "ab") as fh:
            fh.write(tail_bytes[10:] + b"\n")
        check(tt.latest_session_records("active", ledger) ==
              {key: changed, ("active", 1): tail},
              "next Stop recovers completed row")
        index = next(name for name in os.listdir(base) if name.endswith(".idx"))
        with open(os.path.join(base, index), "w", encoding="utf-8") as fh:
            fh.write("{bad cache")
        check(tt.latest_session_records("active", ledger) ==
              {key: changed, ("active", 1): tail}, "invalid cache is rebuilt")
        with open(ledger, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(first) + "\n")
        check(tt.latest_session_records("active", ledger) == {key: first},
              "truncated ledger invalidates session index")
        replacement = os.path.join(base, "replacement")
        with open(replacement, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(changed) + "\n")
        os.replace(replacement, ledger)
        check(tt.latest_session_records("active", ledger) == {key: changed},
              "ledger replacement invalidates session index")

    if _failures:
        print(f"\n{len(_failures)} FAILURE(S):")
        for m in _failures:
            print(f"  - {m}")
        return 1
    print("\nAll token-telemetry self-tests passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
