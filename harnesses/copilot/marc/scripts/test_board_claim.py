#!/usr/bin/env python3
"""Self-test for the claim protocol in `board_claim.py` / `board.py claim*`
(origin: #378). Stdlib only; run directly:  python3 test_board_claim.py

Fixtures are recorded `gh` payload shapes, verified on 2026-10-24 against
NexaDuo/mARC#226 (the only claimed issue at the time):
  * `gh issue view 226 --json comments`  -> {"comments":[{author:{login},
    authorAssociation, body, createdAt, id, url, ...}]}   (camelCase)
  * `gh api repos/NexaDuo/mARC/issues/226/comments` -> [{user:{login},
    author_association, body, created_at, html_url, ...}] (snake_case)
and `git worktree list --porcelain` output from the same clone. Bodies of
synthetic comments reuse the recorded shape; logins are placeholders.
"""
from __future__ import annotations

import copy
import io
from contextlib import redirect_stderr
import json
import os
import sys
import unittest
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import board_claim as bc  # noqa: E402

# Recorded `gh issue view 226 --json comments` (body trimmed after the fields).
GH_VIEW_226 = json.loads(r'''{
  "comments": [
    {
      "id": "IC_kwDOTM3EE88AAAABRW798A",
      "author": {"login": "alexandre-machado"},
      "authorAssociation": "MEMBER",
      "body": "## @techlead claim\noperator: claude-code/ef7c6e1b\nissue: #226\nclaimed-at: 2026-08-29T02:47:30Z\n\nWorking in an isolated worktree on branch `cost/226-skill-diet`, cut from `origin/main` at 43198a3.",
      "createdAt": "2026-08-29T02:47:32Z",
      "includesCreatedEdit": false,
      "isMinimized": false,
      "minimizedReason": "",
      "reactionGroups": [],
      "url": "https://github.com/NexaDuo/mARC/issues/226#issuecomment-5459869168",
      "viewerDidAuthor": true
    }
  ]
}''')

# Recorded `gh api repos/NexaDuo/mARC/issues/226/comments` (one element).
REST_226 = json.loads(r'''[
  {
    "url": "https://api.github.com/repos/NexaDuo/mARC/issues/comments/5459869168",
    "html_url": "https://github.com/NexaDuo/mARC/issues/226#issuecomment-5459869168",
    "issue_url": "https://api.github.com/repos/NexaDuo/mARC/issues/226",
    "id": 5459869168,
    "node_id": "IC_kwDOTM3EE88AAAABRW798A",
    "user": {"login": "alexandre-machado", "type": "User"},
    "created_at": "2026-08-29T02:47:32Z",
    "updated_at": "2026-08-29T02:47:32Z",
    "body": "## @techlead claim\noperator: claude-code/ef7c6e1b\nissue: #226\nclaimed-at: 2026-08-29T02:47:30Z\n",
    "author_association": "MEMBER",
    "pin": null,
    "performed_via_github_app": null
  }
]''')

# Recorded `git worktree list --porcelain` shape (paths shortened).
PORCELAIN = """worktree /repo
HEAD 8e68d8ca957d0fe13fd2a9a5a96f3e06d9a65c60
branch refs/heads/main

worktree /repo-worktrees/agy-343
HEAD dc542d555e6b8f6b7e90388c89e5292891dd801d
branch refs/heads/fix/343-agy-hook-dispatcher

worktree /agents/codex/worktrees/9419/agent-afc5717fb58b6eecd
HEAD 2946113ddc5cfe46205ea6e83174db1266830eb4
detached

worktree /repo/.claude/worktrees/agent-a6403d16481a59d45
HEAD 8e68d8ca957d0fe13fd2a9a5a96f3e06d9a65c60
branch refs/heads/fix/349-sandbox-tests-outside
locked claude agent agent-a6403d16481a59d45 (pid 4284 start 5037131)

worktree /repo/.claude/worktrees/gone
HEAD 8e68d8ca957d0fe13fd2a9a5a96f3e06d9a65c60
branch refs/heads/feat/gone
prunable gitdir file points to non-existent location

worktree /repo/.claude/worktrees/me
HEAD 8e68d8ca957d0fe13fd2a9a5a96f3e06d9a65c60
branch refs/heads/cost/378-scriptify
locked claude agent me
"""
BASE = "8e68d8ca957d0fe13fd2a9a5a96f3e06d9a65c60"


def view_comment(body, assoc="MEMBER", login="op", idx=0):
    c = copy.deepcopy(GH_VIEW_226["comments"][0])
    c.update({"body": body, "authorAssociation": assoc, "author": {"login": login},
              "url": f"https://example.invalid/c{idx}"})
    return c


def claim(op, n=226, marker=bc.CLAIM_MARKER):
    return f"{marker}\noperator: {op}\nissue: #{n}\nclaimed-at: 2026-10-24T00:00:00Z\n"


