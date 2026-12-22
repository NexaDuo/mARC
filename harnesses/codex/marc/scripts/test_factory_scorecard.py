#!/usr/bin/env python3
"""Offline tests; selected fields from real PR #531/Actions JSON, with synthetic edge cases."""
import copy
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
import unittest

import factory_scorecard as f

FIXTURE = json.loads(r'''{
  "pr": {
    "number": 531,
    "merged_at": "2026-12-17T20:03:00Z",
    "merge_commit_sha": "1b04dde7047fcd5c56e428a5391b8bc7d2efc9e6",
    "head": {
      "sha": "68b19280f8fafe0d882c7122d1ab8078fc74ef57"
    },
    "base": {
      "ref": "main"
    }
  },
  "comments": [
    {
      "author_association": "MEMBER",
      "user": {
        "login": "alexandre-machado"
      },
      "created_at": "2026-12-17T19:47:55Z",
      "html_url": "https://github.com/NexaDuo/mARC/pull/531#issuecomment-7818657889",
      "body": "## marc:sec review\nreviewer: codex/tl6-531-sec-r1\nreviewed-sha: eaa07e979625e17ec4e47edc71c299f7829038c8\nverdict: ADVISE",
      "updated_at": "2026-12-17T19:47:55Z"
    },
    {
      "author_association": "MEMBER",
      "user": {
        "login": "alexandre-machado"
      },
      "created_at": "2026-12-17T19:47:56Z",
      "html_url": "https://github.com/NexaDuo/mARC/pull/531#issuecomment-7818658568",
      "body": "## marc:rev review\nreviewer: codex/tl6-531-rev-r1\nreviewed-sha: eaa07e979625e17ec4e47edc71c299f7829038c8\nverdict: ADVISE",
      "updated_at": "2026-12-17T19:47:56Z"
    },
    {
      "author_association": "MEMBER",
      "user": {
        "login": "alexandre-machado"
      },
      "created_at": "2026-12-17T19:56:37Z",
      "html_url": "https://github.com/NexaDuo/mARC/pull/531#issuecomment-7818934454",
      "body": "## marc:sec review\nreviewer: codex/tl6-531-sec-r3\nreviewed-sha: 68b19280f8fafe0d882c7122d1ab8078fc74ef57\nverdict: PASS",
      "updated_at": "2026-12-17T19:56:37Z"
    },
    {
      "author_association": "MEMBER",
      "user": {
        "login": "alexandre-machado"
      },
      "created_at": "2026-12-17T19:56:39Z",
      "html_url": "https://github.com/NexaDuo/mARC/pull/531#issuecomment-7818935237",
      "body": "## marc:rev review\nreviewer: codex/tl6-531-rev-r3\nreviewed-sha: 68b19280f8fafe0d882c7122d1ab8078fc74ef57\nverdict: PASS",
      "updated_at": "2026-12-17T19:56:39Z"
    }
  ],
  "runs": {
    "total_count": 2,
    "workflow_runs": [
      {
        "name": "Token Consumption Benchmark",
        "head_sha": "68b19280f8fafe0d882c7122d1ab8078fc74ef57",
        "id": 50143477137,
        "run_attempt": 1,
        "run_started_at": "2026-12-17T19:53:39Z",
        "updated_at": "2026-12-17T19:54:00Z",
        "conclusion": "success"
      },
      {
        "name": "CI",
        "head_sha": "68b19280f8fafe0d882c7122d1ab8078fc74ef57",
        "id": 50143477226,
        "run_attempt": 1,
        "run_started_at": "2026-12-17T19:53:39Z",
        "updated_at": "2026-12-17T19:55:42Z",
        "conclusion": "success"
      }
    ]
  }
}''')
MERGED = f.stamp(FIXTURE["pr"]["merged_at"])
HEAD = FIXTURE["pr"]["head"]["sha"]


