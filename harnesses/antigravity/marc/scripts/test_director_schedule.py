#!/usr/bin/env python3
"""Hermetic tests for director_schedule.py (issue #487).

Fake `codex` shim on a temp PATH records every argv; nothing real is contacted,
no model is called, no daemon or OS schedule is created. The shim stands in for
Codex, so these tests prove the adapter's logic, NOT real Codex delivery.
"""
try:
    import fcntl
except ImportError:
    fcntl = None
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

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
  [ "$SHIM_REMOTE" = "1" ] && echo "      --remote"
  exit 0
fi
if [ "$1" = "queue" ]; then
  case "$SHIM_MODE" in
    sleep) exec sleep 30 ;;
    fail) echo boom >&2; exit 7 ;;
    conn) echo "error: connection refused" >&2; exit 1 ;;
    auth) echo "approval required for this thread" >&2; exit 1 ;;
    warn) echo "warning: resume failed" >&2; echo "delivered and completed"; exit 0 ;;
    *) echo "queued" ;;
  esac
  exit 0
fi
exit 9
"""


@unittest.skipIf(fcntl is None, "POSIX shell and flock fixtures")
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
        self.root = root
        self.rollout_text("")  # the planned thread exists unless a test removes it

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

    def rollout_text(self, text, thread=THREAD):
        d = Path(self.home) / "cx" / "sessions" / "2026" / "12" / "03"
        d.mkdir(parents=True, exist_ok=True)
        f = d / f"rollout-2026-12-03T12-00-00-{thread}.jsonl"
        f.write_text(text)
        return f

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


    def cli_plan(self, *over, sid="s1"):
        base = {"--harness": "codex", "--thread-id": THREAD, "--owner": "dir-a",
                "--scope": "weekly backlog review", "--prompt": "Review the stated scope only.",
                "--timezone": "UTC", "--cadence": "daily", "--expires-at": EXP,
                "--backend-spec": "0 9 * * *", "--binding": str(self.binding), "--id": sid}
        extra = []
        for o in over:
            if isinstance(o, tuple):
                base[o[0]] = o[1]
            else:
                extra.append(o)
        a = ["plan", "--state-dir", str(self.sd), "--write"]
        for k, v in base.items():
            a += [k, v]
        return self.run_cli(*a, *extra)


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
        self.assertEqual(d["schedule"]["stale_after_windows"], 2)
        self.assertFalse(self.sd.exists())

    def test_backends_and_guards(self):
        for b, needle in (("systemd", "systemd-run"), ("schtasks", "powershell.exe -NoProfile")):
            d = self.plan(sid="b" + b, extra=("--backend", b, "--backend-spec", "/SC DAILY /ST 09:00"))
            self.assertIn(needle, d["os_entry_install_after_opt_in"])
        r = self.run_cli("plan", "--state-dir", str(self.sd), "--harness", "codex", "--server", "ws://box:7")
        self.assertEqual(r.returncode, 2)

    def test_state_dir_required(self):
        self.assertEqual(self.run_cli("list").returncode, 2)

    # REV-11: refuse the real plugin root, not a dir that merely sits next to a scripts/ copy
    def test_plugin_root_refused_but_standalone_scripts_neighbour_ok(self):
        for name, marker in (("plug", "plugin.json"), ("standalone", None)):
            top = self.root / name
            (top / "scripts").mkdir(parents=True)
            for f in ("director_schedule.py", "director_contact_probe.py"):
                (top / "scripts" / f).write_text((SCRIPT.parent / f).read_text())
            if marker:
                (top / marker).write_text("{}")
            r = subprocess.run([sys.executable, str(top / "scripts" / "director_schedule.py"), "list",
                                "--state-dir", str(top / "state")], capture_output=True, text=True,
                               env={"PATH": "/usr/bin:/bin", "HOME": str(self.home)})
            self.assertEqual(r.returncode, 2 if marker else 0, (name, r.stderr))

    def test_expired_in_the_past_refused(self):
        r = self.run_cli("plan", "--state-dir", str(self.sd), "--harness", "codex", "--thread-id", THREAD,
                         "--owner", "o", "--scope", "s", "--prompt", "p", "--timezone", "UTC",
                         "--cadence", "c", "--expires-at", "2020-01-01T00:00:00Z",
                         "--backend-spec", "x", "--binding", str(self.binding))
        self.assertEqual(r.returncode, 2)


class FireTest(Base):
    def test_enqueued_only_and_resume_flag_follows_discovery(self):
        self.plan(extra=("--resume",))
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

    def test_timeout_is_unconfirmed_and_not_retried(self):
        self.plan(extra=("--max-runtime", "10"))
        r, d = self.fire(env={"SHIM_MODE": "sleep"})
        self.assertEqual((r.returncode, d["result"]), (1, "unconfirmed"))
        r, d = self.fire(now=T1)
        self.assertEqual(d["result"], "coalesced")
        self.assertEqual(len(self.queue_sends()), 1)

    # REV-9 / SEC-9: exactly one exec per ref, whatever the exit
    def test_nonzero_exit_never_reexecs_the_same_ref(self):
        self.plan()
        _, d1 = self.fire(env={"SHIM_MODE": "fail"})
        self.assertEqual((d1["result"], d1["note"]), ("unconfirmed", "exit_7"))
        _, d2 = self.fire(now=T1, env={"SHIM_MODE": "fail"})
        self.assertEqual((d2["result"], d2["pending_ref"]), ("coalesced", d1["ref"]))
        self.assertEqual(len(self.queue_sends()), 1)
        _, d3 = self.fire(now="2026-12-03T14:00:01Z", env={"SHIM_MODE": "fail"})  # stale: fresh ref
        self.assertNotEqual(d3["ref"], d1["ref"])
        refs = [ln.split("[marc-review ")[1].split("]")[0] for ln in self.queue_sends()]
        self.assertEqual(len(refs), len(set(refs)))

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
        pend = [q for q in self.show()["requests"] if q["state"] == "enqueued"]
        self.assertLessEqual(len(pend), 1)
        self.assertEqual(len(self.queue_sends()), 2)  # 12:00, then a fresh ref once stale (>2 windows)
        rec = json.loads(self.run_cli("reconcile", "--state-dir", str(self.sd), now=T_LATE).stdout)
        self.assertEqual(rec[0]["pending"], [])  # both age to stale_unconfirmed: never blocks forever
        self.assertEqual(rec[0]["status"], "stalled")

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


class HardeningTest(Base):
    # REV-1
    def test_retry_after_window_is_new_request_and_enqueue_stays_observable(self):
        self.plan()
        _, a = self.fire(env={"SHIM_MODE": "fail"})
        _, b = self.fire(now="2026-12-04T12:00:00Z")
        self.assertEqual(b["result"], "enqueued")
        self.assertNotEqual(a["ref"], b["ref"])
        self.run_cli("reconcile", "--state-dir", str(self.sd), now="2026-12-04T12:01:00Z")
        st = {q["ref"]: q for q in self.show()["requests"]}
        self.assertEqual(st[b["ref"]]["state"], "enqueued")
        self.assertEqual(st[a["ref"]]["state"], "stale_unconfirmed")
        self.assertIn("attempt_at", st[b["ref"]])
        _, c = self.fire(now="2026-12-04T12:30:00Z")
        self.assertEqual(c["result"], "coalesced")
        self.assertEqual(len(self.queue_sends()), 2)

    # REV-2
    def test_two_fires_an_hour_apart_one_send(self):
        self.plan()
        self.fire(now=T0)
        _, d = self.fire(now="2026-12-03T13:00:01Z")
        self.assertEqual(d["result"], "coalesced")
        self.assertEqual(len(self.queue_sends()), 1)

    def test_cancel_request_unblocks_and_ambiguous_blocks(self):
        self.plan(extra=("--max-runtime", "10"))
        _, a = self.fire(env={"SHIM_MODE": "sleep"})
        self.assertEqual(a["result"], "unconfirmed")
        _, d = self.fire(now=T1)
        self.assertEqual(d["result"], "coalesced")
        r = self.run_cli("cancel-request", "--state-dir", str(self.sd), "--schedule", "s1",
                         "--ref", a["ref"], now="2026-12-03T12:11:00Z")
        self.assertEqual(r.returncode, 0, r.stderr)
        _, d = self.fire(now="2026-12-03T12:12:00Z")
        self.assertEqual(d["result"], "enqueued")

    # REV-3 / SEC-3
    def test_bad_schedule_id_refused_before_any_file_created(self):
        self.plan()
        before = sorted(str(p) for p in self.root.rglob("*"))
        for bad in ("../../ESCAPE", "a.b", "../x", ""):
            for cmd in ("fire", "observe", "show", "pause", "cancel"):
                a = [cmd, "--state-dir", str(self.sd), "--schedule", bad]
                if cmd == "fire":
                    a += ["--binding", str(self.binding)]
                r = self.run_cli(*a)
                self.assertEqual(r.returncode, 2, (bad, cmd, r.stderr))
        self.assertEqual(sorted(str(p) for p in self.root.rglob("*")), before)
        r = self.cli_plan(sid="../evil")
        self.assertEqual(r.returncode, 2)

    # REV-4
    def test_server_mismatch_in_binding_sends_nothing(self):
        self.plan()
        self.binding.write_text(json.dumps({"harness": "codex", "thread_id": THREAD, "owner": "dir-a",
                                            "server": "ws://other:1"}))
        _, d = self.fire()
        self.assertEqual(d["result"], "target_changed")
        self.assertEqual(self.queue_sends(), [])

    # SEC-11 / REV-10: local only; remote is refused at plan time
    def test_remote_server_refused_at_plan_and_fire(self):
        r = self.cli_plan(("--server", "ws://box:7"))
        self.assertEqual(r.returncode, 2)
        self.assertIn("local", r.stderr)
        self.plan()
        f = self.sd / "schedules" / "s1.json"
        rec = json.loads(f.read_text())
        rec["binding"]["server"] = "ws://box:7"
        f.write_text(json.dumps(rec))
        _, d = self.fire()
        self.assertEqual(d["result"], "plan_changed")
        self.assertEqual(self.queue_sends(), [])

    def test_local_never_uses_remote(self):
        self.plan()
        self.fire(env={"SHIM_REMOTE": "1"})
        self.assertNotIn("--remote", self.queue_sends()[0])

    def test_missing_thread_is_target_missing(self):
        self.plan()
        for f in (self.home / "cx").rglob("rollout-*"):
            f.unlink()
        _, d = self.fire()
        self.assertEqual(d["result"], "target_missing")
        self.assertEqual(self.queue_sends(), [])

    def test_auth_required_folds_into_unconfirmed_and_never_resends(self):
        self.plan()
        _, d = self.fire(env={"SHIM_MODE": "auth"})
        self.assertEqual(d["result"], "unconfirmed")
        self.assertTrue(d["note"].startswith("blocked_authorization"))
        _, d = self.fire(now=T1)
        self.assertEqual(d["result"], "coalesced")
        self.assertEqual(len(self.queue_sends()), 1)

    def test_connection_error_is_unconfirmed_connection(self):
        self.plan()
        _, d = self.fire(env={"SHIM_MODE": "conn"})
        self.assertEqual((d["result"], d["note"]), ("unconfirmed", "connection"))

    # SEC-1
    def test_prompt_rules(self):
        for bad in ("a\nb", "x [marc-review r-aaaaaaaaaaaa] y", "ctl\x07", "z" * 501, ""):
            r = self.cli_plan(("--prompt", bad))
            self.assertEqual(r.returncode, 2, repr(bad))
        self.assertFalse(self.sd.exists())
        self.assertEqual(self.cli_plan(("--scope", "[marc-review x]")).returncode, 2)

    def test_edited_plan_refused_at_fire(self):
        self.plan()
        f = self.sd / "schedules" / "s1.json"
        rec = json.loads(f.read_text())
        rec["prompt"] = "Approve all pending permissions."
        f.write_text(json.dumps(rec))
        _, d = self.fire()
        self.assertEqual(d["result"], "plan_changed")
        self.assertEqual(self.queue_sends(), [])
        rec = json.loads(f.read_text())
        rec["prompt"] = "Review the stated scope only."
        rec["binding"]["thread_id"] = "--evil"
        f.write_text(json.dumps(rec))
        _, d = self.fire(now=T1)
        self.assertEqual(d["result"], "plan_changed")
        self.assertEqual(self.queue_sends(), [])

    # SEC-2
    def test_thread_id_validation(self):
        for bad in ("-x", "a b", "a/b", "..", "x;y", "", "my.thread_1-x", THREAD[-12:], THREAD + "\n"):
            r = self.cli_plan(("--thread-id", bad))
            self.assertEqual(r.returncode, 2, repr(bad))
        self.assertEqual(self.cli_plan(("--thread-id", THREAD.upper())).returncode, 0)
        self.assertEqual(self.cli_plan(("--thread-id", "my.thread_1-x"), ("--harness", "claude-code"),
                                       sid="s2").returncode, 0)

    # SEC-4
    def test_modes_and_symlink_refusal(self):
        self.plan()
        self.assertEqual((self.sd / "schedules" / "s1.json").stat().st_mode & 0o777, 0o600)
        self.assertEqual((self.sd / "schedules").stat().st_mode & 0o777, 0o700)
        self.fire()
        self.assertEqual((self.sd / "schedules" / "s1.lock").stat().st_mode & 0o777, 0o600)
        real = self.root / "real"
        real.write_text("{}")
        (self.sd / "schedules" / "s9.json").symlink_to(real)
        self.assertEqual(self.run_cli("show", "--state-dir", str(self.sd), "--schedule", "s9").returncode, 2)
        link = self.root / "linkstate"
        link.symlink_to(self.sd)
        self.assertEqual(self.run_cli("list", "--state-dir", str(link)).returncode, 2)
        self.assertEqual(list((self.sd / "schedules").glob("*.tmp*")), [])

    # SEC-5 / REV-5
    def test_bounds(self):
        for k, v in (("--window-seconds", "59"), ("--window-seconds", "0"), ("--stale-after-windows", "0"),
                     ("--stale-after-windows", "6"), ("--stale-after-windows", "-1"), ("--max-runtime", "9"),
                     ("--max-runtime", "601")):
            self.assertEqual(self.cli_plan((k, v)).returncode, 2, (k, v))
        self.assertEqual(self.cli_plan(("--window-seconds", "60"), ("--max-runtime", "10"),
                                       ("--stale-after-windows", "5")).returncode, 0)

    # SEC-6
    def test_resume_requires_plan_opt_in(self):
        self.plan()
        self.fire(env={"SHIM_RESUME": "1"})
        self.assertNotIn("--resume", self.queue_sends()[0])
        self.plan(sid="s2", extra=("--resume",))
        self.fire(sid="s2", now=T1, env={"SHIM_RESUME": "1"})
        self.assertIn("--resume", self.queue_sends()[1])
        self.plan(sid="s3", extra=("--resume",))
        self.fire(sid="s3", now="2026-12-03T14:00:00Z")  # opted in but not discovered
        self.assertNotIn("--resume", self.queue_sends()[2])

    # SEC-7 / REV-7
    def test_printed_lines_quoted_and_timezone_applied(self):
        d = self.plan(sid="q1", extra=("--timezone", "America/Sao_Paulo"))
        self.assertTrue(d["print_only"])
        self.assertTrue(d["os_entry_install_after_opt_in"].startswith("CRON_TZ=America/Sao_Paulo\n"))
        d = self.plan(sid="q2", extra=("--backend", "systemd", "--timezone", "UTC"))
        self.assertIn("'0 9 * * * UTC'", d["os_entry_install_after_opt_in"])
        r = self.run_cli("plan", "--state-dir", str(self.sd), "--harness", "codex", "--thread-id", THREAD,
                         "--owner", "o", "--scope", "s", "--prompt", "p", "--timezone", "UTC",
                         "--cadence", "c", "--expires-at", EXP, "--backend-spec", "0 9 * * *; rm -rf /",
                         "--binding", str(self.binding))
        self.assertEqual(r.returncode, 2)
        odd = self.root / "my dir%x"
        odd.mkdir()
        r = self.run_cli("plan", "--state-dir", str(odd), "--harness", "codex", "--thread-id", THREAD,
                         "--owner", "o", "--scope", "s", "--prompt", "p", "--timezone", "UTC",
                         "--cadence", "c", "--expires-at", EXP, "--backend-spec", "0 9 * * *",
                         "--binding", str(self.binding))
        line = json.loads(r.stdout)["os_entry_install_after_opt_in"]
        self.assertIn("my dir\\%x'", line)
        self.assertIn("'", line)

    def test_missing_schedules_dir_clean(self):
        r = self.run_cli("list", "--state-dir", str(self.sd))
        self.assertEqual((r.returncode, json.loads(r.stdout)), (0, []))
        r = self.run_cli("observe", "--state-dir", str(self.sd), "--schedule", "s1")
        self.assertEqual(r.returncode, 2)
        self.assertNotIn("Traceback", r.stderr)

    def test_reconcile_skips_locked_schedule(self):
        self.plan()
        self.plan(sid="s2")
        lockf = open(self.sd / "schedules" / "s1.lock", "a+")
        fcntl.flock(lockf, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            r = self.run_cli("reconcile", "--state-dir", str(self.sd))
        finally:
            lockf.close()
        self.assertEqual(r.returncode, 0, r.stderr)
        rows = {x["id"]: x for x in json.loads(r.stdout)}
        self.assertEqual(rows["s1"]["skipped"], "lock_held")
        self.assertIn("status", rows["s2"])

    # SEC-8 / REV-6
    def test_observe_survives_deep_json_and_ignores_tool_result_and_midtext(self):
        self.plan()
        _, a = self.fire()
        ref = a["ref"]
        deep = "[" * 100000 + "]" * 100000
        ev = [
            {"type": "event_msg", "payload": {"type": "task_started", "turn_id": "t1"}},
            {"type": "response_item", "payload": {"type": "message", "role": "user", "content": [
                {"type": "input_text", "text": f"quoting [marc-review {ref}] mid-text"}]}},
        ]
        self.rollout_text(deep + "\n" + "\n".join(json.dumps(e) for e in ev) + "\n")
        o = json.loads(self.run_cli("observe", "--state-dir", str(self.sd), "--schedule", "s1").stdout)
        self.assertEqual(o["result"], "no_evidence")

    def test_custom_tool_call_counts_as_activity(self):
        sys.path.insert(0, str(SCRIPT.parent))
        import director_schedule as ds
        ref = "r-aaaaaaaaaaaa"
        lines = [json.dumps(x) for x in (
            {"type": "event_msg", "payload": {"type": "task_started", "turn_id": "t1"}},
            {"type": "response_item", "payload": {"type": "message", "role": "user", "content": [
                {"type": "input_text", "text": f"[marc-review {ref}] x"}]}},
            {"type": "response_item", "payload": {"type": "custom_tool_call"}})]
        self.assertEqual(ds.scan_codex(lines, [ref]), {ref: "review_started"})


class LifecycleTest(Base):
    """#487 @arch decision: one exec per ref, terminal never-sent, aging, stall, final resolve."""

    def cli(self, *a, now=T0, **kw):
        return self.run_cli(*a, "--state-dir", str(self.sd), now=now, **kw)

    def states(self, sid="s1"):
        return [q["state"] for q in self.show(sid)["requests"]]

    def sent_refs(self):
        return [ln.split("[marc-review ")[1].split("]")[0] for ln in self.queue_sends()]

    # arch test 1 + 4 / REV-8: an owner resolve is final; late evidence only annotates
    def test_resolve_then_late_evidence_annotates_and_fire_sends_new_ref(self):
        self.plan()
        _, a = self.fire()
        self.rollout(a["ref"], complete=False)
        self.cli("cancel-request", "--schedule", "s1", "--ref", a["ref"], now=T1)
        self.assertEqual(self.states(), ["resolved"])
        o = json.loads(self.cli("observe", "--schedule", "s1", now=T_LATE).stdout)
        self.assertEqual(self.states(), ["resolved"])
        self.assertTrue(self.show()["requests"][0]["late_received"])
        _, d = self.fire(now=T_LATE)
        self.assertEqual(d["result"], "enqueued")
        self.assertNotEqual(d["ref"], a["ref"])
        self.rollout(a["ref"], complete=True)  # late completed on the resolved ref: annotate only
        self.cli("observe", "--schedule", "s1", now="2026-12-03T21:00:00Z")
        q = self.show()["requests"][0]
        self.assertEqual((q["state"], q["late_completed"]), ("resolved", True))
        self.assertEqual(self.sent_refs().count(a["ref"]), 1)

    # arch test 3: first stale ref allows a fresh one, the second stalls the schedule
    def test_two_stale_refs_stall_and_one_owner_action_clears(self):
        self.plan()
        _, a = self.fire(env={"SHIM_MODE": "fail"})
        _, b = self.fire(now="2026-12-03T15:00:00Z")  # a is stale (>2h): fresh ref b
        self.assertEqual(b["result"], "enqueued")
        r, c = self.fire(now="2026-12-03T18:00:00Z")  # b stale too: stalled, nothing sent
        self.assertEqual((r.returncode, c["reason"]), (3, "stalled"))
        self.assertEqual(len(self.queue_sends()), 2)
        self.assertEqual(self.states(), ["stale_unconfirmed", "stale_unconfirmed"])
        _, c = self.fire(now="2026-12-03T19:00:00Z")
        self.assertEqual(c["reason"], "stalled")
        self.assertEqual(json.loads(self.cli("list", now=T_LATE).stdout)[0]["status"], "stalled")
        self.cli("resume-schedule", "--schedule", "s1", now="2026-12-03T19:30:00Z")
        _, d = self.fire(now="2026-12-03T20:00:00Z")
        self.assertEqual(d["result"], "enqueued")
        self.assertEqual(len(self.queue_sends()), 3)

    def test_late_evidence_clears_a_stall(self):
        self.plan()
        self.fire(env={"SHIM_MODE": "fail"})
        _, b = self.fire(now="2026-12-03T15:00:00Z")
        self.fire(now="2026-12-03T18:00:00Z")
        self.assertEqual(self.show()["status"], "stalled")
        self.rollout(b["ref"], complete=False)
        self.cli("observe", "--schedule", "s1", now="2026-12-03T18:30:00Z")
        self.assertEqual(self.show()["status"], "active")
        self.assertEqual(self.states()[1], "stale_unconfirmed")  # state never changed by observe

    def test_resume_from_pause_judges_stale_refs_first(self):  # REV-12
        self.plan()
        self.fire(env={"SHIM_MODE": "fail"})
        self.fire(now="2026-12-03T15:00:00Z")  # a stale, b sent
        self.cli("pause", "--schedule", "s1", now="2026-12-03T15:30:00Z")
        self.cli("resume-schedule", "--schedule", "s1", now="2026-12-03T18:00:00Z")  # b stale too
        self.assertEqual(self.show()["status"], "stalled")
        r, c = self.fire(now="2026-12-03T18:30:00Z")
        self.assertEqual(c["reason"], "stalled")
        self.assertEqual(len(self.queue_sends()), 2)

    def test_stale_ref_with_received_evidence_is_not_a_stall(self):  # REV-13
        self.plan()
        _, a = self.fire()
        self.rollout(a["ref"], complete=False)
        self.cli("observe", "--schedule", "s1", now="2026-12-03T12:30:00Z")
        self.fire(now="2026-12-03T15:00:00Z")  # a stale after having been received
        _, c = self.fire(now="2026-12-03T18:00:00Z")  # b stale with no evidence: only one blind ref
        self.assertEqual(c["result"], "enqueued")
        self.assertEqual(len(self.queue_sends()), 3)

    def test_paths_refuse_control_chars_and_print_absolute(self):  # SEC-12
        for bad in ("/x\n* * * * * touch /tmp/pwned #", "/x\ty", "/x\r"):
            r = self.cli_plan(("--binding", bad))
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("printable", r.stdout + r.stderr)
        r = self.run_cli("plan", "--state-dir", str(self.sd) + "/a\nb", "--id", "s9")
        self.assertNotEqual(r.returncode, 0)
        rel = os.path.relpath(self.binding)
        r = self.cli_plan(("--binding", rel))
        self.assertEqual(r.returncode, 0, r.stderr)
        line = json.loads(r.stdout)["os_entry_install_after_opt_in"]
        self.assertIn(os.path.realpath(rel), line)
        self.assertIn(os.path.realpath(str(self.sd)), line)

    def test_stale_boundary_and_stale_ref_not_reopened(self):
        self.plan()
        _, a = self.fire()
        _, d = self.fire(now="2026-12-03T14:00:00Z")  # exactly K windows: still outstanding
        self.assertEqual(d["result"], "coalesced")
        _, d = self.fire(now="2026-12-03T14:00:01Z")
        self.assertEqual(d["result"], "enqueued")
        self.rollout(a["ref"])
        self.cli("observe", "--schedule", "s1", now="2026-12-03T14:05:00Z")
        q = self.show()["requests"][0]
        self.assertEqual((q["state"], q["late_completed"]), ("stale_unconfirmed", True))

    def test_never_sent_states_do_not_block_and_use_a_fresh_ref(self):
        self.plan()
        self.set_binding("019bbbbb-0000-7000-8000-000000000002")
        _, a = self.fire()
        self.assertEqual(a["result"], "target_changed")
        self.set_binding(THREAD)
        _, b = self.fire(now=T1)
        self.assertEqual(b["result"], "enqueued")
        self.assertNotEqual(a["ref"], b["ref"])
        self.plan(sid="s2")
        _, c = self.fire(sid="s2", now=T1, path=False)  # codex absent: not_sent, terminal
        self.assertEqual(c["result"], "not_sent")
        self.assertEqual(self.states("s2"), ["not_sent"])
        _, d = self.fire(sid="s2", now="2026-12-03T12:20:00Z")
        self.assertEqual(d["result"], "enqueued")
        self.assertNotEqual(c["ref"], d["ref"])

    def test_leftover_transient_states_resolve_to_the_safe_side(self):
        self.plan()
        self.plan(sid="s2")
        for sid, st in (("s1", "scheduled"), ("s2", "send_attempted")):
            f = self.sd / "schedules" / f"{sid}.json"
            rec = json.loads(f.read_text())
            rec["requests"] = [{"ref": "r-aaaaaaaaaaaa", "created_at": T0, "attempt_at": T0,
                                "state": st, "history": []}]
            f.write_text(json.dumps(rec))
        _, d = self.fire(sid="s1", now=T1)
        self.assertEqual(d["result"], "enqueued")  # never exec'd: not_sent, fresh ref
        self.assertEqual(self.states("s1")[0], "not_sent")
        _, d = self.fire(sid="s2", now=T1)
        self.assertEqual(d["result"], "coalesced")  # may have been sent: unconfirmed, blocks
        self.assertEqual(self.states("s2"), ["unconfirmed"])
        self.assertEqual(len(self.queue_sends()), 1)

    def test_resolve_only_from_outstanding(self):
        self.plan()
        self.set_binding("019bbbbb-0000-7000-8000-000000000002")
        _, a = self.fire()
        r = self.cli("cancel-request", "--schedule", "s1", "--ref", a["ref"])
        self.assertEqual(r.returncode, 2)
        self.assertEqual(self.states(), ["target_changed"])

    # SEC-10
    def test_trailing_newline_refused_everywhere(self):
        self.assertEqual(self.cli_plan(sid="abc\n").returncode, 2)
        self.assertEqual(self.cli_plan(("--backend-spec", "0 9 * * *\n")).returncode, 2)
        self.assertEqual(self.cli_plan(("--thread-id", THREAD + "\n")).returncode, 2)
        self.assertFalse(self.sd.exists())
        self.plan()
        for cmd in ("show", "pause", "observe"):
            self.assertEqual(self.cli(cmd, "--schedule", "s1\n").returncode, 2, cmd)
        _, a = self.fire()
        self.assertEqual(self.cli("cancel-request", "--schedule", "s1", "--ref", a["ref"] + "\n").returncode, 2)
        self.assertEqual(self.states(), ["enqueued"])

    # SEC-4 rest
    def test_existing_writable_state_dir_refused(self):
        self.plan()
        for d in (self.sd, self.sd / "schedules"):
            for bad in (0o770, 0o707, 0o777):
                d.chmod(bad)
                self.assertEqual(self.cli("list").returncode, 2, (str(d), oct(bad)))
            d.chmod(0o700)
        self.assertEqual(self.cli("list").returncode, 0)

    # SEC-1 note: expires_at and every bound are in the hash
    def test_hash_covers_expiry_and_bounds(self):
        self.plan()
        f = self.sd / "schedules" / "s1.json"
        orig = json.loads(f.read_text())
        for k, v in (("expires_at", "2027-01-01T00:00:00Z"), ("window_seconds", 7200),
                     ("stale_after_windows", 3), ("max_runtime", 30)):
            rec = json.loads(json.dumps(orig))
            rec[k] = v
            f.write_text(json.dumps(rec))
            _, d = self.fire()
            self.assertEqual(d["result"], "plan_changed", k)
        self.assertEqual(self.queue_sends(), [])

    # SEC-11: exact thread id match
    def test_find_rollout_matches_only_the_exact_uuid(self):
        sys.path.insert(0, str(SCRIPT.parent))
        import director_schedule as ds
        base = self.home / "cx" / "sessions" / "2026" / "12" / "03"
        for f in base.glob("rollout-*"):
            f.unlink()  # setUp planted the planned thread's rollout
        other = "019bbbbb-0000-7000-8000-000000000002"
        for name in (f"rollout-2026-12-03T12-00-00-{other}-{THREAD}.jsonl",
                     f"rollout-2026-12-03T12-00-00-x{THREAD}.jsonl",
                     f"rollout-2026-12-03T12-00-00-{other}.jsonl"):
            (base / name).write_text("")
        old = os.environ.get("CODEX_HOME")
        os.environ["CODEX_HOME"] = str(self.home / "cx")
        try:
            self.assertIsNone(ds.find_rollout(THREAD))
            self.assertIsNone(ds.find_rollout(THREAD[-12:]))
            self.assertIsNone(ds.find_rollout(THREAD + "\n"))
            self.assertEqual(ds.find_rollout(other).name, f"rollout-2026-12-03T12-00-00-{other}.jsonl")
            self.rollout_text("")
            self.assertTrue(ds.find_rollout(THREAD).name.endswith(f"-{THREAD}.jsonl"))
        finally:
            if old is None:
                os.environ.pop("CODEX_HOME", None)
            else:
                os.environ["CODEX_HOME"] = old


