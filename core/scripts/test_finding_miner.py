#!/usr/bin/env python3
"""Offline miner tests with review comment shapes and anonymized fixtures."""
from datetime import date
import json
import unittest

import finding_miner as miner

START=date(2026,10,20)
END=date(2026,12,18)
HEAD="a"*40


def entry(pr, comment_id, finding, verdict="BLOCK", assoc="MEMBER", created="2026-12-01T12:00:00Z"):
    return {"pr":pr, "comment":{"id":comment_id,"author_association":assoc,"created_at":created,
            "body":f"## marc:sec review\nreviewer: codex/sec-{pr}\nreviewed-sha: {HEAD}\n\n"
                   f"{finding}\n\nverdict: {verdict}"}}


class MinerTests(unittest.TestCase):
    def check(self, rows):
        return miner.mine(rows,"o/r",START,END)

    def test_distinct_pr_count_and_trust(self):
        text="**SEC-1 (high)** checkout policy can weaken sandbox approval"
        rows=[entry(1,1,text),entry(1,2,text),entry(2,3,text),
              entry(3,4,text,assoc="NONE"),entry(4,5,text,verdict="ADVISE"),
              entry(5,6,text,created="2026-10-19T12:00:00Z")]
        result=self.check(rows)
        group=result["classes"][0]
        self.assertEqual(group["class"],"permission boundary weakening")
        self.assertEqual(group["count"],2)
        self.assertEqual(group["prs"],[1,2])
        self.assertIn("#issuecomment-3",miner.markdown(result))

    def test_old_marker_jargon_and_resolved_lines(self):
        result=self.check([entry(1,1,"- SEC-1 (high): resolved. checkout can disable sandbox"),
                           entry(2,2,"### SEC-1 (high) checkout can disable sandbox"),
                           entry(3,3,"```\nSEC-1 checkout can disable sandbox\n```")])
        self.assertEqual(result["classes"],[])
        self.assertEqual(result["parsed_findings"],1)

    def test_legacy_marker_malformed_header_and_date_boundary(self):
        a=entry(1,1,"SEC-1 (high) checkout can disable sandbox",created="2026-10-20T00:00:00Z")
        a["comment"]["body"]=a["comment"]["body"].replace("## marc:sec review","## @sec review")
        b=entry(2,2,"SEC-1 (high) checkout can disable sandbox",created="2026-12-18T23:59:59Z")
        c=entry(3,3,"SEC-1 (high) checkout can disable sandbox",created="2026-12-19T00:00:00Z")
        d=entry(4,4,"SEC-1 (high) checkout can disable sandbox")
        d["comment"]["body"]=d["comment"]["body"].replace("## marc:sec review","## marc-sec review")
        e=entry(5,5,"SEC-1 (high) checkout can disable sandbox")
        e["comment"]["body"]=e["comment"]["body"].replace(HEAD,HEAD[:7])
        result=self.check([a,b,c,d,e])
        self.assertEqual(result["classes"][0]["prs"],[1,2])
        self.assertEqual(result["block_reviews"],2)

    def test_path_validation_class_avoids_positive_escape(self):
        rows=[entry(1,1,"SEC-1 (medium) path validation rejects only literal paths"),
              entry(2,2,"SEC-1 (medium) lock runs before sched_path validation, creates escape file"),
              entry(3,3,"SEC-1 (medium) record_block does escape repo path")]
        self.assertEqual(self.check(rows)["classes"][0]["prs"],[1,2])

    def test_lexical_fallback(self):
        rows=[entry(1,1,"SEC-1 (high) mutable metadata mislabels reviewed candidate execution outcome"),
              entry(2,2,"SEC-1 (high) mutable metadata mislabels reviewed candidate execution results")]
        self.assertEqual(self.check(rows)["classes"][0]["count"],2)

    def test_paginated_read_and_incomplete_search(self):
        def run(args):
            self.assertEqual(args[0],"--paginate")
            if args[1].startswith("search/"):
                return json.dumps({"total_count":2,"incomplete_results":False,"items":[{"number":1}]})+"\n"+json.dumps(
                    {"total_count":2,"incomplete_results":False,"items":[{"number":2}]})
            return json.dumps([entry(1,1,"SEC-1 (high) CI tier red")["comment"]])+"\n"+json.dumps(
                [entry(2,2,"SEC-1 (high) CI tier red")["comment"]])
        rows,count=miner.collect(run,"o/r",START)
        self.assertEqual((len(rows),count),(4,2))
        with self.assertRaisesRegex(ValueError,"Incomplete"):
            miner.collect(lambda args: json.dumps({"total_count":1,"incomplete_results":False,"items":[]}),"o/r",START)


if __name__ == "__main__":
    unittest.main()