class ScorecardTests(unittest.TestCase):
    def test_real_review_and_ci_shapes(self):
        result = f.reviews(FIXTURE["comments"], HEAD, MERGED)
        self.assertTrue(result["final_dual_pass"])
        self.assertEqual(result["rounds"], 2)
        self.assertEqual(f.ci_runs(lambda args: json.dumps(FIXTURE["runs"]), "repos/o/r", HEAD,
                                  MERGED, "CI")["attempts_until_green"], 1)

    def test_full_report_and_unavailable_telemetry(self):
        def run(args):
            route = args[-1]
            if "search/issues?" in route:
                return json.dumps({"total_count": 1, "incomplete_results": False, "items": [{"number":531}]})
            if route.endswith("/pulls/531"):
                return json.dumps(FIXTURE["pr"])
            if "/issues/531/comments?" in route:
                return json.dumps(FIXTURE["comments"])
            if args[0] == "graphql":
                return json.dumps({"data":{"repository":{"pullRequest":{"closingIssuesReferences":
                    {"nodes":[{"number":497,"repository":{"nameWithOwner":"o/r"}}],
                     "pageInfo":{"hasNextPage":False}}}}}})
            if "/issues/497/comments?" in route:
                return "[]"
            if "/issues/497/timeline?" in route:
                return "[]"
            if "/actions/runs?" in route:
                return json.dumps(FIXTURE["runs"])
            if "/commits?" in route:
                return json.dumps([{"commit":{"committer":{"date":f.utc(MERGED+timedelta(hours=1))},
                    "message":"This reverts commit "+FIXTURE["pr"]["merge_commit_sha"]+
                    ", reversing\nchanges made to "+"a"*40+"."}}])
            raise AssertionError(args)
        result=f.report(run,"o/r",date(2026,12,17),date(2026,12,17),14,"CI",
                        {"task":[],"claude":[]},datetime(2026,12,18,tzinfo=timezone.utc))
        row=result["prs"][0]
        self.assertEqual(row["issues"],[497])
        self.assertIsNone(row["lead_hours"])
        self.assertEqual(row["tokens"],{"task":None,"claude":None})
        self.assertFalse(row["followup_complete"])
        self.assertEqual(row["reverts"],1)
        self.assertIn("unavailable",f.markdown(result))

    def test_incomplete_search_not_a_zero_report(self):
        run=lambda args: json.dumps({"total_count":2,"incomplete_results":False,"items":[]})
        with self.assertRaisesRegex(ValueError,"incomplete"):
            f.report(run,"o/r",date(2026,12,17),date(2026,12,17),1,"CI",
                     {"task":[],"claude":[]},MERGED)

    def test_blocked_rounds_and_untrusted_marker(self):
        rows=copy.deepcopy(FIXTURE["comments"])
        row=copy.deepcopy(rows[0])
        row["body"]=row["body"].replace("verdict: ADVISE","verdict: BLOCK").replace("verdict: PASS","verdict: BLOCK")
        # Same old SHA has both original and BLOCK records: count round once.
        rows.append(row)
        result=f.reviews(rows,HEAD,MERGED)
        self.assertEqual(result["blocked_rounds"],1)
        row["author_association"]="NONE"
        self.assertEqual(f.reviews(rows,HEAD,MERGED)["blocked_rounds"],0)

    def test_historical_comment_body_is_not_reconstructed_after_edit(self):
        rows=copy.deepcopy(FIXTURE["comments"])
        rows[0]["updated_at"]=f.utc(MERGED+timedelta(hours=1))
        self.assertIsNone(f.reviews(rows,HEAD,MERGED)["rounds"])
        self.assertEqual(f.edited_after_merge(rows,MERGED),1)

    def test_ledger_mapping_and_claude_last_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            task=Path(tmp)/"usage.jsonl"; claude=Path(tmp)/"token-telemetry.jsonl"
            task.write_text(json.dumps({"task":"one","harness":"codex","input_tokens":12,"output_tokens":3})+"\n")
            records=[{"session_id":"s","turn_index":1,"input":1,"output":5,"cache_read":2,"cache_write":3},
                     {"session_id":"s","turn_index":1,"input":2,"output":5,"cache_read":2,"cache_write":3}]
            claude.write_text("\n".join(map(json.dumps,records)))
            self.assertEqual(f.ledger_totals({"task":[("531","one",task)],"claude":[("531","s",claude)]},531),
                             {"task":15,"claude":12})
            self.assertEqual(f.ledger_totals({"task":[("531","one",task)],"claude":[]},999),
                             {"task":None,"claude":None})

if __name__ == "__main__":
    unittest.main()