def view(*comments):
    return {"comments": list(comments)}


class RecordedShapes(unittest.TestCase):
    def test_gh_view_camelcase(self):
        st = bc.evaluate(GH_VIEW_226, 226)
        self.assertTrue(st.claimed)
        self.assertEqual(st.owner, "claude-code/ef7c6e1b")

    def test_rest_snake_case(self):
        st = bc.evaluate(REST_226, 226)
        self.assertEqual(st.owner, "claude-code/ef7c6e1b")
        self.assertEqual(st.live_claims[0]["url"], REST_226[0]["html_url"])

    def test_wrong_field_name_fails_closed(self):
        # A REST payload re-keyed as if it were `gh issue view` loses the
        # association: it must read as untrusted, never as a claim.
        mangled = {"comments": [{"author": {"login": "x"}, "author_association": "MEMBER",
                                 "body": REST_226[0]["body"]}]}
        st = bc.evaluate(mangled, 226)
        self.assertFalse(st.claimed)
        self.assertEqual(len(st.suspected_forgeries), 1)

    def test_assignee_is_never_read(self):
        st = bc.evaluate({"comments": [], "assignees": [{"login": "someone"}]}, 226)
        self.assertFalse(st.claimed)
        self.assertEqual(st.decision, "unclaimed")


class Rules(unittest.TestCase):
    def test_untrusted_claims_are_suspected(self):
        for assoc in ("NONE", "CONTRIBUTOR", "FIRST_TIME_CONTRIBUTOR", ""):
            st = bc.evaluate(view(view_comment(claim("claude-code/abc"), assoc)), 226)
            self.assertFalse(st.claimed, assoc)
            self.assertEqual(len(st.suspected_forgeries), 1, assoc)

    def test_tie_break_lowest_operator_case_insensitive(self):
        p = view(view_comment(claim("claude-code/sess-2"), idx=0),
                 view_comment(claim("Antigravity/sess-7"), idx=1))
        self.assertEqual(bc.evaluate(p, 226, "claude-code/sess-2").decision, "withdraw")
        self.assertEqual(bc.evaluate(p, 226, "Antigravity/sess-7").decision, "own")

    def test_forged_low_sorting_claim_never_forces_withdraw(self):
        p = view(view_comment(claim("claude-code/sess-2"), idx=0),
                 view_comment(claim("0/0"), "MEMBER", idx=1),
                 view_comment(claim("aaa/forged"), "NONE", idx=2))
        st = bc.evaluate(p, 226, "claude-code/sess-2")
        self.assertEqual(st.decision, "escalate")
        self.assertEqual(st.owner, "claude-code/sess-2")
        self.assertEqual(len(st.suspected_forgeries), 2)
        self.assertNotIn("near-miss comment", st.advice)

    def test_wrong_issue_field_is_malformed(self):
        st = bc.evaluate(view(view_comment(claim("claude-code/abc", n=999))), 226)
        self.assertFalse(st.claimed)

    def test_trusted_matching_withdraw_after_claim_retires(self):
        p = view(view_comment(claim("claude-code/abc"), idx=0),
                 view_comment(claim("claude-code/ABC", marker=bc.WITHDRAW_MARKER), idx=1))
        st = bc.evaluate(p, 226)
        self.assertFalse(st.claimed)
        self.assertEqual(len(st.retired_claims), 1)

    def test_withdraw_before_claim_does_not_retire(self):
        p = view(view_comment(claim("claude-code/abc", marker=bc.WITHDRAW_MARKER), idx=0),
                 view_comment(claim("claude-code/abc"), idx=1))
        self.assertTrue(bc.evaluate(p, 226).claimed)

    def test_withdraw_other_operator_does_not_retire(self):
        p = view(view_comment(claim("claude-code/abc"), idx=0),
                 view_comment(claim("claude-code/xyz", marker=bc.WITHDRAW_MARKER), idx=1))
        self.assertEqual(bc.evaluate(p, 226).owner, "claude-code/abc")

    def test_forged_withdraw_is_suspected_not_retiring(self):
        p = view(view_comment(claim("claude-code/abc"), idx=0),
                 view_comment(claim("claude-code/abc", marker=bc.WITHDRAW_MARKER), "NONE", idx=1))
        st = bc.evaluate(p, 226)
        self.assertEqual(st.owner, "claude-code/abc")
        self.assertEqual(st.suspected_forgeries[0]["kind"], "withdraw")

    def test_other_holds_claim(self):
        st = bc.evaluate(GH_VIEW_226, 226, "codex/sess-9")
        self.assertEqual(st.decision, "claimed-by-other")

    def test_non_marker_comments_ignored(self):
        p = view(view_comment("Looks fine.\n## @techlead claim\noperator: a/bcd\nissue: #226"))
        self.assertFalse(bc.evaluate(p, 226).claimed)


