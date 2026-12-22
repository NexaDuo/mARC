#!/usr/bin/env python3
"""Tests for harness_quota.py (issue #485): hermetic CODEX_HOME fixtures."""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "harness_quota.py"


RESET = int(time.time()) + 3 * 86400


def rl(primary=None, secondary=None, resets=RESET, pwin=10080):
    w = lambda u, m: None if u is None else {"used_percent": u, "window_minutes": m, "resets_at": resets}
    return {"limit_id": "codex", "primary": w(primary, pwin), "secondary": w(secondary, 10080)}


class QuotaTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.home = self.tmp / "codex"
        (self.home / "sessions" / "2026" / "12" / "03").mkdir(parents=True)

    def rollout(self, lines, age_s=0, name="rollout-a.jsonl"):
        p = self.home / "sessions" / "2026" / "12" / "03" / name
        p.write_text("\n".join(lines) + "\n")
        t = time.time() - age_s
        os.utime(p, (t, t))
        return p

    def line(self, used, age_s=0):
        ts = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - age_s))
        return json.dumps({"timestamp": ts, "payload": {"type": "token_count", "rate_limits": rl(used)}})

    def run_q(self, *args):
        env = {"PATH": os.environ.get("PATH", ""), "HOME": str(self.tmp)}
        r = subprocess.run([sys.executable, str(SCRIPT), "--codex-home", str(self.home), *args],
                           env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout, parse_constant=lambda c: self.fail("non-standard JSON " + c))

    def raw(self, obj, name="rollout-a.jsonl", **kw):
        return self.rollout([json.dumps(obj)], name=name, **kw)

    def codex_row(self, *args):
        return self.rows(self.run_q("--harness", "codex", *args), "codex")[0]

    def rows(self, d, h):
        return [r for r in d["harnesses"] if r["harness"] == h]

    def test_ok_reading_uses_last_line(self):
        self.rollout([self.line(5), self.line(12.5)])
        r = self.rows(self.run_q(), "codex")[0]
        self.assertEqual((r["status"], r["used_percent"], r["window"]), ("ok", 12.5, 10080))
        self.assertTrue(r["source"].endswith("rollout-a.jsonl"))
        self.assertEqual(r["resets_at"], time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(RESET)))

    def test_stale_is_unknown_with_reading(self):
        self.rollout([self.line(9, age_s=10 * 3600)], age_s=10 * 3600)
        r = self.rows(self.run_q(), "codex")[0]
        self.assertEqual((r["status"], r["reason"], r["used_percent"]), ("unknown", "stale", 9.0))
        r = self.rows(self.run_q("--max-age", "24"), "codex")[0]
        self.assertEqual(r["status"], "ok")

    def test_malformed_line_skipped(self):
        self.rollout([self.line(7), '{"rate_limits": broken'])
        self.assertEqual(self.rows(self.run_q(), "codex")[0]["used_percent"], 7.0)

    def test_null_rate_limits_only_is_unknown(self):
        self.rollout([json.dumps({"payload": {"rate_limits": None}}), '{"rate_limits":{"primary":null}}'])
        self.assertEqual(self.rows(self.run_q(), "codex")[0]["status"], "unknown")

    def test_missing_dir_unknown(self):
        d = self.run_q("--harness", "codex", "--codex-home", str(self.tmp / "nope"))
        r = d["harnesses"][0]
        self.assertEqual((r["status"], r["used_percent"], r["source"]), ("unknown", None, "none"))

    def test_others_unknown_by_default(self):
        self.rollout([self.line(1)])
        d = self.run_q()
        for h in ("claude", "antigravity", "copilot"):
            r = self.rows(d, h)[0]
            self.assertEqual((r["status"], r["used_percent"]), ("unknown", None))

    def test_claude_statusline_json(self):
        f = self.tmp / "sl.json"
        f.write_text(json.dumps({"rate_limits": {"five_hour": {"used_percentage": 40, "resets_at": RESET},
                                                   "seven_day": {"used_percentage": 85}}}))
        d = self.run_q("--harness", "claude", "--claude-statusline-json", str(f))
        got = {r["window"]: r["used_percent"] for r in d["harnesses"]}
        self.assertEqual(got, {300: 40.0, 10080: 85.0})
        self.assertTrue(all(r["status"] == "ok" for r in d["harnesses"]))

    def test_bad_statusline_unknown(self):
        f = self.tmp / "sl.json"
        f.write_text("not json")
        r = self.run_q("--harness", "claude", "--claude-statusline-json", str(f))["harnesses"][0]
        self.assertEqual(r["status"], "unknown")

    def sl(self, used):
        f = self.tmp / f"sl{used}.json"
        f.write_text(json.dumps({"rate_limits": {"seven_day": {"used_percentage": used}}}))
        return str(f)

    def imb(self, claude_used, codex_used):
        if codex_used is not None:
            self.rollout([self.line(codex_used)])
        args = ["--imbalance", "--harness", "claude", "--harness", "codex"]
        if claude_used is not None:
            args += ["--claude-statusline-json", self.sl(claude_used)]
        return self.run_q(*args)

    def test_imbalance_yes_no_unknown(self):
        self.assertEqual(self.imb(85, 3)["imbalance"], "yes")
        self.assertEqual(self.imb(85, 60)["imbalance"], "no")
        self.assertEqual(self.imb(70, 3)["imbalance"], "no")
        d = self.imb(None, 3)
        self.assertEqual(d["imbalance"], "unknown")
        self.assertIn("owner", d["proposal_scope"])

    def test_band_override(self):
        self.assertEqual(self.imb(60, 3)["imbalance"], "no")
        self.rollout([self.line(3)])
        d = self.run_q("--imbalance", "--band", "55", "--harness", "claude", "--harness", "codex",
                       "--claude-statusline-json", self.sl(60))
        self.assertEqual(d["imbalance"], "yes")

    def test_issue_case_with_unknown_harnesses(self):
        self.rollout([self.line(4)])
        d = self.run_q("--imbalance", "--harness", "claude", "--harness", "codex", "--harness", "antigravity",
                       "--harness", "copilot", "--claude-statusline-json", self.sl(85))
        self.assertEqual(d["imbalance"], "yes")
        self.assertEqual(d["unknown_harnesses"], ["antigravity", "copilot"])
        self.assertEqual(d["detail"], {"claude": 85.0, "codex": 4.0})

    def test_unknown_only_when_fewer_than_two_ok(self):
        self.rollout([self.line(4)])
        d = self.run_q("--imbalance", "--harness", "claude", "--harness", "codex")
        self.assertEqual((d["imbalance"], d["unknown_harnesses"], d["detail"]), ("unknown", ["claude"], {"codex": 4.0}))
        d = self.run_q("--imbalance", "--harness", "claude")
        self.assertEqual((d["imbalance"], d["detail"]), ("unknown", {}))

    def test_unknown_not_treated_as_cool(self):
        d = self.imb(85, None)
        self.assertEqual((d["imbalance"], d["unknown_harnesses"]), ("unknown", ["codex"]))

    def test_band_below_cool_threshold_refused(self):
        r = subprocess.run([sys.executable, str(SCRIPT), "--imbalance", "--band", "30"],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 2)
        self.assertIn("--band", r.stderr)

    def test_newest_file_wins_across_nested_dirs(self):
        self.rollout([self.line(70)], age_s=600, name="old.jsonl")
        other = self.home / "sessions" / "2026" / "11" / "30"
        other.mkdir(parents=True)
        p = other / "new.jsonl"
        p.write_text(self.line(11) + "\n")
        self.assertEqual(self.codex_row()["used_percent"], 11.0)
        old = time.time() - 7200
        os.utime(p, (old, old))
        self.assertEqual(self.codex_row()["used_percent"], 70.0)

    def test_fallback_when_newest_lacks_rate_limits(self):
        self.rollout([self.line(33)], age_s=600, name="older.jsonl")
        self.rollout(['{"payload": {"type": "message"}}'], name="newest.jsonl")
        r = self.codex_row()
        self.assertEqual(r["used_percent"], 33.0)
        self.assertTrue(r["source"].endswith("older.jsonl"))

    def test_two_windows(self):
        limits = rl(20, 90, pwin=300)
        limits["primary"]["resets_at"] = RESET - 2 * 86400
        self.raw({"timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                  "payload": {"rate_limits": limits}})
        d = self.run_q("--harness", "codex")
        rows = {r["window"]: r for r in d["harnesses"]}
        self.assertEqual({w: r["used_percent"] for w, r in rows.items()}, {300: 20.0, 10080: 90.0})
        for key, window in (("primary", 300), ("secondary", 10080)):
            self.assertEqual(rows[window]["status"], "ok")
            self.assertEqual(rows[window]["resets_at"], time.strftime(
                "%Y-%m-%dT%H:%M:%SZ", time.gmtime(limits[key]["resets_at"])))

    def test_malformed_but_valid_json_never_crashes(self):
        ts = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        bad = [
            {"payload": [1], "rate_limits": 1},
            {"payload": "rate_limits"},
            {"payload": {"rate_limits": "x"}},
            {"payload": {"rate_limits": {"primary": "x", "secondary": [1]}}},
            {"timestamp": ts, "payload": {"rate_limits": {"primary": {"used_percent": 5, "resets_at": 1e20}}}},
            {"timestamp": 1e300, "payload": {"rate_limits": rl(5)}},
        ]
        self.rollout([json.dumps(b) for b in bad] + ["[" * 100000, "NaN", '{"rate_limits": NaN}'])
        r = self.codex_row()
        self.assertEqual(r["status"], "unknown")
        self.assertEqual(self.run_q("--imbalance")["imbalance"], "unknown")

    def test_resets_at_milliseconds_treated_as_ms(self):
        ts = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        self.raw({"timestamp": ts, "payload": {"rate_limits": rl(8, resets=RESET * 1000)}})
        r = self.codex_row()
        self.assertEqual((r["status"], r["resets_at"]), ("ok", time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(RESET))))

    def test_used_percent_range(self):
        ts = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        for bad in (-1, 100.5, 1e9, float("nan"), float("inf")):
            self.raw({"timestamp": ts, "payload": {"rate_limits": rl(bad)}})
            self.assertEqual(self.codex_row()["status"], "unknown", bad)
        self.raw({"timestamp": ts, "payload": {"rate_limits": rl(100)}})
        self.assertEqual(self.codex_row()["status"], "ok")

    def test_future_timestamp_unknown(self):
        ts = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + 86400))
        self.raw({"timestamp": ts, "payload": {"rate_limits": rl(2)}})
        r = self.codex_row()
        self.assertEqual((r["status"], r["reason"]), ("unknown", "future"))

    def test_reset_window_unknown(self):
        ts = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        self.raw({"timestamp": ts, "payload": {"rate_limits": rl(90, resets=int(time.time()) - 60)}})
        r = self.codex_row()
        self.assertEqual((r["status"], r["reason"]), ("unknown", "window_reset"))

    def test_source_redacted(self):
        self.rollout([self.line(1)])
        r = self.codex_row()
        self.assertEqual(r["source"], "$CODEX_HOME/sessions/2026/12/03/rollout-a.jsonl")
        f = self.tmp / "sub" / "sl.json"
        f.parent.mkdir()
        f.write_text(json.dumps({"rate_limits": {"seven_day": {"used_percentage": 1}}}))
        r = self.run_q("--harness", "claude", "--claude-statusline-json", str(f))["harnesses"][0]
        self.assertEqual(r["source"], "~/sub/sl.json")
        self.assertNotIn(str(self.tmp), json.dumps(r))
        outside = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(outside, True))
        (outside / "x.json").write_text("{}")
        r = self.run_q("--harness", "claude", "--claude-statusline-json", str(outside / "x.json"))["harnesses"][0]
        self.assertEqual(r["source"], "x.json")

    def test_read_only_and_text(self):
        self.rollout([self.line(2)])
        before = sorted(str(p) for p in self.tmp.rglob("*"))
        env = {"PATH": os.environ.get("PATH", ""), "HOME": str(self.tmp)}
        r = subprocess.run([sys.executable, str(SCRIPT), "--text", "--imbalance", "--codex-home", str(self.home)],
                           env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0)
        self.assertIn("imbalance: unknown", r.stdout)
        self.assertIn("unknown_harnesses: claude, antigravity, copilot", r.stdout)
        self.assertEqual(before, sorted(str(p) for p in self.tmp.rglob("*")))

    def stamp(self):
        return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    def test_huge_integers_unknown_no_crash(self):
        big = int("9" * 400)
        for field in ("used_percent", "window_minutes", "resets_at"):
            w = {"used_percent": 5, "window_minutes": 10080, "resets_at": RESET}
            w[field] = big
            self.raw({"timestamp": self.stamp(), "payload": {"rate_limits": {"primary": w}}})
            r = self.codex_row("--imbalance")
            if field == "window_minutes":
                self.assertEqual(r["status"], "ok")
            else:
                self.assertEqual(r["status"], "unknown", field)
        self.raw({"timestamp": big, "payload": {"rate_limits": rl(5)}})
        self.assertEqual(self.codex_row()["status"], "unknown")

    def test_bad_resets_at_unknown(self):
        self.raw({"timestamp": self.stamp(), "payload": {"rate_limits": rl(5, resets="not-a-date")}})
        r = self.codex_row()
        self.assertEqual((r["status"], r["reason"]), ("unknown", "bad_resets_at"))

    def test_redact_root_or_empty_home(self):
        sys.path.insert(0, str(SCRIPT.parent))
        try:
            import harness_quota as hq
        finally:
            sys.path.pop(0)
        self.assertEqual(hq.redact("/etc/x/y.json", "/"), "y.json")
        self.assertEqual(hq.redact("/etc/x/y.json", ""), "y.json")
        old = os.environ.get("HOME")
        os.environ["HOME"] = "/"
        try:
            self.assertEqual(hq.redact("/etc/x/y.json", "/other"), "y.json")
        finally:
            os.environ["HOME"] = old if old is not None else ""

    def test_imbalance_hot_with_non_ok_sibling_window(self):
        f = self.tmp / "cl.json"
        f.write_text(json.dumps({"rate_limits": {
            "five_hour": {"used_percentage": 3, "resets_at": int(time.time()) - 60},
            "seven_day": {"used_percentage": 85, "resets_at": RESET}}}))
        self.raw({"timestamp": self.stamp(), "payload": {"rate_limits": rl(5)}})
        d = self.run_q("--harness", "claude", "--harness", "codex", "--imbalance",
                       "--claude-statusline-json", str(f))
        self.assertEqual(d["imbalance"], "yes")
        self.assertEqual(d["detail"]["claude"], 85.0)
        # same shape but low ok window + non-ok sibling: not cool, listed unknown
        f.write_text(json.dumps({"rate_limits": {
            "five_hour": {"used_percentage": 3, "resets_at": int(time.time()) - 60},
            "seven_day": {"used_percentage": 10, "resets_at": RESET}}}))
        d = self.run_q("--harness", "claude", "--harness", "codex", "--imbalance",
                       "--claude-statusline-json", str(f))
        self.assertEqual(d["imbalance"], "unknown")
        self.assertIn("claude", d["unknown_harnesses"])

    def test_naive_timestamp_is_utc(self):
        naive = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime())
        self.raw({"timestamp": naive, "payload": {"rate_limits": rl(5)}})
        env = {"PATH": os.environ.get("PATH", ""), "HOME": str(self.tmp), "TZ": "Pacific/Kiritimati"}
        r = subprocess.run([sys.executable, str(SCRIPT), "--harness", "codex", "--codex-home", str(self.home)],
                           env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(json.loads(r.stdout)["harnesses"][0]["status"], "ok", r.stdout)


if __name__ == "__main__":
    unittest.main()
