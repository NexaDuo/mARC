#!/usr/bin/env python3
"""Self-test for `merge_gate.py` (origin: #378). Stdlib only; run directly:
    python3 test_merge_gate.py

Fixtures are `gh` payload SHAPES, verified on 2026-10-24:
  * `gh pr view 374 --json comments,headRefOid,reviewDecision,mergeStateStatus,state`
    (NexaDuo/mARC#374: a NONE bot comment, then @sec/@rev at an older SHA,
    then @sec PASS / @rev ADVISE at the final head). The envelope is recorded;
    the review bodies are NOT: they were rewritten to the strict grammar with
    invented reviewer ids (the real ones predate it).
  * GraphQL `pullRequest.reviewThreads` for NexaDuo/mARC#353 (`id`,
    `isResolved`, `isOutdated`, `path`, first comment `author`,
    `authorAssociation`, `commit.oid`, `url`).
"""
from __future__ import annotations

import base64
import copy
import hashlib
import io
import json
import os
import sys
import unittest
from contextlib import redirect_stdout
from types import SimpleNamespace
from unittest.mock import patch

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import merge_gate as mg  # noqa: E402

HEAD = "2588cec2c505b2d49162b59333741afdf3ed2634"
OLD = "c10e9ea13cfb179c93da596ce0472826d7745afd"

PR_374 = json.loads(r'''{
  "headRefOid": "2588cec2c505b2d49162b59333741afdf3ed2634",
  "reviewDecision": "",
  "mergeStateStatus": "UNKNOWN",
  "state": "MERGED",
  "comments": [
    {"author": {"login": "qodo-code-review"}, "authorAssociation": "NONE",
     "createdAt": "2026-10-19T04:01:24Z", "id": "IC_kwDOTM3EE88AAAABdRY_Zg",
     "url": "https://github.com/NexaDuo/mARC/pull/374#issuecomment-6259359590",
     "body": "<!-- qodo:billing-blocked -->\n\n**Qodo reviews are paused because your trial has ended.**"},
    {"author": {"login": "alexandre-machado"}, "authorAssociation": "MEMBER",
     "createdAt": "2026-10-19T04:09:16Z", "id": "IC_kwDOTM3EE88AAAABdReIFQ",
     "url": "https://github.com/NexaDuo/mARC/pull/374#issuecomment-6259443733",
     "body": "## @sec review\nreviewer: x/sec-1\nreviewed-sha: c10e9ea13cfb179c93da596ce0472826d7745afd\n\nScope: reshaped to the strict grammar (#378).\n\nverdict: PASS"},
    {"author": {"login": "alexandre-machado"}, "authorAssociation": "MEMBER",
     "createdAt": "2026-10-19T04:12:11Z", "id": "IC_kwDOTM3EE88AAAABdRgFgg",
     "url": "https://github.com/NexaDuo/mARC/pull/374#issuecomment-6259475842",
     "body": "## @rev review\nreviewer: x/rev-1\nreviewed-sha: c10e9ea13cfb179c93da596ce0472826d7745afd\n\nScope: reshaped to the strict grammar (#378).\n\nverdict: PASS"},
    {"author": {"login": "alexandre-machado"}, "authorAssociation": "MEMBER",
     "createdAt": "2026-10-19T12:37:50Z", "id": "IC_kwDOTM3EE88AAAABdZC1mQ",
     "url": "https://github.com/NexaDuo/mARC/pull/374#issuecomment-6267385241",
     "body": "## @sec review\nreviewer: x/sec-1\nreviewed-sha: 2588cec2c505b2d49162b59333741afdf3ed2634\n\nScope: reshaped to the strict grammar (#378).\n\nverdict: PASS"},
    {"author": {"login": "alexandre-machado"}, "authorAssociation": "MEMBER",
     "createdAt": "2026-10-19T12:37:50Z", "id": "IC_kwDOTM3EE88AAAABdZC1mw",
     "url": "https://github.com/NexaDuo/mARC/pull/374#issuecomment-6267385243",
     "body": "## @rev review\nreviewer: x/rev-1\nreviewed-sha: 2588cec2c505b2d49162b59333741afdf3ed2634\n\nScope: reshaped to the strict grammar (#378).\n\nverdict: ADVISE"}
  ]
}''')

THREADS_353 = json.loads(r'''{"data": {"repository": {"pullRequest": {"reviewThreads": {"nodes": [
  {"id": "PRRT_kwDOTM3EE86sWL9A", "isResolved": true, "isOutdated": false,
   "path": "core/scripts/dispatch_agent.py",
   "comments": {"nodes": [{"author": {"login": "alexandre-machado"}, "authorAssociation": "MEMBER",
     "commit": {"oid": "551216f3ace82aa0efd1279e2cd17398baedc6cb"},
     "url": "https://github.com/NexaDuo/mARC/pull/353#discussion_r4271640638",
     "body": "**Job store is never garbage-collected**"}]}}
]}}}}}''')["data"]["repository"]["pullRequest"]["reviewThreads"]["nodes"]


SEC_382_BODY = """## @sec review
reviewer: unassigned
reviewed-sha: 5ed67134b7542258e4203633c78435f4c8ed7594

Three-dot diff on a fresh base (origin/main 8e68d8c). The claim logic is faithful to the old prose. The merge gate has one fail-open path.

**SEC-1 (high)** `core/scripts/merge_gate.py:46,79-81`. The parser takes the last "verdict" word followed by PASS/ADVISE/BLOCK anywhere in the body. A real BLOCK flips to a pass when later text says "the prior verdict PASS no longer holds", quotes a PASS line, or holds one inside an HTML comment. I reproduced all three: `ok: True`. Fix: match only a line-anchored `verdict:` field outside code fences and HTML comments, and treat more than one distinct value as a fail-closed ambiguity.

**SEC-2 (medium)** `merge_gate.py:47,84-85`. The old rule said reviewed-sha MUST equal HEAD. A 7-char prefix is 28 bits, which a PR author can grind (lucky_commit style) to reuse a short-SHA PASS on new code. `test_merge_gate.py:98` locks short SHAs in. Fix: require a full-length match.

<details><summary>Verified and limitations</summary>

Verified: the trust set, both association spellings and fail-closed on a missing value. gh errors exit 2.
</details>

verdict: BLOCK
"""

REV_382_BODY = """## @rev review
reviewer: unassigned
reviewed-sha: 5ed67134b7542258e4203633c78435f4c8ed7594

verdict: BLOCK

**REV-1 (high, verified)** `core/scripts/board.py:79`: `claim-status` exits 0 for `claimed-by-other` and for `withdraw` (lost tie-break).

<details><summary>Checks</summary>

- PR #379: `merge_gate.py` returns BLOCKED (rc=1) at 0426dad, with both 857a370 verdicts ignored as not-HEAD. Correct.
</details>
"""


def thread(resolved=False, outdated=False, oid=HEAD):
    t = copy.deepcopy(THREADS_353[0])
    t.update({"isResolved": resolved, "isOutdated": outdated})
    t["comments"]["nodes"][0]["commit"]["oid"] = oid
    return t


def pr(**kw):
    p = copy.deepcopy(PR_374)
    p.update(kw)
    return p


def B(kind="sec", sha=HEAD, reviewer="x/sec-1", result="verdict: PASS", extra=""):
    """A strict-grammar review body (#378)."""
    return f"## @{kind} review\nreviewer: {reviewer}\nreviewed-sha: {sha}\n{extra}\n{result}\n"


REV_OK = B("rev", reviewer="x/rev-1", result="verdict: ADVISE")


def mk(*sec_bodies, rev=REV_OK):
    """A PR whose @rev is a counted ADVISE and whose @sec comments are `sec_bodies` in order."""
    comments = [{"author": {"login": "m"}, "authorAssociation": "MEMBER", "url": f"u-{i}",
                 "createdAt": f"2026-11-14T00:00:{i:02d}Z", "body": b}
                for i, b in enumerate([rev, *sec_bodies])]
    return {"headRefOid": HEAD, "reviewDecision": "", "mergeStateStatus": "CLEAN", "state": "OPEN",
            "comments": comments}


def run(*sec_bodies, expect=None, rev=REV_OK):
    return mg.adjudicate(mk(*sec_bodies, rev=rev), [], expect or {})