class FakeGh:
    """Replays `gh issue view` from an in-memory thread; `gh issue comment` appends."""

    def __init__(self, comments, inject_after_post=None):
        self.comments = list(comments)
        self.inject = inject_after_post or []
        self.calls = []

    def __call__(self, cmd):
        self.calls.append(cmd)
        if cmd[:3] == ["gh", "issue", "view"]:
            return json.dumps({"comments": self.comments})
        if cmd[:3] == ["gh", "issue", "comment"]:
            body = cmd[cmd.index("--body") + 1]
            url = f"https://example.invalid/c{len(self.comments) + len(self.inject) + 1}"
            self.comments.append(dict(view_comment(body, idx=len(self.comments)), url=url))
            self.comments.extend(self.inject)
            self.inject = []
            return url + "\n"
        raise AssertionError(f"unexpected command {cmd}")


NOW = datetime(2026, 10, 24, 12, 0, 0, tzinfo=timezone.utc)


class Flows(unittest.TestCase):
    def test_claim_unclaimed(self):
        gh = FakeGh([])
        out = bc.do_claim(gh, 226, "claude-code/sess-2", "o/r", now=NOW)
        self.assertEqual(out["status"]["decision"], "own")
        posted = [c for c in gh.calls if c[2] == "comment"]
        self.assertEqual(len(posted), 1)
        self.assertIn("--repo", posted[0])
        self.assertTrue(posted[0][posted[0].index("--body") + 1].startswith(
            "## marc:techlead claim\noperator: claude-code/sess-2\nissue: #226\nclaimed-at: 2026-10-24T12:00:00Z"))

    def test_claim_race_lost_withdraws(self):
        racer = view_comment(claim("antigravity/sess-7"), idx=99)
        gh = FakeGh([], inject_after_post=[racer])
        out = bc.do_claim(gh, 226, "claude-code/sess-2", now=NOW)
        self.assertEqual(out["status"]["decision"], "withdrew")
        self.assertEqual(out["status"]["owner"], "antigravity/sess-7")
        bodies = [c[c.index("--body") + 1] for c in gh.calls if c[2] == "comment"]
        self.assertTrue(bodies[1].startswith(bc.WITHDRAW_MARKER))

    def test_claim_race_with_forgery_escalates(self):
        forged = view_comment(claim("0/0"), "NONE", idx=99)
        gh = FakeGh([], inject_after_post=[forged])
        out = bc.do_claim(gh, 226, "claude-code/sess-2", now=NOW)
        self.assertEqual(out["status"]["decision"], "escalate")
        self.assertEqual(len([c for c in gh.calls if c[2] == "comment"]), 1)

    def test_near_miss_and_tie_break_race_does_not_clear_warning(self):
        racer = view_comment(claim("antigravity/sess-7"), idx=1)
        near = view_comment("## @techlead withdraw!", idx=2)
        gh = FakeGh([], inject_after_post=[racer, near])
        out = bc.do_claim(gh, 226, "claude-code/sess-2", now=NOW)
        self.assertEqual(out["status"]["decision"], "escalate")
        self.assertEqual(len(out["actions"]), 1)
        self.assertTrue(out["status"]["suspected_forgeries"][0]["near_miss"])

    def test_claim_taken_posts_nothing(self):
        gh = FakeGh(GH_VIEW_226["comments"])
        out = bc.do_claim(gh, 226, "codex/sess-9", now=NOW)
        self.assertEqual(out["status"]["decision"], "claimed-by-other")
        self.assertFalse([c for c in gh.calls if c[2] == "comment"])

    def test_preexisting_near_miss_prevents_autonomous_claim(self):
        gh = FakeGh([view_comment("## @techlead claim withdrawn")])
        out = bc.do_claim(gh, 226, "claude-code/sess-2", now=NOW)
        self.assertEqual(out["status"]["decision"], "escalate")
        self.assertEqual(out["actions"], [])
        self.assertIn("edits or deletes", out["status"]["advice"])
        self.assertFalse([c for c in gh.calls if c[2] == "comment"])

    def test_bad_operator_rejected(self):
        with self.assertRaises(ValueError):
            bc.do_claim(FakeGh([]), 226, "0/0")


