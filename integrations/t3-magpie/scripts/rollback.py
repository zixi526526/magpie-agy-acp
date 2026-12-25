#!/usr/bin/env python3
"""SHA-256 verified atomic rollback for magpie-agy-acp deployments."""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from common import (
    atomic_write_bytes,
    atomic_write_json,
    resolve_paths,
    sha256_bytes,
    sha256_file,
)


def list_backups(state_dir: Path) -> list[dict[str, Any]]:
    backups_root = state_dir / "backups"
    if not backups_root.is_dir():
        return []
    rows: list[dict[str, Any]] = []
    for child in sorted(backups_root.iterdir(), reverse=True):
        manifest_path = child / "manifest.json"
        if not child.is_dir() or not manifest_path.is_file():
            continue
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
        rows.append(
            {
                "deploy_id": data.get("deploy_id", child.name),
                "created_at": data.get("created_at"),
                "version": data.get("version"),
                "git_head": data.get("git_head"),
                "entry_count": len(data.get("entries", [])),
            }
        )
    return rows


def _select_backup_id(state_dir: Path, requested_id: str | None) -> str:
    if requested_id:
        return requested_id
    deploy_file = state_dir / "deployment.json"
    if deploy_file.is_file():
        data = json.loads(deploy_file.read_text(encoding="utf-8"))
        active = data.get("active_deploy_id")
        if isinstance(active, str) and active:
            return active
    rows = list_backups(state_dir)
    if not rows:
        raise FileNotFoundError(f"No deployment backups found in {state_dir / 'backups'}")
    return str(rows[0]["deploy_id"])


def rollback(
    *,
    home: Path | None = None,
    state_dir: Path | None = None,
    deploy_id: str | None = None,
    dry_run: bool = False,
    force: bool = False,
) -> dict[str, Any]:
    paths = resolve_paths(home=home, state_dir=state_dir)
    target_id = _select_backup_id(paths.state_dir, deploy_id)
    backup_root = paths.state_dir / "backups" / target_id
    manifest_path = backup_root / "manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Backup manifest not found: {manifest_path}")

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    entries = manifest.get("entries", [])
    plugin_root = Path(manifest["plugin_dir"])
    bin_root = Path(manifest["bin_dir"])

    restored: list[str] = []
    removed: list[str] = []
    verified_payloads: list[tuple[dict[str, Any], bytes | None]] = []

    # Phase 1: Verify every backup file and check for out-of-band target edits before writing anything.
    for entry in entries:
        dst = Path(entry["dst"])
        if dst.is_symlink():
            raise ValueError(f"Refusing to roll back symlink target: {dst}")

        if not force:
            if not dst.is_file():
                raise RuntimeError(f"Target file missing since deploy (pass --force to override): {dst}")
            cur_sha = sha256_file(dst)
            if cur_sha != entry["after_sha256"]:
                raise RuntimeError(
                    f"Target modified outside deployment (pass --force to override): {dst}"
                )

        if entry["existed"]:
            backup_file = backup_root / entry["backup_rel"]
            if not backup_file.is_file() or backup_file.is_symlink():
                raise FileNotFoundError(f"Backup copy missing: {backup_file}")
            raw = backup_file.read_bytes()
            if sha256_bytes(raw) != entry["before_sha256"]:
                raise RuntimeError(f"Backup checksum mismatch for {dst}")
            verified_payloads.append((entry, raw))
            restored.append(str(dst))
        else:
            verified_payloads.append((entry, None))
            removed.append(str(dst))

    result: dict[str, Any] = {
        "deploy_id": target_id,
        "dry_run": dry_run,
        "force": force,
        "restored": restored,
        "removed": removed,
        "applied": False,
        "reload_notice": (
            "No services were restarted. Restart Magpie only when the gateway is idle "
            "to load restored plugin files; restart Pi sessions to pick up restored launchers."
        ),
    }

    if dry_run:
        return result

    # Phase 2: Apply restore atomically.
    for entry, raw in verified_payloads:
        dst = Path(entry["dst"])
        if entry["existed"]:
            assert raw is not None
            atomic_write_bytes(dst, raw, int(entry["before_mode"]))
        else:
            dst.unlink(missing_ok=True)
            parent = dst.parent
            stop = plugin_root if entry["kind"] == "plugin" else bin_root
            while parent != stop and parent.is_relative_to(stop):
                try:
                    parent.rmdir()
                except OSError:
                    break
                parent = parent.parent

    now = dt.datetime.now(dt.timezone.utc)
    atomic_write_json(
        paths.state_dir / "deployment.json",
        {
            "schema_version": 1,
            "active_deploy_id": target_id,
            "updated_at": now.isoformat(),
            "rolled_back": True,
            "rolled_back_at": now.isoformat(),
            "restored_count": len(restored),
            "removed_count": len(removed),
        },
        mode=0o644,
    )
    result["applied"] = True
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Roll back a magpie-agy-acp deployment using SHA-256 backups.")
    parser.add_argument("--list", action="store_true", help="List available deployment backups.")
    parser.add_argument("--id", dest="deploy_id", default=None, help="Backup deploy_id to roll back.")
    parser.add_argument("--dry-run", action="store_true", help="Preview rollback without writing.")
    parser.add_argument("--force", action="store_true", help="Ignore out-of-band modifications on target files.")
    parser.add_argument("--json", action="store_true", help="Emit JSON output.")
    parser.add_argument("--state-dir", type=Path, default=None)
    args = parser.parse_args(argv)

    paths = resolve_paths(state_dir=args.state_dir)
    if args.list:
        rows = list_backups(paths.state_dir)
        if args.json:
            print(json.dumps({"backups": rows}, indent=2, sort_keys=True))
        else:
            if not rows:
                print("No backups recorded.")
            for row in rows:
                print(
                    f"{row['deploy_id']}  version={row['version']}  "
                    f"head={str(row['git_head'] or '')[:10]}  files={row['entry_count']}"
                )
        return 0

    result = rollback(
        state_dir=args.state_dir,
        deploy_id=args.deploy_id,
        dry_run=args.dry_run,
        force=args.force,
    )
    if args.json:
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        mode = "DRY-RUN" if args.dry_run else "ROLLBACK"
        print(
            f"[{mode}] backup={result['deploy_id']} "
            f"restored={len(result['restored'])} removed={len(result['removed'])}"
        )
        for path in result["restored"]:
            print(f"  <- {path}")
        for path in result["removed"]:
            print(f"  -  {path}")
        if result["applied"]:
            print(result["reload_notice"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