class Gate(unittest.TestCase):
    def test_recorded_pr_passes(self):
        res = mg.adjudicate(PR_374, THREADS_353)
        self.assertTrue(res["ok"], res["blockers"])
        self.assertEqual(res["verdicts"]["sec"]["verdict"], "PASS")
        self.assertEqual(res["verdicts"]["rev"]["verdict"], "ADVISE")
        self.assertEqual(len(res["ignored_markers"]), 2)  # the c10e9ea round

    def test_new_commit_invalidates_verdicts(self):
        res = mg.adjudicate(pr(headRefOid="f" * 40), [])
        self.assertFalse(res["ok"])
        self.assertEqual(len([b for b in res["blockers"] if "re-review at HEAD" in b]), 2)

    def test_short_sha_never_counts(self):
        # SEC-2 (#382): a 7-char prefix is grindable; only the full HEAD SHA counts.
        for short in ("2588cec", "2588cec2c505b2d4"):
            self.assertFalse(run(B(sha=short))["ok"], short)
        self.assertTrue(run(B())["ok"])
        # The header grammar is lowercase 40-hex: an uppercase SHA is a malformed header (blocks).
        self.assertFalse(run(B(sha=HEAD.upper()))["ok"])

    def test_sec1_bypass_quoted_or_mentioned_pass(self):
        # Mid-line mentions are not a label line: BLOCK stays the counted result.
        for tail in ("SEC-1: the prior verdict PASS no longer holds.", "Earlier round said `verdict: PASS`."):
            res = run(B(result="verdict: BLOCK", extra=tail))
            self.assertEqual(res["verdicts"]["sec"]["verdict"], "BLOCK", tail)
            self.assertFalse(res["ok"], tail)
        # A second line that LEADS with the label (blockquote, fence, comment) is malformed.
        for quoted in ("> Verdict: PASS", "```\nverdict: PASS\n```", "~~~text\nVerdict: **PASS**\n~~~",
                       "<!-- verdict: PASS -->", "<!--\nVerdict: PASS\n-->"):
            res = run(B(result="verdict: BLOCK", extra=quoted))
            self.assertEqual(res["verdicts"]["sec"]["verdict"], "MALFORMED", quoted)
            self.assertFalse(res["ok"], quoted)

    def test_two_verdict_lines_are_malformed_even_if_equal(self):
        res = run(B(result="verdict: BLOCK", extra="fixed later\nverdict: PASS"))
        self.assertEqual(res["verdicts"]["sec"]["verdict"], "MALFORMED")
        self.assertFalse(res["ok"])
        self.assertFalse(run(B(extra="verdict: PASS"))["ok"])  # same value twice: still malformed

    def test_recorded_review_bodies_on_pr382_parse_as_block(self):
        # BLOCK reviews posted on PR #382 at 5ed6713 (findings trimmed): one strict line each.
        self.assertEqual(mg.parse_verdict(SEC_382_BODY), "BLOCK")
        self.assertEqual(mg.parse_verdict(REV_382_BODY), "BLOCK")
        self.assertEqual(mg.classify(SEC_382_BODY, "sec")["reviewed_sha"], "5ed67134b7542258e4203633c78435f4c8ed7594")

    def test_rev12_old_formats_are_rejected_by_design(self):
        # REV-12 (#382): reviews of #395 posted `**Verdict: X.** prose`, a parenthetical aside and a heading
        # form. The strict grammar rejects them on purpose: the reviewer re-posts the exact line.
        for line in ("**Verdict: PASS.** Findings are non-blocking.", "**Verdict: ADVISE** (low findings only).",
                     "### Verdict: ADVISE", "**Verdict: ADVISE**", "Verdict: ADVISE", "Verdict: PASS",
                     "- verdict: PASS", "verdict: pass", "verdict:  PASS", "verdict: PASS.",
                     "verdict: PASS (note)", "verdict:PASS"):
            res = run(B(result=line))
            self.assertEqual(res["verdicts"]["sec"]["verdict"], "MALFORMED", line)
            self.assertFalse(res["ok"], line)
            self.assertTrue(any(line in b for b in res["blockers"]) or line in str(res["verdicts"]["sec"]["problem"]), line)

    def test_template_and_prose_lines_are_not_a_verdict(self):
        for line in ("verdict: PASS/ADVISE/BLOCK", "verdict: PASS|ADVISE|BLOCK", "verdict: PASS or BLOCK",
                     "Verdict: PASS would need SEC-1 fixed"):
            self.assertEqual(mg.parse_verdict(line), "MALFORMED", line)
        self.assertEqual(mg.parse_verdict("no label here"), "MALFORMED")

    def test_sec9_unbound_or_unreadable_trusted_marker_after_pass_blocks(self):
        # SEC-9 + REV-13 (#382): after a counted PASS, a later trusted marker that is not a clean
        # skip never passes silently, whatever shape its result or header has.
        cases = {
            "other reviewer bold block": B(reviewer="other/sec-9", result="**Verdict: BLOCK** - reason"),
            "other reviewer comma": B(reviewer="other/sec-9", result="**Verdict: BLOCK**, reason"),
            "unassigned block": B(reviewer="unassigned", result="verdict: BLOCK"),
            "other reviewer no result": B(reviewer="other/sec-9", result="findings only"),
            "short sha plus reason": f"## @sec review\nreviewer: x/sec-1\nreviewed-sha: {HEAD[:7]} reason\nverdict: BLOCK\n",
            "short sha": B(sha=HEAD[:7], result="verdict: BLOCK"),
            "no sha line": "## @sec review\nreviewer: x/sec-1\nverdict: BLOCK\n",
            "no result line": B(result="findings"),
            "bold sha label": f"## @sec review\nreviewer: x/sec-1\n**reviewed-sha:** {HEAD}\nverdict: BLOCK\n",
            "crlf no sha": "## @sec review\r\nreviewer: x/sec-1\r\nverdict: BLOCK\r\n",
            "same reviewer bold block": B(result="**Verdict: BLOCK** - reason"),
            "line 1 suffix": f"## @sec review (round 2)\nreviewer: x/sec-1\nreviewed-sha: {HEAD}\nverdict: BLOCK\n",
            "leading blank line": "\n" + B(result="verdict: BLOCK"),
            "marker case": B(result="verdict: BLOCK").replace("## @sec review", "## @SEC Review"),
            "other sha uppercase": B(sha=OLD.upper(), result="verdict: BLOCK"),
        }
        for label, late in cases.items():
            for expect in ({"sec": "x/sec-1"}, {}):
                res = run(B(), late, expect=expect)
                self.assertFalse(res["ok"], f"{label} {expect}")
                self.assertTrue(any("fail closed" in b or "counted result" in b for b in res["blockers"]), label)

    def test_closed_skip_list(self):
        # (a) valid header at another FULL sha: an older round, skipped even if it is a BLOCK.
        self.assertTrue(run(B(), B(sha=OLD, result="verdict: BLOCK"))["ok"])
        # (b) at HEAD, other reviewer, strict PASS/ADVISE: skipped; but a BLOCK from it is not.
        self.assertTrue(run(B(), B(reviewer="other/sec-9", result="verdict: ADVISE"), expect={"sec": "x/sec-1"})["ok"])
        self.assertFalse(run(B(), B(reviewer="other/sec-9", result="verdict: BLOCK"), expect={"sec": "x/sec-1"})["ok"])
        # Without --expect-reviewer a later HEAD marker is counted whatever the reviewer says.
        res = run(B(), B(reviewer="other/sec-9", result="verdict: BLOCK"))
        self.assertEqual(res["verdicts"]["sec"]["verdict"], "BLOCK")

    def test_later_counted_marker_supersedes_suspects(self):
        # REV-16 (supersede half, #382): an unbound BLOCK is cleared by a later bound verdict.
        unbound = "## @sec review\nreviewer: x/sec-1\nverdict: BLOCK\n"
        self.assertFalse(run(B(), unbound)["ok"])
        self.assertTrue(run(B(), unbound, B(result="verdict: ADVISE"))["ok"])
        self.assertTrue(run(unbound, B())["ok"])  # a suspect before the counted marker is superseded too
        # A counted marker never hides a LATER suspect.
        self.assertFalse(run(unbound, B(), unbound)["ok"])

    def test_crlf_bodies_normalise(self):
        # REV-14 / SEC-18 (#382): CRLF endings (web UI) read like LF; a trailing CR cannot split fail-open.
        clean = B().replace("\n", "\r\n")
        res = run(clean)
        self.assertEqual(res["verdicts"]["sec"]["verdict"], "PASS")
        self.assertTrue(res["ok"])
        self.assertTrue(run(B().replace("\n", "\r"))["ok"])  # lone CR too
        two = B(result="verdict: BLOCK", extra="x").replace("\n", "\r\n").rstrip("\r\n") + "\r\nverdict: PASS"
        self.assertEqual(mg.parse_verdict(two), "MALFORMED")
        self.assertFalse(run(two)["ok"])

    def test_inline_comment_opener_is_just_text(self):
        # REV-15 (#382): nothing is stripped, so a quoted opener cannot poison a clean review.
        res = run(B(extra="The parser used to choke on `<!--` in prose."))
        self.assertEqual(res["verdicts"]["sec"]["verdict"], "PASS")
        self.assertTrue(res["ok"])

    def test_sec7_residual_hiding_shapes_are_malformed(self):
        # SEC-7 residuals (#382): degenerate comment openers, inline-code fence lookalikes and an
        # indented fence hid a displayed BLOCK from the stripper. With no stripping, every line
        # that leads with the label counts, so the second line makes the body malformed.
        for hidden in ("<!--->\nverdict: BLOCK\n-->", "<!---->\nverdict: BLOCK", "<!-- x\nverdict: BLOCK",
                       "```inline``` text\nverdict: BLOCK\n```", "    ```\nverdict: BLOCK\n    ```",
                       "```\nverdict: BLOCK\n```"):
            res = run(B(extra=hidden))
            self.assertEqual(res["verdicts"]["sec"]["verdict"], "MALFORMED", hidden)
            self.assertFalse(res["ok"], hidden)

    def test_sec16_non_ascii_lookalikes_never_pass(self):
        # SEC-16 (#382): Kelvin sign / long s / dotless i spelled values matched under Unicode case-folding.
        for value in ("BLOCK", "ADVIſE", "PİSS", "PAſſ", "ВLOCK"):
            for shape in (f"verdict: {value}", f"verdict: {value}"):
                res = run(B(result=shape))
                self.assertFalse(res["ok"], shape)
                self.assertEqual(res["verdicts"]["sec"]["verdict"], "MALFORMED", shape)
        # Fullwidth colon, no-break space and zero-width space fail closed too.
        for shape in ("verdict： PASS", "verdict:​PASS", "verdict: PASS"):
            self.assertFalse(run(B(result=shape))["ok"], shape)
        # A lookalike label line next to a strict PASS: the lookalike leads with the label -> malformed.
        self.assertFalse(run(B(extra=" verdict: BLOCK"))["ok"])

    def test_sec17_aside_pass_plus_hidden_block_is_malformed(self):
        # SEC-17 (#382): a loosely shaped PASS plus a bold BLOCK once counted as PASS.
        body = B(result="- verdict: PASS (delta only)", extra="**Verdict: BLOCK** - SEC-9 still open")
        res = run(body)
        self.assertEqual(res["verdicts"]["sec"]["verdict"], "MALFORMED")
        self.assertFalse(res["ok"])

    def test_sec19_reviewer_line_is_required(self):
        # SEC-19 (#382): under --expect-reviewer a PASS without a (readable) reviewer line never counts,
        # and the marker must be the whole first line.
        want = {"sec": "x/sec-1"}
        for body in (f"## @sec review\nreviewed-sha: {HEAD}\nverdict: PASS\n",
                     f"## @sec review\n**reviewer:** x/sec-1\nreviewed-sha: {HEAD}\nverdict: PASS\n",
                     f"## @sec reviewer notes\nreviewer: x/sec-1\nreviewed-sha: {HEAD}\nverdict: PASS\n"):
            res = run(body, expect=want)
            self.assertFalse(res["ok"], body)
            self.assertNotIn("sec", res["verdicts"], body)
        # A missing reviewer line cannot supersede an earlier counted BLOCK either.
        self.assertFalse(run(B(result="verdict: BLOCK"), f"## @sec review\nreviewed-sha: {HEAD}\nverdict: PASS\n",
                             expect=want)["ok"])
        # Reviewer values must be equal, not prefixes.
        self.assertFalse(run(B(reviewer="x/sec-10"), expect=want)["ok"])
        self.assertTrue(run(B(), expect=want)["ok"])

    def test_untrusted_marker_never_suspect_or_counted(self):
        p = mk(B())
        p["comments"].append({"author": {"login": "z"}, "authorAssociation": "NONE", "url": "u-x",
                              "createdAt": "2026-11-14T01:00:00Z", "body": B(result="verdict: BLOCK")})
        self.assertTrue(mg.adjudicate(p, [])["ok"])

    def test_blocker_prints_offending_line(self):
        res = run(B(result="**Verdict: PASS.** fine"))
        self.assertTrue(any("**Verdict: PASS.** fine" in b and "re-posts" in b for b in res["blockers"]), res["blockers"])
        res = run(B(), "## @sec review\nreviewer: oops\nverdict: BLOCK\n")
        self.assertTrue(any("line 3 is not exactly" in b for b in res["blockers"]), res["blockers"])

    def test_block_verdict_blocks(self):
        res = run(B(), rev=B("rev", reviewer="x/rev-1", result="verdict: BLOCK"))
        self.assertFalse(res["ok"])
        self.assertTrue(any("BLOCK" in b for b in res["blockers"]))

    def test_missing_verdict_blocks(self):
        self.assertFalse(run(B(result="still reading"))["ok"])

    def test_untrusted_or_missing_association_fails_closed(self):
        for assoc in ("NONE", "CONTRIBUTOR", "FIRST_TIME_CONTRIBUTOR", "", None):
            p = pr()
            for c in p["comments"][3:]:
                c["authorAssociation"] = assoc
            if assoc is None:
                for c in p["comments"][3:]:
                    del c["authorAssociation"]
            self.assertFalse(mg.adjudicate(p, [])["ok"], assoc)

    def test_expected_reviewer_mismatch_not_counted(self):
        p = pr()
        p["comments"][3]["body"] = B(reviewer="claude-code/sec-pr374-9")
        res = mg.adjudicate(p, [], {"sec": "claude-code/sec-pr374-1"})
        self.assertNotIn("sec", res["verdicts"])
        self.assertFalse(res["ok"])
        self.assertTrue(mg.adjudicate(p, [], {"sec": "claude-code/sec-pr374-9"})["ok"])

    def test_unresolved_thread_blocks_outdated_does_not(self):
        res = mg.adjudicate(PR_374, [thread()])
        self.assertFalse(res["ok"])
        self.assertTrue(res["unresolved_threads"][0]["at_head"])
        res = mg.adjudicate(PR_374, [thread(outdated=True, oid=OLD)])
        self.assertTrue(res["ok"])
        self.assertEqual(len(res["outdated_unresolved_threads"]), 1)

    def test_review_required_blocks_empty_does_not(self):
        res = mg.adjudicate(pr(reviewDecision="REVIEW_REQUIRED"), [])
        self.assertFalse(res["ok"])
        self.assertTrue(any("REVIEW_REQUIRED" in b for b in res["blockers"]))
        self.assertTrue(mg.adjudicate(pr(reviewDecision=None), [])["ok"])

    def test_fetch_uses_recorded_shapes(self):
        calls = []

        def run(cmd):
            calls.append(cmd)
            if cmd[:3] == ["gh", "pr", "view"]:
                return json.dumps(dict(PR_374, url="https://github.example/NexaDuo/mARC/pull/374"))
            if cmd[:3] == ["gh", "api", "graphql"]:
                return json.dumps({"data": {"repository": {"pullRequest": {
                    "reviewThreads": {"nodes": THREADS_353}}}}})
            raise AssertionError(cmd)

        p, t = mg.fetch(run, 374, None)
        self.assertEqual(p["headRefOid"], HEAD)
        self.assertEqual(len(t), 1)
        self.assertIn("comments,headRefOid,reviewDecision,mergeStateStatus,state,url", calls[0])
        self.assertEqual(p["repository"], "NexaDuo/mARC")
        self.assertEqual(calls[1][:3], ["gh", "api", "graphql"])
        self.assertEqual(calls[1][calls[1].index("owner=NexaDuo") - 1], "-f")
        self.assertEqual(calls[1][calls[1].index("repo=mARC") - 1], "-f")
        self.assertEqual(calls[1][-2:], ["--hostname", "github.example"])
        self.assertEqual(len(calls), 2)  # checkout repo is never queried separately

    def test_fetch_refuses_mismatched_pr_metadata(self):
        for url in (None, "https://github.com/NexaDuo/mARC/pull/375"):
            with self.subTest(url=url), self.assertRaises(RuntimeError):
                mg.fetch(lambda _: json.dumps(dict(PR_374, url=url)), 374, None)

    def test_eight_archived_pr_382_review_markers(self):
        # Exact machine-readable lines from the eight bound reviews on #382.
        # Narrative prose is excluded. The comment IDs identify the originals.
        rounds = [
            ("5d9ef5226917cca85bc43e929e563590fdb16003", (6878884781, "ADVISE"), (6878852791, "ADVISE")),
            ("f5be892438960d678c2a2d69da75a072476ace81", (6879050851, "ADVISE"), (6879031191, "ADVISE")),
            ("d90ce0aa2245a28410fc709dc575db8e1ca45b1c", (6879462353, "ADVISE"), (6879467123, "BLOCK")),
            ("c37fc9dc97a3010a26f33e0324c2087196a9992e", (6879637827, "ADVISE"), (6879661161, "ADVISE")),
        ]
        for number, (sha, sec, rev) in enumerate(rounds, start=1):
            for role, (comment, verdict) in zip(("sec", "rev"), (sec, rev)):
                reviewer = f"claude-code/{role}-pr382-{number}"
                body = f"## @{role} review\nreviewer: {reviewer}\nreviewed-sha: {sha}\nverdict: {verdict}\n"
                with self.subTest(comment=comment):
                    self.assertEqual(mg.marker_kind(body), role)
                    info = mg.classify(body, role)
                    self.assertIsNone(info["header_error"])
                    self.assertEqual((info["reviewer"], info["reviewed_sha"], info["verdict"]),
                                     (reviewer, sha, verdict))

    def test_threads_paginate(self):
        # REV-3/SEC-5 (#382): an unresolved thread on page 2 must still block.
        pages = [
            {"pageInfo": {"hasNextPage": True, "endCursor": "Y3Vyc29yOjEwMA=="},
             "nodes": [thread(resolved=True)] * 100},
            {"pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": [thread()]},
        ]
        calls = []

        def run(cmd):
            calls.append(cmd)
            page = pages[1] if any(a.startswith("after=") for a in cmd) else pages[0]
            return json.dumps({"data": {"repository": {"pullRequest": {"reviewThreads": page}}}})

        t = mg.fetch_threads(run, "NexaDuo", "mARC", 382)
        self.assertEqual(len(t), 101)
        self.assertIn("after=Y3Vyc29yOjEwMA==", calls[1])
        self.assertFalse(mg.adjudicate(PR_374, t)["ok"])

    def test_threads_never_ending_fails_closed(self):
        def run(cmd):
            return json.dumps({"data": {"repository": {"pullRequest": {"reviewThreads": {
                "pageInfo": {"hasNextPage": True, "endCursor": "x"}, "nodes": []}}}}})
        with self.assertRaises(RuntimeError):
            mg.fetch_threads(run, "o", "r", 1)

        def run2(cmd):
            return json.dumps({"data": {"repository": {"pullRequest": None}}, "errors": [{"message": "x"}]})
        with self.assertRaises(RuntimeError):
            mg.fetch_threads(run2, "o", "r", 1)

    def test_list_trusted_cli(self):
        path = os.path.join(HERE, "__nonexistent__")
        self.assertFalse(os.path.exists(path))
        import tempfile
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump(PR_374, f)
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = mg.main(["--list-trusted", "--comments-file", f.name])
        os.unlink(f.name)
        self.assertEqual(rc, 0)
        self.assertEqual(len(buf.getvalue().strip().splitlines()), 4)


