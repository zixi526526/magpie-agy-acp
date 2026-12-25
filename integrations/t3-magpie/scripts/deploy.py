#!/usr/bin/env python3
"""Atomic, reversible deployment of magpie-agy-acp plugin files and T3 launchers.

Never touches credentials, logins, gateway keys, T3 default Codex settings,
Magpie provider/plugin configs, or legacy rescue patches.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from common import (
    LAUNCHERS,
    PACKAGE_NAME,
    REPO_ROOT,
    atomic_write_bytes,
    atomic_write_json,
    collect_plugin_payload_files,
    current_git_metadata,
    ensure_no_symlink_components,
    load_package_json,
    resolve_paths,
    sha256_bytes,
    sha256_file,
    verify_pagy_prompt_alignment,
)


def _plan_entries(
    *,
    repo_root: Path,
    plugin_dir: Path,
    bin_dir: Path,
    include_plugin: bool,
    include_launchers: bool,
    init_plugin_dir: bool,
) -> list[dict[str, Any]]:
    plan: list[dict[str, Any]] = []

    if include_plugin:
        if plugin_dir.is_symlink():
            raise ValueError(f"Refusing symlink plugin directory: {plugin_dir}")
        if not plugin_dir.exists():
            if not init_plugin_dir:
                raise FileNotFoundError(
                    f"Plugin directory does not exist: {plugin_dir} "
                    "(pass --init-plugin-dir to create a new target directory)"
                )
        else:
            pkg_file = plugin_dir / "package.json"
            if not pkg_file.is_file() or pkg_file.is_symlink():
                raise ValueError(f"Target plugin directory lacks a regular package.json: {plugin_dir}")
            target_pkg = json.loads(pkg_file.read_text(encoding="utf-8"))
            if target_pkg.get("name") != PACKAGE_NAME:
                raise ValueError(
                    f"Unexpected target package name {target_pkg.get('name')!r}, expected {PACKAGE_NAME!r}"
                )

        for rel in collect_plugin_payload_files(repo_root, include_tests=True):
            src = repo_root / rel
            dst = plugin_dir / rel
            if plugin_dir.exists():
                ensure_no_symlink_components(dst, plugin_dir)
            src_bytes = src.read_bytes()
            src_sha = sha256_bytes(src_bytes)
            src_mode = 0o755 if os.access(src, os.X_OK) else 0o644
            if dst.exists():
                if not dst.is_file():
                    raise ValueError(f"Destination exists and is not a regular file: {dst}")
                dst_sha = sha256_file(dst)
                dst_mode = dst.stat().st_mode & 0o777
                action = "unchanged" if (dst_sha == src_sha and dst_mode == src_mode) else "update"
            else:
                dst_sha = None
                dst_mode = None
                action = "add"
            plan.append(
                {
                    "kind": "plugin",
                    "rel": rel,
                    "src": str(src),
                    "dst": str(dst),
                    "action": action,
                    "before_sha256": dst_sha,
                    "before_mode": dst_mode,
                    "after_sha256": src_sha,
                    "after_mode": src_mode,
                }
            )

    if include_launchers:
        if bin_dir.is_symlink():
            raise ValueError(f"Refusing symlink launcher directory: {bin_dir}")
        for name in LAUNCHERS:
            src = repo_root / "integrations/t3-magpie/bin" / name
            dst = bin_dir / name
            if bin_dir.exists():
                ensure_no_symlink_components(dst, bin_dir)
            src_bytes = src.read_bytes()
            src_sha = sha256_bytes(src_bytes)
            src_mode = 0o755
            if dst.exists():
                if not dst.is_file():
                    raise ValueError(f"Launcher destination exists and is not a regular file: {dst}")
                dst_sha = sha256_file(dst)
                dst_mode = dst.stat().st_mode & 0o777
                action = "unchanged" if (dst_sha == src_sha and dst_mode == src_mode) else "update"
            else:
                dst_sha = None
                dst_mode = None
                action = "add"
            plan.append(
                {
                    "kind": "launcher",
                    "rel": name,
                    "src": str(src),
                    "dst": str(dst),
                    "action": action,
                    "before_sha256": dst_sha,
                    "before_mode": dst_mode,
                    "after_sha256": src_sha,
                    "after_mode": src_mode,
                }
            )
    return plan


def deploy(
    *,
    repo_root: Path = REPO_ROOT,
    home: Path | None = None,
    plugin_dir: Path | None = None,
    bin_dir: Path | None = None,
    state_dir: Path | None = None,
    dry_run: bool = False,
    check_only: bool = False,
    include_plugin: bool = True,
    include_launchers: bool = True,
    init_plugin_dir: bool = False,
) -> dict[str, Any]:
    prompt_ok, prompt_msg = verify_pagy_prompt_alignment(repo_root)
    if not prompt_ok:
        raise ValueError(prompt_msg)

    paths = resolve_paths(
        home=home,
        plugin_dir=plugin_dir,
        bin_dir=bin_dir,
        state_dir=state_dir,
    )
    plan = _plan_entries(
        repo_root=repo_root,
        plugin_dir=paths.plugin_dir,
        bin_dir=paths.bin_dir,
        include_plugin=include_plugin,
        include_launchers=include_launchers,
        init_plugin_dir=init_plugin_dir,
    )
    changes = [item for item in plan if item["action"] != "unchanged"]
    pkg = load_package_json(repo_root)
    git_meta = current_git_metadata(repo_root)

    summary: dict[str, Any] = {
        "dry_run": dry_run,
        "check_only": check_only,
        "package": pkg.get("name"),
        "version": pkg.get("version"),
        "git_head": git_meta.get("head"),
        "plugin_dir": str(paths.plugin_dir),
        "bin_dir": str(paths.bin_dir),
        "state_dir": str(paths.state_dir),
        "total_files": len(plan),
        "changed_count": len(changes),
        "added": [c["dst"] for c in changes if c["action"] == "add"],
        "updated": [c["dst"] for c in changes if c["action"] == "update"],
        "unchanged_count": len(plan) - len(changes),
        "applied": False,
        "backup_id": None,
        "reload_notice": (
            "No services were restarted. Restart Magpie only when the gateway is idle "
            "to load plugin changes; restart Pi sessions to pick up launcher updates."
        ),
    }

    if dry_run or check_only or not changes:
        return summary

    now = dt.datetime.now(dt.timezone.utc)
    deploy_id = now.strftime("%Y%m%dT%H%M%S.%fZ")
    backup_root = paths.state_dir / "backups" / deploy_id
    backup_files_root = backup_root / "files"
    backup_files_root.mkdir(parents=True, exist_ok=False)

    manifest_entries: list[dict[str, Any]] = []
    applied_ops: list[tuple[Path, bool, bytes | None, int | None]] = []

    try:
        for idx, item in enumerate(changes):
            dst = Path(item["dst"])
            src = Path(item["src"])
            new_bytes = src.read_bytes()
            existed = dst.exists()
            old_bytes: bytes | None = None
            old_mode: int | None = None
            backup_rel: str | None = None

            if existed:
                old_bytes = dst.read_bytes()
                old_mode = dst.stat().st_mode & 0o777
                if sha256_bytes(old_bytes) != item["before_sha256"]:
                    raise RuntimeError(f"Concurrent modification detected before deploy: {dst}")
                backup_rel = f"files/{idx:04d}-{item['kind']}-{dst.name}"
                atomic_write_bytes(backup_root / backup_rel, old_bytes, 0o600)

            manifest_entries.append(
                {
                    "kind": item["kind"],
                    "rel": item["rel"],
                    "dst": item["dst"],
                    "existed": existed,
                    "backup_rel": backup_rel,
                    "before_sha256": item["before_sha256"],
                    "before_mode": old_mode,
                    "after_sha256": item["after_sha256"],
                    "after_mode": item["after_mode"],
                }
            )
            atomic_write_bytes(dst, new_bytes, item["after_mode"])
            applied_ops.append((dst, existed, old_bytes, old_mode))

        manifest = {
            "schema_version": 1,
            "deploy_id": deploy_id,
            "created_at": now.isoformat(),
            "package": pkg.get("name"),
            "version": pkg.get("version"),
            "git_head": git_meta.get("head"),
            "plugin_dir": str(paths.plugin_dir),
            "bin_dir": str(paths.bin_dir),
            "entries": manifest_entries,
        }
        atomic_write_json(backup_root / "manifest.json", manifest, mode=0o600)
        atomic_write_json(
            paths.state_dir / "deployment.json",
            {
                "schema_version": 1,
                "active_deploy_id": deploy_id,
                "updated_at": now.isoformat(),
                "package": pkg.get("name"),
                "version": pkg.get("version"),
                "git_head": git_meta.get("head"),
                "plugin_dir": str(paths.plugin_dir),
                "bin_dir": str(paths.bin_dir),
                "changed_count": len(changes),
                "rolled_back": False,
            },
            mode=0o644,
        )
    except BaseException:
        for dst, existed, old_bytes, old_mode in reversed(applied_ops):
            try:
                if existed and old_bytes is not None and old_mode is not None:
                    atomic_write_bytes(dst, old_bytes, old_mode)
                elif not existed:
                    dst.unlink(missing_ok=True)
            except OSError:
                pass
        raise

    summary["applied"] = True
    summary["backup_id"] = deploy_id
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Atomically deploy magpie-agy-acp fork and launchers.")
    parser.add_argument("--dry-run", action="store_true", help="Preview changes without modifying files.")
    parser.add_argument("--check", action="store_true", help="Exit 1 if live targets differ from repository.")
    parser.add_argument("--json", action="store_true", help="Emit JSON output.")
    parser.add_argument("--skip-plugin", action="store_true", help="Do not sync plugin files.")
    parser.add_argument("--skip-launchers", action="store_true", help="Do not sync launcher binaries.")
    parser.add_argument("--init-plugin-dir", action="store_true", help="Allow creating a new plugin target directory.")
    parser.add_argument("--plugin-dir", type=Path, default=None)
    parser.add_argument("--bin-dir", type=Path, default=None)
    parser.add_argument("--state-dir", type=Path, default=None)
    args = parser.parse_args(argv)

    result = deploy(
        plugin_dir=args.plugin_dir,
        bin_dir=args.bin_dir,
        state_dir=args.state_dir,
        dry_run=args.dry_run,
        check_only=args.check,
        include_plugin=not args.skip_plugin,
        include_launchers=not args.skip_launchers,
        init_plugin_dir=args.init_plugin_dir,
    )

    if args.json:
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        mode = "CHECK" if args.check else ("DRY-RUN" if args.dry_run else "DEPLOY")
        print(
            f"[{mode}] {result['package']}@{result['version']} "
            f"changed={result['changed_count']} unchanged={result['unchanged_count']}"
        )
        for path in result["added"]:
            print(f"  + {path}")
        for path in result["updated"]:
            print(f"  ~ {path}")
        if result["applied"]:
            print(f"Backup ID: {result['backup_id']}")
            print(result["reload_notice"])
        elif not result["changed_count"]:
            print("All managed targets are already up to date.")

    if args.check and result["changed_count"] > 0:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
