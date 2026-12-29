#!/usr/bin/env python3
"""Test printed Windows scheduler commands with inert argv capture only."""
import base64
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import director_schedule as schedule


class SchedulePreviewTests(unittest.TestCase):
    def test_visible_arguments_match_the_encoded_preview(self):
        with patch.object(schedule, "SCRIPT", r"C:\Program Files\mARC\director_schedule.py"):
            preview = schedule.backend_lines(
                "s1", "/SC DAILY /ST 09:00", "schtasks", "UTC", r"C:\a b", r"C:\a%b\binding.json",
            )
        create = preview["install_argv"]
        self.assertEqual(create[:8], [
            "schtasks.exe", "/Create", "/TN", "marc-review-s1", "/SC", "DAILY", "/ST", "09:00",
        ])
        self.assertEqual(create[-2], "/TR")
        self.assertIn(r"C:\a%b\binding.json", create[-1])
        self.assertNotIn("local time", preview["install"])
        self.assertIn("local time", preview["note"])
        encoded = preview["install"].split()[-1]
        payload = base64.b64decode(encoded).decode("utf-16-le")
        self.assertIn(subprocess.list2cmdline(create[1:]), payload)

    def test_oversized_action_and_non_schedule_options_are_refused(self):
        with self.assertRaisesRegex(schedule.Refused, "262 characters"):
            schedule.backend_lines("s1", "/SC DAILY", "schtasks", "UTC", "x" * 270, "binding")
        for extra in ("/TR alt", "-s remote"):
            with self.assertRaisesRegex(schedule.Refused, "only scheduling options"):
                schedule.backend_lines("s1", f"/SC DAILY {extra}", "schtasks", "UTC", "state", "binding")

    @unittest.skipUnless(os.name == "nt", "requires native Windows shells")
    def test_cmd_and_powershell_preserve_inert_argv_and_exit_code(self):
        with tempfile.TemporaryDirectory(prefix="mARC argv ") as scratch:
            probe = Path(scratch) / "capture argv.py"
            probe.write_text(
                "import json, sys\nprint(json.dumps(sys.argv[1:]))\nsys.exit(7)\n",
                encoding="utf-8",
            )
            markers = [r'C:\state & data !caret^ %SystemRoot%\owner\'s.txt',
                       'nested "quoted" action', "非ASCII", ""]
            line = schedule._windows_command_preview([sys.executable, str(probe), *markers])
            for shell in (["cmd.exe", "/d", "/v:on", "/c"],
                          ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command"]):
                with self.subTest(shell=shell[0]):
                    # PowerShell's -Command wrapper otherwise maps a native
                    # nonzero exit to 1 instead of returning what the shell saw.
                    script = line if shell[0] == "cmd.exe" else line + "; exit $LASTEXITCODE"
                    result = subprocess.run([*shell, script], capture_output=True, text=True, timeout=15)
                    self.assertEqual(result.returncode, 7, result.stderr)
                    self.assertEqual(json.loads(result.stdout), markers)


if __name__ == "__main__":
    unittest.main()