class Detection(unittest.TestCase):
    """SEC-20/REV-18: a trusted comment that renders like a marker heading is a
    suspect, so a later BLOCK in a near-miss shape cannot be skipped after a PASS."""

    def block_in(self, first):
        return f"{first}\nreviewer: x/sec-2\nreviewed-sha: {HEAD}\n\nverdict: BLOCK\n"

    def assert_blocks_after_pass(self, body):
        res = run(B(), body)
        self.assertFalse(res["ok"], body)
        self.assertTrue(any("cannot be counted" in b for b in res["blockers"]), res["blockers"])

    def test_near_miss_headings_are_suspects(self):
        for first in ["##  @sec review", "##\t@sec review", "## @sec\u00a0review", "\ufeff## @sec review",
                      "<!-- x -->\n## @sec review", "Posting my review.\n## @sec review",
                      "## \\@sec review", "## &#64;sec review", "## &#64;sec&nbsp;review",
                      "@sec review\n---", "<h2>@sec review</h2>", "## `@sec` review",
                      "# @sec review", "### @sec review", "## **@sec review**", "## @SEC Review",
                      "## @sec\u200b review", "## \uff20sec review"]:
            with self.subTest(first=first):
                self.assert_blocks_after_pass(self.block_in(first))

    def test_legacy_and_unicode_near_misses(self):
        for header in ["## @sec: review", "## @sec-review", "## @sec_review",
                       "## @ sec review", "## sec review", "## @s\u2061ec review",
                       "## @s\u2062ec review", "## @s\u2063ec review", "## @s\u2064ec review",
                       "## @s\u034fec review", "## @sеc review", "## @s\u2028ec review",
                       "## @sec\u2028review", "---\n>\n|\n---\n>\n## @sec review",
                       "## marc:s\u2063ec review", "## marc:sec\u2028review",
                       "preamble < 40 lines.\n## @sec review\n> detail",
                       "## <b>@</b>sec review", "## @s<!---->ec review"]:
            with self.subTest(header=header):
                self.assert_blocks_after_pass(self.block_in(header))

    def test_bare_legacy_prose_is_not_a_marker(self):
        for body in ("security review", "## second review", "## sec reviewer note",
                     "reply to sec review", "## rev recommendation"):
            with self.subTest(body=body):
                self.assertIsNone(mg.marker_kind(body))
                self.assertTrue(run(B(), body)["ok"])

    def test_rev_kind_near_miss(self):
        res = run(B(), rev=REV_OK)
        self.assertTrue(res["ok"])
        bad = self.block_in("## `@rev` review").replace("sec-2", "rev-2")
        c = mk(B())
        c["comments"].append({"author": {"login": "m"}, "authorAssociation": "MEMBER", "url": "late",
                              "createdAt": "2026-11-14T01:00:00Z", "body": bad})
        res = mg.adjudicate(c, [], {})
        self.assertFalse(res["ok"])
        self.assertTrue(any("@rev marker cannot be counted" in b for b in res["blockers"]))

    def test_later_counted_marker_supersedes_a_near_miss(self):
        res = run(B(), self.block_in("##  @sec review"), B(reviewer="x/sec-3"))
        self.assertTrue(res["ok"], res["blockers"])

    def test_untrusted_near_miss_is_ignored(self):
        c = mk(B())
        c["comments"].append({"author": {"login": "z"}, "authorAssociation": "NONE", "url": "u",
                              "createdAt": "2026-11-14T01:00:00Z", "body": self.block_in("##  @sec review")})
        self.assertTrue(mg.adjudicate(c, [], {})["ok"])

    def test_plain_mentions_are_not_markers(self):
        for body in ["Reply to the @sec review at 5ed6713: fixed.", "thanks, see the `@rev review` above",
                     "a\nb\nc\nd\ne\n@sec review is running"]:
            with self.subTest(body=body):
                self.assertIsNone(mg.marker_kind(body))
                self.assertTrue(run(B(), body)["ok"])


