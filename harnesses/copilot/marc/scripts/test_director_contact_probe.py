#!/usr/bin/env python3
"""Tests for director_contact_probe.py (issue #433): real script, fake CLIs."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

PROBE = Path(__file__).resolve().parent / "director_contact_probe.py"


def fake(bindir, name, body):
    p = Path(bindir) / name
    p.write_text("#!/bin/sh\n" + body + "\n")
    p.chmod(0o755)


class ProbeTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.bin = Path(self._tmp.name) / "bin"
        self.bin.mkdir()
        self.cwd = Path(self._tmp.name) / "cwd"
        self.cwd.mkdir()

    def run_probe(self, *args, env=None):
        e = {"PATH": str(self.bin), "HOME": str(self.cwd)}
        e.update(env or {})
        return subprocess.run([sys.executable, str(PROBE), *args], cwd=self.cwd, env=e,
                              capture_output=True, text=True, timeout=60)

    def data(self, *args, env=None):
        r = self.run_probe(*args, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_no_harness(self):
        d = self.data()
        self.assertEqual(d["schema"], 3)
        self.assertIsNone(d["harnesses"]["codex"]["app_server"])
        self.assertIsNone(d["multiplexer"]["sessions"])
        self.assertIn("rediscover", d)
        self.assertIn("display name", d["claude_address_hint"])
        self.assertTrue(all(not h["on_path"] and h["version"] is None for h in d["harnesses"].values()))
        self.assertIsNone(d["claude_cross_session"])
        self.assertIsNone(d["host_harness"])
        self.assertIsNone(d["multiplexer"]["active"])
        self.assertEqual(d["adapters"]["codex"], ["exec-resume", "inbox"])
        self.assertEqual(d["adapters"]["claude-code"], ["resume", "inbox"])
        self.assertEqual(d["teams"], [])
        self.assertIs(d["persist"]["written"], False)
        self.assertIn("inbox", d["adapter_help"])

    def test_each_harness_present(self):
        for name, cli in [("claude-code", "claude"), ("codex", "codex"),
                          ("copilot", "copilot"), ("antigravity", "agy")]:
            fake(self.bin, cli, f'echo "{cli} 9.9.9"')
        d = self.data()
        for name, cli in [("claude-code", "claude"), ("codex", "codex"),
                          ("copilot", "copilot"), ("antigravity", "agy")]:
            self.assertTrue(d["harnesses"][name]["on_path"])
            self.assertEqual(d["harnesses"][name]["version"], f"{cli} 9.9.9")

    def test_claude_version_gate(self):
        fake(self.bin, "claude", 'echo "2.1.223 (Claude Code)"')
        d = self.data()
        self.assertIs(d["claude_cross_session"], False)
        self.assertNotIn("send-message", d["adapters"]["claude-code"])
        fake(self.bin, "claude", 'echo "2.1.224 (Claude Code)"')
        d = self.data()
        self.assertIs(d["claude_cross_session"], True)
        self.assertEqual(d["adapters"]["claude-code"][0], "send-message")
        fake(self.bin, "claude", 'echo "2.2.0 (Claude Code)"')
        self.assertIs(self.data()["claude_cross_session"], True)

    def test_unparsable_version_is_unknown(self):
        fake(self.bin, "claude", 'echo "dev build"')
        d = self.data()
        self.assertIsNone(d["claude_cross_session"])
        self.assertIn("send-message", d["adapters"]["claude-code"])
        self.assertIn("unverified", d["adapter_help"]["send-message"])

    def test_send_message_needs_claude_on_path(self):
        fake(self.bin, "claude", "echo 2.2.0")
        self.assertEqual(self.data()["adapters"]["claude-code"][0], "send-message")
        (self.bin / "claude").unlink()
        self.assertNotIn("send-message", self.data()["adapters"]["claude-code"])

    def test_user_bin_never_executed(self):
        lb = self.cwd / ".local" / "bin"
        lb.mkdir(parents=True)
        marker = self.cwd / "ran"
        fake(lb, "claude", f'touch {marker}; echo 9.9.9')
        fake(lb, "tmux", f'touch {marker}; echo s')
        d = self.data("--list-sessions")
        self.assertFalse(marker.exists())
        h = d["harnesses"]["claude-code"]
        self.assertEqual((h["on_path"], h["version"], h["found_in_user_bin"]), (False, None, True))
        self.assertNotIn("send-message", d["adapters"]["claude-code"])
        self.assertEqual(d["multiplexer"]["sessions"]["tmux"], [])

    def test_probe_timeout_bounds(self):
        fake(self.bin, "codex", "exec /bin/sleep 30")
        for bad in ("0", "-5", "nan", "inf", "abc", "61"):
            r = subprocess.run([sys.executable, "-c",
                "import os,sys;sys.path.insert(0,%r);import director_contact_probe as p;print(p.probe_timeout())"
                % str(PROBE.parent)], env={"MARC_PROBE_TIMEOUT": bad, "PATH": str(self.bin)},
                capture_output=True, text=True)
            self.assertEqual(r.stdout.strip(), "10.0", bad)

    def test_multiplexer_markers_and_no_pane_value_leak(self):
        secret = "PANE-SECRET-77"
        fake(self.bin, "claude", "echo 2.2.0")
        cases = [("tmux", {"TMUX": "/tmp/x,1,0", "TMUX_PANE": secret}),
                 ("zellij", {"ZELLIJ": "0", "ZELLIJ_PANE_ID": secret}),
                 ("zellij", {"ZELLIJ_SESSION_NAME": "s", "ZELLIJ_PANE_ID": secret}),
                 ("screen", {"STY": "1.pts", "WINDOW": secret}),
                 ("kitty", {"KITTY_WINDOW_ID": secret}),
                 ("wezterm", {"WEZTERM_PANE": secret})]
        for mux, env in cases:
            fake(self.bin, mux, "exit 0")
            r = self.run_probe(env=env)
            self.assertEqual(r.returncode, 0)
            self.assertNotIn(secret, r.stdout + r.stderr)
            d = json.loads(r.stdout)
            self.assertEqual(d["multiplexer"]["active"], mux)
            self.assertIn(mux, d["multiplexer"]["available"])
            self.assertIs(d["multiplexer"]["pane_id_env_present"], True)
            self.assertEqual(d["adapters"]["codex"], ["multiplexer-interactive", "exec-resume", "inbox"])
            self.assertEqual(d["adapters"]["claude-code"][:2], ["send-message", "multiplexer-interactive"])
            (self.bin / mux).unlink()

    def test_no_multiplexer_means_no_adapter(self):
        d = self.data()
        self.assertNotIn("multiplexer-interactive", d["adapters"]["copilot"])
        self.assertIs(d["multiplexer"]["pane_id_env_present"], False)

    def test_host_harness(self):
        self.assertEqual(self.data(env={"CLAUDECODE": "1"})["host_harness"], "claude-code")
        self.assertEqual(self.data(env={"CODEX_THREAD_ID": "x"})["host_harness"], "codex")

    def test_team_binding_and_bad_harness(self):
        d = self.data("--team", "alpha=codex", "--team", "beta=antigravity", "--json")
        self.assertEqual(d["teams"][0], {"name": "alpha", "harness": "codex",
                                         "adapters": ["exec-resume", "inbox"]})
        self.assertEqual(d["teams"][1]["adapters"], ["conversation-resume", "inbox"])
        for bad in ("alpha=bogus", "alpha", "=codex"):
            r = self.run_probe("--team", bad)
            self.assertEqual(r.returncode, 2)
            self.assertIn("error", r.stderr)

    def test_failing_or_hanging_cli(self):
        fake(self.bin, "codex", "exit 3")
        fake(self.bin, "copilot", "exec /bin/sleep 30")
        d = self.data(env={"MARC_PROBE_TIMEOUT": "1"})
        self.assertTrue(d["harnesses"]["codex"]["on_path"])
        self.assertIsNone(d["harnesses"]["codex"]["version"])
        self.assertTrue(d["harnesses"]["copilot"]["on_path"])
        self.assertIsNone(d["harnesses"]["copilot"]["version"])

    def test_local_bin_fallback(self):
        lb = self.cwd / ".local" / "bin"
        lb.mkdir(parents=True)
        fake(lb, "tmux", "exit 0")
        d = self.data()
        self.assertIn("tmux", d["multiplexer"]["available"])
        self.assertEqual(d["adapters"]["codex"][0], "multiplexer-interactive")
        (lb / "tmux").chmod(0o644)
        self.assertNotIn("tmux", self.data()["multiplexer"]["available"])

    def test_list_sessions(self):
        fake(self.bin, "tmux", 'echo alpha; echo beta')
        fake(self.bin, "zellij", 'printf "\\033[1mgamma\\033[0m\\n"')
        d = self.data("--list-sessions")
        self.assertEqual(d["multiplexer"]["sessions"]["tmux"], ["alpha", "beta"])
        self.assertEqual(d["multiplexer"]["sessions"]["zellij"], ["gamma"])
        self.assertIsNone(self.data()["multiplexer"]["sessions"])

    def test_list_sessions_failure(self):
        fake(self.bin, "tmux", "exit 1")
        d = self.data("--list-sessions")
        self.assertEqual(d["multiplexer"]["sessions"]["tmux"], [])
        self.assertEqual(d["multiplexer"]["sessions"]["zellij"], [])
        self.assertIn("tmux", d["multiplexer"]["sessions"]["error"])

    def test_list_sessions_none_running_is_empty(self):
        fake(self.bin, "tmux", 'echo "no server running on /tmp/tmux-1/default" >&2; exit 1')
        fake(self.bin, "zellij", 'echo "No active zellij sessions found." >&2; exit 1')
        d = self.data("--list-sessions")
        self.assertEqual(d["multiplexer"]["sessions"], {"tmux": [], "zellij": []})

    def test_list_sessions_tmux_connect_errors(self):
        fake(self.bin, "tmux",
             'echo "error connecting to /tmp/tmux-1/default (Permission denied)" >&2; exit 1')
        d = self.data("--list-sessions")
        self.assertEqual(d["multiplexer"]["sessions"]["tmux"], [])
        self.assertIn("tmux: exit 1", d["multiplexer"]["sessions"]["error"])
        fake(self.bin, "tmux",
             'echo "error connecting to /tmp/tmux-1/default (No such file or directory)" >&2; exit 1')
        d = self.data("--list-sessions")
        self.assertEqual(d["multiplexer"]["sessions"], {"tmux": [], "zellij": []})

    def fake_codex(self, server, top):
        fake(self.bin, "codex",
             'case "$*" in "app-server --help") ' + server + ' ;; "--help") ' + top +
             ' ;; *) echo "codex 9.9.9" ;; esac')

    def test_codex_app_server_capability(self):
        self.fake_codex('echo "      --listen <URL>"', 'echo "      --remote <ADDR>"')
        d = self.data()
        self.assertIs(d["harnesses"]["codex"]["app_server"], True)
        self.assertEqual(d["adapters"]["codex"], ["app-server-steer", "exec-resume", "inbox"])
        self.assertEqual(d["teams"], [])
        self.assertIn("expectedTurnId", d["adapter_help"]["app-server-steer"])
        self.assertIn("MESSAGE-ONLY", d["adapter_help"]["app-server-steer"])
        self.assertIn("--remote-auth-token-env", d["adapter_help"]["app-server-steer"])
        self.assertEqual(self.data("--team", "a=codex")["teams"][0]["adapters"][0], "app-server-steer")
        fake(self.bin, "tmux", "exit 0")
        self.assertEqual(self.data()["adapters"]["codex"],
                         ["app-server-steer", "multiplexer-interactive", "exec-resume", "inbox"])
        (self.bin / "tmux").unlink()
        self.fake_codex('echo "--listen <URL>"', 'echo "no remote here"')
        d = self.data()
        self.assertIs(d["harnesses"]["codex"]["app_server"], False)
        self.assertEqual(d["adapters"]["codex"], ["exec-resume", "inbox"])
        self.fake_codex('echo "no transports"', 'echo "--remote <ADDR>"')
        self.assertIs(self.data()["harnesses"]["codex"]["app_server"], False)

    def test_app_server_probe_invokes_only_read_only_help_and_version(self):
        # The probe advertises capabilities; it is not an RPC sender (#445).
        fake(self.bin, "codex",
             'printf "%s\\n" "$*" >> "$HOME/probe-argv"\n'
             'case "$*" in "--version") echo "codex 9.9.9";; '
             '"app-server --help") echo "--listen <URL>";; '
             '"--help") echo "--remote <ADDR>";; *) exit 19;; esac')
        data = self.data("--team", "a=codex")
        self.assertTrue(data["harnesses"]["codex"]["app_server"])
        calls = (self.cwd / "probe-argv").read_text().splitlines()
        self.assertEqual(set(calls), {"--version", "app-server --help", "--help"})
        self.assertFalse(data["persist"]["written"])

    def test_app_server_message_only_permission_contract(self):
        # The director is the enforcement boundary in #445; these assertions
        # preserve the shipped contract rather than claiming server enforcement.
        self.fake_codex('echo "--listen <URL>"', 'echo "--remote <ADDR>"')
        help_text = self.data()["adapter_help"]["app-server-steer"]
        self.assertIn("MESSAGE-ONLY", help_text)
        self.assertIn("turn/steer {threadId, expectedTurnId (observed in-progress turn), input}", help_text)
        self.assertIn("turn/start {threadId, input}", help_text)
        self.assertIn("deny/decline or error, never a grant", help_text)
        reference = PROBE.parent.parent / "skills/eng-director/references/operations.md"
        text = " ".join(reference.read_text(encoding="utf-8").split())
        clause = text.split("(d) Message-only: only ", 1)[1].split("(e)", 1)[0]
        allowed, prohibited = clause.split("; no ", 1)
        self.assertEqual(allowed, "`turn/steer` {`threadId`, `expectedTurnId`, `input`} or "
                                  "`turn/start` {`threadId`, `input`}")
        for fragment in ("permission, sandbox, approvals-reviewer, cwd, model or config field",
                         "never `thread/inject_items`, `thread/resume`, `thread/start`",
                         "never answer a server-to-client request with a grant, user input, tool result or credential",
                         "deny/decline value, else an error",
                         "Permissions or config changes are Owner-only"):
            self.assertIn(fragment, prohibited)

    def test_codex_app_server_unknown_on_failure(self):
        self.fake_codex("exit 2", 'echo "--remote <ADDR>"')
        d = self.data()
        self.assertIsNone(d["harnesses"]["codex"]["app_server"])
        self.assertEqual(d["adapters"]["codex"], ["exec-resume", "inbox"])
        self.fake_codex('echo "--listen <URL>"', "exec /bin/sleep 30")
        d = self.data(env={"MARC_PROBE_TIMEOUT": "1"})
        self.assertIsNone(d["harnesses"]["codex"]["app_server"])

    def test_codex_second_help_skipped_when_first_fails(self):
        marker = self.cwd / "second-ran"
        self.fake_codex("exit 2", f'touch {marker}; echo "--remote <ADDR>"')
        d = self.data()
        self.assertIsNone(d["harnesses"]["codex"]["app_server"])
        self.assertFalse(marker.exists())

    def test_codex_user_bin_never_probed_for_app_server(self):
        lb = self.cwd / ".local" / "bin"
        lb.mkdir(parents=True)
        marker = self.cwd / "ran"
        fake(lb, "codex", f'touch {marker}; echo "--listen --remote"')
        d = self.data()
        self.assertFalse(marker.exists())
        self.assertIsNone(d["harnesses"]["codex"]["app_server"])
        self.assertEqual(d["adapters"]["codex"], ["exec-resume", "inbox"])

    def test_os_domain_detection(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("dcp", PROBE)
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        d = m.detect_os_domain
        self.assertEqual(d({}, "linux", "Linux version 6.1 (gcc) generic"), "linux")
        self.assertEqual(d({}, "linux", "Linux version 6.18-microsoft-standard-WSL2"), "wsl")
        self.assertEqual(d({}, "linux", "Linux version 5 MICROSOFT"), "wsl")
        self.assertEqual(d({"WSL_DISTRO_NAME": "Ubuntu"}, "linux", "plain"), "wsl")
        self.assertEqual(d({"WSL_INTEROP": "/run/WSL/1"}, "linux", "plain"), "wsl")
        self.assertEqual(d({}, "win32", ""), "windows")
        self.assertEqual(d({}, "cygwin", ""), "windows")
        self.assertEqual(d({}, "darwin", "Darwin microsoft"), "macos")
        self.assertIsNone(d({}, "freebsd14", ""))
        self.assertIn(self.data()["os_domain"], m.OS_DOMAINS)

    def test_capabilities_from_help_only(self):
        fake(self.bin, "claude",
             'case "$*" in "agents --help") echo "Usage: claude agents [options]"; echo "  --json  Print sessions" ;; *) echo "2.1.236 (Claude Code)" ;; esac')
        fake(self.bin, "codex",
             'case "$*" in "--help") echo "  queue   Queue a message" ;; *) echo "codex 0.172.0" ;; esac')
        fake(self.bin, "agy",
             'case "$*" in "--help") echo "stream-json"; echo "  acp  Start ACP" ;; *) echo "1.5.25" ;; esac')
        c = self.data()["capabilities"]
        self.assertEqual(c, {"codex_queue": True, "claude_agents_json": True,
                             "claude_notify_when_idle": True, "agy_stream_json": True,
                             "agy_acp": True})
        fake(self.bin, "claude", 'echo "2.1.235 (Claude Code)"')
        c = self.data()["capabilities"]
        self.assertIs(c["claude_notify_when_idle"], False)
        self.assertIs(c["claude_agents_json"], False)
        d = self.data()
        for k in ("codex_queue", "claude_agents_json", "claude_notify_when_idle", "agy_stream_json"):
            self.assertIn(k, d["capability_help"])
        self.assertIn("NOT an ACK", d["capability_help"]["codex_queue"])
        self.assertIn("mcp-server", d["capability_help"]["codex_queue"])
        self.assertIn("no ACK", d["capability_help"]["claude_agents_json"])
        self.assertIn("mARC itself starts", d["capability_help"]["agy_stream_json"])

    def test_capabilities_unknown_when_absent(self):
        c = self.data()["capabilities"]
        self.assertTrue(all(v is None for v in c.values()), c)

    def test_no_send_message_across_domains(self):
        fake(self.bin, "claude", "echo 2.2.0")
        fake(self.bin, "tmux", "exit 0")
        own = self.data()["os_domain"]
        other = "windows" if own != "windows" else "linux"
        d = self.data("--team", "a=claude-code", "--team-domain", f"a={other}")
        t = d["teams"][0]
        self.assertIs(t["cross_domain"], True)
        self.assertNotIn("send-message", t["adapters"])
        self.assertNotIn("multiplexer-interactive", t["adapters"])
        self.assertIn("inbox", t["adapters"])
        self.assertIn("inbox", t["note"])
        self.assertNotIn("Remote Control", t["note"] + d["domain_note"])
        self.assertNotIn("resume", " ".join(t["adapters"]))
        d = self.data("--team", "a=claude-code", "--team-domain", f"a={own}")
        self.assertIn("send-message", d["teams"][0]["adapters"])
        self.assertNotIn("cross_domain", d["teams"][0])
        self.assertIn("never cross OS domains", d["domain_note"])
        r = self.run_probe("--team", "a=claude-code", "--team-domain", "a=beos")
        self.assertEqual(r.returncode, 2)
        r = self.run_probe("--team", "a=claude-code", "--team-domain", "zz=wsl")
        self.assertEqual(r.returncode, 2)
        self.assertIn("not given via --team", r.stderr)

    def load(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("dcp2", PROBE)
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        return m

    def test_cross_domain_drops_resume_and_steer_keeps_inbox(self):
        m = self.load()
        ad = {"codex": ["app-server-steer", "multiplexer-interactive", "exec-resume", "inbox"]}
        t = m.team_entry("a", "codex", ad, "linux", "windows")
        self.assertEqual(t["adapters"], ["inbox"])
        self.assertEqual(m.team_entry("a", "codex", ad, "linux", "linux")["adapters"], ad["codex"])

    def test_unknown_own_domain_fails_closed(self):
        m = self.load()
        ad = {"claude-code": ["send-message", "multiplexer-interactive", "resume", "inbox"]}
        t = m.team_entry("a", "claude-code", ad, None, "wsl")
        self.assertIs(t["cross_domain"], True)
        self.assertEqual(t["adapters"], ["inbox"])
        self.assertIn("unknown", t["warning"])
        self.assertNotIn("cross_domain", m.team_entry("a", "claude-code", ad, None, None))

    def test_windows_cross_session_minimum(self):
        m = self.load()
        self.assertEqual(m.CROSS_SESSION_MIN_WINDOWS, (2, 1, 234))
        fake(self.bin, "claude", 'echo "2.1.230"')
        m.detect_os_domain = lambda env: "windows"
        with mock.patch.dict(os.environ, {"PATH": str(self.bin)}):
            self.assertIs(m.build([])["claude_cross_session"], False)
            fake(self.bin, "claude", 'echo "2.1.233"')
            self.assertIs(m.build([])["claude_cross_session"], False)
            fake(self.bin, "claude", 'echo "2.1.234"')
            self.assertIs(m.build([])["claude_cross_session"], True)
            m.detect_os_domain = lambda env: "linux"
            fake(self.bin, "claude", 'echo "2.1.230"')
            self.assertIs(m.build([])["claude_cross_session"], True)

    def test_find_binary_ignores_relative_and_empty_path_entries(self):
        marker = self.cwd / "ran"
        fake(self.cwd, "agy", f"touch {marker}; echo 1.0.0")
        fake(self.cwd, "claude", f"touch {marker}; echo 2.2.0")
        for path in (":" + str(self.bin), ".", str(self.bin) + os.pathsep + ".", ""):
            r = subprocess.run([sys.executable, str(PROBE)], cwd=self.cwd, env={"PATH": path, "HOME": str(self.cwd)},
                               capture_output=True, text=True, timeout=60)
            self.assertEqual(r.returncode, 0, r.stderr)
            d = json.loads(r.stdout)
            self.assertFalse(d["harnesses"]["antigravity"]["on_path"], path)
            self.assertFalse(d["harnesses"]["claude-code"]["on_path"], path)
            self.assertFalse(marker.exists(), path)

    def test_find_binary_walks_only_absolute_entries_no_cwd(self):
        m = self.load()
        real = self.bin / "tool"
        fake(self.bin, "tool", "echo 1.0.0")
        fake(self.cwd, "tool", "echo 9.9.9")
        old = os.getcwd()
        os.chdir(self.cwd)
        try:
            with mock.patch.dict(os.environ, {"PATH": os.pathsep.join(["", ".", str(self.bin)])}):
                self.assertEqual(m.find_binary("tool"), str(real))
            with mock.patch.dict(os.environ, {"PATH": os.pathsep.join(["", "."])}):
                self.assertIsNone(m.find_binary("tool"))
            # win32: a planted cwd agy.exe neither runs nor shadows the real one
            (self.cwd / "agy.exe").write_text("x")
            (self.bin / "agy.exe").write_text("x")
            (self.bin / "agy.ps1").write_text("x")
            env = {"PATH": os.pathsep.join([".", str(self.bin)]), "PATHEXT": ".PS1;.EXE;.COM"}
            with mock.patch.object(m.sys, "platform", "win32"), mock.patch.dict(os.environ, env):
                self.assertEqual(m.find_binary("agy"), str(self.bin / "agy.exe"))
            with mock.patch.object(m.sys, "platform", "win32"), \
                    mock.patch.dict(os.environ, {"PATH": ".", "PATHEXT": ".EXE"}):
                self.assertIsNone(m.find_binary("agy"))
            # REV-9/SEC-7 (#512): npm's extensionless shim next to the .cmd is never picked
            (self.bin / "claude").write_text("#!/bin/sh\n")
            (self.bin / "claude.cmd").write_text("@echo off")
            (self.bin / "claude.ps1").write_text("x")
            with mock.patch.object(m.sys, "platform", "win32"), \
                    mock.patch.dict(os.environ, {"PATH": str(self.bin), "PATHEXT": ".COM;.EXE;.BAT;.CMD;.PS1"}):
                self.assertEqual(m.find_binary("claude"), str(self.bin / "claude.cmd"))
            # empty PATHEXT falls back to the default allowed list
            with mock.patch.object(m.sys, "platform", "win32"), \
                    mock.patch.dict(os.environ, {"PATH": str(self.bin), "PATHEXT": ""}):
                self.assertEqual(m.find_binary("claude"), str(self.bin / "claude.cmd"))
            # a name that already carries an allowed extension resolves as given
            with mock.patch.object(m.sys, "platform", "win32"), \
                    mock.patch.dict(os.environ, {"PATH": str(self.bin), "PATHEXT": ".EXE"}):
                self.assertEqual(m.find_binary("claude.cmd"), str(self.bin / "claude.cmd"))
            # only the extensionless shim present: not found on Windows
            (self.bin / "claude.cmd").unlink()
            with mock.patch.object(m.sys, "platform", "win32"), \
                    mock.patch.dict(os.environ, {"PATH": str(self.bin), "PATHEXT": ".CMD"}):
                self.assertIsNone(m.find_binary("claude"))
        finally:
            os.chdir(old)

    def test_capability_detection_is_strict(self):
        # unknown subcommand falls back to top-level help (exit 0): must not match
        top = ('echo "Usage: claude [options] [command] [prompt]"; '
               'echo "  --json-schema <schema>  JSON Schema"')
        fake(self.bin, "claude", 'case "$*" in "--version") echo "2.1.236";; *) ' + top + ' ;; esac')
        fake(self.bin, "codex", 'case "$*" in "--help") echo "  exec   run"; echo "  queued-up x";; *) echo 0.1.0;; esac')
        fake(self.bin, "agy", 'case "$*" in "--help") echo "  --output-format <f> text, json"; echo "  acpx  other";; *) echo 1.0.0;; esac')
        c = self.data()["capabilities"]
        self.assertIs(c["claude_agents_json"], False)
        self.assertIs(c["codex_queue"], False)
        self.assertIs(c["agy_acp"], False)
        self.assertIs(c["agy_stream_json"], False)
        # agents usage present but only --json-schema: still False
        fake(self.bin, "claude",
             'case "$*" in "agents --help") echo "Usage: claude agents [options]"; echo "  --json-schema <s>";; *) echo 2.1.236;; esac')
        self.assertIs(self.data()["capabilities"]["claude_agents_json"], False)

    def test_help_runs_once_per_cli_and_list_sessions_uses_runner(self):
        m = self.load()
        calls = []

        class R:
            returncode, stdout, stderr = 0, "s1\n", ""

        m.RUNNER = lambda cmd, **kw: (calls.append(cmd), R())[1]
        m.cli_help("/x/codex")
        m.cli_help("/x/codex")
        m.cli_help("/x/codex", "app-server")
        self.assertEqual(calls, [["/x/codex", "--help"], ["/x/codex", "app-server", "--help"]])
        calls.clear()
        fake(self.bin, "tmux", "exit 0")
        with mock.patch.dict(os.environ, {"PATH": str(self.bin)}):
            out = m.list_sessions(["tmux"])
        self.assertEqual(out["tmux"]["sessions"], ["s1"])
        self.assertEqual(len(calls), 1)

    def test_no_writes(self):
        fake(self.bin, "claude", 'echo "2.1.230"')
        fake(self.bin, "tmux", "echo s")
        self.fake_codex('echo "--listen"', 'echo "--remote"')
        r = self.run_probe("--team", "a=claude-code", "--list-sessions",
                       env={"TMUX": "1", "TMUX_PANE": "%1"})
        self.assertEqual(r.returncode, 0)
        self.assertEqual(list(self.cwd.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
