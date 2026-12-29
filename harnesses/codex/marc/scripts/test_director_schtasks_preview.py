#!/usr/bin/env python3
"""Test printed Windows scheduler commands with inert argv capture only."""
import base64
import json
import os
import re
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
        encoded_arguments = re.findall(r"FromBase64String\('([A-Za-z0-9+/=]+)'\)", payload)
        self.assertEqual([base64.b64decode(value).decode("utf-16-le") for value in encoded_arguments],
                         [create[0], subprocess.list2cmdline(create[1:])])

    def test_oversized_action_and_non_schedule_options_are_refused(self):
        args = ("s1", "/SC DAILY", "schtasks", "UTC")
        with (patch.object(schedule, "SCRIPT", r"C:\marc\schedule.py"),
              patch.object(schedule.os, "name", "nt"),
              patch.object(schedule, "_windows_preview_shell", return_value=r"C:\Windows\System32\powershell.exe")):
            base = schedule.backend_lines(*args, "x", "binding")["install_argv"][-1]
            boundary = "x" * (262 - len(base))
            exact = schedule.backend_lines(*args, boundary, "binding")["install_argv"][-1]
            self.assertEqual(len(exact.encode("utf-16-le")) // 2, 261)
            with self.assertRaisesRegex(schedule.Refused, "262 UTF-16 code units .*limit 261"):
                schedule.backend_lines(*args, boundary + "x", "binding")
        with patch.object(schedule.os, "name", "posix"):
            preview = schedule.backend_lines(*args, "x" * 270, "binding")
            self.assertIn("Reprint on native Windows", preview["note"])
        for state, binding in ((r"C:\%TEMP%\state", "binding"),
                               (r"C:\50% done\state", r"C:\50% done\binding.json")):
            with self.assertRaisesRegex(schedule.Refused, "expand environment variables"):
                schedule.backend_lines(*args, state, binding)
        with self.assertRaisesRegex(schedule.Refused, "spec has characters"):
            schedule.backend_lines("s1", '/SC ONEVENT /MO "event query"', "schtasks", "UTC", "state", "binding")
        onevent = schedule.backend_lines("s1", "/SC ONEVENT /EC System", "schtasks", "UTC", "state", "binding")
        self.assertIn("/EC", onevent["install_argv"])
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
                       'nested "quoted" action', "O’Brien ‘Alpha’ ‚Beta‛", "非ASCII", ""]
            line = schedule._windows_command_preview([sys.executable, str(probe), *markers])
            launcher = Path(line.split(" ", 1)[0])
            self.assertTrue(launcher.is_absolute() and launcher.is_file())
            self.assertEqual(launcher.name.lower(), "powershell.exe")
            lookup = schedule._windows_command_preview(["where.exe", "cmd.exe"])

            def run(shell, command):
                # PowerShell's -Command wrapper otherwise maps a native
                # nonzero exit to 1 instead of returning what the shell saw.
                script = command if shell[0] == "cmd.exe" else command + "; exit $LASTEXITCODE"
                return subprocess.run([*shell, script], capture_output=True, text=True, timeout=15)

            for shell in (["cmd.exe", "/d", "/v:on", "/c"],
                          ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command"]):
                with self.subTest(shell=shell[0]):
                    result = run(shell, line)
                    self.assertEqual(result.returncode, 7, result.stderr)
                    self.assertEqual(json.loads(result.stdout), markers)
                    system = run(shell, lookup)
                    self.assertEqual(system.returncode, 0, system.stderr)
                    self.assertIn("cmd.exe", system.stdout.lower())


if __name__ == "__main__":
    unittest.main()