class CliExitCodes(unittest.TestCase):
    """REV-1 (#382): `board.py claim-status` / `claim` exit codes, end to end
    through `board.main()` with `gh` replaced by recorded payloads."""

    def run_cli(self, argv, gh):
        import board  # noqa: PLC0415
        import io
        import tempfile
        from contextlib import redirect_stderr, redirect_stdout

        def runner(cmd):
            if cmd[:3] == ["gh", "repo", "view"]:
                return "o/r\n"
            if isinstance(gh, Exception):
                raise gh
            return gh(cmd)

        saved_runner, saved_argv = board._default_runner, sys.argv
        out = io.StringIO()
        self.stderr = io.StringIO()
        with tempfile.TemporaryDirectory() as root:
            board._default_runner = runner
            sys.argv = ["board.py"] + argv + ["--repo-root", root, "--json"]
            try:
                with redirect_stdout(out), redirect_stderr(self.stderr):
                    rc = board.main()
            finally:
                board._default_runner, sys.argv = saved_runner, saved_argv
        return rc, out.getvalue()

    def status(self, comments, operator=None):
        argv = ["claim-status", "--issue", "226"] + (["--operator", operator] if operator else [])
        return self.run_cli(argv, FakeGh(comments))

    def test_claim_status_codes(self):
        mine = view_comment(claim("claude-code/sess-2"), idx=0)
        lower = view_comment(claim("antigravity/sess-7"), idx=1)
        forged = view_comment(claim("0/0"), "NONE", idx=2)
        cases = [
            ("own", [mine], "claude-code/sess-2", 0),
            ("unclaimed", [], "claude-code/sess-2", 0),
            ("claimed-by-other (recorded #226)", GH_VIEW_226["comments"], "codex/sess-9", 1),
            ("lost tie-break", [mine, lower], "claude-code/sess-2", 1),
            ("escalate: forgery competes with own claim", [mine, forged], "claude-code/sess-2", 3),
            ("unclaimed but forged marker present", [forged], "claude-code/sess-2", 3),
            ("no --operator, claimed (recorded #226)", GH_VIEW_226["comments"], None, 1),
            ("no --operator, unclaimed", [], None, 0),
        ]
        for label, comments, op, want in cases:
            rc, out = self.status(comments, op)
            self.assertEqual(rc, want, f"{label}: {out}")

    def test_legacy_warning_preserves_json_and_exit_code(self):
        for op in ("codex/sess-9", "claude-code/ef7c6e1b"):
            rc, out = self.status(GH_VIEW_226["comments"], op)
            legacy = json.loads(out)
            warning = self.stderr.getvalue()
            newer = copy.deepcopy(GH_VIEW_226["comments"])
            newer[0]["body"] = newer[0]["body"].replace("## @techlead claim", bc.CLAIM_MARKER)
            new_rc, new_out = self.status(newer, op)
            self.assertEqual((rc, legacy), (new_rc, json.loads(new_out)))
            self.assertEqual(bool(warning), op == "codex/sess-9")
            self.assertEqual(self.stderr.getvalue(), "")

    def test_claim_legacy_warning_once_across_do_claim_rereads(self):
        mine = view_comment(claim("claude-code/sess-2"), idx=0)
        peer = view_comment(claim("antigravity/sess-7", marker="## @techlead claim"), idx=1)
        # Exercise a warning first seen before or after posting, and ensure a
        # later CLI invocation in the same process still gets its own warning.
        for initial in ([], [mine, peer]):
            for invocation in range(2):
                with self.subTest(initial=bool(initial), invocation=invocation):
                    gh = FakeGh(initial, inject_after_post=[] if initial else [peer])
                    rc, out = self.run_cli(
                        ["claim", "--issue", "226", "--operator", "claude-code/sess-2"], gh)
                    self.assertEqual(rc, 1, out)
                    status = json.loads(out)["status"]
                    self.assertEqual(status["decision"], "withdrew")
                    self.assertEqual(status["owner"], "antigravity/sess-7")
                    self.assertEqual(sum(c[2] == "view" for c in gh.calls), 3)
                    self.assertEqual(len(self.stderr.getvalue().splitlines()), 1)
                    self.assertIn("live legacy-form claim", self.stderr.getvalue())

    def test_claim_status_error_is_2(self):
        rc, _ = self.run_cli(["claim-status", "--issue", "226"], RuntimeError("gh: HTTP 502"))
        self.assertEqual(rc, 2)

    def test_claim_near_miss_exit_3_without_post(self):
        gh = FakeGh([view_comment("## techlead claim")])
        rc, out = self.run_cli(
            ["claim", "--issue", "226", "--operator", "claude-code/sess-2"], gh)
        self.assertEqual(rc, 3, out)
        self.assertEqual(json.loads(out)["actions"], [])
        self.assertFalse([c for c in gh.calls if c[2] == "comment"])

    def test_claim_codes(self):
        rc, _ = self.run_cli(["claim", "--issue", "226", "--operator", "claude-code/sess-2"], FakeGh([]))
        self.assertEqual(rc, 0)
        racer = view_comment(claim("antigravity/sess-7"), idx=99)
        rc, out = self.run_cli(["claim", "--issue", "226", "--operator", "claude-code/sess-2"],
                               FakeGh([], inject_after_post=[racer]))
        self.assertEqual(rc, 1, out)
        self.assertEqual(json.loads(out)["status"]["decision"], "withdrew")
        rc, _ = self.run_cli(["claim", "--issue", "226", "--operator", "codex/sess-9"],
                             FakeGh(GH_VIEW_226["comments"]))
        self.assertEqual(rc, 1)
        forged = view_comment(claim("0/0"), "NONE", idx=99)
        rc, _ = self.run_cli(["claim", "--issue", "226", "--operator", "claude-code/sess-2"],
                             FakeGh([], inject_after_post=[forged]))
        self.assertEqual(rc, 3)


    def test_withdraw_only_posts_for_a_live_trusted_claim(self):
        operator = "claude-code/sess-2"
        a = ["withdraw", "--issue", "226", "--operator", operator]
        mine = view_comment(claim(operator))
        for existing in ([], [view_comment(claim("codex/someone"))]):
            runner = FakeGh(existing)
            rc, out = self.run_cli(a, runner)
            self.assertEqual(rc, 1, out)
            self.assertEqual(len(runner.calls), 1)
            self.assertEqual(json.loads(out)["status"]["decision"], "no-live-claim")
        runner = FakeGh([mine])
        rc, out = self.run_cli(a, runner)
        self.assertEqual(rc, 0, out)
        self.assertEqual(json.loads(out)["status"]["decision"], "withdrawn")
        self.assertEqual([c[2] for c in runner.calls], ["view", "comment", "view"])

    def test_withdraw_reports_suspicion_before_and_after_post(self):
        operator = "claude-code/sess-2"
        a = ["withdraw", "--issue", "226", "--operator", operator]
        mine = view_comment(claim(operator), idx=0)
        suspect = view_comment("## marc:techlead claim\noperator: malformed\nissue: #226", idx=4)
        for runner, count in ((FakeGh([mine, suspect]), 0),
                              (FakeGh([mine], inject_after_post=[suspect]), 1)):
            rc, out = self.run_cli(a, runner)
            self.assertEqual(rc, 3, out)
            self.assertEqual(sum(c[2] == "comment" for c in runner.calls), count)

    def test_withdraw_requires_the_posted_marker_even_if_claim_disappears(self):
        class DisappearingThread(FakeGh):
            def __call__(self, cmd):
                response = super().__call__(cmd)
                if cmd[2] == "comment":
                    self.comments.clear()
                return response

        operator = "claude-code/sess-2"
        runner = DisappearingThread([view_comment(claim(operator))])
        rc, out = self.run_cli(["withdraw", "--issue", "226", "--operator", operator], runner)
        self.assertEqual(rc, 1, out)
        self.assertEqual(json.loads(out)["status"]["decision"], "withdraw-not-observed")
        self.assertEqual([c[2] for c in runner.calls], ["view", "comment", "view"])

    def test_suspect_diagnostics_bound_fields_and_render_control_characters(self):
        bogus = "x" * 60 + "\x1b" + "x" * 5000
        marker = f"## marc:techlead claim\noperator: {bogus}\nissue: {bogus}"
        status = bc.evaluate(view(view_comment(marker)), 226, "codex/fixture").to_dict()
        suspect, = status["suspected_forgeries"]
        self.assertLessEqual(len(suspect["operator"]), 80)
        self.assertLess(len(suspect["reason"]), 300)
        self.assertNotIn("\x1b", suspect["reason"])


