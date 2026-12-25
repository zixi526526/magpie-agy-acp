#!/usr/bin/env python3
"""Read-only upstream drift inspector and upgrade planner for magpie-agy-acp."""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from common import FIX_INVENTORY, REPO_ROOT, run_git


def _version_at_ref(repo: Path, ref: str) -> str | None:
    res = run_git(repo, "show", f"{ref}:package.json", check=False)
    if res.returncode != 0:
        return None
    try:
        return json.loads(res.stdout).get("version")
    except ValueError:
        return None


def _latest_semver_tag(repo: Path, ref: str) -> str | None:
    res = run_git(repo, "tag", "--merged", ref, "v*", check=False)
    if res.returncode != 0:
        return None
    parsed: list[tuple[tuple[int, int, int], str]] = []
    for raw in res.stdout.splitlines():
        tag = raw.strip()
        m = re.fullmatch(r"v(\d+)\.(\d+)\.(\d+)", tag)
        if m:
            parsed.append(((int(m.group(1)), int(m.group(2)), int(m.group(3))), tag))
    if not parsed:
        return None
    parsed.sort(key=lambda item: item[0], reverse=True)
    return parsed[0][1]


def check_upgrade(
    *,
    repo_root: Path = REPO_ROOT,
    base_ref: str = "HEAD",
    upstream_ref: str = "upstream/main",
    do_fetch: bool = False,
    remote: str = "upstream",
) -> dict[str, Any]:
    if do_fetch:
        run_git(repo_root, "fetch", remote, "--tags", check=True)

    base_sha = run_git(repo_root, "rev-parse", "--verify", f"{base_ref}^{{commit}}").stdout.strip()
    upstream_sha = run_git(repo_root, "rev-parse", "--verify", f"{upstream_ref}^{{commit}}").stdout.strip()
    merge_base = run_git(repo_root, "merge-base", base_sha, upstream_sha).stdout.strip()

    counts = run_git(
        repo_root, "rev-list", "--left-right", "--count", f"{base_sha}...{upstream_sha}"
    ).stdout.strip().split()
    ahead = int(counts[0])
    behind = int(counts[1])

    commits_raw = run_git(
        repo_root, "log", "--format=%H\t%cs\t%s", f"{base_sha}..{upstream_sha}"
    ).stdout.splitlines()
    upstream_commits = []
    for line in commits_raw:
        parts = line.split("\t", 2)
        if len(parts) == 3:
            upstream_commits.append({"sha": parts[0][:10], "date": parts[1], "subject": parts[2]})

    changed_upstream = sorted(
        {
            line.strip()
            for line in run_git(
                repo_root, "diff", "--name-only", f"{merge_base}..{upstream_sha}"
            ).stdout.splitlines()
            if line.strip()
        }
    )
    changed_set = set(changed_upstream)

    fix_overlap: list[dict[str, Any]] = []
    for fix in FIX_INVENTORY:
        touched = sorted(f for f in fix.files if f in changed_set)
        fix_overlap.append(
            {
                "id": fix.id,
                "title": fix.title,
                "scope": fix.scope,
                "status": "upstream_touched" if touched else "untouched",
                "touched_files": touched,
                "doc": fix.doc,
            }
        )

    fork_version = _version_at_ref(repo_root, base_sha)
    upstream_version = _version_at_ref(repo_root, upstream_sha)
    latest_tag = _latest_semver_tag(repo_root, upstream_sha)

    return {
        "up_to_date_with_upstream": behind == 0,
        "base_ref": base_ref,
        "base_sha": base_sha,
        "fork_version": fork_version,
        "upstream_ref": upstream_ref,
        "upstream_sha": upstream_sha,
        "upstream_version": upstream_version,
        "latest_upstream_tag": latest_tag,
        "merge_base": merge_base,
        "ahead_commits": ahead,
        "behind_commits": behind,
        "upstream_commits": upstream_commits,
        "upstream_changed_files": changed_upstream,
        "fix_overlap": fix_overlap,
        "recommended_steps": [
            "1. Create a managed worktree from upstream/main to test unmodified upstream baseline.",
            "2. Check each fix marked upstream_touched to decide whether upstream merged it.",
            "3. Re-apply only remaining needed fixes on a sync/upstream-<version> worktree branch.",
            "4. Run integrations/t3-magpie/scripts/test-all.sh and live Pi RPC smoke before PR merge.",
            "5. Deploy via deploy.py (auto-backups previous copy) and keep legacy patches until verified.",
        ],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Inspect upstream agy-acp changes against this fork.")
    parser.add_argument("--check", action="store_true", help="Run read-only upstream comparison (default).")
    parser.add_argument("--fetch", action="store_true", help="Fetch upstream remote and tags before comparing.")
    parser.add_argument("--remote", default="upstream", help="Upstream remote name (default: upstream).")
    parser.add_argument("--base-ref", default="HEAD", help="Local ref to compare (default: HEAD).")
    parser.add_argument("--upstream-ref", default="upstream/main", help="Upstream ref (default: upstream/main).")
    parser.add_argument("--repo", type=Path, default=REPO_ROOT, help="Repository path.")
    parser.add_argument("--json", action="store_true", help="Emit JSON report.")
    args = parser.parse_args(argv)

    report = check_upgrade(
        repo_root=args.repo,
        base_ref=args.base_ref,
        upstream_ref=args.upstream_ref,
        do_fetch=args.fetch,
        remote=args.remote,
    )

    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        print(
            f"Fork {report['fork_version']} ({report['base_sha'][:10]}) vs "
            f"Upstream {report['upstream_version']} ({report['upstream_sha'][:10]}, tag={report['latest_upstream_tag']})"
        )
        print(
            f"Merge-base: {report['merge_base'][:10]} | "
            f"ahead={report['ahead_commits']} behind={report['behind_commits']}"
        )
        if report["upstream_commits"]:
            print("Upstream commits not yet merged:")
            for c in report["upstream_commits"][:20]:
                print(f"  - {c['sha']} {c['date']} {c['subject']}")
        else:
            print("Fork already includes all commits from upstream ref.")
        print("Local fix overlap:")
        for item in report["fix_overlap"]:
            touched = ", ".join(item["touched_files"]) if item["touched_files"] else "none"
            print(f"  - {item['id']} [{item['status']}] touched={touched}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
