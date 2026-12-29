#!/usr/bin/env python3
"""Bounded timeout cleanup fixtures for the Windows task pipeline."""
import contextlib
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

import task_pipeline as tp


class WindowsTimeoutTests(unittest.TestCase):
    def test_cleanup_command_failure_only_kills_owned_child(self):
        proc = Mock(pid=123, **{"poll.return_value": None})
        with patch.object(tp, "_windows_taskkill", return_value=False) as taskkill:
            self.assertFalse(tp._finish_windows_timeout(proc))
        taskkill.assert_called_once_with(proc.pid)
        proc.kill.assert_called_once_with()
        proc.wait.assert_called_once_with(timeout=tp.WINDOWS_EXIT_TIMEOUT)

    def test_taskkill_launch_failure_is_unconfirmed(self):
        with patch.object(tp.subprocess, "Popen", side_effect=OSError("unavailable")):
            self.assertFalse(tp._windows_taskkill(123))

    def test_stalled_taskkill_has_only_bounded_waits(self):
        utility = Mock(**{"poll.return_value": None})
        utility.wait.side_effect = subprocess.TimeoutExpired("taskkill", 5)
        with patch.object(tp.subprocess, "Popen", return_value=utility) as spawn:
            self.assertFalse(tp._windows_taskkill(123))
        self.assertEqual(spawn.call_args.kwargs["stdout"], subprocess.DEVNULL)
        utility.kill.assert_called_once_with()
        self.assertEqual([call.kwargs["timeout"] for call in utility.wait.call_args_list],
                         [tp.WINDOWS_TREE_TIMEOUT, tp.WINDOWS_EXIT_TIMEOUT])

    def test_even_a_still_running_child_has_only_bounded_waits(self):
        proc = Mock(pid=123, **{"poll.return_value": None})
        proc.wait.side_effect = subprocess.TimeoutExpired("child", tp.WINDOWS_EXIT_TIMEOUT)
        with patch.object(tp, "_windows_taskkill", return_value=True):
            self.assertFalse(tp._finish_windows_timeout(proc))
        proc.kill.assert_called_once_with()
        self.assertEqual(proc.wait.call_count, 2)
        for call in proc.wait.call_args_list:
            self.assertEqual(call.kwargs, {"timeout": tp.WINDOWS_EXIT_TIMEOUT})

    def test_exited_child_does_not_trigger_pid_cleanup(self):
        proc = Mock(pid=123, **{"poll.return_value": 0})
        with patch.object(tp, "_windows_taskkill") as run:
            self.assertFalse(tp._finish_windows_timeout(proc))
        run.assert_not_called()
        proc.kill.assert_not_called()

    @unittest.skipUnless(os.name == "nt", "requires native Windows")
    def test_real_windows_tree_cleanup_and_logs(self):
        import msvcrt

        with tempfile.TemporaryDirectory() as scratch:
            root = Path(scratch)
            lock = root / "grandchild.lock"
            lock.write_bytes(b" ")
            grandchild = root / "grandchild.py"
            grandchild.write_text(
                "import msvcrt, sys, time\n"
                "with open(sys.argv[1], 'r+b') as lock:\n"
                "    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)\n"
                "    print('grandchild ready', flush=True)\n"
                "    time.sleep(12)\n", encoding="utf-8",
            )
            parent = root / "parent.py"
            parent.write_text(
                "import subprocess, sys, time\n"
                "subprocess.Popen([sys.executable, *sys.argv[1:]])\n"
                "time.sleep(12)\n", encoding="utf-8",
            )
            log = root / "stdout.log"
            started = time.monotonic()
            warning = io.StringIO()
            with contextlib.redirect_stderr(warning):
                result = tp.run_to_file([sys.executable, str(parent), str(grandchild), str(lock)],
                                        stdin=None, out=log, timeout=4)
            self.assertEqual(result, "timeout")
            self.assertEqual(warning.getvalue(), "")
            self.assertIn("grandchild ready", log.read_text())
            self.assertLess(time.monotonic() - started, 12)
            with lock.open("r+b") as stream:
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)

    @unittest.skipUnless(os.name == "nt", "requires native Windows")
    def test_windows_failed_tree_cleanup_returns_timeout_with_warning(self):
        with tempfile.TemporaryDirectory() as scratch:
            log = Path(scratch) / "stdout.log"
            warning = io.StringIO()
            start = time.monotonic()
            with (patch.object(tp, "_windows_taskkill", return_value=False),
                  contextlib.redirect_stderr(warning)):
                result = tp.run_to_file(
                    [sys.executable, "-c", "import time; print('partial', flush=True); time.sleep(10)"],
                    stdin=None, out=log, timeout=2,
                )
            self.assertEqual(result, "timeout")
            self.assertIn("could not confirm Windows process-tree cleanup", warning.getvalue())
            self.assertIn("partial", log.read_text())
            self.assertLess(time.monotonic() - start, 8)


if __name__ == "__main__":
    unittest.main()
