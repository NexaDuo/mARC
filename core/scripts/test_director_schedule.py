#!/usr/bin/env python3
"""Hermetic tests for director_schedule.py (issue #487).

Fake `codex` shim on a temp PATH records every argv; nothing real is contacted,
no model is called, no daemon or OS schedule is created. The shim stands in for
Codex, so these tests prove the adapter's logic, NOT real Codex delivery.
"""
import fcntl
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "director_schedule.py"
T0 = "2026-12-03T12:00:00Z"
T1 = "2026-12-03T12:10:00Z"
T_LATE = "2026-12-03T20:00:00Z"
EXP = "2026-12-10T00:00:00Z"
THREAD = "019aaaaa-0000-7000-8000-000000000001"

SHIM = r"""#!/bin/sh
echo "$@" >> "$SHIM_LOG"
if [ "$1" = "--version" ]; then echo "codex-cli 9.9.9"; exit 0; fi
if [ "$1" = "queue" ] && [ "$2" = "--help" ]; then
  echo "Usage: codex queue --thread <T> --message <M>"
  [ "$SHIM_RESUME" = "1" ] && echo "      --resume"
  exit 0
fi
if [ "$1" = "queue" ]; then
  case "$SHIM_MODE" in
    sleep) sleep 5 ;;
    fail) echo boom >&2; exit 7 ;;
    warn) echo "warning: resume failed" >&2; echo "delivered and completed"; exit 0 ;;
    *) echo "queued" ;;
  esac
  exit 0
fi
exit 9
"""


