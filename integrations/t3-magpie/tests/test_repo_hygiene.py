"""Static public-fork hygiene, safety boundary, and structural consistency tests."""
from __future__ import annotations

import json
import re
import sys
import unittest
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
SCRIPTS_DIR = TESTS_DIR.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from common import (
    FIX_INVENTORY,
    REPO_ROOT,
    load_manifest_summary,
    load_package_json,
    verify_pagy_prompt_alignment,
)

# Forbidden leak patterns for a public fork (hostnames, local user home paths, real credentials).
FORBIDDEN_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("private-key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("github-token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b")),
    ("github-pat", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{40,}\b")),
    ("google-api-key", re.compile(r"\bAIza[0-9A-Za-z_-]{30,}\b")),
    ("local-home-path", re.compile(r"/home/[a-z][a-z0-9_-]{2,}/")),
    ("private-host-tag", re.compile(r"\b(?:eos-kde|vm121|zixi-pc2?|workspace-eins)\b", re.IGNORECASE)),
)
CJK_RE = re.compile(r"[\u3000-\u303F\u4E00-\u9FFF\uFF01-\uFF60\uFFE0-\uFFE6]")


class TestRepoHygiene(unittest.TestCase):
    def test_release_workflow_is_isolated_to_upstream(self) -> None:
        text = (REPO_ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8")
        self.assertNotIn('tags: ["v*"]', text)
        self.assertGreaterEqual(text.count("github.repository == 'sidkang/agy-acp'"), 3)

    def test_gitignore_keeps_agents_md_untracked(self) -> None:
        lines = [
            line.strip()
            for line in (REPO_ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.strip().startswith("#")
        ]
        self.assertIn("AGENTS.md", lines)

    def test_pagy_prompt_marker_is_aligned(self) -> None:
        ok, msg = verify_pagy_prompt_alignment(REPO_ROOT)
        self.assertTrue(ok, msg)

    def test_fix_inventory_files_and_docs_exist(self) -> None:
        for fix in FIX_INVENTORY:
            self.assertTrue((REPO_ROOT / fix.doc).is_file(), f"Missing fix doc: {fix.doc}")
            for rel in fix.files:
                self.assertTrue((REPO_ROOT / rel).is_file(), f"Missing fix file: {rel}")

    def test_manifest_and_templates_are_consistent_and_valid_json(self) -> None:
        manifest = load_manifest_summary(REPO_ROOT)
        pkg = load_package_json(REPO_ROOT)
        self.assertEqual(manifest.get("tested_versions.agy_acp"), pkg["version"])
        self.assertEqual(manifest.get("providers.t3_global_default"), "codex")
        self.assertEqual(manifest.get("deployment.preserve_credentials"), "true")
        self.assertEqual(manifest.get("deployment.preserve_t3_default"), "true")
        self.assertEqual(manifest.get("deployment.preserve_legacy_rescue_patches"), "true")

        for tmpl in (REPO_ROOT / "integrations/t3-magpie/config").glob("*.template.json"):
            data = json.loads(tmpl.read_text(encoding="utf-8"))
            self.assertIsInstance(data, dict)

    def test_public_fork_contains_no_private_host_user_or_secret_leaks(self) -> None:
        skip_dirs = {".git", "node_modules", ".sandbox", "__pycache__"}
        for path in sorted(REPO_ROOT.rglob("*")):
            if not path.is_file() or any(part in skip_dirs for part in path.parts):
                continue
            rel = path.relative_to(REPO_ROOT).as_posix()
            # Skip this test file's own regex literal definitions.
            if rel == "integrations/t3-magpie/tests/test_repo_hygiene.py":
                continue
            raw = path.read_bytes()
            if b"\x00" in raw:
                continue
            text = raw.decode("utf-8", errors="replace")
            for name, pattern in FORBIDDEN_PATTERNS:
                match = pattern.search(text)
                self.assertIsNone(match, f"{rel} matched forbidden public-fork pattern {name}")

    def test_fork_added_files_are_english_only(self) -> None:
        targets = [
            REPO_ROOT / "FORK.md",
            REPO_ROOT / "project.yaml",
            REPO_ROOT / ".github/workflows/fork-ci.yml",
            REPO_ROOT / ".github/workflows/upstream-check.yml",
            REPO_ROOT / ".github/workflows/release.yml",
        ]
        targets.extend(
            p for p in (REPO_ROOT / "integrations").rglob("*") if p.is_file() and "__pycache__" not in p.parts
        )
        for path in targets:
            text = path.read_text(encoding="utf-8")
            self.assertIsNone(
                CJK_RE.search(text),
                f"{path.relative_to(REPO_ROOT)} contains CJK/fullwidth characters forbidden by scripts/check-release.mjs",
            )


if __name__ == "__main__":
    unittest.main()