class WorktreesCli(CliExitCodes):
    """REV-10 (#382): `board.py worktrees --branch` exit codes match the docs:
    0 free, 1 taken by a live holder, 3 held by a dead worktree."""

    def wt(self, branch, porcelain=PORCELAIN):
        def gh(cmd):
            if cmd[:4] == ["git", "-C", cmd[2], "worktree"]:
                return porcelain
            if "--show-toplevel" in cmd:
                return "/repo/.claude/worktrees/me\n"
            if "rev-parse" in cmd:
                return BASE + "\n"
            if cmd[:3] == ["gh", "pr", "list"]:
                return "[]"
            return ""
        return self.run_cli(["worktrees", "--branch", branch], gh)[0]

    def test_codes(self):
        # (other dead worktrees in the fixture make a free branch exit 3, never 1)
        self.assertEqual(self.wt("fix/343-agy-hook-dispatcher"), 1)  # live holder: taken
        self.assertEqual(self.wt("feat/gone"), 3)  # dead holder: escalate, not "pick another"
        self.assertNotEqual(self.wt("cost/378-scriptify"), 1)  # own worktree is not taken
        self.assertNotEqual(self.wt("brand/new"), 1)


    def test_no_dead_worktrees_own_or_free_exits_zero(self):
        porcelain = "\n\n".join(
            entry for entry in PORCELAIN.strip().split("\n\n")
            if "locked" not in entry and "prunable" not in entry
        ) + "\n"
        self.assertEqual(self.wt("cost/378-scriptify", porcelain), 0)
        self.assertEqual(self.wt("brand/new", porcelain), 0)


