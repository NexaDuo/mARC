"""Native Windows integration tests using disposable Python children."""
import json
import os
import shutil
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import dispatch_agent as dispatch
import dispatch_role_usage as usage


@unittest.skipUnless(os.name == "nt", "native Windows Job Objects and file locking required")
class WindowsDispatch(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.store = self.root / "state" / "marc" / "jobs"
        self.env = patch.dict(os.environ, XDG_STATE_HOME=str(self.root / "state"))
        self.env.start()
        self.addCleanup(self.env.stop)
        self.launcher = self.root / "runner_fixture.py"
        self.heartbeat = self.root / "child-pids.json"
        self.respawn = self.root / "spawn.py"
        self.respawn.write_text(
            "import json, os, pathlib, subprocess, sys, time\n"
            "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
            "pathlib.Path(sys.argv[1]).write_text(json.dumps([os.getpid(), child.pid]), encoding='utf-8')\n"
            "time.sleep(60)\n",
            encoding="utf-8",
        )
        self.write_launcher()

    def write_launcher(self, refuse_attach=False, refuse_drain=False):
        self.launcher.write_text(
            "import sys\n"
            f"sys.path.insert(0, {str(Path(dispatch.__file__).parent)!r})\n"
            "import dispatch_agent as agent\n"
            "import dispatch_windows as windows\n"
            "agent._validate_spec = lambda spec: spec['prepared']\n"
            + ("def refuse(*args): raise OSError('injected assignment refusal')\nwindows.attach = refuse\n"
               if refuse_attach else "")
            + ("def refuse_drain(*args): raise OSError('injected teardown observation failure')\n"
               "windows.drain_job = refuse_drain\n" if refuse_drain else "")
            + "raise SystemExit(agent.main())\n",
            encoding="utf-8",
        )

    def start(self, *args, timeout=15):
        prepared = {"command": [sys.executable, *args], "role": "dev", "harness": "claude-code"}
        with (patch.object(dispatch, "__file__", str(self.launcher)),
              patch.object(dispatch, "prepare_dispatch", return_value=prepared),
              patch.object(dispatch, "_validate_spec", side_effect=lambda spec: spec["prepared"])):
            return dispatch.start_job("dev", "inert test", cwd=self.root, timeout=timeout)

    def handles_for_fixture(self):
        from ctypes import WinDLL, WinError, get_last_error, wintypes
        import _winapi

        deadline = time.monotonic() + 10
        while True:
            try:
                pids = json.loads(self.heartbeat.read_text(encoding="utf-8"))
                break
            except (OSError, ValueError):
                if time.monotonic() >= deadline:
                    self.fail("disposable child and descendant never started")
                time.sleep(0.025)
        kernel = WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        kernel.OpenProcess.restype = wintypes.HANDLE
        handles = []
        for pid in pids:
            handle = kernel.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE, test-owned children only
            if not handle:
                raise WinError(get_last_error())
            self.addCleanup(_winapi.CloseHandle, handle)
            handles.append(handle)
            self.assertEqual(_winapi.WaitForSingleObject(handle, 0), _winapi.WAIT_TIMEOUT)
        return handles

    def test_native_start_and_wait_read_result(self):
        code, job = self.start("-c", "print('from contained python'); print('second line')")
        self.assertEqual(code, 0)
        code, summaries = dispatch.wait_jobs([job["job_id"]], timeout=10, root=self.store)
        self.assertEqual(code, 0, summaries)
        result = json.loads(Path(job["result_path"]).read_text(encoding="utf-8"))
        self.assertEqual(result["stdout"], "from contained python\nsecond line\n")
        self.assertEqual(summaries[0]["status"], "succeeded")

    def test_native_exit_code_keeps_its_full_dword(self):
        _, job = self.start("-c", "import ctypes; ctypes.windll.kernel32.ExitProcess(ctypes.c_uint32(0xE0010001))")
        code, (state,) = dispatch.wait_jobs([job["job_id"]], timeout=10, root=self.store)
        self.assertEqual((code, state["exit_code"]), (dispatch.EXIT_FAILED, 0xE0010001), state)

    def test_cancel_confirms_tree_exit_and_preserves_unrelated_sibling(self):
        import _winapi

        sibling = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        try:
            _, job = self.start(str(self.respawn), str(self.heartbeat))
            handles = self.handles_for_fixture()
            code, states = dispatch.wait_jobs([job["job_id"]], timeout=0, root=self.store)
            self.assertEqual(code, dispatch.EXIT_STILL_RUNNING, states)
            self.assertEqual(states[0]["status"], "running")
            code, final = dispatch.cancel_job(job["job_id"], timeout=10, root=self.store)
            self.assertEqual((code, final["status"]), (dispatch.EXIT_OK, "cancelled"), final)
            for handle in handles:
                self.assertEqual(_winapi.WaitForSingleObject(handle, 0), _winapi.WAIT_OBJECT_0)
            self.assertIsNone(sibling.poll())
        finally:
            sibling.terminate()
            sibling.wait(timeout=5)

    def test_timeout_confirms_tree_exit(self):
        import _winapi

        _, job = self.start(str(self.respawn), str(self.heartbeat), timeout=4)
        handles = self.handles_for_fixture()
        code, states = dispatch.wait_jobs([job["job_id"]], timeout=12, root=self.store)
        self.assertEqual(code, 1, states)
        self.assertEqual(states[0]["status"], "timed_out", states)
        for handle in handles:
            self.assertEqual(_winapi.WaitForSingleObject(handle, 0), _winapi.WAIT_OBJECT_0)

    @unittest.skipIf(os.environ.get("MARC_TEST_WINDOWS_VENV") == "1", "outer test already uses a venv")
    def test_venv_dispatch_uses_base_python_and_contains_descendants(self):
        venv = self.root / "venv"
        subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(venv)],
                       check=True, timeout=30)
        python = venv / "Scripts" / "python.exe"
        check_base = (
            "import os, pathlib, sys; "
            f"sys.path.insert(0, {str(Path(__file__).resolve().parent)!r}); "
            "from dispatch_windows import base_python; "
            "assert pathlib.Path(base_python()) == pathlib.Path(sys._base_executable).resolve(); "
            "assert pathlib.Path(base_python()) != pathlib.Path(sys.executable)"
        )
        subprocess.run([str(python), "-c", check_base], check=True, timeout=10)
        result = subprocess.run(
            [str(python), str(Path(__file__).resolve()),
             "WindowsDispatch.test_cancel_confirms_tree_exit_and_preserves_unrelated_sibling",
             "WindowsDispatch.test_timeout_confirms_tree_exit"],
            env=dict(os.environ, MARC_TEST_WINDOWS_VENV="1"), capture_output=True, text=True, timeout=40,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_attachment_refusal_never_runs_the_payload(self):
        self.write_launcher(refuse_attach=True)
        with self.assertRaisesRegex(dispatch.JobStoreError, "containment refused"):
            self.start(str(self.respawn), str(self.heartbeat))
        self.assertFalse(self.heartbeat.exists())
        result_path, = self.store.glob("*/result.json")
        result = json.loads(result_path.read_text(encoding="utf-8"))
        self.assertIn("injected assignment refusal", result["error"])
        self.assertEqual(result["status"], "failed")

    def test_real_cli_routes_to_a_native_fixture(self):
        tools = self.root / "tools"
        tools.mkdir()
        # This system utility receives the real routed CLI arguments. It
        # cannot call a model and its nonzero exit shows the .exe was invoked.
        from director_schedule import _windows_powershell

        system_directory = _windows_powershell().parents[2]
        shutil.copyfile(system_directory / "where.exe", tools / "claude.exe")
        env = dict(os.environ, PATH=os.pathsep.join((str(tools), os.environ.get("PATH", ""))))
        run = subprocess.run(
            [sys.executable, str(Path(dispatch.__file__).resolve()), "start",
             "--role", "dev", "--harness", "claude-code", "--prompt", "inert-test", "--timeout", "15"],
            cwd=self.root, env=env, capture_output=True, text=True, timeout=40,
        )
        self.assertEqual(run.returncode, 0, run.stderr)
        job = json.loads(run.stdout)
        code, states = dispatch.wait_jobs([job["job_id"]], timeout=10, root=self.store)
        self.assertEqual(code, dispatch.EXIT_FAILED, states)
        result = json.loads(Path(job["result_path"]).read_text(encoding="utf-8"))
        self.assertEqual(result["status"], "failed")
        self.assertFalse(result.get("error"), result)
        self.assertIn("claude", result["command"][0])

    def test_launch_survives_the_starting_process_exiting(self):
        parent = self.root / "start_fixture.py"
        parent.write_text(
            "import sys\n"
            f"sys.path.insert(0, {str(Path(dispatch.__file__).parent)!r})\n"
            "import dispatch_agent as agent\n"
            f"agent.__file__ = {str(self.launcher)!r}\n"
            "agent._validate_spec = lambda spec: spec['prepared']\n"
            "agent.prepare_dispatch = lambda **kw: {"
            f"'command': [{sys.executable!r}, {str(self.respawn)!r}, {str(self.heartbeat)!r}], "
            "'role': 'dev', 'harness': 'claude-code'}\n"
            "raise SystemExit(agent.main())\n",
            encoding="utf-8",
        )
        run = subprocess.run(
            [sys.executable, str(parent), "start", "--role", "dev", "--prompt", "inert",
             "--timeout", "15"],
            cwd=self.root, capture_output=True, text=True, timeout=40,
        )
        self.assertEqual(run.returncode, 0, run.stderr)
        job = json.loads(run.stdout)
        self.handles_for_fixture()
        cli = [sys.executable, str(Path(dispatch.__file__).resolve())]
        help_text = subprocess.check_output([*cli, "wait", "--help"], text=True, timeout=10)
        self.assertIn("cancelled/lost/unknown", help_text)
        wait = subprocess.run(
            [*cli, "wait", job["job_id"], "--timeout", "0", "--store", str(self.store)],
            capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(wait.returncode, dispatch.EXIT_STILL_RUNNING, wait.stderr)
        self.assertEqual(json.loads(wait.stdout)["status"], "running")
        cancel = subprocess.run(
            [*cli, "cancel", job["job_id"], "--timeout", "10", "--store", str(self.store)],
            capture_output=True, text=True, timeout=20,
        )
        self.assertEqual(cancel.returncode, dispatch.EXIT_OK, cancel.stderr)
        self.assertEqual(json.loads(cancel.stdout)["status"], "cancelled")

    def test_existing_private_clone_store(self):
        clone = self.root / "clone"
        subprocess.run(["git", "init", "-q", str(clone)], check=True, timeout=15)
        (clone / ".git" / "marc").mkdir(mode=0o700)
        self.root = clone
        self.store = clone / ".git" / "marc" / "jobs"
        _, job = self.start("-c", "print('native clone job')")
        self.assertEqual(Path(job["result_path"]).parent.parent, self.store)
        code, (state,) = dispatch.wait_jobs([job["job_id"]], timeout=10, root=self.store)
        self.assertEqual((code, state["status"]), (dispatch.EXIT_OK, "succeeded"), state)

    def test_runner_exit_releases_its_lock_and_job_object(self):
        from ctypes import WinDLL, WinError, get_last_error, wintypes
        import _winapi

        _, job = self.start(str(self.respawn), str(self.heartbeat))
        tree = self.handles_for_fixture()
        kernel = WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        kernel.OpenProcess.restype = wintypes.HANDLE
        # Terminate only the fixture runner launched by this test. The
        # production runner and callers never signal using a stored PID.
        runner = kernel.OpenProcess(0x00100001, False, job["pid"])
        if not runner:
            raise WinError(get_last_error())
        try:
            self.assertEqual(_winapi.WaitForSingleObject(runner, 0), _winapi.WAIT_TIMEOUT)
            _winapi.TerminateProcess(runner, 1)
            self.assertEqual(_winapi.WaitForSingleObject(runner, 5000), _winapi.WAIT_OBJECT_0)
            for handle in tree:
                self.assertEqual(_winapi.WaitForSingleObject(handle, 5000), _winapi.WAIT_OBJECT_0)
        finally:
            _winapi.CloseHandle(runner)
        code, (state,) = dispatch.wait_jobs([job["job_id"]], timeout=5, root=self.store)
        self.assertEqual((code, state["status"]), (dispatch.EXIT_FAILED, "lost"), state)

    def test_unconfirmed_teardown_is_never_reported_as_cancelled_or_timed_out(self):
        self.write_launcher(refuse_drain=True)
        for cancel in (True, False):
            with self.subTest(cancel=cancel):
                self.heartbeat.unlink(missing_ok=True)
                _, job = self.start(str(self.respawn), str(self.heartbeat), timeout=15 if cancel else 4)
                self.handles_for_fixture()
                if cancel:
                    code, state = dispatch.cancel_job(job["job_id"], timeout=10, root=self.store)
                else:
                    code, (state,) = dispatch.wait_jobs([job["job_id"]], timeout=12, root=self.store)
                self.assertEqual((code, state["status"]), (dispatch.EXIT_FAILED, "failed"), state)
                result = json.loads(Path(job["result_path"]).read_text(encoding="utf-8"))
                self.assertIn("teardown could not be confirmed", result["error"])
                self.assertFalse(result.get("cancelled"))
                self.assertFalse(result.get("timed_out"))

    def test_wait_reads_legacy_terminal_without_inferring_liveness_from_pid(self):
        legacy = self.store / "legacy"
        legacy.mkdir(parents=True)
        (legacy / "job.json").write_text(json.dumps({"job_id": "legacy", "pid": os.getpid()}), encoding="utf-8")
        self.assertEqual(dispatch.job_summary("legacy", self.store)["status"], "unknown")
        self.assertEqual(usage.classify_result(legacy), ("unknown", {}))
        code, (state,) = dispatch.wait_jobs(["legacy"], timeout=0, root=self.store)
        self.assertEqual((code, state["status"]), (dispatch.EXIT_FAILED, "unknown"))
        (legacy / "result.json").write_text('{"success":true,"exit_code":0}', encoding="utf-8")
        self.assertEqual(dispatch.job_summary("legacy", self.store)["status"], "succeeded")
        self.assertEqual(usage.classify_result(legacy), ("succeeded", {}))


if __name__ == "__main__":
    unittest.main()
