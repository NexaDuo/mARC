#!/usr/bin/env python3
"""Profile-specific compact hooks and compiled integration resources."""
import os
from pathlib import Path
import subprocess
import shutil
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
REFS = ("integration.md", "integration-ff.md", "invariants-card.md", "invariants-pr.md", "invariants-ff.md")


class IntegrationProfiles(unittest.TestCase):
    def test_resources_ship_on_every_harness(self):
        for plugin in sorted(ROOT.glob("harnesses/*/marc")):
            with self.subTest(harness=plugin.parent.name):
                refs = plugin / "skills/tech-lead/references"
                for filename in REFS:
                    self.assertTrue((refs / filename).is_file(), filename)
                    self.assertNotIn("{{ ", (refs / filename).read_text(encoding="utf-8"))
                self.assertEqual(
                    (plugin / "scripts/ff_gate.py").read_bytes(),
                    (ROOT / "core/scripts/ff_gate.py").read_bytes(),
                )

    def test_compact_hook_loads_only_selected_profile(self):
        for harness, env_key, legacy in (
            ("claude-code", "CLAUDE_PROJECT_DIR", ".claude"),
            ("codex", "CODEX_PROJECT_DIR", ".codex"),
        ):
            plugin = ROOT / f"harnesses/{harness}/marc"
            for profile, config_dir in (
                (None, ".agents"), ("pr", ".agents"), ("ff", ".agents"),
                ("ff", legacy), ("bad", ".agents"), ("unavailable", ".agents"),
                ("missing-python", ".agents"), ("timeout", ".agents"),
            ):
                with self.subTest(harness=harness, profile=profile, config_dir=config_dir):
                    with tempfile.TemporaryDirectory() as tmp:
                        if profile not in (None, "unavailable", "missing-python", "timeout"):
                            config = Path(tmp) / config_dir / "team.toml"
                            config.parent.mkdir()
                            config.write_text(f'integration = "{profile}"\n', encoding="utf-8")
                        env = {key: value for key, value in os.environ.items()
                               if key not in ("MARC_INVARIANTS_CARD", "CLAUDE_PROJECT_DIR",
                                              "CODEX_PROJECT_DIR", "PLUGIN_ROOT", "CLAUDE_PLUGIN_ROOT")}
                        env[env_key] = tmp
                        hook_root = plugin
                        if profile in ("unavailable", "timeout"):
                            hook_root = Path(tmp) / "plugin"
                            shutil.copytree(plugin, hook_root, ignore=shutil.ignore_patterns("ff_gate.py", "__pycache__"))
                            if profile == "timeout":
                                (hook_root / "scripts/ff_gate.py").write_text("import time; time.sleep(10)\n", encoding="utf-8")
                        if profile == "missing-python":
                            # Not the project directory itself: the hook refuses that (#609).
                            shim = Path(tmp) / "bin/python3"
                            shim.parent.mkdir()
                            shim.write_text("#!/bin/sh\nexit 127\n", encoding="utf-8")
                            shim.chmod(0o755)
                            env["PATH"] = str(shim.parent) + os.pathsep + env["PATH"]
                        output = subprocess.run(
                            ["sh", str(hook_root / "hooks/invariants-card.sh")], input='{"source":"compact"}',
                            cwd=tmp, env=env, capture_output=True, check=True, text=True, timeout=10,
                        ).stdout
                        self.assertIn("operating invariants", output)
                        self.assertLess(len(output.encode("utf-8")), 8000)
                        self.assertEqual("## marc:sec review" in output, profile != "ff")
                        self.assertEqual("## marc:rev review" in output, profile != "ff")
                        self.assertEqual("Fast-forward profile reminder" in output, profile == "ff")
                        unresolved = profile in ("bad", "unavailable", "missing-python", "timeout")
                        self.assertEqual("profile unresolved" in output, unresolved)
                        self.assertEqual("Integration is blocked" in output, unresolved)
                        self.assertEqual(output.count("Release phases run to validated done"), 1)


    def test_explicit_card_override_emits_only_that_card(self):
        hook = ROOT / "harnesses/claude-code/marc/hooks/invariants-card.sh"
        with tempfile.TemporaryDirectory() as tmp:
            card = Path(tmp) / "custom.md"
            card.write_text("Custom card\n", encoding="utf-8")
            env = {**os.environ, "MARC_INVARIANTS_CARD": str(card), "CLAUDE_PROJECT_DIR": tmp}
            result = subprocess.run(
                ["sh", str(hook)], input='{"source":"compact"}', cwd=tmp, env=env,
                capture_output=True, check=True, text=True, timeout=10,
            )
            self.assertEqual(result.stdout, "Custom card\n")


if __name__ == "__main__":
    unittest.main()
