#!/usr/bin/env python3
"""Offline queue fixtures for trust, identity, chronology and readiness."""
from datetime import datetime, timezone
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import board_decisions as d

NOW=datetime(2026,12,18,12,tzinfo=timezone.utc)
HEAD="a"*40


def comment(body, login="operator", association="MEMBER", when="2026-12-17T12:00:00Z"):
    return {"author_association":association,"user":{"login":login},"body":body,
            "created_at":when,"updated_at":when,"html_url":"https://example.test/comment"}


REQUEST="## marc:decision-needed\nid: first\nquestion: Ship?\noptions: yes/no\nrecommendation: yes\nparked: PR"
ANSWER="## marc:decision\nid: first\nanswer: yes"


class DecisionTests(unittest.TestCase):
    def test_only_configured_owner_can_answer(self):
        rows=[comment(REQUEST),comment(ANSWER,login="team-bot"),
              comment(ANSWER,login="owner",association="NONE")]
        self.assertEqual(len(d.pending(rows,"owner",1)),1)
        rows.append(comment(ANSWER,login="OWNER",when="2026-12-17T13:00:00Z"))
        self.assertEqual(d.pending(rows,"owner",1,{3}),[])
        self.assertEqual(len(d.pending(rows,None,1)),1)

    def test_order_and_exact_markers(self):
        rows=[comment(ANSWER,login="owner"),comment(REQUEST,when="2026-12-17T13:00:00Z"),
              comment(" "+ANSWER,login="owner",when="2026-12-17T14:00:00Z"),
              comment(ANSWER+"\nextra: ignored",login="owner",when="2026-12-17T15:00:00Z")]
        self.assertEqual(len(d.pending(rows,"owner",1)),1)
        rows.append(comment(REQUEST,association="NONE"))
        self.assertEqual(d.pending([rows[-1]],"owner",1),[])

    def test_owner_answer_edit_is_rejected_and_request_revision_reopens(self):
        request=comment(REQUEST)
        answer=comment(ANSWER,login="owner",when="2026-12-17T13:00:00Z")
        self.assertEqual(d.pending([request,answer],"owner",1,{1}),[])
        answer["updated_at"]="2026-12-17T14:00:00Z"
        self.assertEqual(len(d.pending([request,answer],"owner",1,{1})),1)
        answer["updated_at"]=answer["created_at"]
        request["updated_at"]="2026-12-17T15:00:00Z"
        self.assertEqual(d.pending([request,answer],"owner",1,{1})[0]["since"],request["updated_at"])
        later=comment(ANSWER,login="owner",when="2026-12-17T16:00:00Z")
        self.assertEqual(d.pending([request,answer,later],"owner",1,{1,2}),[])
        del later["updated_at"]
        self.assertEqual(len(d.pending([request,answer,later],"owner",1,{1,2})),1)

    def test_same_second_request_and_answer_never_resolve(self):
        request=comment(REQUEST)
        answer=comment(ANSWER,login="owner")
        self.assertEqual(len(d.pending([request,answer],"owner",1,{1})),1)

    def test_graphql_edit_provenance_needed_for_owner_answer(self):
        answer=comment(ANSWER,login="owner",when="2026-12-17T13:00:00Z")
        answer["node_id"]="IC_fixture"
        node={"body":ANSWER,"createdAt":answer["created_at"],"updatedAt":answer["updated_at"],
              "lastEditedAt":None,"includesCreatedEdit":False,"editor":None,
              "author":{"login":"owner"},"authorAssociation":"MEMBER"}
        def run(argv):
            self.assertIn("graphql",argv)
            return json.dumps({"data":{"node":node}})
        verified=d.verify_answers(run,[comment(REQUEST),answer],"owner")
        self.assertEqual(verified,{1})
        self.assertEqual(d.pending([comment(REQUEST),answer],"owner",1,verified),[])
        node["lastEditedAt"]=answer["created_at"]
        node["editor"]={"login":"team-bot"}
        self.assertEqual(d.verify_answers(run,[comment(REQUEST),answer],"owner"),set())
        self.assertEqual(len(d.pending([comment(REQUEST),answer],"owner",1)),1)

    def test_org_owner_policy_reads_default_branch_only(self):
        def run(argv):
            endpoint=argv[-1]
            if endpoint=="repos/o/r":
                return json.dumps({"owner":{"type":"Organization","login":"o"},"default_branch":"main"})
            if endpoint=="repos/o/r/git/ref/heads/main":
                return json.dumps({"object":{"sha":HEAD}})
            raise AssertionError(argv)
        base=SimpleNamespace(read=lambda name:b'[decision_queue]\nowner_login="owner"\n')
        with patch.object(d,"Snapshot",return_value=base) as snapshot:
            self.assertEqual(d.owner_login(run,"o/r"),"owner")
            snapshot.assert_called_once_with(run,"o/r",HEAD)
        base=SimpleNamespace(read=lambda name:None)
        with patch.object(d,"Snapshot",return_value=base):
            self.assertIsNone(d.owner_login(run,"o/r"))

    def test_queue_realistic_project_and_issue_shape(self):
        config=SimpleNamespace(gh_repo="o/r",gh_org="o",project_number=2)
        def run(argv):
            if argv[-1]=="repos/o/r":
                return json.dumps({"owner":{"type":"User","login":"owner"},"default_branch":"main"})
            if "issues?state=open" in argv[-1]:
                return json.dumps([{"number":1,"comments":1},{"number":2,"comments":0},
                                   {"number":3,"comments":0,"pull_request":{}}])
            if "issues/1/comments" in argv[-1]:
                return json.dumps([comment(REQUEST)])
            if argv[:3]==["gh","project","item-list"]:
                return json.dumps({"totalCount":2,"items":[{"status":"Blocked","content":{"number":1,"repository":"o/r"}},
                                  {"status":"Blocked","content":{"number":2,"repository":"o/r","title":"blocked"}}]})
            raise AssertionError(argv)
        with patch.object(d,"ready_pr",return_value={"number":3,"head":HEAD,"since":"2026-12-17T14:00:00Z",
                                                    "url":"https://example.test/pr"}) as ready:
            result=d.collect(run,config,NOW)
            ready.assert_called_once_with(run,"o/r",3)
        self.assertEqual(result["pending"][0]["age_hours"],24)
        self.assertEqual(result["ready_prs"][0]["age_hours"],22)
        self.assertEqual([r["number"] for r in result["blocked_unknown"]],[2])

    def test_ready_rechecks_head_and_gates(self):
        candidate={"headRefOid":HEAD,"createdAt":"2026-12-17T12:00:00Z","state":"OPEN",
                   "isDraft":False,"mergeStateStatus":"CLEAN","statusCheckRollup":[
                       {"status":"COMPLETED","conclusion":"SUCCESS","completedAt":"2026-12-17T14:00:00Z"}]}
        res={"ok":True,"head":HEAD,"merge_state_status":"CLEAN","verdicts":{
            "sec":{"verdict":"PASS","created_at":"2026-12-17T13:00:00Z"},
            "rev":{"verdict":"PASS","created_at":"2026-12-17T13:30:00Z"}}}
        with patch.object(d.merge_gate,"fetch",return_value=({"comments":[]},[])), \
             patch.object(d.merge_gate,"adjudicate",return_value=res), \
             patch.object(d.merge_gate.workflow_lint,"check",return_value={"blocking":False,"state":"SKIPPED"}), \
             patch.object(d.merge_gate.execution_evidence,"check",return_value={"blocking":False,"state":"PRESENT"}):
            self.assertIsNotNone(d.ready_pr(lambda argv:json.dumps(candidate),"o/r",1))
            changed={**candidate,"headRefOid":"b"*40}
            replies=iter([json.dumps(candidate),json.dumps(changed)])
            self.assertIsNone(d.ready_pr(lambda argv:next(replies),"o/r",1))


if __name__=="__main__":
    unittest.main()
