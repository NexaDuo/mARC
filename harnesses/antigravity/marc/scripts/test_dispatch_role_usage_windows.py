#!/usr/bin/env python3
"""Native Windows fixtures for the retained, read-only dispatch usage report."""
from contextlib import ExitStack
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import dispatch_role_usage as usage

NOW = 1_800_000_000


@unittest.skipUnless(os.name == "nt", "requires native Windows")
class WindowsRoleUsageTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.state = Path(scratch.name)
        self.jobs = self.state / "jobs"
        self.jobs.mkdir()
        self.ledger = self.state / "usage"
        self.ledger.mkdir()

    def make_job(self, number, result=None, *, started_at=NOW):
        job = self.jobs / f"20261229-100000-{number:08x}"
        job.mkdir()
        (job / "job.json").write_text(json.dumps({
            "started_at": started_at, "role": "dev", "harness": "codex",
        }))
        if result is not None:
            (job / "result.json").write_text(json.dumps(result))
        return job

    def test_terminal_and_unknown_records_and_audit(self):
        job = self.make_job(1, {"status": "cancelled", "usage": {"input_tokens": 11}})
        live = self.make_job(2)
        (live / "lock").touch()
        audit = {
            "job_id": job.name, "step": "dispatch", "started_at": NOW,
            "role": "dev", "harness": "codex", "input_tokens": 11, "prompt": "not reportable",
        }
        (self.ledger / f"job-{job.name}.json").write_text(json.dumps(audit))
        result = usage.report(self.jobs, 1, now=NOW, include_runs=True)
        role = result["roles"]["dev"]
        self.assertEqual(result["store_status"], "ok")
        self.assertEqual(role["statuses"], {"cancelled": 1, "unknown": 1})
        self.assertEqual(role["by_harness"]["codex"]["metrics"]["input_tokens"]["total"], 11)
        self.assertEqual(result["runs"][0]["job_id"], job.name)
        self.assertNotIn("prompt", result["runs"][0])
        self.assertEqual((live / "lock").stat().st_size, 0)

    def test_hardlinked_and_oversized_results_are_unavailable(self):
        linked = self.make_job(1)
        other = self.state / "outside.json"
        other.write_text('{"status":"succeeded", "usage":{"input_tokens":99}}')
        os.link(other, linked / "result.json")
        self.make_job(2, {"status": "succeeded", "stdout": "x" * 260})
        with patch.object(usage, "MAX_RESULT_BYTES", 250):
            result = usage.report(self.jobs, 1, now=NOW)
        role = result["roles"]["dev"]
        self.assertEqual(role["statuses"], {"unknown": 2})
        self.assertEqual(role["by_harness"]["codex"]["usage_observed_jobs"], 0)

    def test_native_junctions_are_refused(self):
        import _winapi

        outside = self.state / "outside"
        outside.mkdir()
        (outside / "job.json").write_text(json.dumps({
            "started_at": NOW, "role": "dev", "harness": "codex",
        }))
        alias = self.state / "store-alias"
        _winapi.CreateJunction(str(self.jobs), str(alias))
        self.addCleanup(os.unlink, alias)
        self.assertEqual(usage.report(alias, 1, now=NOW)["store_status"], "unreadable")
        child = self.jobs / "20261229-100000-00000001"
        _winapi.CreateJunction(str(outside), str(child))
        self.addCleanup(os.unlink, child)
        self.assertEqual(usage.report(self.jobs, 1, now=NOW)["skipped_jobs"], 1)

    def test_directory_cannot_be_renamed_while_reader_holds_it(self):
        moved = self.state / "moved"
        with ExitStack() as stack:
            self.assertTrue(usage._open_directory(stack, self.jobs).samefile(self.jobs))
            with self.assertRaises(PermissionError):
                self.jobs.rename(moved)
        self.jobs.rename(moved)
        self.assertTrue(moved.is_dir())

    def test_directory_path_is_resolved_from_the_held_handle(self):
        import _winapi

        alias = self.state / "ancestor-alias"
        target = self.state / "actual-parent"
        target.mkdir()
        folder = target / "jobs"
        folder.mkdir()
        _winapi.CreateJunction(str(target), str(alias))
        self.addCleanup(os.unlink, alias)
        with ExitStack() as stack:
            pinned = usage._open_directory(stack, alias / "jobs")
            self.assertTrue(pinned.samefile(folder))
            self.assertNotIn(alias.name, pinned.parts)

    def test_usage_junction_and_directory_record_are_refused(self):
        import _winapi

        outside = self.state / "outside"
        outside.mkdir()
        self.ledger.rmdir()
        _winapi.CreateJunction(str(outside), str(self.ledger))
        self.addCleanup(os.unlink, self.ledger)
        job = self.make_job(1)
        (job / "result.json").mkdir()
        result = usage.report(self.jobs, 1, now=NOW, include_runs=True)
        self.assertEqual(result["run_audit_status"], "unreadable")
        self.assertEqual(result["runs"], [])
        self.assertEqual(result["roles"]["dev"]["statuses"], {"unknown": 1})

    def test_existing_store_path_lookup_failure_is_unreadable(self):
        import ctypes

        def unresolved(*args):
            ctypes.set_last_error(3)  # ERROR_PATH_NOT_FOUND after successful open
            return 0

        kernel, _ = usage._windows_api()
        with patch.object(kernel, "GetFinalPathNameByHandleW", side_effect=unresolved):
            result = usage.report(self.jobs, 1, now=NOW, include_runs=True)
        self.assertEqual(result["store_status"], "unreadable")
        self.assertEqual(result["run_audit_status"], "unreadable")

    def test_missing_store_does_not_mask_valid_synchronous_audits(self):
        ident = "20261229-100000-00000007"
        row = {"run_id": ident, "step": "dispatch", "started_at": NOW, "role": "dev", "harness": "codex"}
        (self.ledger / f"{ident}.json").write_text(json.dumps(row))
        result = usage.report(self.state / "missing", 1, now=NOW, include_runs=True)
        self.assertEqual(result["store_status"], "missing")
        self.assertEqual(result["runs"][0]["run_id"], ident)

    def test_cli_leaves_store_unchanged(self):
        job = self.make_job(1, {"success": True, "usage": {"output_tokens": 5}},
                            started_at=time.time() - 60)
        before = {path: path.read_bytes() for path in job.iterdir()}
        script = Path(usage.__file__)
        completed = subprocess.run(
            [sys.executable, str(script), "--store", str(self.jobs), "--days", "36500"],
            capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        report = json.loads(completed.stdout)
        self.assertEqual(report["store_status"], "ok")
        role = report["roles"]["dev"]
        self.assertEqual(role["statuses"], {"succeeded": 1})
        self.assertEqual(role["by_harness"]["codex"]["metrics"]["output_tokens"]["total"], 5)
        self.assertEqual({path: path.read_bytes() for path in job.iterdir()}, before)


if __name__ == "__main__":
    unittest.main()