class MentionFreeGrammar(unittest.TestCase):
    """#419 step 1: `## marc:<kind> review` is counted and detected like the legacy form."""

    def N(self, kind="sec", **kw):
        return B(kind, **kw).replace(f"## @{kind} review", f"## marc:{kind} review", 1)

    def test_new_form_counted(self):
        res = run(self.N())
        self.assertTrue(res["ok"], res["blockers"])
        self.assertEqual(res["verdicts"]["sec"]["verdict"], "PASS")

    def test_new_form_rev_counted_and_legacy_still_counted(self):
        res = run(B(), rev=self.N("rev", reviewer="x/rev-1", result="verdict: ADVISE"))
        self.assertTrue(res["ok"], res["blockers"])
        self.assertEqual(res["verdicts"]["rev"]["verdict"], "ADVISE")
        self.assertTrue(run(B())["ok"])

    def test_malformed_new_form_blocks_after_pass(self):
        for first in ["##  marc:sec review", "## marc:SEC review", "## Marc:sec review",
                      "## marc: sec review", "## `marc:sec` review", "Posting.\n## marc:sec review",
                      "# marc:sec review", "## marc:sec review "[:-1] + "!"]:
            body = f"{first}\nreviewer: x/sec-2\nreviewed-sha: {HEAD}\n\nverdict: BLOCK\n"
            with self.subTest(first=first):
                res = run(B(), body)
                self.assertFalse(res["ok"], first)
                self.assertTrue(any("cannot be counted" in b for b in res["blockers"]))

    def test_malformed_body_in_new_form_blocks(self):
        bad = self.N(result="verdict: pass")
        self.assertFalse(run(bad)["ok"])

    def test_new_form_from_non_collaborator_ignored(self):
        forged = self.N(reviewer="x/sec-9", result="verdict: BLOCK")
        c = mk(B())
        c["comments"].append({"author": {"login": "z"}, "authorAssociation": "NONE", "url": "u",
                              "createdAt": "2026-11-14T01:00:00Z", "body": forged})
        res = mg.adjudicate(c, [], {})
        self.assertTrue(res["ok"], res["blockers"])
        self.assertTrue(any(i["reason"] == "untrusted author association" for i in res["ignored_markers"]))
        c["comments"][-1].pop("authorAssociation")  # missing association fails closed
        self.assertTrue(mg.adjudicate(c, [], {})["ok"])

    def test_mixed_supersession_latest_wins_either_order(self):
        blk_new = self.N(reviewer="x/sec-2", result="verdict: BLOCK")
        blk_old = B(reviewer="x/sec-2", result="verdict: BLOCK")
        self.assertFalse(run(B(), blk_new)["ok"])
        self.assertTrue(run(blk_new, B(reviewer="x/sec-3"))["ok"])
        self.assertFalse(run(self.N(), blk_old)["ok"])
        self.assertTrue(run(blk_old, self.N(reviewer="x/sec-3"))["ok"])

    def test_malformed_new_form_superseded_by_legacy_counted(self):
        bad = f"##  marc:sec review\nreviewer: x/sec-2\nreviewed-sha: {HEAD}\n\nverdict: BLOCK\n"
        self.assertTrue(run(bad, B(reviewer="x/sec-3"))["ok"])

    def test_expect_reviewer_applies_to_new_form(self):
        res = run(self.N(reviewer="x/sec-1"), expect={"sec": "x/sec-other"})
        self.assertFalse(res["ok"])

    def test_list_trusted_sees_both_forms(self):
        cs = [{"body": self.N(), "authorAssociation": "MEMBER"}, {"body": B(), "authorAssociation": "MEMBER"},
              {"body": self.N(), "authorAssociation": "NONE"}]
        self.assertEqual(len(mg.trusted_markers(cs)), 2)

    NEAR_MISS = ["## marc sec review", "## marc-sec review", "## marc/sec review", "## marc_sec review",
                 "## marcsec review", "## marc::sec review", "## marc:@sec review",
                 "## marc: sec-review", "## Marc Sec Review"]

    def test_loose_near_misses_fail_closed_after_pass(self):
        for first in self.NEAR_MISS:
            body = f"{first}\nreviewer: x/sec-2\nreviewed-sha: {HEAD}\n\nverdict: BLOCK\n"
            with self.subTest(first=first):
                res = run(B(), body)
                self.assertFalse(res["ok"], first)
                self.assertTrue(any("cannot be counted" in b for b in res["blockers"]))

    def test_loose_near_miss_rev_kind(self):
        c = mk(B())
        c["comments"].append({"author": {"login": "m"}, "authorAssociation": "MEMBER", "url": "late",
                              "createdAt": "2026-11-14T01:00:00Z",
                              "body": f"## marc-rev review\nreviewer: x/rev-2\nreviewed-sha: {HEAD}\n\nverdict: BLOCK\n"})
        self.assertFalse(mg.adjudicate(c, [], {})["ok"])

    def test_prose_is_not_a_marker(self):
        for body in ["marc security review of the change", "## marc secure review", "marc second review",
                     "## Review of marc sections"]:
            with self.subTest(body=body):
                self.assertIsNone(mg.marker_kind(body))
                self.assertTrue(run(B(), body + "\n\nverdict: BLOCK\n")["ok"])

    def test_missing_marker_text_names_mention_free_first(self):
        res = mg.adjudicate(mk(), [], {})
        self.assertTrue(any("`## marc:sec review` (or `## @sec review`)" in b for b in res["blockers"]), res["blockers"])

    def test_header_error_names_mention_free_first(self):
        for kind in mg.KINDS:
            error = mg.classify("## bad header", kind)["header_error"]
            self.assertTrue(error.startswith(
                f"line 1 is not exactly `## marc:{kind} review` (or `## @{kind} review`)"), error)



