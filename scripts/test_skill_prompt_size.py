#!/usr/bin/env python3
"""Tier-1 size gate for compiled skill prompts (#486).

Codex injects at most 8,000 bytes of a skill's SKILL.md and truncates the rest
(MAX_SKILL_PROMPT_BYTES in codex-rs/ext/skills/src/render.rs). The worst case
is the UTF-8 byte length plus one byte per bare LF (a Windows CRLF checkout).
Codex skills must stay <= LIMIT; eng-director additionally <= MARGIN.
Other harnesses' leader skills are measured and printed only.
"""
import glob
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LIMIT = 8000
MARGIN = 7000
MARGIN_SKILLS = {"eng-director"}
# Known-over-limit skills, printed as PENDING on every run (not silently skipped).
PENDING = {"init": "#486: over the Codex 8,000 B skill limit; rewrite is a follow-up"}


def worst_case_bytes(data: bytes) -> int:
    """UTF-8 length plus one byte per LF (CRLF conversion)."""
    return len(data) + data.count(b"\n") - data.count(b"\r\n")


def _skills(harness):
    pat = os.path.join(ROOT, "harnesses", harness, "marc", "skills", "*", "SKILL.md")
    for path in sorted(glob.glob(pat)):
        with open(path, "rb") as fh:
            yield os.path.basename(os.path.dirname(path)), worst_case_bytes(fh.read())


class WorstCase(unittest.TestCase):
    def test_multibyte(self):
        self.assertEqual(worst_case_bytes("—".encode()), 3)
        self.assertEqual(worst_case_bytes("a—\n".encode()), 1 + 3 + 1 + 1)

    def test_crlf(self):
        self.assertEqual(worst_case_bytes(b"a\nb\n"), 6)
        self.assertEqual(worst_case_bytes(b"a\r\nb\r\n"), 6)  # already CRLF


class CodexSkillSize(unittest.TestCase):
    def test_codex_skills(self):
        skills = list(_skills("codex"))
        self.assertTrue(skills, "no compiled codex skills found")
        failures = []
        for name, size in skills:
            print(f"codex/{name}: {size} B")
            if name in PENDING:
                print(f"PENDING {name}: {size} B ({PENDING[name]})")
                continue
            cap = MARGIN if name in MARGIN_SKILLS else LIMIT
            if size > cap:
                failures.append(f"{name}: {size} B > {cap} B")
        self.assertFalse(failures, "; ".join(failures))

    def test_pending_still_pending(self):
        sizes = dict(_skills("codex"))
        for name in PENDING:
            if name in sizes and sizes[name] <= LIMIT:
                self.fail(f"{name} is now within the limit; remove it from PENDING")

    def test_report_other_harnesses(self):
        for harness in ("claude-code", "copilot", "antigravity"):
            for name, size in _skills(harness):
                print(f"report {harness}/{name}: {size} B")


if __name__ == "__main__":
    sys.exit(0 if unittest.main(exit=False, verbosity=1).result.wasSuccessful() else 1)
