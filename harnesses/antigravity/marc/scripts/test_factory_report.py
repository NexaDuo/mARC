#!/usr/bin/env python3
"""Offline snapshot renderer tests, using the producer JSON shapes."""
from contextlib import redirect_stdout
import copy
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import factory_report as f

SCORE={"repo":"NexaDuo/mARC","range":["2026-12-17","2026-12-17"],
       "observed_at":"2026-12-18T17:34:06Z",
       "prs":[{"pr":476,"issues":[172],"merged_at":"2026-12-17T19:14:24Z",
               "rounds":4,"blocked_rounds":0,"sec_blocked_rounds":0,"rev_blocked_rounds":0,
               "final_dual_pass":True,"attempts_until_green":1,"owner_touches":0,
               "lead_hours":475.46,"tokens":{"task":None,"claude":None},"reverts":0,
               "reopens":0,"followup_complete":False}],
       "aggregate":{"rounds":{"sum":4,"coverage":1},"task_tokens":{"sum":None,"coverage":0}}}
QUEUE={"repo":"NexaDuo/mARC","owner_login":None,
       "pending":[{"number":25,"age_hours":0.11,"url":"https://github.com/NexaDuo/mARC/issues/25#issuecomment-7848960419",
                  "question":"Keep upstream eligibility organization-only?","options":"Keep | widen",
                  "recommendation":"Keep","parked":"upstream change"}],
       "ready_prs":[{"number":537,"age_hours":0.41,"url":"https://github.com/NexaDuo/mARC/pull/537",
                     "review_verdicts":{"sec":"PASS","rev":"PASS"},"workflow_lint":"PASSED",
                     "execution_evidence":"PRESENT"}],
       "blocked_unknown":[{"number":218,"title":"preference-sharing","state":"open"}],
       "warnings":["Organization owner login is unconfigured on the trusted base"]}


class ReportTests(unittest.TestCase):
    def test_render_all_sections_and_missing_values(self):
        output=f.report(SCORE,QUEUE)
        for expected in ("Delivered PRs (1)","Pending decisions (1)","PRs ready for owner merge (1)",
                         "Blocked, reason unknown (1)","Tokens: task unavailable; Claude unavailable",
                         "Task ledger tokens: unavailable (0/1)","BLOCK rounds 0","dual PASS yes",
                         "Live agent activity","Organization owner login is unconfigured",
                         "https://github.com/NexaDuo/mARC/issues/25#issuecomment-7848960419"):
            self.assertIn(expected,output)

    def test_mixed_repositories_and_invalid_input_rejected(self):
        with self.assertRaisesRegex(ValueError,"same OWNER/REPO"):
            f.report(SCORE,{**QUEUE,"repo":"o/other"})
        with self.assertRaisesRegex(ValueError,"array"):
            f.report({**SCORE,"prs":None},QUEUE)

    def test_control_and_external_links_are_not_interpreted(self):
        data=copy.deepcopy(QUEUE)
        data["pending"][0].update(question="prefix\x1b[31m\n\u2028fake",url="https://other.example/")
        data["ready_prs"][0]["url"]="https://github.com/NexaDuo/mARC/pull/999"
        output=f.report(SCORE,data)
        self.assertNotIn("\x1b",output)
        self.assertNotIn("\u2028",output)
        self.assertNotIn("other.example",output)
        self.assertNotIn("/pull/999",output)
        self.assertIn("https://github.com/NexaDuo/mARC/issues/25",output)
        self.assertIn("https://github.com/NexaDuo/mARC/pull/537",output)

    def test_cli_never_modifies_input_snapshots(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths=[Path(tmp)/"score.json",Path(tmp)/"queue.json"]
            for path,value in zip(paths,[SCORE,QUEUE]):
                path.write_text(json.dumps(value))
            before=[path.read_bytes() for path in paths]
            with patch("sys.argv",["factory_report.py","--scorecard",str(paths[0]),"--decisions",str(paths[1])]), \
                 redirect_stdout(io.StringIO()) as output:
                f.main()
            self.assertIn("Delivered PRs (1)",output.getvalue())
            self.assertEqual([path.read_bytes() for path in paths],before)
            self.assertEqual(set(Path(tmp).iterdir()),set(paths))


if __name__=="__main__":
    unittest.main()
