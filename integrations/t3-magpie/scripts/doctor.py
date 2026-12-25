#!/usr/bin/env python3
"""Read-only diagnostics for the magpie-agy-acp fork and T3/Pi/Magpie runtime."""
from __future__ import annotations

import argparse
import json
import os
import subprocess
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
    collect_plugin_payload_files,
    current_git_metadata,
    find_bun_binary,
    load_package_json,
    resolve_paths,
    sha256_file,
    verify_pagy_prompt_alignment,
)


def _cmd_version(argv: list[str]) -> str | None:
    try:
        r = subprocess.run(argv, text=True, capture_output=True, timeout=5)
        if r.returncode == 0:
            out = (r.stdout or r.stderr).strip().splitlines()
            return out[0].strip() if out else None
    except (OSError, subprocess.SubprocessError):
        return None
    return None


def inspect_runtime(
    *,
    repo_root: Path = REPO_ROOT,
    home: Path | None = None,
    plugin_dir: Path | None = None,
    bin_dir: Path | None = None,
    state_dir: Path | None = None,
    magpie_config_dir: Path | None = None,
    t3_settings_path: Path | None = None,
) -> dict[str, Any]:
    paths = resolve_paths(
        home=home,
        plugin_dir=plugin_dir,
        bin_dir=bin_dir,
        state_dir=state_dir,
        magpie_config_dir=magpie_config_dir,
        t3_settings_path=t3_settings_path,
    )
    warnings: list[str] = []
    errors: list[str] = []

    pkg = load_package_json(repo_root)
    prompt_ok, prompt_msg = verify_pagy_prompt_alignment(repo_root)
    if not prompt_ok:
        errors.append(prompt_msg)

    # Plugin comparison (read-only)
    plugin_info: dict[str, Any] = {
        "target": str(paths.plugin_dir),
        "exists": paths.plugin_dir.is_dir(),
        "name": None,
        "version": None,
        "matched": 0,
        "differing": [],
        "missing": [],
    }
    if paths.plugin_dir.is_dir():
        target_pkg_path = paths.plugin_dir / "package.json"
        if target_pkg_path.is_file():
            try:
                tpkg = json.loads(target_pkg_path.read_text(encoding="utf-8"))
                plugin_info["name"] = tpkg.get("name")
                plugin_info["version"] = tpkg.get("version")
            except (OSError, ValueError):
                errors.append("Installed plugin package.json is unreadable")
        for rel in collect_plugin_payload_files(repo_root, include_tests=True):
            src = repo_root / rel
            dst = paths.plugin_dir / rel
            if not dst.is_file():
                plugin_info["missing"].append(rel)
            elif sha256_file(src) != sha256_file(dst):
                plugin_info["differing"].append(rel)
            else:
                plugin_info["matched"] += 1
        if plugin_info["differing"] or plugin_info["missing"]:
            warnings.append(
                f"Installed plugin differs from repo ({len(plugin_info['differing'])} changed, "
                f"{len(plugin_info['missing'])} missing)"
            )
    else:
        warnings.append("Installed plugin directory not found")

    # Launchers comparison (read-only)
    launchers_info: dict[str, Any] = {}
    for name in LAUNCHERS:
        src = repo_root / "integrations/t3-magpie/bin" / name
        dst = paths.bin_dir / name
        entry: dict[str, Any] = {
            "target": str(dst),
            "exists": dst.is_file(),
            "executable": bool(dst.is_file() and os.access(dst, os.X_OK)),
            "in_sync": False,
        }
        if dst.is_file() and src.is_file():
            entry["in_sync"] = sha256_file(src) == sha256_file(dst)
        if not entry["exists"]:
            warnings.append(f"Launcher missing: {name}")
        elif not entry["executable"]:
            warnings.append(f"Launcher not executable: {name}")
        elif not entry["in_sync"]:
            warnings.append(f"Launcher differs from repo: {name}")
        launchers_info[name] = entry

    # Non-sensitive Magpie posture (never read or emit keys/tokens/accounts)
    magpie_posture: dict[str, Any] = {
        "plugin_auto_update": None,
        "plugin_spec_present": False,
        "account_failover": None,
        "minimal_agent": None,
        "gateway_running_pid": None,
    }
    plugins_json = paths.magpie_config_dir / "plugins.json"
    if plugins_json.is_file():
        try:
            pdata = json.loads(plugins_json.read_text(encoding="utf-8"))
            for item in pdata.get("plugins", []):
                spec = str(item.get("spec", ""))
                if "agy-acp" in spec:
                    magpie_posture["plugin_spec_present"] = True
                    magpie_posture["plugin_auto_update"] = item.get("autoUpdate", "default")
                    if item.get("autoUpdate") != "off":
                        warnings.append("magpie-agy-acp autoUpdate is not set to 'off'")
        except (OSError, ValueError):
            warnings.append("Unable to parse Magpie plugins.json")

    settings_json = paths.magpie_config_dir / "settings.json"
    if settings_json.is_file():
        try:
            sdata = json.loads(settings_json.read_text(encoding="utf-8"))
            opts = sdata.get("pluginOptions", {}).get("agy-acp", {})
            magpie_posture["account_failover"] = bool(opts.get("account_failover", False))
            magpie_posture["minimal_agent"] = bool(opts.get("minimal_agent", False))
            if magpie_posture["account_failover"]:
                warnings.append("agy-acp account_failover is enabled")
        except (OSError, ValueError):
            warnings.append("Unable to parse Magpie settings.json")

    gateway_json = paths.magpie_config_dir / "gateway.json"
    if gateway_json.is_file():
        try:
            gdata = json.loads(gateway_json.read_text(encoding="utf-8"))
            pid = gdata.get("pid")
            if isinstance(pid, int) and pid > 0:
                try:
                    os.kill(pid, 0)
                    magpie_posture["gateway_running_pid"] = pid
                except OSError:
                    magpie_posture["gateway_running_pid"] = None
        except (OSError, ValueError):
            pass

    # Non-sensitive T3 posture (verify Codex global default & launcher paths)
    t3_posture: dict[str, Any] = {
        "settings_present": paths.t3_settings_path.is_file(),
        "default_instance_id": None,
        "codex_is_default": False,
        "pi_pagy_1_configured": False,
        "antigravity_magpie_configured": False,
    }
    if paths.t3_settings_path.is_file():
        try:
            tdata = json.loads(paths.t3_settings_path.read_text(encoding="utf-8"))
            default_id = (tdata.get("defaultModelSelection") or {}).get("instanceId")
            t3_posture["default_instance_id"] = default_id
            t3_posture["codex_is_default"] = default_id == "codex"
            if default_id != "codex":
                warnings.append(f"T3 global default is {default_id!r}, expected 'codex'")
            instances = tdata.get("providerInstances") or {}
            pi_bin = ((instances.get("pi_pagy_1") or {}).get("config") or {}).get("binaryPath")
            agy_bin = ((instances.get("antigravity_magpie") or {}).get("config") or {}).get("binaryPath")
            t3_posture["pi_pagy_1_configured"] = bool(pi_bin)
            t3_posture["antigravity_magpie_configured"] = bool(agy_bin)
        except (OSError, ValueError):
            warnings.append("Unable to parse T3 settings.json")

    # Rescue path & deployment state
    rescue_present = paths.legacy_patches_dir.is_dir()
    deploy_file = paths.state_dir / "deployment.json"
    backups_dir = paths.state_dir / "backups"
    backup_count = (
        sum(1 for p in backups_dir.iterdir() if p.is_dir())
        if backups_dir.is_dir()
        else 0
    )
    bun_bin = find_bun_binary(paths.home)

    return {
        "ok": not errors,
        "strict_ok": not errors and not warnings,
        "repo": {
            "package": pkg.get("name"),
            "version": pkg.get("version"),
            "pagy_prompt_aligned": prompt_ok,
            **current_git_metadata(repo_root),
        },
        "tools": {
            "python3": sys.version.split()[0],
            "bun": _cmd_version([str(bun_bin), "--version"]) if bun_bin else None,
            "bun_path": str(bun_bin) if bun_bin else None,
        },
        "plugin": plugin_info,
        "launchers": launchers_info,
        "magpie": magpie_posture,
        "t3": t3_posture,
        "state": {
            "state_dir": str(paths.state_dir),
            "deployment_recorded": deploy_file.is_file(),
            "backup_count": backup_count,
            "legacy_rescue_patches_present": rescue_present,
        },
        "warnings": warnings,
        "errors": errors,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only doctor for T3/Pi/Magpie fork integration.")
    parser.add_argument("--json", action="store_true", help="Emit JSON report.")
    parser.add_argument("--strict", action="store_true", help="Exit non-zero on warnings as well as errors.")
    parser.add_argument("--plugin-dir", type=Path, default=None)
    parser.add_argument("--bin-dir", type=Path, default=None)
    parser.add_argument("--state-dir", type=Path, default=None)
    parser.add_argument("--magpie-config-dir", type=Path, default=None)
    parser.add_argument("--t3-settings-path", type=Path, default=None)
    args = parser.parse_args(argv)

    report = inspect_runtime(
        plugin_dir=args.plugin_dir,
        bin_dir=args.bin_dir,
        state_dir=args.state_dir,
        magpie_config_dir=args.magpie_config_dir,
        t3_settings_path=args.t3_settings_path,
    )

    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        print(f"Repository: {report['repo']['package']}@{report['repo']['version']} ({report['repo'].get('branch')} {str(report['repo'].get('head') or '')[:10]})")
        print(f"Bun: {report['tools']['bun'] or 'not found'}")
        plug = report["plugin"]
        print(
            f"Plugin: exists={plug['exists']} version={plug['version']} "
            f"matched={plug['matched']} differing={len(plug['differing'])} missing={len(plug['missing'])}"
        )
        for name, info in report["launchers"].items():
            print(f"Launcher {name}: exists={info['exists']} exec={info['executable']} in_sync={info['in_sync']}")
        print(
            f"Magpie: autoUpdate={report['magpie']['plugin_auto_update']} "
            f"account_failover={report['magpie']['account_failover']} "
            f"gateway_pid={report['magpie']['gateway_running_pid']}"
        )
        print(
            f"T3: codex_default={report['t3']['codex_is_default']} "
            f"pi_pagy_1={report['t3']['pi_pagy_1_configured']} "
            f"antigravity_magpie={report['t3']['antigravity_magpie_configured']}"
        )
        print(
            f"State: deployment_recorded={report['state']['deployment_recorded']} "
            f"backups={report['state']['backup_count']} "
            f"legacy_rescue_present={report['state']['legacy_rescue_patches_present']}"
        )
        for item in report["warnings"]:
            print(f"WARN: {item}")
        for item in report["errors"]:
            print(f"ERROR: {item}")

    if report["errors"]:
        return 1
    if args.strict and report["warnings"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