class WorkflowLintTest(unittest.TestCase):
    workflow = ".github/workflows/ci.yml"
    config = ".github/actionlint.yaml"
    repo = "NexaDuo/mARC"

    def setUp(self):
        self.rows = [{"filename": self.workflow, "status": "modified"}]
        self.git = {}
        self.git_tree(HEAD, {self.workflow: b"name: example\n",
                            self.config: b"head config must not be read",
                            ".agents/team.toml": b"[workflow_lint]\nrequired = false\n"})
        self.git_tree(OLD, {self.config: b"self-hosted-runner: {}\n"})
        self.metadata_reads = 0
        self.report_count = None
        self.head_after = HEAD
        self.base_after = OLD
        self.final_read_error = False
        self.returncode = 0
        self.binary = "/bin/actionlint"
        self.executed = []
        self.api_calls = []
        self.merge_base = OLD
        self.head_repo = self.repo

    def git_tree(self, commit, files):
        def save(kind, data, oid=None):
            oid = oid or hashlib.sha1(json.dumps(data).encode()).hexdigest()
            self.git[f"git/{kind}/{oid}"] = data
            return oid

        def node(items, oid=None):
            contents = {}
            for filename, data in items.items():
                part, slash, rest = filename.partition("/")
                if slash:
                    contents.setdefault(part, {})[rest] = data
                else:
                    contents[part] = data
            entries = []
            for path, data in contents.items():
                if isinstance(data, dict):
                    info = {"type": "tree", "mode": "040000", "sha": node(data)}
                else:
                    mode, payload = data if isinstance(data, tuple) else ("100644", data)
                    blob_hash = hashlib.sha1(payload).hexdigest()
                    blob = {"sha": blob_hash, "size": len(payload), "encoding": "base64",
                            "content": base64.b64encode(payload).decode()}
                    info = {"type": "blob", "mode": mode, "sha": save("blobs", blob, blob_hash)}
                entries.append({"path": path, **info})
            return save("trees", {"tree": entries, "truncated": False}, oid)

        node(files, commit)

    def run_gh(self, args):
        self.api_calls.append(args)
        endpoint = args[2] if args[2] != "--paginate" else args[3]
        _, owner, name, path = endpoint.split("/", 3)
        api_repo = f"{owner}/{name}"
        if path == "pulls/497":
            self.metadata_reads += 1
            if self.metadata_reads == 2 and self.final_read_error:
                raise RuntimeError("rate limit")
            head = HEAD if self.metadata_reads == 1 else self.head_after
            base = OLD if self.metadata_reads == 1 else self.base_after
            count = len(self.rows) if self.report_count is None else self.report_count
            return json.dumps({"head": {"sha": head, "repo": {"full_name": self.head_repo}},
                               "base": {"sha": base}, "changed_files": count})
        if path == "pulls/497/files?per_page=100":
            self.assertIn("--paginate", args)
            return "\n".join(json.dumps(row) for row in self.rows)
        if path == f"compare/{OLD}...{HEAD}?per_page=1":
            return self.merge_base + "\n"
        payload = copy.deepcopy(self.git[path])
        for entry in payload.get("tree", []):
            entry["url"] = f"https://api.github.com/repos/{api_repo}/git/objects/{entry['sha']}"
        return json.dumps(payload)

    def execute(self, args, cwd):
        self.executed.append(args)
        if args[-1] == "-version":
            return SimpleNamespace(returncode=0, stdout="1.7.7\n", stderr="")
        self.assertEqual((cwd / self.workflow).read_bytes(), b"name: example\n")
        if self.config in args:
            self.assertEqual((cwd / self.config).read_bytes(), b"self-hosted-runner: {}\n")
        return SimpleNamespace(returncode=self.returncode, stdout="diagnostic" if self.returncode else "",
                               stderr="")

    def check(self):
        return mg.workflow_lint.check(self.run_gh, self.repo, 497, HEAD,
                                      find=lambda name: self.binary, execute=self.execute)

    def test_workflow_is_linted_from_head_with_base_config(self):
        self.rows.append({"filename": self.config, "status": "modified"})
        result = self.check()
        self.assertEqual(result["state"], "PASSED")
        self.assertEqual(result["version"], "1.7.7")
        self.assertTrue(result["config_changed"])
        self.assertEqual(self.executed[-1], [self.binary, "-shellcheck=", "-pyflakes=", "-no-color",
                                             "-config-file", self.config, self.workflow])

    def test_actionlint_failure_blocks(self):
        self.returncode = 1
        result = self.check()
        self.assertEqual(result["state"], "FAILED")
        self.assertTrue(result["blocking"])

    def test_missing_binary_is_an_advisory_by_default(self):
        self.binary = None
        result = self.check()
        self.assertEqual(result["state"], "UNAVAILABLE")
        self.assertFalse(result["blocking"])
        self.assertIn("was not run", result["message"])
        self.assertEqual(self.executed, [])

    def test_missing_binary_blocks_when_base_requires_it(self):
        self.binary = None
        self.git_tree(OLD, {".agents/team.toml": b"[workflow_lint]\nrequired = true\n"})
        result = self.check()
        self.assertEqual(result["state"], "UNAVAILABLE")
        self.assertTrue(result["blocking"])

    def test_non_workflow_and_removal_skip_but_config_change_is_visible(self):
        self.rows = [{"filename": "README.md", "status": "modified"},
                     {"filename": self.workflow, "status": "removed"},
                     {"filename": "config.yaml", "previous_filename": self.config, "status": "renamed"}]
        self.git_tree(OLD, {self.workflow: b"old workflow", self.config: b"old config"})
        self.git_tree(HEAD, {})
        result = self.check()
        self.assertEqual(result["state"], "SKIPPED")
        self.assertTrue(result["config_changed"])
        self.assertEqual(self.executed, [])

    def test_rename_lints_the_destination(self):
        self.rows[0].update(status="renamed", previous_filename=".github/workflows/old.yml")
        self.assertEqual(self.check()["files"], [self.workflow])

    def test_incomplete_list_fails_required_policy(self):
        self.report_count = 2
        self.git_tree(OLD, {".agents/team.toml": b"[workflow_lint]\nrequired = true\n"})
        result = self.check()
        self.assertEqual(result["state"], "UNVERIFIED")
        self.assertTrue(result["blocking"])
        self.assertIn("incomplete", result["message"])
        self.assertFalse(self.executed)

    def test_ref_race_and_final_read_failure_invalidate_lint(self):
        for head, base, error in [(OLD, OLD, False), (HEAD, HEAD, False), (HEAD, OLD, True)]:
            with self.subTest(head=head, base=base, error=error):
                self.metadata_reads = 0
                self.head_after, self.base_after, self.final_read_error = head, base, error
                result = self.check()
                self.assertEqual(result["state"], "UNVERIFIED")
                self.assertTrue(result["blocking"])

    def test_traversal_symlink_and_reserved_name_are_never_materialized(self):
        for filename in [".github/workflows/../x.yml", ".github/workflows/CON.yml",
                         ".github/workflows/.git/x.yml"]:
            with self.subTest(filename=filename):
                self.rows[0]["filename"] = filename
                self.assertEqual(self.check()["state"], "UNVERIFIED")
        self.rows[0]["filename"] = self.workflow
        self.git_tree(HEAD, {self.workflow: ("120000", b"/etc/passwd")})
        result = self.check()
        self.assertEqual(result["state"], "UNVERIFIED")
        self.assertIn("not a regular file", result["message"])
        self.assertFalse(self.executed)

    def test_mutable_file_list_cannot_hide_an_immutable_workflow_change(self):
        self.git_tree(OLD, {".agents/team.toml": b"[workflow_lint]\nrequired = true\n"})
        self.rows = [{"filename": "notes.md", "status": "modified"}]
        result = self.check()
        self.assertEqual(result["state"], "UNVERIFIED")
        self.assertTrue(result["blocking"])
        self.assertIn("disagrees", result["message"])
        self.assertFalse(self.executed)

    def test_diff_uses_merge_base_but_policy_and_configuration_use_target_base(self):
        ancestor = "c" * 40
        self.git_tree(ancestor, {".agents/team.toml": b"[workflow_lint]\nrequired = false\n"})
        self.git_tree(OLD, {self.workflow: b"name: example\n",
                            ".agents/team.toml": b"[workflow_lint]\nrequired = true\n"})
        self.merge_base = ancestor
        self.binary = None
        result = self.check()
        self.assertEqual(result["state"], "UNAVAILABLE")
        self.assertTrue(result["blocking"])

    def test_spaces_and_unicode_are_passed_as_literal_multi_file_arguments(self):
        other = ".github/workflows/build and café.yml"
        self.git_tree(HEAD, {self.workflow: b"name: example\n",
                             other: "name: café\n".encode()})
        self.rows.append({"filename": other, "status": "added"})
        result = self.check()
        self.assertEqual(result["state"], "PASSED")
        self.assertEqual(self.executed[-1][-2:], [other, self.workflow])

    def test_fork_metadata_urls_do_not_turn_identical_files_into_changes(self):
        self.head_repo = "contributor/mARC"
        unchanged = ".github/workflows/unchanged.yml"
        config = b"self-hosted-runner: {}\n"
        self.git_tree(OLD, {self.workflow: b"name: old\n", unchanged: b"name: same\n",
                            self.config: config})
        self.git_tree(HEAD, {self.workflow: b"name: example\n", unchanged: b"name: same\n",
                             self.config: config})
        result = self.check()
        self.assertEqual(result["state"], "PASSED")
        self.assertEqual(result["files"], [self.workflow])
        self.assertFalse(result["config_changed"])

    def test_main_uses_lint_blocking_flag_and_separate_status(self):
        with patch.object(mg, "fetch", return_value=(pr(repository=self.repo), [])), \
             patch.object(mg.workflow_lint, "check") as check, \
             patch.object(mg.execution_evidence, "check", return_value={"state": "MISSING", "blocking": False}):
            for blocking in [False, True]:
                check.return_value = {"state": "UNAVAILABLE", "blocking": blocking,
                                      "message": "workflow lint was not run"}
                with redirect_stdout(io.StringIO()) as output:
                    rc = mg.main(["--pr", "497", "--json"])
                self.assertEqual(rc, int(blocking))
                self.assertEqual(json.loads(output.getvalue())["workflow_lint"]["state"], "UNAVAILABLE")


class ExecutionEvidenceTest(unittest.TestCase):
    def marker(self, sha=HEAD, kind="repro", association="MEMBER", suffix=None):
        if suffix is None:
            suffix = "command: python3 test.py\nbefore: FAIL exit 1\nafter: PASS exit 0"
        return {"authorAssociation": association, "url": "https://example.test/comment",
                "body": f"## marc:evidence\nsha: {sha}\nkind: {kind}\n{suffix}\n"}

    def record(self, comments):
        return mg.execution_evidence.record(comments, HEAD, mg.TRUSTED)

    def test_present_stale_missing_na_and_untrusted(self):
        for comments, state in [
            ([], "MISSING"), ([self.marker()], "PRESENT"),
            ([self.marker(OLD)], "STALE"),
            ([self.marker(kind="n/a", suffix="reason: documentation only")], "N/A"),
            ([self.marker(association="NONE")], "MISSING"),
            ([self.marker(), self.marker(OLD, association="NONE")], "PRESENT"),
            ([self.marker(), self.marker(OLD)], "STALE"),
            ([self.marker(OLD), self.marker()], "PRESENT"),
        ]:
            with self.subTest(state=state, comments=comments):
                self.assertEqual(self.record(comments)["state"], state)

    def test_malformed_latest_does_not_pass(self):
        for suffix in ["reason: ", "command: x\nbefore: PASS x\nafter: PASS y",
                       "command: x\nbefore: FAIL x\nafter: FAIL y",
                       "command: x\nbefore: FAIL x\nafter: PASS y\nextra: y"]:
            with self.subTest(suffix=suffix):
                self.assertEqual(self.record([self.marker(), self.marker(suffix=suffix)])["state"], "MISSING")
        self.assertEqual(self.record([self.marker(kind="n/a", suffix="reason: ")])["state"], "MISSING")
        self.assertEqual(self.record([self.marker(kind="acceptance", suffix=
                         "command: test\nbefore: ABSENT check\nafter: PASS exit 0")])["state"], "PRESENT")
        self.assertEqual(self.record([self.marker(HEAD[:7])])["state"], "MISSING")

    def test_policy_is_base_pinned_and_required_blocks_missing_or_stale(self):
        class Base:
            def __init__(self, required):
                self.required = required

            def read(self, path):
                self_path = ".agents/team.toml"
                assert path == self_path
                return f"[execution_evidence]\nrequired = {self.required}\n".encode()

        metadata = {"head": {"sha": HEAD}, "base": {"sha": OLD}, "changed_files": 1}
        def run(args):
            self.assertEqual(args, ["gh", "api", "repos/o/r/pulls/1"])
            return json.dumps(metadata)

        for value in ("true", "false"):
            with patch.object(mg.execution_evidence, "Snapshot", return_value=Base(value)) as snapshot:
                for comments, state in [([], "MISSING"), ([self.marker(OLD)], "STALE"),
                                        ([self.marker()], "PRESENT"),
                                        ([self.marker(kind="n/a", suffix="reason: docs")], "N/A")]:
                    result = mg.execution_evidence.check(run, "o/r", 1, HEAD, comments, mg.TRUSTED)
                    self.assertEqual(result["state"], state)
                    self.assertEqual(result["blocking"], value == "true" and state in ("MISSING", "STALE"))
                    snapshot.assert_called_with(run, "o/r", OLD)

    def test_head_change_and_policy_read_error_block(self):
        a = {"head": {"sha": HEAD}, "base": {"sha": OLD}, "changed_files": 1}
        b = {"head": {"sha": OLD}, "base": {"sha": OLD}, "changed_files": 1}
        with patch.object(mg.execution_evidence, "required_policy", return_value=False):
            sequence = iter([json.dumps(a), json.dumps(b)])
            result = mg.execution_evidence.check(lambda args: next(sequence), "o/r", 1, HEAD,
                                                [self.marker()], mg.TRUSTED)
            self.assertTrue(result["blocking"])
            self.assertIn("changed", result["policy_error"])

    def test_render_names_evidence_state_even_if_advisory(self):
        res = mg.adjudicate(PR_374, [])
        res["execution_evidence"] = self.record([])
        self.assertIn("EVIDENCE: MISSING", mg.render(res))

