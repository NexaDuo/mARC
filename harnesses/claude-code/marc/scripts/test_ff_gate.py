#!/usr/bin/env python3
"""Deterministic FF gate regression tests against local disposable Git repos."""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import ff_gate

SCRIPT = Path(ff_gate.__file__).resolve()
REVIEWERS = {"sec": "claude-code/security-1", "rev": "claude-code/correctness-1"}


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(cwd), *args], capture_output=True, check=True, text=True, timeout=15,
    ).stdout.strip()


class FastForwardGate(unittest.TestCase):
    def setUp(self) -> None:
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.target = self.root / "target"
        self.target.mkdir()
        git(self.target, "init", "-b", "main")
        git(self.target, "config", "user.name", "Fixture")
        git(self.target, "config", "user.email", "test@example.invalid")
        git(self.target, "commit", "--allow-empty", "-m", "Base")
        self.candidate = self.root / "candidate with spaces"
        git(self.target, "worktree", "add", "-b", "candidate", str(self.candidate))
        (self.candidate / "change").write_text("candidate\n", encoding="utf-8")
        git(self.candidate, "add", "change")
        git(self.candidate, "commit", "-m", "Candidate")
        self.config = self.target / ".agents/team.toml"
        self.config.parent.mkdir()
        self.config.write_text('integration = "ff"\n', encoding="utf-8")
        self.evidence = {role: self.root / f"{role}.txt" for role in REVIEWERS}
        self.reviewed_target = git(self.target, "rev-parse", "HEAD")
        self.write_evidence()

    def write_evidence(self, commit: str | None = None) -> None:
        self.commit = commit or git(self.candidate, "rev-parse", "HEAD")
        for role, reviewer in REVIEWERS.items():
            self.evidence[role].write_bytes(
                f"Reviewed: @{role}=PASS\nReviewed-SHA: {self.commit}\nReviewer: {reviewer}\n".encode("ascii")
            )

    def run_gate(self, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
        args = ["--candidate", str(self.candidate), "--expect-target", self.reviewed_target]
        for role, reviewer in REVIEWERS.items():
            args += [f"--{role}-evidence", str(self.evidence[role]), f"--expect-{role}", reviewer]
        return self.run_cli(*args, env=env)

    def run_cli(self, *args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, "-I", str(SCRIPT), *args], cwd=self.target, env=env,
            capture_output=True, text=True, timeout=20,
        )

    def assertBlocked(self, result: subprocess.CompletedProcess) -> None:
        self.assertNotEqual(result.returncode, 0, result)
        self.assertEqual(result.stdout, "", result)

    def test_valid_returns_only_pinned_sha_and_changes_nothing(self):
        target = git(self.target, "rev-parse", "HEAD")
        files = {role: path.read_bytes() for role, path in self.evidence.items()}
        result = self.run_gate()
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, self.commit + "\n", ""))
        self.assertEqual(git(self.candidate, "rev-parse", "HEAD"), self.commit)
        self.assertEqual(git(self.target, "rev-parse", "HEAD"), target)
        self.assertEqual({role: path.read_bytes() for role, path in self.evidence.items()}, files)

    def test_target_ignored_local_configuration_remains_supported(self):
        exclude = self.target / ".git/info/exclude"
        exclude.write_text("/.agents/team.toml\n", encoding="utf-8")
        self.assertEqual(git(self.target, "check-ignore", ".agents/team.toml"), ".agents/team.toml")
        self.assertEqual(self.run_gate().stdout, self.commit + "\n")

    def test_detached_target_is_rejected_even_at_reviewed_sha(self):
        git(self.target, "checkout", "--detach", self.reviewed_target)
        result = self.run_gate()
        self.assertBlocked(result)
        self.assertIn("target checkout must be on a named branch", result.stderr)

    def test_target_tracked_and_staged_changes_are_rejected(self):
        git(self.target, "add", ".agents/team.toml")
        self.assertBlocked(self.run_gate())
        git(self.target, "commit", "-m", "Track team configuration")
        git(self.candidate, "rebase", "main")
        self.reviewed_target = git(self.target, "rev-parse", "HEAD")
        self.write_evidence()
        self.assertEqual(self.run_gate().stdout, self.commit + "\n")
        self.config.write_text('integration = "ff" # local changed profile file\n', encoding="utf-8")
        result = self.run_gate()
        self.assertBlocked(result)
        self.assertIn("target checkout has tracked changes", result.stderr)

    def test_incomplete_evidence_fails_closed(self):
        self.evidence["rev"].unlink()
        self.assertBlocked(self.run_gate())

    def test_bad_role_sha_verdict_and_record_syntax(self):
        original = self.evidence["sec"].read_bytes()
        cases = {
            "other role": original.replace(b"@sec", b"@rev"),
            "ADVISE": original.replace(b"PASS", b"ADVISE"),
            "BLOCK": original.replace(b"PASS", b"BLOCK"),
            "abbreviated SHA": original.replace(self.commit.encode(), self.commit[:7].encode()),
            "uppercase SHA": original.replace(self.commit.encode(), self.commit.upper().encode()),
            "wrong reviewer": original.replace(b"security-1", b"security-2"),
            "duplicate key": original + original,
            "carriage return": original.replace(b"\n", b"\r\n"),
            "continuation": original + b" continuation\n",
            "non-ASCII": original.replace(b"security", "séc".encode()),
            "leading prose": b"prose\n" + original,
            "extra blank line": original + b"\n",
            "oversized": original * 200,
        }
        for name, data in cases.items():
            with self.subTest(name=name):
                self.evidence["sec"].write_bytes(data)
                self.assertBlocked(self.run_gate())

    def test_same_dispatch_id_even_across_harnesses_is_refused(self):
        er = self.evidence["rev"]
        er.write_bytes(er.read_bytes().replace(REVIEWERS["rev"].encode(), b"other/security-1"))
        self.assertBlocked(self.run_cli(
            "--candidate", str(self.candidate), "--expect-target", self.reviewed_target,
            "--sec-evidence", str(self.evidence["sec"]),
            "--rev-evidence", str(er), "--expect-sec", REVIEWERS["sec"], "--expect-rev", "other/security-1",
        ))

    def test_candidate_rewritten_after_amend_and_rebase_needs_new_evidence(self):
        git(self.candidate, "commit", "--amend", "-m", "Same change with a new commit")
        self.assertBlocked(self.run_gate())
        self.write_evidence()
        self.assertEqual(self.run_gate().returncode, 0)
        git(self.target, "commit", "--allow-empty", "-m", "Base moves")
        self.assertBlocked(self.run_gate())
        git(self.candidate, "rebase", "main")
        self.reviewed_target = git(self.target, "rev-parse", "HEAD")
        self.assertBlocked(self.run_gate())
        self.write_evidence()
        self.assertEqual(self.run_gate().returncode, 0)

    def test_target_drift_to_another_ancestor_requires_new_handoff(self):
        git(self.target, "commit", "--allow-empty", "-m", "Intermediate target")
        git(self.candidate, "rebase", "main")
        self.reviewed_target = git(self.target, "rev-parse", "HEAD")
        self.write_evidence()
        self.assertEqual(self.run_gate().returncode, 0)

        git(self.target, "reset", "--hard", "HEAD^")
        git(self.target, "merge-base", "--is-ancestor", "HEAD", self.commit)
        self.assertBlocked(self.run_gate())

    def test_git_grafts_do_not_turn_diverged_history_into_ancestry(self):
        tree = git(self.candidate, "rev-parse", "HEAD^{tree}")
        unrelated = git(self.candidate, "commit-tree", tree, "-m", "Unrelated root")
        git(self.candidate, "checkout", "--detach", unrelated)
        self.write_evidence()
        graft = self.root / "grafts"
        graft.write_text(f"{unrelated} {self.reviewed_target}\n", encoding="ascii")
        env = {**os.environ, "GIT_GRAFT_FILE": str(graft)}
        self.assertBlocked(self.run_gate(env=env))

    def test_replacements_and_checkout_redirection_do_not_select_reviewed_tree(self):
        tree = git(self.candidate, "rev-parse", "HEAD^{tree}")
        unrelated = git(self.candidate, "commit-tree", tree, "-m", "Unrelated root")
        git(self.candidate, "replace", self.commit, unrelated)
        env = {
            **os.environ,
            "GIT_DIR": str(self.root / "nonexistent"),
            "GIT_WORK_TREE": str(self.root),
            "GIT_COMMON_DIR": str(self.root / "not-the-common-dir"),
            "GIT_INDEX_FILE": str(self.root / "not-the-index"),
        }
        self.assertEqual(self.run_gate(env=env).stdout, self.commit + "\n")

    def test_existing_default_pr_does_not_opt_in_even_if_candidate_does(self):
        self.config.unlink()
        cfg = self.candidate / ".agents/team.toml"
        cfg.parent.mkdir()
        cfg.write_text('integration = "ff"\n', encoding="utf-8")
        self.assertEqual(self.run_cli("--profile").stdout, "pr\n")
        self.assertBlocked(self.run_gate())
        self.config.write_text('[validation]\nvalidation_command = "test"\n', encoding="utf-8")
        self.assertEqual(self.run_cli("--profile").stdout, "pr\n")
        self.assertBlocked(self.run_gate())

    def test_invalid_and_outside_configuration_block(self):
        for config in ('integration = "fast-forward"\n', 'integration = true\n',
                       'integration = "ff"\nintegration = "pr"\n', '[integration]\n'):
            with self.subTest(config=config):
                self.config.write_text(config, encoding="utf-8")
                self.assertBlocked(self.run_cli("--profile"))
                self.assertBlocked(self.run_gate())
        outside = self.root / "outside.toml"
        outside.write_text('integration = "ff"\n', encoding="utf-8")
        self.config.unlink()
        try:
            self.config.symlink_to(outside)
        except OSError as exc:
            self.skipTest(f"symlink creation unavailable: {exc}")
        self.assertBlocked(self.run_cli("--profile"))
        self.assertBlocked(self.run_gate())

    def test_fallback_and_full_toml_parse(self):
        self.config.unlink()
        legacy = self.target / ".codex/team.toml"
        legacy.parent.mkdir()
        legacy.write_text('"integration" = "ff" # comment\n', encoding="utf-8")
        self.assertEqual(self.run_cli("--profile", "--legacy-dir", ".codex").stdout, "ff\n")
        self.config.write_text("# " + ("z" * 9000) + '\nintegration = "ff"\n', encoding="utf-8")
        self.assertEqual(self.run_cli("--profile").stdout, "ff\n")

    def test_older_python_default_profile_and_unresolved_opt_in(self):
        with patch.dict(sys.modules, {"tomllib": None}):
            self.config.write_text('# integration = "ff"\n[validation]\nvalidation_command = "test"\n')
            self.assertEqual(ff_gate.integration_profile(self.target, ".claude"), "pr")
            self.config.write_text(
                '[paths]\napp_paths = [\n    "src\\\\gen",\n    "integration"\n]\n',
                encoding="utf-8",
            )
            self.assertEqual(ff_gate.integration_profile(self.target, ".claude"), "pr")
            for text in ('integration = "ff"', r'"\u0069ntegration" = "ff"', "[integration]"):
                self.config.write_text(text, encoding="utf-8")
                with self.assertRaises(ff_gate.GateError):
                    ff_gate.integration_profile(self.target, ".claude")

    def test_unreadable_git_fails_closed(self):
        self.candidate = self.root / "not-a-repository"
        self.candidate.mkdir()
        self.assertBlocked(self.run_gate())


if __name__ == "__main__":
    unittest.main()
