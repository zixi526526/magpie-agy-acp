# Upgrade, Deployment, and Rollback Guide

## Safety Invariants

- Never commit credentials, gateway keys, OAuth tokens, account identifiers, real logs, or host-specific configuration into Git.
- Never run `git push --tags` to `origin`; keep `.github/workflows/release.yml` isolated to `sidkang/agy-acp`.
- Keep Magpie's `magpie-agy-acp` auto-update set to `off` (`magpie plugin autoupdate magpie-agy-acp off`) so unverified upstream updates do not overwrite local fixes.
- Keep T3 global default on Codex (`defaultModelSelection.instanceId == "codex"`).
- Keep the legacy local patch directory (`~/.local/share/magpie-t3/patches/`) intact as a secondary rescue path until explicitly retired.

## Checking Upstream Updates

```bash
# Fetch upstream read-only and inspect commit/file overlap with fixes 001-004
python3 integrations/t3-magpie/scripts/upgrade.py --check --fetch
```

When upstream advances:

1. Create an isolated worktree from `upstream/main` and run the unmodified upstream test suite first to establish the new baseline.
2. Inspect every fix reported as `upstream_touched` against its removal criteria in `docs/fixes/`.
3. Drop fixes upstream has absorbed; re-apply only the remaining fixes on a `sync/upstream-<version>` worktree branch.
4. Update `integrations/t3-magpie/manifest.yaml` with the tested version matrix.
5. Run `integrations/t3-magpie/scripts/test-all.sh` and open a PR targeting `zixi526526/magpie-agy-acp:main`.

## Deployment

Deployment syncs only the plugin payload files into `~/.config/magpie/plugins/node_modules/magpie-agy-acp` and the launchers into `~/.local/share/magpie-t3/bin/`. It never modifies credentials, `plugins.json`, `providers.json`, T3 settings, or `~/.local/share/magpie-t3/patches/`.

```bash
python3 integrations/t3-magpie/scripts/doctor.py
python3 integrations/t3-magpie/scripts/deploy.py --dry-run
python3 integrations/t3-magpie/scripts/deploy.py
```

Restart Magpie only when the gateway is idle so the updated plugin loads cleanly. Restart active Pi processes to pick up launcher updates.

## Rollback

### Primary Rollback (Fork Deployment Snapshots)

Every `deploy.py` run writes an immutable backup under `~/.local/state/magpie-t3/backups/<deploy-id>/` with SHA-256 checksums for every modified or newly added file.

```bash
python3 integrations/t3-magpie/scripts/rollback.py --list
python3 integrations/t3-magpie/scripts/rollback.py --dry-run
python3 integrations/t3-magpie/scripts/rollback.py
```

Then restart Magpie when idle and restart Pi processes.

### Legacy Rescue Path (`~/.local/share/magpie-t3/patches/`)

The pre-fork local patch archive under `~/.local/share/magpie-t3/patches/pagy-0.1.12/` (with `maintain.py`, `manifest.json`, `pi-magpie.before`, `pi-magpie.after`, and `magpie-agy-acp-toolsummary.patch`) is preserved untouched by all scripts in this repository. If a deployment needs manual recovery independent of `~/.local/state/magpie-t3/`, follow `~/.local/share/magpie-t3/patches/pagy-0.1.12/README.md` while the gateway is idle.