class ReviewChecksTests(unittest.TestCase):
    def test_base_checkout_fresh_stale_and_unverified(self):
        import shlex
        import subprocess
        import tempfile
        from pathlib import Path
        import review_checks as rc

        with tempfile.TemporaryDirectory() as td:
            repo = Path(td) / "repo space"
            repo.mkdir()
            def git(*args):
                return subprocess.check_output(["git", "-C", str(repo), *args],
                                               text=True, stderr=subprocess.DEVNULL).strip()
            git("init", "-q", "-b", "main")
            git("-c", "user.name=fixture", "-c", "user.email=fixture@example.test",
                "commit", "--allow-empty", "-qm", "old")
            old = git("rev-parse", "HEAD")
            git("update-index", "--add", "--cacheinfo", f"160000,{old},dependency")
            git("-c", "user.name=fixture", "-c", "user.email=fixture@example.test",
                "commit", "-qm", "base")
            base = git("rev-parse", "HEAD")
            git("update-ref", "refs/remotes/origin/main", base)
            (repo / "proof.txt").write_text("review fixture\n")
            (repo / "driver.txt").write_text("driver fixture\n")
            (repo / ".gitattributes").write_text("proof.txt -diff\ndriver.txt diff=hide\n")
            (repo / "binary.dat").write_bytes(b"\x00\x01\x02")
            git("add", "proof.txt", "driver.txt", ".gitattributes", "binary.dat")
            git("update-index", "--cacheinfo", f"160000,{base},dependency")
            git("-c", "user.name=fixture", "-c", "user.email=fixture@example.test",
                "commit", "-qm", "candidate")
            head = git("rev-parse", "HEAD")

            def base_cli(base_sha, expected_head, ref="origin/main"):
                command = [sys.executable, "-I", rc.__file__, "base", "--base-ref", ref,
                           "--base-sha", base_sha]
                if expected_head is not None:
                    command += ["--head-sha", expected_head]
                run = subprocess.run(command, cwd=repo, text=True, capture_output=True)
                return run.returncode, json.loads(run.stdout) if run.stdout else None

            code, fresh = base_cli(base, head)
            self.assertEqual((code, fresh["status"]), (0, "fresh"))
            command = shlex.split(fresh["diff_command"])
            self.assertEqual(command[-1], f"{base}...{head}")
            env = dict(os.environ, GIT_EXTERNAL_DIFF="false")
            for setting in command[:2]:
                key, value = setting.split("=", 1)
                env[key] = value
            git("config", "diff.relative", "true")
            git("config", "diff.ignoreSubmodules", "all")
            git("config", "diff.submodule", "log")
            git("config", "diff.hide.binary", "true")
            nested = repo / "nested"
            nested.mkdir()
            inventory = shlex.split(fresh["inventory_command"])
            self.assertEqual(inventory[:2], command[:2])
            listed = subprocess.run(inventory[2:], cwd=nested, env=env, text=True,
                                    capture_output=True, check=True)
            self.assertIn("-\t-\tproof.txt", listed.stdout)
            self.assertIn("-\t-\tdriver.txt", listed.stdout)
            self.assertIn("-\t-\tbinary.dat", listed.stdout)
            diff = subprocess.run(command[2:], cwd=nested, env=env, text=True,
                                  capture_output=True, check=True)
            self.assertIn("+review fixture", diff.stdout)
            self.assertIn("+driver fixture", diff.stdout)
            self.assertIn("-Subproject commit " + old, diff.stdout)
            self.assertIn("+Subproject commit " + base, diff.stdout)
            filtered = subprocess.run(command[2:] + ["--", "proof.txt", "driver.txt",
                                                       ".gitattributes", "dependency"],
                                      cwd=nested, env=env, text=True,
                                      capture_output=True, check=True)
            self.assertIn("+review fixture", filtered.stdout)
            self.assertIn("+driver fixture", filtered.stdout)
            self.assertIn("+Subproject commit " + base, filtered.stdout)
            self.assertNotIn("binary.dat", filtered.stdout)
            self.assertEqual(base_cli(old, head)[0], 1)
            self.assertEqual(base_cli(base, None)[0], 2)
            git("checkout", "--detach", old)
            self.assertEqual(base_cli(base, old)[0], 1)
            self.assertEqual(base_cli(base, head)[0], 2)
            self.assertEqual(base_cli(base, old, "missing")[0], 2)

    def test_review_json_copy_rejects_ambiguous_or_lossy_values(self):
        import tempfile
        from pathlib import Path
        import review_checks as rc

        with tempfile.TemporaryDirectory() as td:
            source = Path(td) / "input.json"
            dest = Path(td) / "copy.json"
            for data in (b'{"body":"old","body":"new"}',
                         b'{"amount":0.12345678901234567890123456789}'):
                with self.subTest(data=data):
                    source.write_bytes(data)
                    try:
                        rc.json_copy(source, dest)
                    except ValueError:
                        pass
                    else:
                        dest.unlink()
                        self.fail("ambiguous or lossy JSON copy was accepted")
                    self.assertFalse(dest.exists())

    def test_long_lines_and_json_scratch_copy(self):
        import tempfile
        from pathlib import Path
        import review_checks as rc

        with tempfile.TemporaryDirectory() as td:
            source = Path(td) / "long.txt"
            source.write_bytes(b"a\n" + b"x" * (rc.CHUNK_BYTES * 2 + 3) + b"\nlast")
            self.assertEqual(rc.line_metrics(source), {
                "line_count": 3, "max_line_bytes": rc.CHUNK_BYTES * 2 + 3})
            source.write_bytes(b'{"a":[1,2]}')
            self.assertEqual(rc.line_metrics(source)["line_count"], 1)
            dest = Path(td) / "pretty.json"
            rc.json_copy(source, dest)
            self.assertEqual(json.loads(dest.read_text()), {"a": [1, 2]})
            self.assertGreater(rc.line_metrics(dest)["line_count"], 1)
            with self.assertRaises(FileExistsError):
                rc.json_copy(source, dest)
            self.assertEqual(json.loads(dest.read_text()), {"a": [1, 2]})
            over = Path(td) / "over.json"
            with patch.object(rc, "MAX_COPY_BYTES", 4):
                with self.assertRaises(ValueError):
                    rc.json_copy(source, over)
            self.assertFalse(over.exists())