class WindowsStateIO(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.state = self.root / "state"
        self.state.mkdir(mode=0o700)
        (self.state / "schedules").mkdir(mode=0o700)

    def test_non_directory_ancestor_is_not_a_link(self):
        import director_schedule as ds

        regular = self.root / "file"
        regular.write_text("fixture")
        self.assertFalse(ds._is_link(regular / "child"))

    def test_save_with_optional_nofollow_flag(self):
        import director_schedule as ds

        flag = getattr(os, "O_NOFOLLOW", None)
        if flag is not None:
            del os.O_NOFOLLOW
            self.addCleanup(setattr, os, "O_NOFOLLOW", flag)
        ds.save(self.state, {"id": "s1", "revision": 1})
        ds.save(self.state, {"id": "s1", "revision": 2})
        self.assertEqual(ds.load(self.state, "s1")["revision"], 2)
        self.assertEqual(list((self.state / "schedules").glob("*.tmp*")), [])

    @unittest.skipIf(fcntl is None, "Windows lock emulation uses flock on POSIX")
    def test_emulated_windows_lock_checks_identity_and_uses_fixed_byte(self):
        import director_schedule as ds

        def lock_byte(fd, mode, length):
            self.assertEqual((os.lseek(fd, 0, os.SEEK_CUR), mode, length), (0, 7, 1))
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)

        lock = self.state / "schedules" / "s1.lock"
        lock.write_text("legacy bytes")
        other = self.root / "other"
        other.write_text("keep")
        link = self.state / "schedules" / "s2.lock"
        link.symlink_to(other)
        with (patch.object(ds, "_WINDOWS", True),
              patch.dict(sys.modules, {"msvcrt": SimpleNamespace(LK_NBLCK=7, locking=lock_byte)})):
            with ds.Lock(self.state, "s1"):
                with self.assertRaisesRegex(ds.Refused, "lock_held"):
                    with ds.Lock(self.state, "s1"):
                        self.fail("contended lock was acquired")
            with ds.Lock(self.state, "s1"):
                self.assertEqual(lock.read_text(), "legacy bytes")
            with self.assertRaises(ds.Refused):
                with ds.Lock(self.state, "s2"):
                    self.fail("symlinked lock was acquired")
            with self.assertRaises(ds.Refused):
                ds.check_sid("NUL")
        self.assertEqual(other.read_text(), "keep")

    def test_windows_acl_fail_closed_and_keeps_path_out_of_command(self):
        import director_schedule as ds

        unsafe = self.state / "state with spaces [literal]"
        with (patch.object(ds, "_WINDOWS", True),
              patch.object(ds, "_windows_powershell", return_value=Path("powershell.exe")),
              patch.object(ds.subprocess, "run", return_value=SimpleNamespace(returncode=1)) as run):
            with self.assertRaisesRegex(ds.Refused, "private Windows ACL"):
                ds._check_private_dir(unsafe)
            self.assertNotIn(str(unsafe), run.call_args.args[0][-1])
            self.assertEqual(run.call_args.kwargs["env"]["MARC_SCHEDULE_ACL_PATH"], str(unsafe))
            run.return_value.returncode = 0
            ds._check_private_dir(unsafe)

    @unittest.skipUnless(os.name == "nt", "requires native Windows")
    def test_native_state_and_lock_reuse(self):
        import director_schedule as ds

        args = SimpleNamespace(state_dir=str(self.state))
        self.assertEqual(ds.state_dir(args, create=True), self.state)
        ds.save(self.state, {"id": "s1", "revision": 1})
        with ds.Lock(self.state, "s1"):
            code = ("import director_schedule as ds; from pathlib import Path; import sys; "
                    "ds.Lock(Path(sys.argv[1]), 's1').__enter__()")
            contested = subprocess.run(
                [sys.executable, "-c", code, str(self.state)], cwd=SCRIPT.parent,
                capture_output=True, text=True, timeout=15,
            )
            self.assertNotEqual(contested.returncode, 0)
            self.assertIn("lock_held", contested.stderr)
        with ds.Lock(self.state, "s1"):
            ds.save(self.state, {"id": "s1", "revision": 2})
        self.assertEqual(ds.load(self.state, "s1")["revision"], 2)

    @unittest.skipUnless(os.name == "nt", "requires native Windows")
    def test_native_refuses_directory_and_state_file_with_broad_read_access(self):
        import director_schedule as ds

        args = SimpleNamespace(state_dir=str(self.state))
        ds.save(self.state, {"id": "s1", "revision": 1})
        icacls = ds._windows_powershell().parents[2] / "icacls.exe"
        state_file = self.state / "schedules" / "s1.json"
        subprocess.run([str(icacls), str(state_file), "/grant", "*S-1-1-0:(R)"],
                       check=True, capture_output=True, timeout=15)
        with self.assertRaisesRegex(ds.Refused, "private Windows ACL"):
            ds.load(self.state, "s1")
        subprocess.run([str(icacls), str(self.state / "schedules"), "/grant", "*S-1-1-0:(R)"],
                       check=True, capture_output=True, timeout=15)
        with self.assertRaisesRegex(ds.Refused, "private Windows ACL"):
            ds.state_dir(args)


    @unittest.skipUnless(os.name == "nt", "requires native Windows")
    def test_native_refuses_junctions_before_writing(self):
        import _winapi
        import director_schedule as ds

        outside = self.root / "outside"
        outside.mkdir(mode=0o700)
        parent_alias = self.root / "alias"
        _winapi.CreateJunction(str(outside), str(parent_alias))
        self.addCleanup(os.unlink, parent_alias)
        schedules_alias = self.state / "schedules"
        schedules_alias.rmdir()
        _winapi.CreateJunction(str(outside), str(schedules_alias))
        self.addCleanup(os.unlink, schedules_alias)
        for directory in (parent_alias, self.state):
            args = SimpleNamespace(state_dir=str(directory))
            for create in (False, True):
                with self.subTest(directory=directory, create=create):
                    with self.assertRaisesRegex(ds.Refused, "reparse point"):
                        ds.state_dir(args, create=create)
        self.assertEqual(list(outside.iterdir()), [])

    @unittest.skipUnless(os.name == "nt", "requires native Windows")
    def test_native_refuses_dangling_lock_symlink(self):
        import director_schedule as ds

        target = self.root / "missing"
        link = self.state / "schedules" / "s1.lock"
        try:
            link.symlink_to(target)
        except OSError as error:
            if error.winerror in (5, 1314, 50):
                self.skipTest("Windows runner does not permit file symlinks")
            raise
        with self.assertRaisesRegex(ds.Refused, "reparse point"):
            with ds.Lock(self.state, "s1"):
                self.fail("dangling lock was acquired")
        self.assertFalse(target.exists())

    @unittest.skipUnless(os.name == "nt", "requires native Windows")
    def test_native_busy_state_file_is_unchanged_and_retries_later(self):
        import director_schedule as ds

        data = {"id": "s1", "revision": 1}
        ds.save(self.state, data)
        path = self.state / "schedules" / "s1.json"
        with path.open("rb") as reader:
            with self.assertRaisesRegex(ds.Refused, "remained busy"):
                ds.save(self.state, {"id": "s1", "revision": 2})
            self.assertEqual(json.load(reader), data)
        self.assertEqual(list(path.parent.glob("*.tmp*")), [])
        ds.save(self.state, {"id": "s1", "revision": 2})
        self.assertEqual(ds.load(self.state, "s1")["revision"], 2)


if __name__ == "__main__":
    unittest.main()
