"""Offline tests for the native Python hook entrypoint."""
import json
import os
from pathlib import Path
import subprocess
import shutil
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import hook_runtime

SCRIPT = Path(__file__).with_name("hook_runtime.py")


class HookRuntime(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(prefix="mARC hook ")
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.state = self.root / "state"
        self.manifest = self.root / "plugin.json"
        self.manifest.write_text('{"version":"1.0.0"}', encoding="utf-8")
        self.remote = self.root / "remote manifest.json"
        self.remote.write_text('{"version":"1.1.0"}', encoding="utf-8")
        self.env = dict(os.environ, CLAUDE_PLUGIN_ROOT=str(self.root), MARC_STATE_DIR=str(self.state),
                        MARC_REMOTE_PLUGIN_JSON_URL=self.remote.resolve().as_uri(),
                        MARC_VERSION_CHECK_INTERVAL="604800")

    def hook(self, name, payload=None, *, raw=None, script=SCRIPT, **env):
        result = subprocess.run(
            [sys.executable, "-I", str(script), name], input=raw if raw is not None else json.dumps(payload or {}),
            env=dict(self.env, **env), capture_output=True, text=True, timeout=10,
        )
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        return result.stdout

    def test_version_check_and_recheck_gate(self):
        self.assertIn("update available: 1.0.0 -> 1.1.0", self.hook("outdated-recheck"))
        stamp = self.state / "outdated-check-last-run"
        fresh = stamp.read_text(encoding="ascii")
        self.assertEqual(self.hook("outdated-recheck"), "")
        self.assertEqual(stamp.read_text(encoding="ascii"), fresh)
        stamp.write_text(str(int(time.time()) - 8 * 86400), encoding="ascii")
        self.assertIn("update available: 1.0.0 -> 1.1.0", self.hook("outdated-recheck"))
        self.assertLess(abs(int(time.time()) - int(stamp.read_text(encoding="ascii"))), 30)

    def test_patch_only_and_an_unreadable_remote_stay_silent(self):
        self.remote.write_text('{"version":"1.0.9"}', encoding="utf-8")
        self.assertEqual(self.hook("outdated-check"), "")
        self.remote.unlink()
        self.assertEqual(self.hook("outdated-check"), "")

    def test_non_regular_input_is_rejected_before_any_open(self):
        for path in (self.root, self.root / "missing"):
            with self.subTest(path=path), patch.object(hook_runtime.os, "open") as open_file:
                with self.assertRaisesRegex(OSError, "must be a regular file"):
                    hook_runtime.regular_bytes(path, 32)
                open_file.assert_not_called()

    def test_non_regular_stamp_does_not_block_the_recheck(self):
        (self.state / "outdated-check-last-run").mkdir(parents=True)
        self.assertIn("update available: 1.0.0 -> 1.1.0", self.hook("outdated-recheck"))
        self.manifest.unlink()
        self.manifest.mkdir()
        self.assertEqual(self.hook("outdated-check"), "")

    def test_compact_source_and_missing_card(self):
        card = self.root / "invariants card.md"
        card.write_text("fixture invariants\n", encoding="utf-8")
        for event in ("startup", "resume"):
            self.assertEqual(self.hook("invariants-card", {"source": event},
                                       MARC_INVARIANTS_CARD=str(card)), "")
        self.assertEqual(self.hook("invariants-card", {"source": "compact"},
                                   MARC_INVARIANTS_CARD=str(card)), "fixture invariants\n")
        card.unlink()
        self.assertEqual(self.hook("invariants-card", {"source": "compact"},
                                   MARC_INVARIANTS_CARD=str(card)), "")

    def test_malformed_event_and_oversized_payload_keep_the_compact_card(self):
        card = self.root / "invariants card.md"
        card.write_text("fixture invariants\n", encoding="utf-8")
        for data in ('{"source":', "x" * (64 * 1024 + 1)):
            self.assertEqual(self.hook("invariants-card", raw=data, MARC_INVARIANTS_CARD=str(card)),
                             "fixture invariants\n")

    def test_unreadable_profile_keeps_base_and_pr_cards(self):
        plugin = self.root / "fixture plugin"
        scripts = plugin / "scripts"
        refs = plugin / "skills" / "tech-lead" / "references"
        scripts.mkdir(parents=True)
        refs.mkdir(parents=True)
        script = scripts / SCRIPT.name
        shutil.copyfile(SCRIPT, script)
        (scripts / "ff_gate.py").write_text("print('ff')\n", encoding="utf-8")
        (refs / "invariants-card.md").write_text("base card\n", encoding="utf-8")
        (refs / "invariants-pr.md").write_text("PR card\n", encoding="utf-8")
        (refs / "invariants-ff.md").write_bytes(b"\xFF")
        output = self.hook("invariants-card", {"source": "compact"}, script=script)
        self.assertIn("base card\n", output)
        self.assertIn("Integration profile unresolved", output)
        self.assertIn("PR card\n", output)

    @unittest.skipUnless(os.name == "posix", "compatibility shell launchers run on POSIX")
    def test_compiled_version_launchers(self):
        repo = SCRIPT.resolve().parents[2]
        for harness, names in {
            "antigravity": ("outdated-check", "outdated-recheck"),
            "claude-code": ("outdated-check", "outdated-recheck"),
            "codex": ("outdated-check",),
        }.items():
            plugin = repo / "harnesses" / harness / "marc"
            for name in names:
                launcher = plugin / "hooks" / (name + ".sh")
                self.assertTrue(launcher.is_file(), launcher)
                with self.subTest(plugin=plugin.parent.name, hook=name):
                    (self.state / "outdated-check-last-run").unlink(missing_ok=True)
                    result = subprocess.run(
                        ["sh", str(launcher)], env=self.env, capture_output=True, text=True, timeout=10,
                    )
                    self.assertEqual((result.returncode, result.stderr), (0, ""))
                    self.assertIn("update available: 1.0.0 -> 1.1.0", result.stdout)


if __name__ == "__main__":
    unittest.main()