class Worktrees(unittest.TestCase):
    def assess(self, linked=None, exists=None, dirty=None, branch=None):
        entries = bc.parse_worktrees(PORCELAIN)
        return bc.assess_worktrees(
            entries, BASE, linked or (lambda b: None),
            exists or (lambda p: p != "/repo/.claude/worktrees/gone"),
            branch, dirty or (lambda p: False), current="/repo/.claude/worktrees/me")

    def test_parse(self):
        e = bc.parse_worktrees(PORCELAIN)
        self.assertEqual(len(e), 6)
        self.assertEqual(e[1]["branch"], "fix/343-agy-hook-dispatcher")
        self.assertTrue(e[2]["detached"])
        self.assertTrue(e[3]["locked"])
        self.assertTrue(e[4]["prunable"])

    def test_dead_detection_and_remedy(self):
        out = self.assess()
        dead = {d["path"]: d["remedy"] for d in out["dead"]}
        self.assertEqual(dead, {
            "/repo/.claude/worktrees/agent-a6403d16481a59d45":
                "git worktree remove --force /repo/.claude/worktrees/agent-a6403d16481a59d45",
            "/repo/.claude/worktrees/gone": "git worktree prune",
        })
        self.assertIn("never run it", out["advice"])

    def test_remedy_path_is_shell_quoted(self):
        # SEC-6 (#382)
        porcelain = PORCELAIN.replace("agent-a6403d16481a59d45", "a b;rm -rf x")
        entries = bc.parse_worktrees(porcelain)
        out = bc.assess_worktrees(entries, BASE, lambda b: None, lambda p: True)
        remedies = [d["remedy"] for d in out["dead"]]
        self.assertIn("git worktree remove --force '/repo/.claude/worktrees/a b;rm -rf x'", remedies)

    def test_dirty_check_takes_no_optional_locks(self):
        calls = []

        def run(cmd):
            calls.append(cmd)
            if "worktree" in cmd:
                return PORCELAIN
            if "rev-parse" in cmd:
                return BASE + "\n"
            if cmd[:3] == ["gh", "pr", "list"]:
                return "[]"
            return ""

        out = bc.worktrees(run, exists=lambda p: True)
        self.assertIn("freshly fetched base", out["freshness_advice"])
        self.assertIn("gh pr update-branch", out["freshness_advice"])
        status_calls = [c for c in calls if "status" in c]
        self.assertTrue(status_calls)
        self.assertTrue(all("--no-optional-locks" in c for c in status_calls))

    def test_linked_pr_or_dirty_is_not_dead(self):
        out = self.assess(linked=lambda b: 42 if b == "feat/gone" else None,
                          dirty=lambda p: True)
        self.assertEqual(out["dead"], [])

    def test_branch_taken(self):
        out = self.assess(branch="fix/343-agy-hook-dispatcher")
        self.assertTrue(out["branch_taken"])
        self.assertEqual(out["branch_path"], "/repo-worktrees/agy-343")
        self.assertFalse(self.assess(branch="feat/new")["branch_taken"])

    def test_own_worktree_does_not_take_the_branch(self):
        # REV-10 (#382): the caller's own checkout is not "taken elsewhere".
        out = self.assess(branch="cost/378-scriptify")
        self.assertFalse(out["branch_taken"])
        self.assertTrue(out["branch_is_current"])
        self.assertEqual(out["dead"], [d for d in out["dead"] if d["path"] != "/repo/.claude/worktrees/me"])

    def test_dead_holder_flagged(self):
        out = self.assess(branch="feat/gone")
        self.assertTrue(out["branch_taken"])
        self.assertTrue(out["branch_holder_dead"])
        live = self.assess(branch="fix/343-agy-hook-dispatcher")
        self.assertTrue(live["branch_taken"])
        self.assertFalse(live["branch_holder_dead"])

    def test_no_base_no_dead(self):
        out = bc.assess_worktrees(bc.parse_worktrees(PORCELAIN), None, lambda b: None)
        self.assertEqual(out["dead"], [])


