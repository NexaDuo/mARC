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


def rl(primary=None, secondary=None):
    w = lambda u: None if u is None else {"used_percent": u, "window_minutes": 10080, "resets_at": 1796888296}
    return {"limit_id": "codex", "primary": w(primary), "secondary": w(secondary)}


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
        return json.loads(r.stdout)

    def rows(self, d, h):
        return [r for r in d["harnesses"] if r["harness"] == h]

    def test_ok_reading_uses_last_line(self):
        self.rollout([self.line(5), self.line(12.5)])
        r = self.rows(self.run_q(), "codex")[0]
        self.assertEqual((r["status"], r["used_percent"], r["window"]), ("ok", 12.5, 10080))
        self.assertTrue(r["source"].endswith("rollout-a.jsonl"))
        self.assertEqual(r["resets_at"], "2026-12-10T07:38:16Z")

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
        f.write_text(json.dumps({"rate_limits": {"five_hour": {"used_percentage": 40, "resets_at": 1796888296},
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

    def test_read_only_and_text(self):
        self.rollout([self.line(2)])
        before = sorted(str(p) for p in self.tmp.rglob("*"))
        env = {"PATH": os.environ.get("PATH", ""), "HOME": str(self.tmp)}
        r = subprocess.run([sys.executable, str(SCRIPT), "--text", "--imbalance", "--codex-home", str(self.home)],
                           env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0)
        self.assertIn("imbalance: unknown", r.stdout)
        self.assertEqual(before, sorted(str(p) for p in self.tmp.rglob("*")))


if __name__ == "__main__":
    unittest.main()
