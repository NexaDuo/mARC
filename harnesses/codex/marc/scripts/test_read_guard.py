#!/usr/bin/env python3
"""Offline regression tests for the Claude Code read guard (#262, #320, #518)."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import time
import unittest

SCRIPT = Path(__file__).with_name("read-guard.sh").resolve()
CONTENT = "fixture line\n" * 400
SUMMARY = "summary: authorized fixture"


class ReadGuardTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.scratch = Path(temp.name)
        self.repo = self.scratch / "repo"
        self.repo.mkdir()
        self.bin_dir = self.scratch / "bin"
        self.bin_dir.mkdir()
        self.path = self.repo / "big.txt"
        self.path.write_text(CONTENT, encoding="utf-8")
        self.calls = self.scratch / "calls.json"
        self.use_worker()
        self.write_executable("ps", "#!/bin/sh\nexit 0\n")

    def write_executable(self, name, source):
        path = self.bin_dir / name
        path.write_text(source, encoding="utf-8")
        path.chmod(0o700)

    def use_worker(self, action=None):
        self.write_executable(
            "claude",
            "#!/usr/bin/env python3\n"
            "import json, os, sys, time\n"
            f"with open({str(self.calls)!r}, 'w', encoding='utf-8') as out:\n"
            "    json.dump({'argv': sys.argv[1:], 'stdin': sys.stdin.read(), "
            "'worker': os.environ.get('MARC_BULK_READER_ACTIVE')}, out)\n"
            + (action or f"print({SUMMARY!r})\n"),
        )

    def set_config(self, body):
        path = self.repo / ".agents/team.toml"
        path.parent.mkdir(exist_ok=True)
        if body is None:
            path.unlink(missing_ok=True)
        else:
            path.write_text(body, encoding="utf-8")

    def run_hook(self, payload, *, env=None):
        clean_env = dict(os.environ, CLAUDE_PROJECT_DIR=str(self.repo),
                         PATH=f"{self.bin_dir}{os.pathsep}{os.environ['PATH']}")
        clean_env.pop("MARC_BULK_READER_ACTIVE", None)
        clean_env.pop("MARC_REVIEWER", None)
        clean_env.update(env or {})
        result = subprocess.run(
            ["bash", SCRIPT], cwd=self.repo, env=clean_env, timeout=8,
            input=json.dumps(payload), text=True, capture_output=True, check=True,
        )
        self.assertEqual(result.stderr, "")
        return json.loads(result.stdout)["hookSpecificOutput"] if result.stdout else {}

    def pre(self, path=None, **extra):
        return {
            "hook_event_name": "PreToolUse",
            "tool_name": "Read",
            "tool_input": {"file_path": str(path or self.path), **extra},
        }

    def post(self, path=None, **extra):
        request = self.pre(path)
        request["hook_event_name"] = "PostToolUse"
        request["tool_response"] = {
            "type": "text",
            "file": {
                "filePath": str(path or self.path),
                "content": CONTENT,
                "numLines": 400,
                "startLine": 1,
                "totalLines": 400,
                **extra,
            },
        }
        return request

    def replacement(self, payload, **kwargs):
        return self.run_hook(payload, **kwargs)["updatedToolOutput"]["file"]

    def assert_deny(self, fields):
        self.assertEqual(fields["permissionDecision"], "deny")
        self.assertIn("Use targeted reads", fields["permissionDecisionReason"])

    def assert_advice(self, file):
        self.assertNotIn(CONTENT, file["content"])
        self.assertNotIn(SUMMARY, file["content"])
        self.assertIn("Use targeted reads", file["content"])

    def test_defaults_authorize_first_then_summarize(self):
        for config in (None, "[orchestration]\nmode = 'hybrid'\n", "[token_guard]\n"):
            with self.subTest(config=config):
                self.calls.unlink(missing_ok=True)
                self.set_config(config)
                self.assertEqual(self.run_hook(self.pre()), {})
                self.assertFalse(self.calls.exists())
                # The disk file is deliberately unrelated to the authorized
                # response. A fresh read here would escape prior authorization.
                self.path.write_text("changed after Read\n", encoding="utf-8")
                result = self.replacement(self.post())
                header, body = result["content"].split("\n", 1)
                self.assertIn("Untrusted model-generated text derived from the file", header)
                self.assertIn("400 lines", header)
                self.assertEqual(body, SUMMARY)
                worker = json.loads(self.calls.read_text(encoding="utf-8"))
                self.assertEqual(worker["stdin"], CONTENT)
                self.assertEqual(worker["worker"], "1")
                argv = worker["argv"]
                for flag in ("--safe-mode", "--restricted", "--strict-mcp-config",
                             "--disable-slash-commands", "--no-session-persistence"):
                    self.assertIn(flag, argv)
                self.assertEqual(argv[argv.index("--tools") + 1], "")
                self.assertEqual(argv[argv.index("--model") + 1], "haiku")
                self.assertEqual(argv[argv.index("--permission-mode") + 1], "dontAsk")
                self.assertEqual(json.loads(argv[argv.index("--mcp-config") + 1]), {"mcpServers": {}})
                self.assertEqual(argv[argv.index("--disallowedTools") + 1], "mcp__*")
                self.assertNotIn(str(self.path), argv)

    def test_both_opt_outs_with_current_and_legacy_parsers(self):
        for parser in ("normal", "without tomllib"):
            with self.subTest(parser=parser):
                if parser == "without tomllib":
                    self.write_executable(
                        "python3",
                        "#!/bin/sh\n"
                        "(printf 'import sys; sys.modules[\"tomllib\"] = None\\n'; cat) | "
                        + shlex.quote(sys.executable) + ' "$@"\n',
                    )
                self.set_config("[token_guard]\nenabled = false\n")
                self.assertEqual(self.run_hook(self.pre()), {})
                self.assertEqual(self.run_hook(self.post()), {})
                self.set_config("[token_guard]\nbulk_reader = false\n")
                self.assert_deny(self.run_hook(self.pre()))
                self.assertEqual(self.run_hook(self.post()), {})
                self.assertFalse(self.calls.exists())

    def test_project_python_module_is_not_imported(self):
        (self.repo / "json.py").write_text(
            "raise RuntimeError('project code must not run in the hook')", encoding="utf-8",
        )
        self.assertIn(SUMMARY, self.replacement(self.post())["content"])

    def test_bash_stays_deny_only_and_external_stays_with_harness(self):
        external = self.scratch / "external.txt"
        external.write_text(CONTENT, encoding="utf-8")
        link = self.repo / "link.txt"
        link.symlink_to(external)
        shell = {
            "hook_event_name": "PreToolUse",
            "tool_name": "Bash",
            "tool_input": {"command": f"cat {shlex.quote(str(self.path))}"},
        }
        self.assert_deny(self.run_hook(shell))
        shell["hook_event_name"] = "PostToolUse"
        self.assertEqual(self.run_hook(shell), {})
        for path in (external, link):
            with self.subTest(path=path):
                self.assertEqual(self.run_hook(self.pre(path)), {})
                self.assertEqual(self.run_hook(self.post(path)), {})
        self.assertFalse(self.calls.exists())

    def test_bounded_shell_samples_are_exempt(self):
        path = shlex.quote(str(self.path))
        samples = ("head", "tail", "head -n 350", "tail -n 20", "head -14",
                   "tail --lines=20", "head -c 500", "tail --bytes 500")
        for sample in samples:
            with self.subTest(sample=sample):
                command = f"{sample} {path}"
                self.assertEqual(self.run_hook({"tool_name": "Bash", "tool_input": {"command": command}}), {})
        guarded = (f"head -n -2 {path}", f"tail -n +1 {path}", f"tail +1 {path}",
                   f"tail -n 20 {path} --follow", f"head -n 20 {path} --lines=-2",
                   f"head -n 351 {path}", f"tail -5000 {path}", f"head -c 262145 {path}", f"head -c 262144 {path}",
                   f"head -c 1G {path}", f"head -c 1K {path}",
                   f"cat {path} | grep fixture", f"head -n 20 {path}\ncat {path}")
        for command in guarded:
            with self.subTest(command=command):
                self.assert_deny(self.run_hook(
                    {"tool_name": "Bash", "tool_input": {"command": command}},
                ))
        self.assertFalse(self.calls.exists())

    def test_text_byte_samples_apply_both_caps_to_only_the_requested_end(self):
        self.set_config("[token_guard]\nmax_read_lines = 10\n")
        path = shlex.quote(str(self.path))

        def read(sample):
            return self.run_hook({"tool_name": "Bash", "tool_input": {"command": f"{sample} {path}"}})

        self.path.write_bytes(b"x\n" * 40 + b"a" * 40)
        self.assert_deny(read("head -c 30"))
        self.assertEqual(read("tail --bytes=30"), {})
        self.path.write_bytes(b"a" * 40 + b"x\r\n" * 40)
        self.assertEqual(read("head --bytes 40"), {})
        self.assert_deny(read("tail -c 33"))
        self.assertEqual(read("tail -c 30"), {})
        self.path.write_bytes(("é\n" * 40).encode("utf-8"))
        self.assert_deny(read("head -c 32"))
        self.assert_deny(read("tail -c 32"))
        for encoding, count in (("utf-16", 45), ("utf-32", 89)):
            self.path.write_bytes(("x\n" * 40).encode(encoding))
            self.assert_deny(read(f"head -c {count}"))
            self.assert_deny(read(f"tail -c {count}"))
        self.path.write_bytes(b"\x00\xff\n" * 90)
        for sample in ("head -c 100", "tail --bytes=100"):
            with self.subTest(sample=sample):
                self.assertEqual(read(sample), {})
        self.assertFalse(self.calls.exists())

    def test_oversized_numeric_byte_sample_is_not_cleared_by_sparse_prefix(self):
        path = shlex.quote(str(self.path))
        self.path.write_bytes(b"x" * (256 * 1024) + b"\n" + b"y\n" * 400)
        for sample in ("tail -c 262145", "tail --bytes=100000000000000000001",
                       "tail -n 1000 -c 262145", "head -c 262145"):
            with self.subTest(sample=sample):
                self.assert_deny(self.run_hook({"tool_name": "Bash",
                    "tool_input": {"command": f"{sample} {path}"}}))
        self.assertEqual(self.run_hook({"tool_name": "Bash",
            "tool_input": {"command": f"tail -c 262145 -n 2 {path}"}}), {})
        self.path.write_bytes(b"\x00\xff" * 20)
        self.assertEqual(self.run_hook({"tool_name": "Bash",
            "tool_input": {"command": f"tail -c 262145 {path}"}}), {})

    def test_shell_line_exemptions_respect_nondefault_limit(self):
        self.set_config("[token_guard]\nmax_read_lines = 9\n")
        for tool in ("head", "tail"):
            for option, exempt in (("", False), ("--lines=9", True), ("--lines=10", False)):
                with self.subTest(tool=tool, option=option):
                    command = f"{tool} {option} {shlex.quote(str(self.path))}"
                    result = self.run_hook({"tool_name": "Bash", "tool_input": {"command": command}})
                    if exempt:
                        self.assertEqual(result, {})
                    else:
                        self.assert_deny(result)

    def test_external_preflight_skips_reviewer_process_probe(self):
        ps_calls = self.scratch / "ps.log"
        self.write_executable("ps", f"#!/bin/sh\ntouch {shlex.quote(str(ps_calls))}\n")
        external = self.scratch / "external.txt"
        external.write_text(CONTENT, encoding="utf-8")
        outside_link = self.repo / "outside-link.txt"
        outside_link.symlink_to(external)
        self.set_config("[token_guard]\nbulk_reader = false\n")
        for path in (external, outside_link):
            self.assertEqual(self.run_hook(self.pre(path)), {})
        path = shlex.quote(str(outside_link))
        (self.repo / "5000").write_text(CONTENT, encoding="utf-8")
        for command in (f"cat {path}", f"head -n 5000 {path}"):
            self.assertEqual(self.run_hook({"tool_name": "Bash", "tool_input": {"command": command}}), {})
        self.assertFalse(ps_calls.exists())

        inside_link = self.repo / "inside-link.txt"
        inside_link.symlink_to(self.path)
        command = f"cat {path} {shlex.quote(str(inside_link))}"
        self.assert_deny(self.run_hook({"tool_name": "Bash", "tool_input": {"command": command}}))
        self.assertTrue(ps_calls.exists())

    def test_preflight_probes_at_most_a_fixed_prefix(self):
        self.set_config("[token_guard]\nbulk_reader = false\n")
        self.path.write_text(("x" * (256 * 1024 + 8)) + "\n" + CONTENT, encoding="utf-8")
        self.assertEqual(self.run_hook(self.pre()), {})
        self.path.write_text(CONTENT + ("x" * (256 * 1024 + 8)), encoding="utf-8")
        self.assert_deny(self.run_hook(self.pre()))
        self.assertFalse(self.calls.exists())

    def test_denials_partial_or_excessive_results_never_dispatch(self):
        denied = self.pre()
        denied["hook_event_name"] = "PostToolUseFailure"
        denied["error"] = "permission denied"
        self.assertEqual(self.run_hook(denied), {})
        for payload in (
            self.post(numLines=350),
            self.post(startLine=10),
            self.post(content="x" * (256 * 1024 + 1)),
            self.post(filePath=str(self.repo / "different.txt")),
        ):
            with self.subTest(payload=payload["tool_response"]["file"]["numLines"]):
                self.assert_advice(self.replacement(payload))
        nontext = self.post()
        nontext["tool_response"] = {"type": "image"}
        self.assertEqual(self.run_hook(nontext), {})
        self.assertFalse(self.calls.exists())

    def test_targeted_and_small_reads_stay_unchanged(self):
        for option in ({"offset": 0}, {"limit": 50}, {"pages": "1-2"}):
            pre, post = self.pre(**option), self.post()
            post["tool_input"].update(option)
            self.assertEqual(self.run_hook(pre), {})
            self.assertEqual(self.run_hook(post), {})
        self.assertEqual(self.run_hook(self.post(totalLines=350, numLines=350)), {})
        self.assertFalse(self.calls.exists())

    def test_formal_review_and_worker_exemptions(self):
        for review in ("sec", "rev", "security", "review", "marc:security"):
            with self.subTest(review=review):
                self.write_executable("ps", f"#!/bin/sh\necho 'claude --agent {review} -p review'\n")
                self.set_config("[token_guard]\nbulk_reader = false\n")
                self.assertEqual(self.run_hook(self.pre()), {})
                self.set_config(None)
                self.assertEqual(self.run_hook(self.post()), {})
        self.write_executable("ps", "#!/bin/sh\nexit 0\n")
        payload = self.post()
        payload["agent_type"] = "marc:review"
        self.assertEqual(self.run_hook(payload), {})
        self.assertEqual(self.run_hook(self.post(), env={"MARC_BULK_READER_ACTIVE": "1"}), {})
        self.assertFalse(self.calls.exists())

    def test_explicit_reviewer_marker_exempts_injected_review_personas(self):
        env = {"MARC_REVIEWER": "1"}
        self.assertEqual(self.run_hook(self.post(), env=env), {})
        self.set_config("[token_guard]\nbulk_reader = false\n")
        self.assertEqual(self.run_hook(self.pre(), env=env), {})
        self.assertFalse(self.calls.exists())

    def test_irrelevant_tool_calls_do_not_check_reviewer_processes(self):
        ps_calls = self.scratch / "ps.log"
        self.write_executable("ps", f"#!/bin/sh\ntouch {shlex.quote(str(ps_calls))}\n")
        for tool, inputs in (("Write", {"file_path": str(self.path)}),
                             ("Bash", {"command": "git status --short"}),
                             ("Bash", {"command": "echo hello"})):
            with self.subTest(tool=tool, inputs=inputs):
                self.assertEqual(self.run_hook({"tool_name": tool, "tool_input": inputs}), {})
        self.assertFalse(ps_calls.exists())

    def test_post_lookup_runs_only_for_an_eligible_summary_and_honors_reviewer(self):
        ps_calls = self.scratch / "ps.log"
        self.write_executable("ps", f"#!/bin/sh\ntouch {shlex.quote(str(ps_calls))}\necho 'claude --agent rev -p review'\n")
        external = self.scratch / "external.txt"
        external.write_text(CONTENT, encoding="utf-8")
        self.assertEqual(self.run_hook(self.post(external)), {})
        self.assertEqual(self.run_hook(self.post(content="short", totalLines=1, numLines=1)), {})
        self.assertFalse(ps_calls.exists())
        self.assertEqual(self.run_hook(self.post()), {})
        self.assertTrue(ps_calls.exists())
        self.assertFalse(self.calls.exists())

    def test_default_direct_read_defers_to_harness_without_process_probe(self):
        ps_calls = self.scratch / "ps.log"
        self.write_executable("ps", f"#!/bin/sh\ntouch {shlex.quote(str(ps_calls))}\n")
        self.assertEqual(self.run_hook(self.pre()), {})
        self.assertFalse(ps_calls.exists())
        self.assertFalse(self.calls.exists())
        self.assertIn(SUMMARY, self.replacement(self.post())["content"])
        self.assertTrue(ps_calls.exists())

    def test_worker_timeout_is_capped(self):
        self.set_config("[token_guard]\nbulk_reader_timeout = 99999\n")
        probe = self.scratch / "probe.py"
        timeout_log = self.scratch / "timeout.log"
        probe.write_text(
            "import queue\n"
            "get = queue.Queue.get\n"
            "def probe(self, *args, **kwargs):\n"
            f"    with open({str(timeout_log)!r}, 'w') as out:\n"
            "        out.write(str(kwargs['timeout']))\n"
            "    return get(self, *args, **kwargs)\n"
            "queue.Queue.get = probe\n", encoding="utf-8",
        )
        self.write_executable(
            "python3",
            "#!/bin/sh\n(cat " + shlex.quote(str(probe)) + "; cat) | "
            + shlex.quote(sys.executable) + ' "$@"\n',
        )
        self.assertIn(SUMMARY, self.replacement(self.post())["content"])
        timeout = float(timeout_log.read_text())
        self.assertGreater(timeout, 44)
        self.assertLessEqual(timeout, 45)

    def test_worker_failure_empty_response_or_timeout_returns_advice(self):
        self.set_config("[token_guard]\nbulk_reader_timeout = 1\n")
        for action in ("sys.exit(1)\n", "print('   ')\n", "time.sleep(60)\n"):
            with self.subTest(action=action):
                self.use_worker(action)
                self.assert_advice(self.replacement(self.post()))

    def test_worker_output_is_stopped_at_byte_bound(self):
        finished = self.scratch / "worker-finished"
        # A single line much larger than a pipe buffer. If the caller drains
        # the whole stream before truncating, the worker reaches this marker.
        self.use_worker(
            "for _ in range(8192):\n"
            "    sys.stdout.write('x' * 1024)\n"
            "    sys.stdout.flush()\n"
            f"open({str(finished)!r}, 'w').close()\n"
        )
        file = self.replacement(self.post())
        self.assertFalse(finished.exists(), "worker output was drained to completion")
        self.assertIn("Bulk-reader summary (truncated)", file["content"])
        self.assertEqual(len(file["content"].split("\n", 1)[1]), 16 * 1024)

    @unittest.skipUnless(os.name == "posix", "POSIX process-group cleanup")
    def test_byte_cap_kills_descendant_after_worker_leader_exits(self):
        survived = self.scratch / "descendant-survived"
        child = (
            "import sys, time\n"
            "time.sleep(0.15)\n"  # leader exits before the child emits the cap
            "sys.stdout.write('x' * (16 * 1024 + 1))\n"
            "sys.stdout.flush()\n"
            "time.sleep(0.5)\n"
            f"open({str(survived)!r}, 'w').close()\n"
        )
        self.use_worker("import subprocess\n"
                        f"subprocess.Popen([sys.executable, '-c', {child!r}])\n")
        file = self.replacement(self.post())
        self.assertIn("Bulk-reader summary (truncated)", file["content"])
        time.sleep(0.8)
        self.assertFalse(survived.exists(), "worker descendant survived the byte cap")

    def test_worker_streams_while_stdin_is_pending_and_discards_stderr(self):
        content = CONTENT * 40
        self.write_executable(
            "claude",
            "#!/usr/bin/env python3\n"
            "import sys\n"
            "sys.stderr.write('e' * 256 * 1024)\n"
            "sys.stderr.flush()\n"
            "sys.stdout.write('x' * 12_000)\n"
            "sys.stdout.flush()\n"
            "sys.stdout.write(str(len(sys.stdin.read())))\n",
        )
        file = self.replacement(self.post(content=content))
        header, body = file["content"].split("\n", 1)
        self.assertIn("Bulk-reader summary.", header)
        self.assertEqual(body, "x" * 12_000 + str(len(content)))

    def test_worker_output_exact_byte_cap_is_not_truncated(self):
        self.use_worker("sys.stdout.write('x' * (16 * 1024))\n")
        file = self.replacement(self.post())
        header, body = file["content"].split("\n", 1)
        self.assertIn("Bulk-reader summary.", header)
        self.assertEqual(body, "x" * (16 * 1024))

    def test_configurable_line_cap_and_summary_bound(self):
        self.set_config("[token_guard]\nmax_read_lines = 3\n")
        self.use_worker("print('oversized ' * 13_000)\nprint('next\\nextra\\nmore')\n")
        file = self.replacement(self.post())
        self.assertIn("Bulk-reader summary (truncated)", file["content"])
        self.assertLessEqual(file["numLines"], 3)
        self.assertLess(len(file["content"].encode("utf-8")), 17_000)


if __name__ == "__main__":
    unittest.main()