class MentionFreeMarkers(unittest.TestCase):
    """#419: emit mention-free claims and withdrawals; keep legacy acceptance."""
    NC = "## marc:techlead claim"
    NW = "## marc:techlead withdraw"

    def test_emission_is_mention_free(self):
        self.assertEqual(bc.CLAIM_MARKER, self.NC)
        self.assertEqual(bc.WITHDRAW_MARKER, self.NW)

    def test_new_claim_counted(self):
        st = bc.evaluate(view(view_comment(claim("claude-code/abc", marker=self.NC))), 226)
        self.assertTrue(st.claimed)
        self.assertEqual(st.owner, "claude-code/abc")

    def test_new_withdraw_retires_legacy_claim_and_vice_versa(self):
        p = view(view_comment(claim("claude-code/abc", marker="## @techlead claim"), idx=0),
                 view_comment(claim("claude-code/ABC", marker=self.NW), idx=1))
        self.assertFalse(bc.evaluate(p, 226).claimed)
        p = view(view_comment(claim("claude-code/abc", marker=self.NC), idx=0),
                 view_comment(claim("claude-code/abc", marker="## @techlead withdraw"), idx=1))
        self.assertFalse(bc.evaluate(p, 226).claimed)

    def test_untrusted_new_claim_is_suspected(self):
        st = bc.evaluate(view(view_comment(claim("claude-code/abc", marker=self.NC), assoc="NONE")), 226)
        self.assertFalse(st.claimed)
        self.assertEqual(len(st.suspected_forgeries), 1)

    def test_untrusted_new_withdraw_naming_claim_is_suspected(self):
        p = view(view_comment(claim("claude-code/abc"), idx=0),
                 view_comment(claim("claude-code/abc", marker=self.NW), assoc="NONE", idx=1))
        st = bc.evaluate(p, 226)
        self.assertTrue(st.claimed)
        self.assertEqual(len(st.suspected_forgeries), 1)

    def test_case_sensitive_header(self):
        for m in ["## marc:Techlead claim", "## Marc:techlead claim", "## MARC:TECHLEAD CLAIM"]:
            st = bc.evaluate(view(view_comment(claim("claude-code/abc", marker=m))), 226)
            self.assertFalse(st.claimed, m)

    def test_cross_form_tie_break(self):
        p = view(view_comment(claim("claude-code/zzz", marker="## @techlead claim"), idx=0),
                 view_comment(claim("claude-code/aaa", marker=self.NC), idx=1))
        self.assertEqual(bc.evaluate(p, 226).owner, "claude-code/aaa")

    def test_trusted_near_miss_is_suspected_never_ignored(self):
        for m in ["## marc techlead claim", "## marc-techlead claim", "## marc::techlead claim",
                  "## marc:@techlead claim", "## Marc Techlead Claim", "## marc_techlead claim",
                  "## marc-techlead withdraw", "## @Techlead claim", "## `@techlead` claim"]:
            with self.subTest(m=m):
                st = bc.evaluate(view(view_comment(claim("claude-code/abc", marker=m))), 226)
                self.assertFalse(st.claimed)
                self.assertEqual(len(st.suspected_forgeries), 1)
                st = bc.evaluate(view(view_comment(claim("claude-code/abc", marker=m))), 226, "claude-code/xyz")
                self.assertEqual(st.decision, "unclaimed")
                self.assertIn("forger", st.advice)

    def test_near_miss_withdraw_never_retires_and_escalates_owner(self):
        p = view(view_comment(claim("claude-code/abc"), idx=0),
                 view_comment(claim("claude-code/abc", marker="## marc-techlead withdraw"), idx=1))
        st = bc.evaluate(p, 226, "claude-code/abc")
        self.assertTrue(st.claimed)
        self.assertEqual(st.decision, "escalate")

    def test_untrusted_near_miss_and_prose_ignored(self):
        st = bc.evaluate(view(view_comment(claim("claude-code/abc", marker="## marc-techlead claim"), assoc="NONE")), 226)
        self.assertEqual(st.suspected_forgeries, [])
        for body in ["marc technical lead claim", "the techlead claim was posted"]:
            st = bc.evaluate(view(view_comment(body)), 226)
            self.assertEqual(st.suspected_forgeries, [])

    def test_397_shape_near_miss_then_valid_claim_is_own(self):
        p = view(view_comment("## @techlead claim withdrawn\nnote", idx=0),
                 view_comment(claim("claude-code/abc"), idx=1))
        st = bc.evaluate(p, 226, "claude-code/abc")
        self.assertEqual(st.decision, "own")
        self.assertEqual(st.suspected_forgeries, [])
        self.assertEqual(len(st.ignored), 1)
        self.assertTrue(st.ignored[0]["near_miss"])

    def test_near_miss_alone_escalates_with_remedy(self):
        gh = FakeGh([view_comment("## @techlead claim withdrawn", idx=0)])
        out = bc.do_claim(gh, 226, "claude-code/abc")
        self.assertEqual(out["status"]["decision"], "escalate")
        self.assertIn("edits or deletes", out["status"]["advice"])
        self.assertEqual(out["actions"], [])

    def test_near_miss_after_valid_claim_escalates(self):
        p = view(view_comment(claim("claude-code/abc"), idx=0),
                 view_comment("## @techlead claim withdrawn", idx=1))
        self.assertEqual(bc.evaluate(p, 226, "claude-code/abc").decision, "escalate")

    def test_later_withdraw_supersedes_near_miss(self):
        p = view(view_comment("## @techlead claim withdrawn", idx=0),
                 view_comment(claim("claude-code/abc", marker=bc.WITHDRAW_MARKER), idx=1))
        self.assertEqual(bc.evaluate(p, 226).suspected_forgeries, [])

    def test_untrusted_or_malformed_later_marker_does_not_supersede(self):
        p = view(view_comment("## @techlead claim withdrawn", idx=0),
                 view_comment(claim("claude-code/abc"), assoc="NONE", idx=1))
        self.assertEqual(len(bc.evaluate(p, 226).suspected_forgeries), 2)
        p = view(view_comment("## @techlead claim withdrawn", idx=0),
                 view_comment(claim("claude-code/abc", n=999), idx=1))
        self.assertGreaterEqual(len(bc.evaluate(p, 226).suspected_forgeries), 1)
        p = view(view_comment("## @techlead claim withdrawn", idx=0),
                 view_comment("## marc-techlead claim", idx=1))
        self.assertEqual(len(bc.evaluate(p, 226).suspected_forgeries), 2)

    def test_legacy_near_miss_variants(self):
        for header in ["## @techlead: claim", "## @techlead-claim", "## @techlead_claim",
                       "## techlead claim", "## @ techlead claim",
                       "## @te\u2061chlead claim", "## @te\u2062chlead claim",
                       "## @te\u2063chlead claim", "## @te\u2064chlead claim",
                       "## @te\u034fchlead claim", "## @tеchlead claim",
                       "## @te\u2028chlead claim", "## @techlead\u2028withdraw",
                       "---\n>\n|\n## @techlead withdraw", "## <b>@</b>techlead claim"]:
            with self.subTest(header=header):
                st = bc.evaluate(view(view_comment(claim("claude-code/abc", marker=header))), 226)
                self.assertFalse(st.claimed)
                self.assertEqual(len(st.suspected_forgeries), 1)

    def test_normalisation_parity(self):
        for body in ["\n## @techlead claim", "<h2>@techlead claim</h2>", "## &#64;techlead claim",
                     "## @ techlead claim", "## @\u200etechlead claim", "## \u200f@techlead claim"]:
            with self.subTest(body=body):
                st = bc.evaluate(view(view_comment(body + "\noperator: claude-code/abc\nissue: #226\n")), 226)
                self.assertFalse(st.claimed)
                self.assertEqual(len(st.suspected_forgeries), 1)


