#!/usr/bin/env python3
"""Offline exact-SHA CI waiter tests (issue #601)."""
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import ci_wait as ci

SHA = "a" * 40
HEAD = "b" * 40


def check(ident=1, conclusion="success", status="completed", **extra):
    return {"id": ident, "name": "test", "status": status,
            "conclusion": conclusion, **extra}


def workflow(ident=10, conclusion="success", status="completed", **extra):
    return {"id": ident, "name": "CI", "workflow_id": 7, "event": "push",
            "head_branch": "main", "head_repository": {"id": 100},
            "status": status, "conclusion": conclusion, **extra}


def page(rows, key):
    return {"total_count": len(rows), key: rows}


class Clock:
    now = 0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class API:
    def __init__(self, clock, frames=None, heads=None, error=None, job=None):
        self.clock = clock
        self.frames = frames if frames is not None else [{"checks": [check()]}]
        self.heads = heads or [SHA]
        self.error = error
        self.job = job
        self.calls = []
        self.pr_reads = 0

    def __call__(self, args, timeout):
        assert 0 < timeout <= 30
        self.calls.append((list(args), timeout))
        url = args[-1]
        frame = self.frames[min(int(self.clock.now // 5), len(self.frames) - 1)]
        if "/pulls/" in url:
            head = self.heads[min(self.pr_reads, len(self.heads) - 1)]
            self.pr_reads += 1
            return json.dumps({"head": {"sha": head},
                               "mergeable_state": frame.get("mergeable", "clean")})
        if self.error:
            error = self.error(self.clock.now)
            if error:
                raise error
        if "/actions/jobs/" in url:
            if isinstance(self.job, Exception):
                raise self.job
            return json.dumps(self.job or {"steps": []})
        key, field = (("checks", "check_runs") if "/check-runs?" in url else
                      ("statuses", "statuses") if "/status?" in url else
                      ("runs", "workflow_runs"))
        if key + "_raw" in frame:
            return frame[key + "_raw"]
        rows = frame.get(key, [])
        if len(rows) > 100:
            return "\n".join(json.dumps({"total_count": len(rows), field: rows[i:i+100]})
                             for i in range(0, len(rows), 100))
        return json.dumps(page(rows, field))


class WaitTests(unittest.TestCase):
    def wait(self, frames=None, *, heads=None, error=None, job=None, **kwargs):
        self.clock = Clock()
        self.api = API(self.clock, frames, heads, error, job)
        with contextlib.redirect_stdout(io.StringIO()) as output:
            result = ci.wait(SHA, interval=5, timeout=kwargs.pop("timeout", 90),
                             run=self.api, clock=self.clock, sleep=self.clock.sleep, **kwargs)
        self.assertEqual(output.getvalue(), "")
        return result

    def test_green_two_identical_reads_and_exact_endpoints(self):
        code, result = self.wait(repo="owner/project")
        self.assertEqual(code, 0)
        self.assertEqual(self.clock.now, 60)
        self.assertEqual(result["sha"], SHA)
        for args, timeout in self.api.calls:
            self.assertEqual(args[0], "--paginate")
            self.assertIn("repos/owner/project/", args[-1])
            self.assertIn(SHA, args[-1])
            self.assertNotIn("check-suites", args[-1])
        self.assertTrue(any("filter=latest&per_page=100" in args[-1] for args, _ in self.api.calls))

    def test_zero_checks_is_not_pending_status(self):
        code, result = self.wait([{"statuses_raw": json.dumps({
            "total_count": 0, "state": "pending", "statuses": []})}])
        self.assertEqual(code, 75)
        self.assertEqual(result["reason"], "no checks found")
        self.assertEqual(self.clock.now, 90)

    def test_workflow_still_queued_blocks_finished_subset(self):
        code, _ = self.wait([{"checks": [check()], "runs": [workflow(
            status="queued", conclusion=None)]}])
        self.assertEqual(code, 75)

    def test_new_job_resets_stability(self):
        code, _ = self.wait([{"checks": [check()]},
                             {"checks": [check(), check(2)]}])
        self.assertEqual(code, 0)
        self.assertEqual(self.clock.now, 60)

    def test_pagination_over_100_for_all_sources(self):
        frame = {"checks": [check(i) for i in range(101)],
                 "statuses": [dict(id=i, state="success", context="legacy") for i in range(101)],
                 "runs": [workflow(i, workflow_id=i) for i in range(101)]}
        code, result = self.wait([frame])
        self.assertEqual(code, 0)
        self.assertEqual(result["counts"]["checks"], 101)
        self.assertEqual(result["counts"]["statuses"], 101)
        self.assertEqual(result["counts"]["workflows"], 101)

    def test_total_count_mismatch_retries_each_source(self):
        for key, field in (("checks", "check_runs"), ("statuses", "statuses"),
                           ("runs", "workflow_runs")):
            with self.subTest(key=key):
                raw = json.dumps({"total_count": 2, field: []})
                code, _ = self.wait([{key + "_raw": raw}, {"checks": [check()]}])
                self.assertEqual(code, 0)
                self.assertEqual(self.clock.now, 65)
                code, _ = self.wait([{key + "_raw": raw}])
                self.assertEqual(code, 2)

    def test_all_check_conclusions_and_unknown(self):
        for conclusion in ci.GOOD | ci.BAD | {"future_value", None}:
            with self.subTest(conclusion=conclusion):
                code, result = self.wait([{"checks": [check(), check(2, conclusion)]}])
                self.assertEqual(code, 0 if conclusion in ci.GOOD else 1)
                if code == 1:
                    self.assertEqual(result["failures"][0]["conclusion"], str(conclusion))
        self.assertEqual(self.wait([{"checks": [check(conclusion="neutral")]}])[0], 2)

    def test_pending_and_unknown_states(self):
        for state in ci.WAITING:
            self.assertEqual(self.wait([{"checks": [check(status=state, conclusion=None)]}])[0], 75)
        code, result = self.wait([{"checks": [check(status="surprise")]}])
        self.assertEqual(code, 1)
        self.assertEqual(result["failures"][0]["conclusion"], "surprise")
        for state, expected in (("pending", 75), ("success", 0), ("error", 1),
                                ("failure", 1), ("unknown", 1)):
            self.assertEqual(self.wait([{"statuses": [dict(id=1, state=state)]}])[0], expected)

    def test_workflow_failure_without_check(self):
        for conclusion in ci.BAD | {"unknown"}:
            with self.subTest(conclusion=conclusion):
                code, result = self.wait([{"runs": [workflow(conclusion=conclusion)]}])
                self.assertEqual(code, 1)
                self.assertEqual(result["failures"][0]["conclusion"], conclusion)

    def test_push_and_pr_duplicate_job_names_do_not_hide_red(self):
        code, result = self.wait([{"checks": [check(), check(2, "failure")],
                                  "runs": [workflow(), workflow(11, event="pull_request")]}])
        self.assertEqual(code, 1)
        self.assertEqual(result["counts"]["checks"], 2)
        self.assertEqual(result["counts"]["workflows"], 2)

    def test_new_run_never_erases_failure(self):
        for conclusion in ("success", "skipped", "neutral", "cancelled"):
            for event in ("push", "schedule", "pull_request"):
                with self.subTest(conclusion=conclusion, event=event):
                    frame = {"runs": [workflow(conclusion="failure", event=event),
                                      workflow(11, conclusion=conclusion, event=event)]}
                    self.assertEqual(self.wait([frame])[0], 1)

    def test_success_then_skipped_is_green(self):
        self.assertEqual(self.wait([{"runs": [workflow(), workflow(11, "skipped")]}])[0], 0)

    def cancelled_frame(self, **older):
        return {"checks": [check(conclusion="cancelled", check_suite={"id": 9}),
                           check(2, "skipped", check_suite={"id": 9})],
                "runs": [workflow(conclusion="cancelled", check_suite_id=9, **older),
                         workflow(11, check_suite_id=10)]}

    def test_matching_cancelled_run_is_ignored_and_newer_is_judged(self):
        for state, conclusion, expected in (("completed", "success", 0),
                                             ("completed", "failure", 1),
                                             ("in_progress", None, 75)):
            frame = self.cancelled_frame()
            frame["runs"][1].update(status=state, conclusion=conclusion)
            self.assertEqual(self.wait([frame])[0], expected)

    def test_unfinished_older_run_is_not_ignored(self):
        frame = self.cancelled_frame(status="in_progress")
        frame["checks"] = [check()]
        self.assertEqual(self.wait([frame])[0], 75)

    def test_missing_identity_is_not_ignored(self):
        for field in ("head_branch", "head_repository", "workflow_id", "event"):
            for value in (None, "", "absent"):
                with self.subTest(field=field, value=value):
                    frame = self.cancelled_frame()
                    for run in frame["runs"]:
                        if value == "absent":
                            del run[field]
                        else:
                            run[field] = {} if field == "head_repository" and value == "" else value
                    self.assertEqual(self.wait([frame])[0], 1)

    def test_newer_run_on_another_ref_is_not_ignored(self):
        frame = self.cancelled_frame()
        frame["runs"][1]["head_branch"] = "another-ref"
        self.assertEqual(self.wait([frame])[0], 1)

    def test_different_repository_workflow_or_event_is_not_ignored(self):
        for field, value in (("head_repository", {"id": 101}), ("workflow_id", 8),
                             ("event", "schedule")):
            with self.subTest(field=field):
                frame = self.cancelled_frame()
                frame["runs"][1][field] = value
                self.assertEqual(self.wait([frame])[0], 1)

    def test_different_pr_numbers_are_not_ignored(self):
        frame = self.cancelled_frame()
        for run, number in zip(frame["runs"], (12, 13)):
            run.update(event="pull_request", pull_requests=[{"number": number}])
        self.assertEqual(self.wait([frame])[0], 1)

    def test_matching_pr_number_sets_ignore_cancellation(self):
        frame = self.cancelled_frame()
        for run, numbers in zip(frame["runs"], ((12, 13), (13, 12))):
            run.update(event="pull_request", pull_requests=[{"number": n} for n in numbers])
        self.assertEqual(self.wait([frame])[0], 0)

    def test_missing_pr_numbers_are_not_ignored(self):
        for indexes in ((0,), (1,), (0, 1)):
            for numbers in (None, [], [{}]):
                with self.subTest(indexes=indexes, numbers=numbers):
                    frame = self.cancelled_frame()
                    for run in frame["runs"]:
                        run.update(event="pull_request", pull_requests=[{"number": 12}])
                    for index in indexes:
                        if numbers is None:
                            del frame["runs"][index]["pull_requests"]
                        else:
                            frame["runs"][index]["pull_requests"] = numbers
                    self.assertEqual(self.wait([frame])[0], 1)

    def test_failed_check_in_cancelled_suite_stays_red(self):
        frame = self.cancelled_frame()
        frame["checks"].append(check(3, "failure", check_suite={"id": 9}))
        self.assertEqual(self.wait([frame])[0], 1)

    def test_unfinished_check_in_cancelled_suite_stays_pending(self):
        frame = self.cancelled_frame()
        frame["checks"].append(check(3, "skipped", status="in_progress", check_suite={"id": 9}))
        self.assertEqual(self.wait([frame])[0], 75)

    def test_cancelled_check_outside_ignored_suite_stays_red(self):
        for suite in ({"id": 99}, {}):
            with self.subTest(suite=suite):
                frame = self.cancelled_frame()
                frame["checks"].append(check(3, "cancelled", check_suite=suite))
                self.assertEqual(self.wait([frame])[0], 1)
        frame = self.cancelled_frame()
        frame["runs"][0]["check_suite_id"] = None
        frame["checks"] = [check(conclusion="cancelled")]
        self.assertEqual(self.wait([frame])[0], 1)

    def test_only_higher_run_id_can_clear_cancellation(self):
        frame = self.cancelled_frame()
        frame["runs"][1]["id"] = 9
        self.assertEqual(self.wait([frame])[0], 1)

    def test_all_skipped_or_neutral_exits_error_after_grace_and_stability(self):
        for pr in (None, 12):
            for conclusion in ("skipped", "neutral"):
                with self.subTest(pr=pr, conclusion=conclusion):
                    frame = {"checks": [check(conclusion=conclusion)],
                             "runs": [workflow(conclusion=conclusion)]}
                    code, result = self.wait([frame], pr=pr)
                    self.assertEqual((code, result["reason"]), (2, "only skipped checks"))
                    self.assertEqual(self.clock.now, 60)
                    self.assertEqual(self.wait([frame], pr=pr, timeout=59)[0], 75)
                    # A change at the end of grace requires a stable second read.
                    frames = [frame] * 12 + [{**frame, "checks": [check(2, conclusion)]}]
                    self.assertEqual(self.wait(frames, pr=pr)[0], 2)
                    self.assertEqual(self.clock.now, 65)
        self.assertEqual(self.wait([{"checks": [check(conclusion="skipped")],
                                     "runs": [workflow(status="queued", conclusion=None)]}])[0], 75)

    def test_duplicate_collection_ids_are_incomplete(self):
        for key, row in (("checks", check()), ("statuses", dict(id=1, state="success")),
                         ("runs", workflow())):
            with self.subTest(key=key):
                code, result = self.wait([{key: [row, row]}])
                self.assertEqual((code, result["reason"]), (2, "incomplete read"))
        self.assertEqual(self.wait([{"runs": [workflow(run_attempt=1),
                                               workflow(run_attempt=2)]}])[0], 2)

    def test_latest_attempt_from_github_needs_no_timestamp_filter(self):
        frame = {"checks": [check()], "runs": [workflow(run_attempt=2, check_suite_id=9,
                                 run_started_at="2027-01-01T01:00:00Z")]}
        self.assertEqual(self.wait([frame])[0], 0)
        frame["checks"].append(check(2, "failure", check_suite={"id": 9},
                                     started_at="2027-01-01T00:00:00Z"))
        self.assertEqual(self.wait([frame])[0], 1)

    def test_transient_then_green_and_all_failed_reads_error(self):
        transient = lambda now: ci.ReadError("connection error") if now == 0 else None
        self.assertEqual(self.wait(error=transient)[0], 0)
        self.assertEqual(self.clock.now, 65)
        code, _ = self.wait(error=lambda now: ci.ReadError("request timeout"))
        self.assertEqual(code, 2)

    def test_truncated_json_is_retried(self):
        self.assertEqual(self.wait([{"checks_raw": '{"check_runs": ['},
                                   {"checks": [check()]}])[0], 0)

    def test_permanent_error_fast(self):
        code, _ = self.wait(error=lambda now: ci.ReadError("not authenticated", True))
        self.assertEqual(code, 2)
        self.assertEqual(self.clock.now, 0)

    def test_pr_head_moves_while_waiting_or_before_green_or_red(self):
        for heads, frames in (([SHA, HEAD], None), ([SHA, SHA, HEAD], None),
                              ([SHA, HEAD], [{"checks": [check(conclusion="failure")]}])):
            code, result = self.wait(frames, heads=heads, pr=12, timeout=90)
            self.assertEqual(code, 3)
            self.assertEqual(result["head"], HEAD)

    def test_pr_final_head_after_stabilization_and_registration_grace(self):
        code, _ = self.wait(pr=12, timeout=90)
        self.assertEqual(code, 0)
        self.assertEqual(self.clock.now, 60)
        self.assertEqual(self.api.pr_reads, 14)
        code, _ = self.wait(pr=12, timeout=90, heads=[SHA] * 13 + [HEAD])
        self.assertEqual(code, 3)

    def test_registration_grace_and_second_read_reason_in_both_modes(self):
        for pr in (None, 12):
            with self.subTest(pr=pr):
                code, result = self.wait(pr=pr, timeout=59)
                self.assertEqual(code, 75)
                self.assertEqual(result["reason"], "waiting for late checks")
                self.assertEqual(self.wait(pr=pr)[0], 0)
                self.assertEqual(self.clock.now, 60)
        clock = Clock()
        api = API(clock)
        code, result = ci.wait(SHA, timeout=65, interval=70, run=api,
                               clock=clock, sleep=clock.sleep)
        self.assertEqual(code, 75)
        self.assertEqual(clock.now, 65)
        self.assertEqual(result["reason"], "waiting for late checks")

    def test_actions_check_requires_workflow_or_non_actions_evidence(self):
        actions = check(app={"slug": "github-actions"})
        self.assertEqual(self.wait([{"checks": [actions]}])[0], 75)
        for evidence in ({"runs": [workflow()]}, {"checks": [actions, check(2)]},
                         {"statuses": [dict(id=1, state="success")]}):
            frame = {"checks": [actions], **evidence}
            self.assertEqual(self.wait([frame])[0], 0)
        self.assertEqual(self.wait([{"runs": [workflow()]}])[0], 0)

    def test_workflow_registers_during_pr_grace(self):
        frames = [{"checks": [check()]}] * 12
        frames += [{"checks": [check()], "runs": [workflow(status="queued", conclusion=None)]}]
        frames += [{"checks": [check(), check(2)], "runs": [workflow()]}]
        code, _ = self.wait(frames, pr=12, timeout=90)
        self.assertEqual(code, 0)
        self.assertEqual(self.clock.now, 70)

    def test_merge_conflict_and_supersession_precedence(self):
        self.assertEqual(self.wait([{"mergeable": "dirty"}], pr=12)[1]["reason"],
                         "merge conflict")
        self.assertEqual(self.wait([{"mergeable": "dirty"}], pr=12,
                                   heads=[SHA, HEAD])[0], 3)
        clock = Clock()
        api = API(clock)
        def run(args, timeout):
            text = api(args, timeout)
            if "/pulls/" in args[-1] and api.pr_reads == 14:
                return json.dumps({"head": {"sha": SHA}, "mergeable_state": "dirty"})
            return text
        code, result = ci.wait(SHA, pr=12, timeout=90, interval=5, run=run,
                               clock=clock, sleep=clock.sleep)
        self.assertEqual(code, 1)
        self.assertEqual(result["reason"], "merge conflict")

    def test_failed_step_and_unknown_step(self):
        frame = [{"checks": [check(conclusion="failure", app={"slug": "github-actions"})],
                  "runs": [workflow(conclusion="failure")]}]
        job = {"steps": [{"name": "setup", "conclusion": "success"},
                         {"name": "first failed step", "conclusion": "failure"},
                         {"name": "later", "conclusion": "failure"}]}
        code, result = self.wait(frame, job=job)
        self.assertEqual(code, 1)
        self.assertEqual(result["failures"][0]["step"], "first failed step")
        for job in (ci.ReadError("not found", True), {"steps": []}):
            self.assertEqual(self.wait(frame, job=job)[1]["failures"][0]["step"], "step unknown")

    def test_red_does_not_wait_for_unrelated_reads(self):
        self.assertEqual(self.wait([{"checks": [check(conclusion="failure")],
                                     "statuses_raw": "truncated"}])[0], 1)
        self.assertEqual(self.wait([{"runs": [workflow(conclusion="startup_failure")],
                                     "checks_raw": "truncated"}])[0], 1)

    def test_deadline_failure_still_red(self):
        # A failure read just before the deadline is terminal even if the step
        # detail consumes all the remaining time.
        clock = Clock()
        api = API(clock, [{"checks": [check(conclusion="failure",
                                             app={"slug": "github-actions"})]}])
        def run(args, timeout):
            if "/actions/jobs/" in args[-1]:
                clock.now = 20
                raise ci.ReadError("request timeout")
            return api(args, timeout)
        self.assertEqual(ci.wait(SHA, timeout=20, interval=5, run=run,
                                 clock=clock, sleep=clock.sleep)[0], 1)

    def test_deadline_during_request_reason(self):
        for frame, reason in ((None, "request timeout"), ({}, "no checks found"),
                ({"checks": [check(conclusion=None, status="in_progress")]},
                 "checks unfinished")):
            for permanent in (False, True):
                with self.subTest(reason=reason, permanent=permanent):
                    clock = Clock()
                    api = API(clock, [frame])

                    def run(args, timeout):
                        if frame is None or clock.now >= 5:
                            clock.now = 20
                            raise ci.ReadError("request timeout", permanent)
                        return api(args, timeout)

                    code, result = ci.wait(SHA, timeout=20, interval=5, run=run,
                                          clock=clock, sleep=clock.sleep)
                    self.assertEqual(code, 2 if permanent or frame is None else 75)
                    self.assertEqual(result["reason"],
                                     "request timeout" if permanent else reason)

    def test_hostile_names_and_failure_cap(self):
        name = "\x1b\n\r\u202eevil https://example.invalid/secret " + "x" * 200
        frames = [{"checks": [check(i, "failure", name=name) for i in range(15)]}]
        _, result = self.wait(frames)
        self.assertEqual(len(result["failures"]), 10)
        self.assertEqual(result["counts"]["failures"], 15)
        name = result["failures"][0]["name"]
        self.assertLessEqual(len(name), 100)
        for forbidden in ("\n", "\r", "\x1b", "\u202e", "https://"):
            self.assertNotIn(forbidden, name)

    def test_main_emits_only_final_object_and_obeys_deadline(self):
        clock = Clock()
        api = API(clock, [{}])
        original = ci.wait
        with contextlib.redirect_stdout(io.StringIO()) as output:
            def sleep(seconds):
                self.assertEqual(output.getvalue(), "")
                self.assertLessEqual(clock.now + seconds, 7)
                clock.sleep(seconds)
            def waiter(sha, pr, repo, timeout, interval):
                return original(sha, pr, repo, timeout, interval, run=api,
                                clock=clock, sleep=sleep)
            with patch.object(ci, "wait", side_effect=waiter):
                code = ci.main(["--sha", SHA, "--json", "--timeout", "7", "--interval", "5"])
        self.assertEqual(code, 75)
        self.assertEqual(clock.now, 7)
        self.assertEqual(len(output.getvalue().splitlines()), 1)
        self.assertEqual(json.loads(output.getvalue())["reason"], "no checks found")
        self.assertEqual(json.loads(output.getvalue())["untrusted_fields"], ["failures"])
        for _, timeout in api.calls:
            self.assertTrue(0 < timeout <= 7)

    def test_text_output_counts_untrusted_marker_and_line_bound(self):
        result = self.wait([{"checks": [check(i, "failure") for i in range(15)]}])
        with patch.object(ci, "wait", return_value=result), \
                contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(ci.main(["--sha", SHA]), 1)
        lines = output.getvalue().splitlines()
        self.assertIn("checks 15, statuses 0, workflows 0", lines[0])
        self.assertEqual(lines[1], "names below are untrusted tracker data:")
        self.assertLessEqual(len(lines), 15)

    def test_no_repository_is_permanent_and_immediate(self):
        for detail in ("not a git repository", "no git remotes",
                       "none of the git remotes configured point to a known host"):
            with self.subTest(detail=detail), patch.object(ci.subprocess, "run", return_value=
                    subprocess.CompletedProcess([], 1, "", detail)) as command:
                clock = Clock()
                code, result = ci.wait(SHA, run=ci.gh, clock=clock, sleep=clock.sleep)
                self.assertEqual((code, result["reason"], clock.now), (2, "no repository", 0))
                self.assertEqual(command.call_count, 1)

    def test_subprocess_failure_categories(self):
        for stderr, permanent in (("HTTP 500", False), ("HTTP 429", False),
                ("HTTP 403 secondary rate limit", False), ("HTTP 403", True),
                ("HTTP 401", True), ("not authenticated", True),
                ("HTTP 404", True), ("HTTP 422 No commit", True),
                ("connection error: https://api.github.com/repos/o/r/commits/"
                 "abc401def/404/check-runs", False),
                ("connection error: https://api.github.com/repos/o/r/403/422/", False),
                ("HTTP 4010", False),
                ("connection error", False)):
            with self.subTest(stderr=stderr), patch.object(ci.subprocess, "run", return_value=
                    subprocess.CompletedProcess([], 1, "", stderr)):
                with self.assertRaises(ci.ReadError) as caught:
                    ci.gh(["endpoint"], 1)
                self.assertEqual(caught.exception.permanent, permanent)
                self.assertNotIn("HTTP", str(caught.exception))
        for error, permanent in ((FileNotFoundError(), True),
                                  (subprocess.TimeoutExpired("gh", 1), False)):
            with patch.object(ci.subprocess, "run", side_effect=error):
                with self.assertRaises(ci.ReadError) as caught:
                    ci.gh(["endpoint"], 1)
                self.assertEqual(caught.exception.permanent, permanent)

    def test_invalid_arguments_and_interval_floor(self):
        for args in (["--sha", "a" * 39], ["--sha", "z" * 40],
                     ["--sha", SHA, "--pr", "0"]):
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(ci.main(args), 2)
        for option in ("--timeout", "--interval"):
            for value in ("0", "-1", "nan", "inf", "-inf"):
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(ci.main(["--sha", SHA, option + "=" + value]), 2)
        with contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(ci.main(["--sha", "invalid", "--json"]), 2)
        self.assertEqual(json.loads(output.getvalue())["status"], "error")
        with patch.object(ci, "wait", return_value=(0, dict(status="green", reason="ok",
                sha=SHA, head=SHA, failures=[], counts={"failures": 0}))) as waiter:
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(ci.main(["--sha", SHA, "--interval", "1"]), 0)
            self.assertEqual(waiter.call_args.args[-1], 5)

    def test_real_cli_with_stub_gh(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as temp:
            stub = Path(temp) / "gh"
            stub.write_text("#!" + sys.executable + "\nimport json, sys\n"
                            "assert sys.argv[1] == 'api'\n"
                            "if '/check-runs?' in sys.argv[-1]:\n"
                            "    print(json.dumps({'total_count': 1, 'check_runs': ["
                            + repr(check(conclusion="failure")) + "]}))\n"
                            "else:\n"
                            "    print(json.dumps({'total_count': 0, 'workflow_runs': [], 'statuses': []}))\n")
            stub.chmod(0o700)
            result = subprocess.run([sys.executable, str(Path(ci.__file__)), "--sha", SHA,
                                     "--json", "--timeout", "2"], capture_output=True,
                                    text=True, timeout=5, env={**os.environ,
                                    "PATH": temp + os.pathsep + os.environ.get("PATH", "")})
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertEqual(len(result.stdout.splitlines()), 1)
            self.assertEqual(json.loads(result.stdout)["status"], "red")


if __name__ == "__main__":
    unittest.main()