class Base(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.addCleanup(self._t.cleanup)
        root = Path(self._t.name)
        self.bin, self.sd = root / "bin", root / "state"
        self.bin.mkdir()
        self.log = root / "shim.log"
        self.log.write_text("")
        sh = self.bin / "codex"
        sh.write_text(SHIM)
        sh.chmod(0o755)
        self.binding = root / "binding.json"
        self.set_binding(THREAD)
        self.home = root / "home"
        self.home.mkdir()

    def set_binding(self, thread, harness="codex"):
        self.binding.write_text(json.dumps({"harness": harness, "thread_id": thread, "owner": "dir-a"}))

    def run_cli(self, *args, now=T0, env=None, path=True):
        e = {"PATH": str(self.bin) + ":/usr/bin:/bin" if path else "/usr/bin:/bin",
             "HOME": str(self.home), "SHIM_LOG": str(self.log), "CODEX_HOME": str(self.home / "cx"),
             "SHIM_MODE": "ok"}
        e.update(env or {})
        a = list(args)
        if now:
            a += ["--now", now]
        return subprocess.run([sys.executable, str(SCRIPT), *a], env=e, capture_output=True,
                              text=True, timeout=60)

    def plan(self, sid="s1", harness="codex", extra=()):
        r = self.run_cli("plan", "--state-dir", str(self.sd), "--write", "--id", sid,
                         "--harness", harness, "--thread-id", THREAD, "--owner", "dir-a",
                         "--scope", "weekly backlog review", "--prompt", "Review the stated scope only.",
                         "--timezone", "UTC", "--cadence", "daily 09:00", "--expires-at", EXP,
                         "--backend-spec", "0 9 * * *", "--binding", str(self.binding), *extra)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def fire(self, sid="s1", now=T0, **kw):
        r = self.run_cli("fire", "--state-dir", str(self.sd), "--schedule", sid,
                         "--binding", str(self.binding), now=now, **kw)
        return r, (json.loads(r.stdout) if r.stdout.strip() else None)

    def show(self, sid="s1"):
        return json.loads(self.run_cli("show", "--state-dir", str(self.sd), "--schedule", sid).stdout)

    def queue_sends(self):
        return [ln for ln in self.log.read_text().splitlines()
                if ln.startswith("queue") and "--help" not in ln]

    def rollout(self, ref, complete=True, same_turn=True):
        d = Path(self.home) / "cx" / "sessions" / "2026" / "12" / "03"
        d.mkdir(parents=True, exist_ok=True)
        f = d / f"rollout-2026-12-03T12-00-00-{THREAD}.jsonl"
        ev = [
            {"type": "event_msg", "payload": {"type": "task_started", "turn_id": "t1"}},
            {"type": "response_item", "payload": {"type": "message", "role": "user", "content": [
                {"type": "input_text", "text": f"[marc-review {ref}] synthetic"}]}},
            {"type": "response_item", "payload": {"type": "message", "role": "assistant", "content": []}},
        ]
        if complete:
            ev.append({"type": "event_msg", "payload": {
                "type": "task_complete", "turn_id": "t1" if same_turn else "other"}})
        f.write_text("\n".join(json.dumps(e) for e in ev) + "\n")
        return f


class DiscoverTest(Base):
    def test_discover_with_and_without_resume(self):
        d = json.loads(self.run_cli("discover", env={"SHIM_RESUME": "1"}).stdout)
        self.assertEqual(d["harnesses"]["codex"]["queue_resume"], "listed")
        self.assertEqual(d["harnesses"]["codex"]["version"], "codex-cli 9.9.9")
        d = json.loads(self.run_cli("discover").stdout)
        self.assertEqual(d["harnesses"]["codex"]["queue_resume"], "absent")
        self.assertEqual(d["native_scheduler"]["codex"], "unknown")
        self.assertEqual(d["harnesses"]["claude-code"]["on_path"], False)

    def test_discover_never_invokes_queue_or_exec(self):
        self.run_cli("discover")
        for ln in self.log.read_text().splitlines():
            self.assertTrue(ln.startswith("--version") or ln == "queue --help" or ln == "--help"
                            or ln == "app-server --help" or ln.startswith("--help"), ln)
        self.assertEqual(self.queue_sends(), [])
        self.assertNotIn("exec", self.log.read_text())

    def test_discover_without_codex(self):
        d = json.loads(self.run_cli("discover", path=False).stdout)
        self.assertFalse(d["harnesses"]["codex"]["on_path"])
        self.assertEqual(d["harnesses"]["codex"]["queue"], "unknown")


class PlanTest(Base):
    def test_plan_prints_without_write_and_installs_nothing(self):
        r = self.run_cli("plan", "--state-dir", str(self.sd), "--harness", "codex", "--thread-id", THREAD,
                         "--owner", "o", "--scope", "s", "--prompt", "p", "--timezone", "UTC",
                         "--cadence", "c", "--expires-at", EXP, "--backend-spec", "0 9 * * *",
                         "--binding", str(self.binding))
        self.assertEqual(r.returncode, 0, r.stderr)
        d = json.loads(r.stdout)
        self.assertFalse(d["written"])
        self.assertFalse(d["installed"])
        self.assertIn("fire --schedule", d["os_entry_install_after_opt_in"])
        self.assertEqual(d["schedule"]["max_attempts"], 2)
        self.assertFalse(self.sd.exists())

    def test_backends_and_guards(self):
        for b, needle in (("systemd", "systemd-run"), ("schtasks", "schtasks /Create")):
            d = self.plan(sid="b" + b, extra=("--backend", b))
            self.assertIn(needle, d["os_entry_install_after_opt_in"])
        r = self.run_cli("plan", "--state-dir", str(Path(SCRIPT).parent.parent), "--harness", "codex")
        self.assertEqual(r.returncode, 2)

    def test_state_dir_required_and_not_in_plugin_tree(self):
        r = self.run_cli("list")
        self.assertEqual(r.returncode, 2)
        r = self.run_cli("list", "--state-dir", str(SCRIPT.parent.parent / "x"))
        self.assertEqual(r.returncode, 2)

    def test_expired_in_the_past_refused(self):
        r = self.run_cli("plan", "--state-dir", str(self.sd), "--harness", "codex", "--thread-id", THREAD,
                         "--owner", "o", "--scope", "s", "--prompt", "p", "--timezone", "UTC",
                         "--cadence", "c", "--expires-at", "2020-01-01T00:00:00Z",
                         "--backend-spec", "x", "--binding", str(self.binding))
        self.assertEqual(r.returncode, 2)


class FireTest(Base):
    def test_enqueued_only_and_resume_flag_follows_discovery(self):
        self.plan()
        r, d = self.fire(env={"SHIM_RESUME": "1"})
        self.assertEqual((r.returncode, d["result"]), (0, "enqueued"))
        self.assertFalse(d["delivery_proven"])
        sends = self.queue_sends()
        self.assertEqual(len(sends), 1)
        self.assertIn("--thread " + THREAD, sends[0])
        self.assertIn("--resume", sends[0])
        self.assertIn("[marc-review r-", sends[0])
        self.assertEqual(self.show()["requests"][0]["state"], "enqueued")
        self.assertNotIn("Review the stated", json.dumps(self.show()["requests"]))

    def test_no_resume_flag_when_not_discovered(self):
        self.plan()
        self.fire()
        self.assertNotIn("--resume", self.queue_sends()[0])

    def test_resume_warning_exit0_is_enqueued_not_success(self):
        self.plan()
        r, d = self.fire(env={"SHIM_MODE": "warn", "SHIM_RESUME": "1"})
        self.assertEqual(d["result"], "enqueued")
        self.assertIn("resume_warning", d["note"])
        self.assertEqual(self.show()["requests"][0]["state"], "enqueued")  # stdout 'completed' ignored

    def test_timeout_is_ambiguous_and_not_retried(self):
        self.plan(extra=("--max-runtime", "1"))
        r, d = self.fire(env={"SHIM_MODE": "sleep"})
        self.assertEqual((r.returncode, d["result"]), (1, "ambiguous"))
        r, d = self.fire(now=T1)
        self.assertEqual(d["result"], "coalesced")
        self.assertEqual(len(self.queue_sends()), 1)

    def test_nonzero_failed_then_bounded_retry_same_ref(self):
        self.plan()
        _, d1 = self.fire(env={"SHIM_MODE": "fail"})
        self.assertEqual(d1["result"], "failed")
        _, d2 = self.fire(now=T1, env={"SHIM_MODE": "fail"})
        self.assertEqual((d2["result"], d2["ref"]), ("failed", d1["ref"]))
        _, d3 = self.fire(now="2026-12-03T12:20:00Z", env={"SHIM_MODE": "fail"})
        self.assertNotEqual(d3["ref"], d1["ref"])  # cap of 2 reached -> fresh request
        self.assertEqual(self.show()["requests"][0]["attempts"], 2)

    def test_singleton_coalesce(self):
        self.plan()
        _, a = self.fire()
        _, b = self.fire(now=T1)
        self.assertEqual(b["result"], "coalesced")
        self.assertEqual(b["pending_ref"], a["ref"])
        self.assertEqual(len(self.queue_sends()), 1)
        self.assertEqual(len(self.show()["requests"]), 1)

    def test_lock_contention_sends_nothing(self):
        self.plan()
        lockf = open(self.sd / "schedules" / "s1.lock", "a+")
        fcntl.flock(lockf, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            r, _ = self.fire()
            self.assertEqual(r.returncode, 3)
            self.assertIn("lock_held", r.stderr)
        finally:
            lockf.close()
        self.assertEqual(self.queue_sends(), [])

    def test_schedule_expiry_refuses(self):
        self.plan()
        r, d = self.fire(now="2026-12-11T00:00:00Z")
        self.assertEqual((r.returncode, d["reason"]), (3, "expired"))
        self.assertEqual(self.queue_sends(), [])

    def test_director_switch_sends_to_no_one(self):
        self.plan()
        self.set_binding("019bbbbb-0000-7000-8000-000000000002")
        r, d = self.fire()
        self.assertEqual(d["result"], "target_changed")
        self.assertEqual(self.queue_sends(), [])
        self.binding.unlink()  # missing binding also fails closed
        _, d = self.fire(now=T1)
        self.assertEqual(d["result"], "target_changed")
        self.assertEqual(self.queue_sends(), [])

    def test_claude_code_is_unsupported_no_send(self):
        self.set_binding(THREAD, harness="claude-code")
        self.plan(harness="claude-code")
        _, d = self.fire()
        self.assertEqual(d["result"], "unsupported")
        self.assertEqual(self.queue_sends(), [])

    def test_pause_cancel_stop_fires(self):
        self.plan()
        self.run_cli("pause", "--state-dir", str(self.sd), "--schedule", "s1")
        r, d = self.fire()
        self.assertEqual((r.returncode, d["reason"]), (3, "paused"))
        self.run_cli("resume-schedule", "--state-dir", str(self.sd), "--schedule", "s1")
        _, d = self.fire()
        self.assertEqual(d["result"], "enqueued")
        c = json.loads(self.run_cli("cancel", "--state-dir", str(self.sd), "--schedule", "s1").stdout)
        self.assertEqual(c["status"], "cancelled")
        r, d = self.fire(now=T1)
        self.assertEqual(d["reason"], "cancelled")
        self.assertEqual(len(self.queue_sends()), 1)
        self.assertNotEqual(self.run_cli("resume-schedule", "--state-dir", str(self.sd),
                                         "--schedule", "s1").returncode, 0)

    def test_late_return_yields_one_pending(self):
        self.plan()
        self.fire()
        for i in range(5):  # machine was off: several late fires
            self.fire(now=f"2026-12-03T1{3 + i}:00:00Z")
        pend = [q for q in self.show()["requests"] if q["state"] not in
                ("completed", "failed", "expired", "coalesced", "target_changed", "unsupported")]
        self.assertLessEqual(len(pend), 1)
        rec = json.loads(self.run_cli("reconcile", "--state-dir", str(self.sd), now=T_LATE).stdout)
        self.assertEqual(rec[0]["pending"], [])
        self.fire(now=T_LATE)
        self.assertEqual(len([q for q in self.show()["requests"] if q["state"] == "enqueued"]), 1)

    def test_list_show_and_clean_state_dir_outside_repo(self):
        self.plan()
        rows = json.loads(self.run_cli("list", "--state-dir", str(self.sd)).stdout)
        self.assertEqual(rows[0]["id"], "s1")
        self.assertFalse(str(self.sd).startswith(str(SCRIPT.parent.parent)))
        self.assertEqual(sorted(p.name for p in (self.sd / "schedules").iterdir()), ["s1.json"])


class ObserveTest(Base):
    def setUp(self):
        super().setUp()
        self.plan()
        _, d = self.fire()
        self.ref = d["ref"]

    def observe(self, *extra):
        return json.loads(self.run_cli("observe", "--state-dir", str(self.sd), "--schedule", "s1",
                                       *extra).stdout)

    def test_no_evidence_leaves_state(self):
        self.assertEqual(self.observe()["result"], "no_evidence")
        self.assertEqual(self.show()["requests"][0]["state"], "enqueued")

    def test_matching_ref_completes_via_codex_home_lookup(self):
        self.rollout(self.ref)
        self.assertEqual(self.observe()["result"], "observed")
        self.assertEqual(self.show()["requests"][0]["state"], "completed")

    def test_received_then_review_started_without_completion(self):
        self.rollout(self.ref, complete=False)
        self.observe()
        self.assertEqual(self.show()["requests"][0]["state"], "review_started")

    def test_other_ref_or_other_turn_does_not_advance(self):
        self.rollout("r-000000000000")
        self.assertEqual(self.observe()["result"], "no_evidence")
        f = self.rollout(self.ref, same_turn=False)
        self.observe("--transcript", str(f))
        self.assertEqual(self.show()["requests"][0]["state"], "review_started")

    def test_claude_transcript_scan(self):
        sys.path.insert(0, str(SCRIPT.parent))
        import director_schedule as ds
        lines = [json.dumps(x) for x in (
            {"type": "user", "message": {"role": "user", "content": "[marc-review r-aaaaaaaaaaaa] x"}},
            {"type": "assistant", "message": {"role": "assistant", "stop_reason": "tool_use"}},
            {"type": "assistant", "message": {"role": "assistant", "stop_reason": "end_turn"}})]
        self.assertEqual(ds.scan_claude(lines, ["r-aaaaaaaaaaaa", "r-bbbbbbbbbbbb"]),
                         {"r-aaaaaaaaaaaa": "completed"})
        self.assertEqual(ds.scan_claude(lines[:1], ["r-aaaaaaaaaaaa"]), {"r-aaaaaaaaaaaa": "received"})


if __name__ == "__main__":
    unittest.main()