class LegacyClaimWarning(unittest.TestCase):
    def evaluate(self, comments, operator="codex/sess-9"):
        err = io.StringIO()
        with redirect_stderr(err):
            status = bc.evaluate(view(*comments), 226, operator)
        return status, err.getvalue()

    def test_live_peer_warns_once_even_with_multiple_legacy_claims(self):
        comments = [view_comment(claim(op, marker="## @techlead claim"), idx=i)
                    for i, op in enumerate(("claude-code/abc", "antigravity/xyz"))]
        status, warning = self.evaluate(comments)
        self.assertEqual(status.decision, "claimed-by-other")
        self.assertEqual(warning.splitlines(), [
            "warning: live legacy-form claim from another operator id seen "
            "(may be yours from an earlier session); "
            "installs older than 26.11.25.1 write the legacy form; "
            "installs older than 26.11.25 cannot see marc: claims; "
            "update every harness on this clone together"])

    def test_no_warning_for_new_own_untrusted_malformed_or_withdrawn_claim(self):
        legacy = claim("claude-code/abc", marker="## @techlead claim")
        withdrawn = [view_comment(legacy, idx=0),
                     view_comment(claim("claude-code/ABC", marker=bc.WITHDRAW_MARKER), idx=1)]
        cases = [([view_comment(claim("claude-code/abc"))], "codex/sess-9"),
                 ([view_comment(legacy)], "CLAUDE-CODE/ABC"),
                 ([view_comment(legacy, assoc="NONE")], "codex/sess-9"),
                 ([view_comment(legacy.replace("#226", "#999"))], "codex/sess-9"),
                 ([view_comment(legacy.replace("claude-code/abc", "0/0"))], "codex/sess-9"),
                 ([view_comment(legacy.replace("## @techlead", "## @Techlead"))], "codex/sess-9"),
                 (withdrawn, "codex/sess-9"), ([view_comment(legacy)], None)]
        for comments, op in cases:
            with self.subTest(comments=comments, op=op):
                self.assertEqual(self.evaluate(comments, op)[1], "")

    def test_deduplicated_legacy_claim_still_warns(self):
        comments = [view_comment(claim("claude-code/abc"), idx=0),
                    view_comment(claim("claude-code/abc", marker="## @techlead claim"), idx=1)]
        self.assertIn("live legacy-form claim", self.evaluate(comments)[1])

    def test_warning_does_not_change_tie_break(self):
        comments = [view_comment(claim("codex/sess-9"), idx=0),
                    view_comment(claim("claude-code/abc", marker="## @techlead claim"), idx=1)]
        status, warning = self.evaluate(comments)
        self.assertEqual(status.decision, "withdraw")
        self.assertTrue(warning)
        comments[1]["body"] = comments[1]["body"].replace("## @techlead claim", bc.CLAIM_MARKER)
        newer, warning = self.evaluate(comments)
        self.assertEqual(status.to_dict(), newer.to_dict())
        self.assertEqual(warning, "")


if __name__ == "__main__":
    unittest.main(verbosity=1)