class ReviewRouteTests(unittest.TestCase):
    """Routing fixtures use actual trees, modes, histories and NUL paths."""
    def setUp(self):
        import tempfile
        from pathlib import Path
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.repo = Path(self.temp.name)
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "fixture")
        self.git("config", "user.email", "fixture@example.test")
        self.base = self.commit()
        self.git("update-ref", "refs/heads/base", self.base)

    def git(self, *args):
        import subprocess
        return subprocess.check_output(["git", "-C", str(self.repo), *args],
                                       text=True, stderr=subprocess.DEVNULL).strip()

    def write(self, path, data):
        dest = self.repo / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data if isinstance(data, bytes) else data.encode())

    def commit(self):
        self.git("add", "-A")
        self.git("commit", "--allow-empty", "-qm", "fixture")
        return self.git("rev-parse", "HEAD")

    def configure_base(self, data, path=".agents/team.toml"):
        self.write(path, data)
        self.base = self.commit()
        self.git("update-ref", "refs/heads/base", self.base)

    def route(self, cwd=None, **overrides):
        import subprocess
        import review_checks as rc
        args = dict(base_ref="base", base_sha=self.base, head_sha=self.git("rev-parse", "HEAD"),
                    sec_full=self.base, sec_last=self.base, sec_verdict="PASS",
                    rev_full=self.base, rev_last=self.base, rev_verdict="PASS")
        args.update(overrides)
        command = [sys.executable, "-I", rc.__file__, "route"]
        for key, value in args.items():
            command += ["--" + key.replace("_", "-"), value]
        run = subprocess.run(command, cwd=cwd or self.repo, text=True, capture_output=True)
        self.assertEqual(run.returncode, 0, run.stderr)
        return json.loads(run.stdout)

    def routes(self, result, sec="delta", rev="delta"):
        self.assertEqual((result["sec"]["route"], result["rev"]["route"]), (sec, rev), result)

    def test_small_and_each_verdict_combination(self):
        self.write("note.txt", "hello\n")
        head = self.commit()
        for sec in ("PASS", "ADVISE", "BLOCK"):
            for rev in ("PASS", "ADVISE", "BLOCK"):
                with self.subTest(sec=sec, rev=rev):
                    result = self.route(sec_verdict=sec, rev_verdict=rev)
                    self.routes(result, "full" if sec == "BLOCK" else "delta",
                                "full" if rev == "BLOCK" else "delta")
                    self.assertEqual(result["head_sha"], head)
                    self.assertEqual(result["sec"]["delta_from"], self.base)
                    self.assertEqual(result["counts"], {"files": 1, "lines": 1})
                    self.assertTrue(result["small"])
                    self.assertFalse(result["sensitive"])

    def test_large_by_files(self):
        for index in range(6):
            self.write(f"note{index}.txt", f"line {index}\n")
            if index == 4:
                self.commit()
                self.routes(self.route())
        self.commit()
        result = self.route()
        self.routes(result, "full", "full")
        self.assertEqual(result["counts"]["files"], 6)

    def test_large_by_lines_and_exact_limits(self):
        self.write("note.txt", "line\n" * 60)
        self.commit()
        self.routes(self.route())
        self.write("note.txt", "line\n" * 61)
        self.commit()
        result = self.route()
        self.routes(result, "full", "full")
        self.assertEqual(result["counts"]["lines"], 61)

    def test_mirrors_count_once_but_all_paths_are_sensitive(self):
        for directory in ("source", "a", "b", "c", "d", "skills"):
            self.write(f"{directory}/example.md", "hello\n" * 40)
        self.commit()
        result = self.route()
        self.routes(result, "full", "delta")
        self.assertEqual(result["counts"], {"files": 1, "lines": 40})
        self.routes(self.route(rev_verdict="BLOCK"), "full", "full")

    def test_same_basename_group_over_six_counts_every_file(self):
        for index in range(7):
            self.write(f"d{index}/note.txt", "hello\n")
        self.commit()
        result = self.route()
        self.routes(result, "full", "full")
        self.assertEqual(result["counts"], {"files": 7, "lines": 7})

    def test_unrelated_identical_removals_do_not_collapse(self):
        for index in range(40):
            self.write(f"note{index}.txt", "discard\nkeep\n")
        self.base = self.commit()
        self.git("update-ref", "refs/heads/base", self.base)
        for index in range(40):
            self.write(f"note{index}.txt", "keep\n")
        self.commit()
        result = self.route()
        self.routes(result, "full", "full")
        self.assertEqual(result["counts"], {"files": 40, "lines": 40})

    def test_mirror_sequences_must_match_both_sides(self):
        self.write("a/note.txt", "first\n")
        self.write("b/note.txt", "second\n")
        self.base = self.commit()
        self.git("update-ref", "refs/heads/base", self.base)
        self.write("a/note.txt", "same\n")
        self.write("b/note.txt", "same\n")
        self.commit()
        self.assertEqual(self.route()["counts"], {"files": 2, "lines": 4})

    def test_access_identifier_fragments_on_both_diff_sides(self):
        examples = (
            "GH_TOKEN", "client_secret", "db_password", "AWS_SECRET_ACCESS_KEY",
            "access_token", "if not user.is_admin", "@login_required",
            "@author_required", "is_author(user)",
            "dbPasswd", "userPWD", "clientCredential", "apiKey", "private_key",
            "clientAuth", "Bearer", "savedCookie", "userSession", "Permission",
            "isPermitted", "currentRole", "hasPrivilege", "ownerCheck",
            "allow_list", "deny-list", "checkCsrf", "enableCors", "encryptData",
            "decryptData", "checkSignature", "verifyHmac", "Certificate", "TLS", "SSL",
            "privileged: true", "hostPath: /var/run", "docker.sock",
        )
        last = self.base
        for text in examples:
            with self.subTest(text=text):
                self.write("lib/plain.txt", text + "\n")
                head = self.commit()
                self.routes(self.route(sec_full=last, sec_last=last,
                                       rev_full=last, rev_last=last), "full", "delta")
                self.write("lib/plain.txt", "ordinary prose\n")
                removed = self.commit()
                self.routes(self.route(sec_full=head, sec_last=head,
                                       rev_full=head, rev_last=head), "full", "delta")
                last = removed

    def test_additional_sensitive_paths_in_real_trees(self):
        paths = (
            "infra/docker-compose.yml", "infra/myCompose.YAML", "infra/compose.ycustomml",
            ".env", ".env.local",
            "CODEOWNERS", ".npmrc", ".pypirc", ".netrc", "nested/.tool/options",
            "certs/site.PEM", "certs/site.key", "certs/site.crt", "certs/site.p12",
            "server/site.conf", "scripts/custom_gate.py", "scripts/marker_detection.py",
            "scripts/pre_hook.py", "scripts/guard.py", "scripts/dispatch.js",
            "scripts/trust.rb", "scripts/claim.py", "scripts/release.py",
        )
        last = self.base
        for path in paths:
            with self.subTest(path=path):
                self.write(path, "ordinary prose\n")
                self.commit()
                self.routes(self.route(sec_full=last, sec_last=last,
                                       rev_full=last, rev_last=last), "full", "delta")
                last = self.git("rev-parse", "HEAD")

    def test_plain_documentation_can_be_non_sensitive(self):
        self.write("docs/guide.md", "A short guide to writing clear prose.\n")
        self.commit()
        result = self.route()
        self.routes(result)
        self.assertFalse(result["sensitive"])

    def test_sensitive_paths_and_content_patterns(self):
        import review_checks as rc
        for path in (".github/workflows/check.yml", "RUN.SH", "Dockerfile", "infra/main.tf",
                     "AGENTS.md", "CLAUDE.md", "hooks/check.py", ".mcp.json", "plugin.json",
                     "settings.json", "team.toml", "package.json", "Cargo.lock", "db/001.SQL",
                     "lib/AUTH.py", "lib/session.py", "secrets/data", "credential.txt",
                     "token.py", "crypto/key.py", "permission.py", "security.py",
                     ".gitattributes", ".gitmodules", "merge_gate.py", "ff_gate.py",
                     "review_checks.py", "release_gate.py"):
            with self.subTest(path=path):
                self.assertTrue(rc.SENSITIVE_PATH.search(path))
        for text in ("subprocess.run(x)", "os.system(x)", "eval(x)", "exec(x)",
                     "pickle.loads(x)", "deserialize(x)", "requests.get(x)", "fetch(x)",
                     "curl x", "password=x", "verify=False", "--no-verify"):
            with self.subTest(text=text):
                self.assertTrue(rc.SENSITIVE_CONTENT.search(text))
        self.write("lib/auth.py", "hello\n")
        self.commit()
        self.routes(self.route(), "full", "delta")

    def test_added_and_removed_sensitive_content(self):
        self.write("note.txt", "subprocess.run(command)\n")
        sensitive_head = self.commit()
        self.routes(self.route(), "full", "delta")
        self.write("note.txt", "hello\n")
        self.commit()
        result = self.route(sec_full=sensitive_head, sec_last=sensitive_head,
                            rev_full=sensitive_head, rev_last=sensitive_head)
        self.routes(result, "full", "delta")

    def test_routing_sensitivity_corrections(self):
        cases = [
            ("note.txt", text, True) for text in (
                "spawnSync(x)", "execSync(x)", "spawnFile(x)", "execFileSync(x)",
                "popenSync(x)", "new Function(x)", "node.innerHTML = x",
                "dangerouslySetInnerHTML=x", "network_mode: host", 'network_mode: "host"',
                "hostNetwork: true", "cap_add: [ALL]", "sudo tool", "chmod 755 tool",
                "--dangerously-skip-checks")
        ] + [
            (path, "hello", True) for path in (
                "action.yml", "action.yaml", "nested/action.yml", "nested/action.yaml",
                "pipeline.txt", "build/pipelines/note.txt")
        ] + [
            (path, "hello", False) for path in (
                "navigate.py", "navigation.py", "nested/reaction.yml")
        ] + [
            (path, "hello", True) for path in (
                "author.py", "authors.py", "authored.py", "authoring.py",
                "authorize.py", "authorization.py", "authority.py",
                "merge_gate.py", "gate.py", "quality-gate")
        ] + [
            ("note.txt", text, False) for text in (
                "navigate navigation", "new Widget(x)",
                "node.outerHTML = x", "network_mode: bridge", "cap_drop: [ALL]", "pseudo chmode")
        ] + [
            ("note.txt", text, True) for text in (
                "author authors authored authoring", "authorize", "authorization", "authority")
        ] + [
            ("link" + suffix, "https://example.com/guide", True)
            for suffix in (".md", ".markdown", ".txt", ".text", ".py", ".json")
        ] + [
            ("note.md", text, True) for text in (
                "fetch('https://example.com')", "https://example.com/authorization",
                "https://example.com --dangerously-skip-checks")
        ]
        last = self.base
        for index, (path, text, expected) in enumerate(cases):
            with self.subTest(path=path, text=text):
                # A new directory isolates each case without changing its basename.
                dest = f"case{index}/{path}"
                self.write(dest, text + "\n")
                head = self.commit()
                result = self.route(sec_full=last, sec_last=last, rev_full=last, rev_last=last)
                self.assertEqual(result["status"], "computed", result)
                self.assertEqual(result["sensitive"], expected, result)
                self.routes(result, "full" if expected else "delta", "delta")
                last = head

    def test_url_only_line_changed_in_markdown_code_block_is_sensitive(self):
        self.write("note.md", "```\nhttps://example.com/before\n```\n")
        last = self.commit()
        self.write("note.md", "```\nhttps://example.com/after\n```\n")
        self.commit()
        result = self.route(sec_full=last, sec_last=last, rev_full=last, rev_last=last)
        self.assertTrue(result["sensitive"], result)
        self.routes(result, "full", "delta")

    def test_root_action_and_added_executable(self):
        for path in ("action.yml", "action.yaml"):
            last = self.git("rev-parse", "HEAD")
            self.write(path, "hello\n")
            self.commit()
            self.routes(self.route(sec_full=last, sec_last=last, rev_full=last, rev_last=last),
                        "full", "delta")
        last = self.git("rev-parse", "HEAD")
        self.write("plain", "hello\n")
        normal = self.commit()
        self.routes(self.route(sec_full=last, sec_last=last, rev_full=last, rev_last=last))
        self.write("executable", "hello\n")
        (self.repo / "executable").chmod(0o755)
        self.commit()
        self.routes(self.route(sec_full=normal, sec_last=normal, rev_full=normal, rev_last=normal),
                    "full", "delta")

    def test_base_hot_surfaces_exact_directory_glob_and_fallback(self):
        self.configure_base('[review]\nhot_surfaces=["note.txt", "docs/", "*.data"]\n',
                            ".claude/team.toml")
        last = self.base
        for path in ("note.txt", "docs/note.txt", "sample.data"):
            self.write(path, path + "\n")
            self.commit()
            self.routes(self.route(sec_full=last, sec_last=last, rev_full=last, rev_last=last),
                        "full", "delta")
            last = self.git("rev-parse", "HEAD")

    def test_hot_surface_component_globs_and_normalization(self):
        cases = (
            ("./Docs/", "docs/a.txt", True),
            ("./Docs/", "docs/line\nname.txt", True),
            ("/docs/*", "docs/deep/a.txt", True),
            ("src/pay*nt?/", "src/payments/a.txt", True),
            ("src/*/note.?xt", "src/one/note.txt", True),
            ("src/*/note.?xt", "src/one/two/note.txt", False),
            ("**/payments/**", "payments/x.txt", True),
            ("**/payments/**", "src/payments/x.txt", True),
            ("**/ledger/**", "ledger", True),
            ("**/balance/**/**", "balance", True),
            ("**", "root.txt", True),
            ("src/**/note.txt", "src/note.txt", True),
            ("src/**/note.txt", "src/one/two/note.txt", True),
            ("docs/note.txt", "other/docs/note.txt", False),
            ("src/.", "src/note.txt", True),
            ("././src", "src/note.txt", True),
            ("src/.", "other/src/note.txt", False),
            ("././src", "other/src/note.txt", False),
            (".", "any/depth/note.txt", True),
            ("././", "any/depth/note.txt", True),
            ("", "any/depth/note.txt", True),
            ("/", "any/depth/note.txt", True),
            ("*.ledger", "nested/book.ledger", True),
            ("*.ledger", "nested/book.txt", False),
            ("payments", "nested/payments/note.txt", True),
            ("payments", "nested/repayments/note.txt", False),
            ("/payments", "nested/payments/note.txt", False),
            ("@team", "nested/@team/note.txt", True),
            ("@team", "nested/team/note.txt", False),
            ("two words", "nested/two words/note.txt", True),
            ("two words", "nested/twowords/note.txt", False),
            ("app/?id?/", "app/[id]/page.tsx", True),
            ("café", "nested/café/note.txt", True),
            ("café", "nested/cafe/note.txt", False),
        )
        for pattern, path, expected in cases:
            with self.subTest(pattern=pattern, path=path):
                self.configure_base('[review]\nhot_surfaces=' + json.dumps([pattern]) + '\n')
                self.write(path, self.base + "\n")
                self.commit()
                result = self.route()
                self.assertEqual(result["status"], "computed", result)
                self.routes(result, "full" if expected else "delta", "delta")

    def test_invalid_hot_surface_patterns_fail_closed(self):
        for pattern in ("\t", "\n", "\0", "\x1f", "\x7f", "\x85", "{a,b}", "!docs", "docs\\a",
                        "../docs", "a/../b", "a//b", "abc**def", "a/**b", "***",
                        "[ab]", "db/[0-9]*.up", "app/[id]/", " ", "docs/ ",
                        " docs", "docs ", " docs/", "docs /note.txt", "docs/ note.txt"):
            with self.subTest(pattern=pattern):
                self.configure_base('[review]\nhot_surfaces=' + json.dumps([pattern]) + '\n')
                self.write("note.txt", self.base + "\n")
                self.commit()
                result = self.route()
                self.routes(result, "full", "full")
                self.assertEqual(result["status"], "fail_closed", result)

    def test_pr_cannot_remove_base_hot_surface(self):
        self.configure_base('[review]\nhot_surfaces=["note.txt"]\n')
        self.write(".agents/team.toml", '[review]\nhot_surfaces=[]\n')
        changed = self.commit()
        self.write("note.txt", "hello\n")
        self.commit()
        self.routes(self.route(sec_full=changed, sec_last=changed,
                               rev_full=changed, rev_last=changed), "full", "delta")

    def test_base_config_precedence_and_pr_config_is_ignored(self):
        self.configure_base('[review]\nhot_surfaces=["note.txt"]\n', ".claude/team.toml")
        self.configure_base('[review]\nhot_surfaces=[]\n')
        self.write("note.txt", "hello\n")
        self.commit()
        self.routes(self.route())
        self.write(".agents/team.toml", '[review]\nhot_surfaces=["note.txt"]\n')
        changed = self.commit()
        # Keep the PR config change out of the cumulative range to isolate its
        # attempted effect on the next review. The base config remains trusted.
        self.write("note.txt", "hello again\n")
        self.commit()
        self.routes(self.route(sec_full=changed, sec_last=changed,
                               rev_full=changed, rev_last=changed))

    def test_invalid_base_config_fails_closed(self):
        for data in (b"[broken", b"\xff", b"review=1", b"[review]\nhot_surfaces=1",
                     b'[review]\nhot_surfaces=[1]'):
            with self.subTest(data=data):
                self.configure_base(data)
                self.write("note.txt", str(data) + "\n")
                self.commit()
                result = self.route()
                self.routes(result, "full", "full")
                self.assertEqual(result["status"], "fail_closed")

    def test_symlink_base_config_fails_closed(self):
        (self.repo / ".agents").mkdir()
        (self.repo / ".agents/team.toml").symlink_to("missing")
        self.base = self.commit()
        self.git("update-ref", "refs/heads/base", self.base)
        self.write("note.txt", "hello\n")
        self.commit()
        self.routes(self.route(), "full", "full")

    def test_binary_fails_closed(self):
        self.write("data.bin", b"\x00\x01")
        self.commit()
        result = self.route()
        self.routes(result, "full", "full")
        self.assertIn("binary", result["sec"]["reasons"][0])

    def test_nul_blobs_fail_closed_despite_text_attributes(self):
        for data, replacement in ((b"plain\n", b"changed\0line\n"),
                                  (b"keep\0here\nold\n", b"keep\0here\nnew\n"),
                                  (b"removed\0line\n", b"plain\n")):
            with self.subTest(data=data, replacement=replacement):
                self.write(".gitattributes", "sample.dat diff text\n")
                self.write("sample.dat", data)
                before = self.commit()
                self.write("sample.dat", replacement)
                self.commit()
                result = self.route(sec_full=before, sec_last=before,
                                    rev_full=before, rev_last=before)
                self.routes(result, "full", "full")
                self.assertEqual(result["status"], "fail_closed", result)

    def test_subdirectory_uses_root_config_and_blob_paths(self):
        self.configure_base('[review]\nhot_surfaces=["docs/plain.txt"]\n')
        self.write("docs/plain.txt", "ordinary prose\n")
        self.commit()
        result = self.route(cwd=self.repo / "docs")
        self.routes(result, "full", "delta")
        self.assertEqual(result["status"], "computed", result)
        self.assertEqual(result["counts"], {"files": 1, "lines": 1})

    def test_rename_uses_no_renames_and_checks_destination(self):
        self.write("note.txt", "hello\n")
        self.base = self.commit()
        self.git("update-ref", "refs/heads/base", self.base)
        self.git("mv", "note.txt", "auth.txt")
        self.commit()
        result = self.route()
        self.routes(result, "full", "delta")
        self.assertEqual(result["counts"], {"files": 2, "lines": 2})

    def test_symlink_submodule_and_mode_change_are_sensitive(self):
        (self.repo / "link").symlink_to("note.txt")
        self.write("note.txt", "hello\n")
        old = self.commit()
        self.routes(self.route(), "full", "delta")
        (self.repo / "note.txt").chmod(0o755)
        head = self.commit()
        self.routes(self.route(sec_full=old, sec_last=old, rev_full=old, rev_last=old),
                    "full", "delta")
        self.git("update-index", "--add", "--cacheinfo", f"160000,{self.base},module")
        self.git("commit", "-qm", "module")
        self.routes(self.route(sec_full=head, sec_last=head, rev_full=head, rev_last=head),
                    "full", "delta")

    def test_merge_and_nonancestor_fail_closed(self):
        self.git("checkout", "-qb", "side")
        self.write("side.txt", "side\n")
        side = self.commit()
        self.git("checkout", "-q", "main")
        self.write("main.txt", "main\n")
        main = self.commit()
        self.routes(self.route(sec_full=side, sec_last=side), "full", "full")
        self.git("merge", "--no-ff", "-qm", "merge", "side")
        result = self.route()
        self.routes(result, "full", "full")
        self.assertIn("merge commit", result["sec"]["reasons"][0])
        self.routes(self.route(sec_full=main, sec_last=self.base), "full", "full")

    def test_base_ref_mismatch_alone_fails_closed(self):
        self.write("note.txt", "hello\n")
        head = self.commit()
        self.routes(self.route())
        result = self.route(base_sha=head)
        self.routes(result, "full", "full")
        self.assertEqual(result["status"], "fail_closed")
        self.assertIn("base-ref differs", result["sec"]["reasons"][0])

    def test_last_sha_outside_head_history_alone_fails_closed(self):
        self.git("checkout", "-qb", "side")
        self.write("side.txt", "hello\n")
        side = self.commit()
        self.git("checkout", "-q", "main")
        self.write("note.txt", "hello\n")
        self.commit()
        self.routes(self.route())
        for kind in ("sec", "rev"):
            with self.subTest(kind=kind):
                result = self.route(**{kind + "_last": side})
                self.routes(result, "full", "full")
                self.assertEqual(result["status"], "fail_closed")

    def test_full_sha_not_ancestor_of_last_alone_fails_closed(self):
        self.write("note.txt", "hello\n")
        full = self.commit()
        self.write("note.txt", "hello again\n")
        self.commit()
        self.routes(self.route(sec_full=full, sec_last=full, rev_full=full, rev_last=full))
        for kind in ("sec", "rev"):
            with self.subTest(kind=kind):
                result = self.route(**{kind + "_full": full})
                self.routes(result, "full", "full")
                self.assertEqual(result["status"], "fail_closed")

    def test_chained_deltas_use_each_last_full(self):
        self.write("note.txt", "line\n" * 35)
        last = self.commit()
        self.write("note.txt", "line\n" * 65)
        self.commit()
        result = self.route(sec_last=last, rev_full=last, rev_last=last)
        self.routes(result, "full", "delta")
        self.assertFalse(result["small"])
        self.assertFalse(result["sec"]["small"])
        self.assertTrue(result["rev"]["small"])
        self.assertEqual(result["sec"]["counts"], {"files": 1, "lines": 65})
        self.assertEqual(result["rev"]["counts"], {"files": 1, "lines": 30})
        self.assertEqual(result["sec"]["delta_from"], last)
        self.assertEqual(result["counts"]["lines"], 65)
        result = self.route(sec_full=last, sec_last=last, rev_last=last)
        self.routes(result, "delta", "full")

    def test_reviewer_sensitivity_uses_its_own_range(self):
        self.write("note.txt", "accessToken\n")
        last = self.commit()
        self.write("guide.txt", "ordinary prose\n")
        self.commit()
        result = self.route(sec_full=last, sec_last=last)
        self.routes(result)
        self.assertTrue(result["sensitive"])
        self.assertFalse(result["sec"]["sensitive"])
        self.assertTrue(result["rev"]["sensitive"])
        result = self.route(rev_full=last, rev_last=last)
        self.routes(result, "full", "delta")
        self.assertTrue(result["sec"]["sensitive"])
        self.assertFalse(result["rev"]["sensitive"])

    def test_failure_in_either_range_makes_both_full(self):
        self.write("sample.dat", b"bad\0line\n")
        before = self.commit()
        self.write("guide.txt", "ordinary prose\n")
        self.commit()
        for kind in ("sec", "rev"):
            with self.subTest(kind=kind):
                result = self.route(**{kind + "_full": before, kind + "_last": before})
                self.routes(result, "full", "full")
                self.assertEqual(result["status"], "fail_closed", result)

    def test_head_base_mismatch_empty_commit_and_odd_names(self):
        for path in ("space name.txt", "tab\tname.txt", "line\nname.txt", "-leading.txt",
                     'quote".txt', "carriage\rname.txt", "caf\u00e9.txt"):
            self.write(path, "hello\n")
        head = self.commit()
        self.routes(self.route(), "full", "full")
        self.assertEqual(self.route()["counts"], {"files": 7, "lines": 7})
        self.routes(self.route(head_sha=self.base), "full", "full")
        self.routes(self.route(base_sha=head), "full", "full")
        self.commit()
        result = self.route(sec_full=head, sec_last=head, rev_full=head, rev_last=head)
        self.routes(result, "full", "full")
        self.assertIn("empty range", result["sec"]["reasons"][0])

    def test_crlf_sequences_are_distinct_from_lf(self):
        self.write("crlf.txt", b"hello\r\n")
        self.write("lf.txt", b"hello\n")
        self.commit()
        result = self.route()
        self.routes(result)
        self.assertEqual(result["counts"], {"files": 2, "lines": 2})

    def test_route_usage_errors(self):
        import subprocess
        import review_checks as rc
        for args in ([], ["--base-sha", "short"], ["--sec-verdict", "UNKNOWN"]):
            run = subprocess.run([sys.executable, "-I", rc.__file__, "route", *args],
                                 cwd=self.repo, text=True, capture_output=True)
            self.assertEqual(run.returncode, 2)

    def test_git_failure_unreadable_output_and_missing_tomllib_fail_closed(self):
        import review_checks as rc
        self.configure_base('[review]\nhot_surfaces=[]\n')
        self.write("note.txt", "hello\n")
        head = self.commit()
        original = rc.git
        def actual_git(*args):
            # Keep real git objects, redirect only the repository location.
            return original("-C", str(self.repo), *args)
        args = dict(base_ref="base", base_sha=self.base, head_sha=head,
                    sec_full=self.base, sec_last=self.base, sec_verdict="PASS",
                    rev_full=self.base, rev_last=self.base, rev_verdict="PASS")
        with patch.object(rc, "git", side_effect=actual_git):
            with patch.dict(sys.modules, {"tomllib": None}):
                self.routes(rc.route_check(**args), "full", "full")
            def bad_git(*items):
                if "ls-tree" in items:
                    return SimpleNamespace(returncode=1, stdout="", stderr="fixture")
                return actual_git(*items)
            with patch.object(rc, "git", side_effect=bad_git):
                self.routes(rc.route_check(**args), "full", "full")
            def unreadable_git(*items):
                if "--raw" in items:
                    return SimpleNamespace(returncode=0, stdout="truncated", stderr="")
                return actual_git(*items)
            with patch.object(rc, "git", side_effect=unreadable_git):
                self.routes(rc.route_check(**args), "full", "full")


if __name__ == "__main__":
    unittest.main(verbosity=1)
