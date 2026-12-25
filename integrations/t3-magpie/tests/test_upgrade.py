"""Offline bare-repo fixture tests for upgrade.py."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
SCRIPTS_DIR = TESTS_DIR.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from upgrade import check_upgrade


def _git(cwd: Path, *args: str) -> str:
    env = {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_AUTHOR_NAME": "Test Author",
        "GIT_AUTHOR_EMAIL": "test@example.com",
        "GIT_COMMITTER_NAME": "Test Author",
        "GIT_COMMITTER_EMAIL": "test@example.com",
    }
    return subprocess.run(
        ["git", "-C", str(cwd), *args],
        env=env,
        text=True,
        capture_output=True,
        check=True,
    ).stdout.strip()


class TestUpgradeCheck(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.upstream_bare = self.root / "upstream.git"
        self.upstream_work = self.root / "upstream-work"
        self.fork_work = self.root / "fork"

        self.upstream_bare.mkdir()
        _git(self.upstream_bare, "init", "--bare", "-b", "main")
        self.upstream_work.mkdir()
        _git(self.upstream_work, "init", "-b", "main")
        _git(self.upstream_work, "remote", "add", "origin", str(self.upstream_bare))

        (self.upstream_work / "package.json").write_text(
            json.dumps({"name": "magpie-agy-acp", "version": "0.1.12"}) + "\n",
            encoding="utf-8",
        )
        (self.upstream_work / "src/usage").mkdir(parents=True)
        (self.upstream_work / "src/usage/tracker.ts").write_text("export const v = 1;\n", encoding="utf-8")
        (self.upstream_work / "README.md").write_text("# upstream\n", encoding="utf-8")
        _git(self.upstream_work, "add", ".")
        _git(self.upstream_work, "commit", "-m", "initial v0.1.12")
        _git(self.upstream_work, "tag", "v0.1.12")
        _git(self.upstream_work, "push", "-u", "origin", "main", "--tags")

        subprocess.run(
            ["git", "clone", str(self.upstream_bare), str(self.fork_work)],
            check=True,
            capture_output=True,
        )
        _git(self.fork_work, "remote", "rename", "origin", "upstream")
        # Add one local fork commit.
        (self.fork_work / "FORK.md").write_text("# Fork\n", encoding="utf-8")
        _git(self.fork_work, "add", "FORK.md")
        _git(self.fork_work, "commit", "-m", "fork: add FORK.md")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_up_to_date_then_upstream_advance_and_fix_overlap(self) -> None:
        # 1. Fork ahead by 1, behind by 0.
        r0 = check_upgrade(repo_root=self.fork_work, upstream_ref="upstream/main")
        self.assertTrue(r0["up_to_date_with_upstream"])
        self.assertEqual(r0["ahead_commits"], 1)
        self.assertEqual(r0["behind_commits"], 0)
        self.assertEqual(r0["latest_upstream_tag"], "v0.1.12")
        self.assertTrue(all(item["status"] == "untouched" for item in r0["fix_overlap"]))

        # 2. Upstream pushes an unrelated docs commit.
        (self.upstream_work / "README.md").write_text("# upstream updated\n", encoding="utf-8")
        _git(self.upstream_work, "add", "README.md")
        _git(self.upstream_work, "commit", "-m", "docs: update readme")
        _git(self.upstream_work, "push", "origin", "main")

        r1 = check_upgrade(repo_root=self.fork_work, upstream_ref="upstream/main", do_fetch=True)
        self.assertFalse(r1["up_to_date_with_upstream"])
        self.assertEqual(r1["behind_commits"], 1)
        self.assertTrue(all(item["status"] == "untouched" for item in r1["fix_overlap"]))

        # 3. Upstream modifies src/usage/tracker.ts and tags v0.1.13.
        (self.upstream_work / "package.json").write_text(
            json.dumps({"name": "magpie-agy-acp", "version": "0.1.13"}) + "\n",
            encoding="utf-8",
        )
        (self.upstream_work / "src/usage/tracker.ts").write_text("export const v = 2;\n", encoding="utf-8")
        _git(self.upstream_work, "add", ".")
        _git(self.upstream_work, "commit", "-m", "fix(usage): settle multi-step prompt")
        _git(self.upstream_work, "tag", "v0.1.13")
        _git(self.upstream_work, "push", "origin", "main", "--tags")

        r2 = check_upgrade(repo_root=self.fork_work, upstream_ref="upstream/main", do_fetch=True)
        self.assertEqual(r2["behind_commits"], 2)
        self.assertEqual(r2["fork_version"], "0.1.12")
        self.assertEqual(r2["upstream_version"], "0.1.13")
        self.assertEqual(r2["latest_upstream_tag"], "v0.1.13")
        by_id = {item["id"]: item for item in r2["fix_overlap"]}
        self.assertEqual(by_id["003-token-accounting"]["status"], "upstream_touched")
        self.assertEqual(by_id["003-token-accounting"]["touched_files"], ["src/usage/tracker.ts"])
        self.assertEqual(by_id["001-toolsummary-alias"]["status"], "untouched")


if __name__ == "__main__":
    unittest.main()
