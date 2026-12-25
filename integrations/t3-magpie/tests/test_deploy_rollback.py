"""Offline isolated-HOME tests for deploy.py, doctor.py, and rollback.py."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
SCRIPTS_DIR = TESTS_DIR.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from common import REPO_ROOT, sha256_file
from deploy import deploy
from doctor import inspect_runtime
from rollback import list_backups, rollback


class TestDeployAndRollback(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.home = Path(self._tmp.name) / "home"
        self.home.mkdir()

        self.magpie_cfg = self.home / ".config/magpie"
        self.plugin_dir = self.magpie_cfg / "plugins/node_modules/magpie-agy-acp"
        self.bin_dir = self.home / ".local/share/magpie-t3/bin"
        self.state_dir = self.home / ".local/state/magpie-t3"
        self.patches_dir = self.home / ".local/share/magpie-t3/patches/pagy-0.1.12"
        self.t3_settings = self.home / ".t3/userdata/settings.json"

        # Seed fake upstream-like plugin install + untouched credentials + rescue patches
        self.plugin_dir.mkdir(parents=True)
        (self.plugin_dir / "package.json").write_text(
            json.dumps({"name": "magpie-agy-acp", "version": "0.1.12"}) + "\n",
            encoding="utf-8",
        )
        (self.plugin_dir / "src/runtime").mkdir(parents=True)
        (self.plugin_dir / "src/runtime/diagnostics.ts").write_text("// old upstream file\n", encoding="utf-8")

        self.bin_dir.mkdir(parents=True)
        (self.bin_dir / "pi-magpie").write_text("#!/usr/bin/env bash\necho old-pi\n", encoding="utf-8")
        (self.bin_dir / "pi-magpie").chmod(0o755)

        # Credentials, configs, and legacy rescue path must NEVER be touched.
        self.cred_file = self.magpie_cfg / "t3-gateway-key.txt"
        self.cred_file.write_text("dummy-local-gateway-value\n", encoding="utf-8")
        (self.magpie_cfg / "plugins.json").write_text(
            json.dumps({"plugins": [{"spec": "https://github.com/sidkang/agy-acp", "autoUpdate": "off"}]}),
            encoding="utf-8",
        )
        (self.magpie_cfg / "settings.json").write_text(
            json.dumps({"pluginOptions": {"agy-acp": {"account_failover": False, "minimal_agent": False}}}),
            encoding="utf-8",
        )
        self.t3_settings.parent.mkdir(parents=True)
        self.t3_settings.write_text(
            json.dumps(
                {
                    "defaultModelSelection": {"instanceId": "codex", "model": "example-codex"},
                    "providerInstances": {
                        "pi_pagy_1": {"config": {"binaryPath": str(self.bin_dir / "pi-magpie")}},
                        "antigravity_magpie": {"config": {"binaryPath": str(self.bin_dir / "agy")}},
                    },
                }
            ),
            encoding="utf-8",
        )
        self.patches_dir.mkdir(parents=True)
        self.rescue_marker = self.patches_dir / "README.md"
        self.rescue_marker.write_text("legacy rescue marker\n", encoding="utf-8")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_dry_run_deploy_doctor_and_rollback_roundtrip(self) -> None:
        before_diag = (self.plugin_dir / "src/runtime/diagnostics.ts").read_bytes()
        before_pi = (self.bin_dir / "pi-magpie").read_bytes()
        before_cred = self.cred_file.read_bytes()
        before_t3 = self.t3_settings.read_bytes()
        before_rescue = self.rescue_marker.read_bytes()

        # 1. Dry-run makes zero filesystem modifications.
        dry = deploy(home=self.home, dry_run=True)
        self.assertFalse(dry["applied"])
        self.assertGreater(dry["changed_count"], 0)
        self.assertFalse(self.state_dir.exists())
        self.assertEqual((self.plugin_dir / "src/runtime/diagnostics.ts").read_bytes(), before_diag)
        self.assertFalse((self.bin_dir / "agy").exists())

        # 2. Actual deploy updates plugin + launchers, records backup, preserves untouched paths.
        applied = deploy(home=self.home)
        self.assertTrue(applied["applied"])
        self.assertIsNotNone(applied["backup_id"])
        self.assertEqual(
            sha256_file(self.plugin_dir / "src/runtime/diagnostics.ts"),
            sha256_file(REPO_ROOT / "src/runtime/diagnostics.ts"),
        )
        self.assertEqual(
            sha256_file(self.bin_dir / "pi-magpie"),
            sha256_file(REPO_ROOT / "integrations/t3-magpie/bin/pi-magpie"),
        )
        self.assertTrue(os.access(self.bin_dir / "agy", os.X_OK))
        self.assertEqual(self.cred_file.read_bytes(), before_cred)
        self.assertEqual(self.t3_settings.read_bytes(), before_t3)
        self.assertEqual(self.rescue_marker.read_bytes(), before_rescue)

        # 3. Doctor sees clean sync & Codex default & preserved rescue path.
        doc = inspect_runtime(home=self.home)
        self.assertTrue(doc["ok"])
        self.assertTrue(doc["strict_ok"], f"Unexpected doctor warnings: {doc['warnings']}")
        self.assertTrue(doc["t3"]["codex_is_default"])
        self.assertTrue(doc["state"]["deployment_recorded"])
        self.assertTrue(doc["state"]["legacy_rescue_patches_present"])

        # 4. Re-deploy is idempotent (zero changes).
        second = deploy(home=self.home)
        self.assertFalse(second["applied"])
        self.assertEqual(second["changed_count"], 0)

        # 5. Out-of-band edit blocks rollback unless --force.
        diag_path = self.plugin_dir / "src/runtime/diagnostics.ts"
        deployed_diag = diag_path.read_bytes()
        diag_path.write_text("// unexpected manual edit\n", encoding="utf-8")
        with self.assertRaises(RuntimeError):
            rollback(home=self.home)
        diag_path.write_bytes(deployed_diag)

        # 6. Rollback restores pre-deploy bytes and removes newly added files.
        backups = list_backups(self.state_dir)
        self.assertEqual(len(backups), 1)
        rb_dry = rollback(home=self.home, dry_run=True)
        self.assertFalse(rb_dry["applied"])
        self.assertGreater(len(rb_dry["restored"]), 0)
        self.assertGreater(len(rb_dry["removed"]), 0)

        rb = rollback(home=self.home)
        self.assertTrue(rb["applied"])
        self.assertEqual(diag_path.read_bytes(), before_diag)
        self.assertEqual((self.bin_dir / "pi-magpie").read_bytes(), before_pi)
        self.assertFalse((self.bin_dir / "agy").exists())
        self.assertFalse((self.plugin_dir / "src/usage/tracker.ts").exists())
        self.assertEqual(self.cred_file.read_bytes(), before_cred)
        self.assertEqual(self.t3_settings.read_bytes(), before_t3)
        self.assertEqual(self.rescue_marker.read_bytes(), before_rescue)

    def test_deploy_refuses_symlink_destination(self) -> None:
        outside = self.home / "outside.txt"
        outside.write_text("do-not-overwrite\n", encoding="utf-8")
        (self.bin_dir / "agy").symlink_to(outside)
        with self.assertRaises(ValueError):
            deploy(home=self.home)
        self.assertEqual(outside.read_text(encoding="utf-8"), "do-not-overwrite\n")


if __name__ == "__main__":
    unittest.main()
