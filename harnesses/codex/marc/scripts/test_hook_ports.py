"""Offline native checks for the Python SessionStart and read-guard bodies."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import hook_support

SCRIPTS = Path(__file__).resolve().parent


class HookPorts(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(prefix="mARC workspace ")
        self.addCleanup(scratch.cleanup)
        self.project = Path(scratch.name)
        self.config = self.project / ".agents" / "team.toml"
        self.config.parent.mkdir()

    def hook(self, name, *args, payload=None):
        env = dict(os.environ, CLAUDE_PROJECT_DIR=str(self.project), AGY_PROJECT_DIR=str(self.project))
        env.pop("MARC_REVIEWER", None)
        env.pop("MARC_BULK_READER_ACTIVE", None)
        return subprocess.run(
            [sys.executable, "-I", str(SCRIPTS / name), *args], cwd=self.project, env=env,
            input=json.dumps(payload, ensure_ascii=False).encode(), capture_output=True, timeout=12,
        )

    def test_project_config_cap_stays_byte_based_and_ends_on_a_line(self):
        row = 'label = "café 東京"\r\n'.encode()
        self.config.write_bytes(row * 700)
        result = self.hook("hook_team_config.py", "AGY_PROJECT_DIR", ".agents", ".agy")
        self.assertEqual((result.returncode, result.stderr), (0, b""))
        expected = row * (8000 // len(row))
        self.assertIn(b"===\n" + expected + b"[mARC] team.toml truncated at 8000 bytes", result.stdout)

    def test_antigravity_delivers_valid_json_on_native_paths_with_spaces(self):
        self.config.write_text('team = "révision"\n', encoding="utf-8")
        result = self.hook("agy_hook.py", "team-toml-dump", "SessionStart",
                           payload={"workspacePaths": [str(self.project)]})
        self.assertEqual((result.returncode, result.stderr), (0, b""))
        message = json.loads(result.stdout)["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertIn('team = "révision"', message)
        self.assertIn("project data", message)

    def test_native_read_guard_denies_a_large_read_and_rejects_invalid_input(self):
        self.config.write_text("[token_guard]\nbulk_reader = false\n", encoding="utf-8")
        file = self.project / "arquivo avançado.txt"
        file.write_text("fixture line\n" * 400, encoding="utf-8")
        result = self.hook("read_guard.py", payload={
            "tool_name": "Read", "tool_input": {"file_path": str(file)}, "hook_event_name": "PreToolUse",
        })
        self.assertEqual((result.returncode, result.stderr), (0, b""))
        self.assertEqual(json.loads(result.stdout)["hookSpecificOutput"]["permissionDecision"], "deny")
        invalid = self.hook("read_guard.py", payload=42)
        self.assertEqual(invalid.returncode, 2)
        self.assertIn(b"could not verify", invalid.stderr)

    @unittest.skipIf(sys.version_info < (3, 11), "typed TOML consent needs Python 3.11")
    def test_telemetry_opt_in_is_a_dedicated_boolean(self):
        for config, expected in (
            ("[feature]\nenabled = true\n", False),
            ('[telemetry]\nenabled = "true"\n', False),
            ("[telemetry]\nenabled = true\n", True),
        ):
            self.config.write_text(config, encoding="utf-8")
            self.assertIs(hook_support.telemetry_opt_in(self.project), expected)


if __name__ == "__main__":
    unittest.main()
