# T3 Code / Pi / Magpie Integration

This directory centralizes local launchers, non-sensitive configuration templates, deployment/rollback/upgrade tooling, offline integration tests, live Pi RPC smoke tests, and technical fix records for running `magpie-agy-acp` behind T3 Code.

## Call Chain and Posture

- **T3 global default**: Codex (preserved unchanged).
- **Primary Magpie route (`pi_pagy_1` / `pagy-1`)**:
  `T3 -> ~/.local/share/magpie-t3/bin/pi-magpie -> Pi RPC -> Magpie -> magpie-agy-acp -> agy ACP`
- **Backup Magpie route (`antigravity_magpie`)**:
  `T3 -> ~/.local/share/magpie-t3/bin/agy -> Magpie -> magpie-agy-acp -> agy ACP`
- **Core binaries untouched**: T3 Code, Pi, Magpie, and `agy` binaries are never modified.

## Directory Layout

- `manifest.yaml`: Tested version matrix, context budgets, and deployment invariants.
- `bin/`: Managed launcher scripts (`pi-magpie`, `agy`).
- `config/`: Non-sensitive JSON templates for T3, Magpie plugin options, and Pi defaults.
- `scripts/`:
  - `doctor.py`: Read-only health check (plugin drift, launchers, Codex default, rescue path).
  - `deploy.py`: Atomic deployment with SHA-256 backups under `~/.local/state/magpie-t3/backups/`.
  - `rollback.py`: SHA-256 verified atomic rollback to a recorded pre-deploy snapshot.
  - `upgrade.py`: Read-only upstream commit/tag drift and local-fix overlap check.
  - `test-all.sh`: Unified offline verification suite (Python + Bun + release gate).
- `tests/`: Offline isolated unit/integration tests (`test_*.py`) plus live Pi RPC `smoke.py`.
- `docs/`: Upgrade/rollback guide and per-fix technical records (`docs/fixes/`).

## Quick Operations

```bash
# Offline tests (uses temp directories only; never touches live state)
integrations/t3-magpie/scripts/test-all.sh

# Read-only diagnostics
python3 integrations/t3-magpie/scripts/doctor.py

# Preview deployment changes
python3 integrations/t3-magpie/scripts/deploy.py --dry-run

# Apply atomic deployment (creates SHA-256 backup; never touches credentials or rescue patches)
python3 integrations/t3-magpie/scripts/deploy.py

# List and roll back deployments
python3 integrations/t3-magpie/scripts/rollback.py --list
python3 integrations/t3-magpie/scripts/rollback.py --dry-run
python3 integrations/t3-magpie/scripts/rollback.py

# Compare fork with upstream/main
python3 integrations/t3-magpie/scripts/upgrade.py --check
```

## Live Pi RPC Smoke (Uses Real Quota)

Run only in a trusted local environment with an active Magpie gateway:

```bash
python3 integrations/t3-magpie/tests/smoke.py short
python3 integrations/t3-magpie/tests/smoke.py edit
python3 integrations/t3-magpie/tests/smoke.py chain
python3 integrations/t3-magpie/tests/smoke.py oversize
python3 integrations/t3-magpie/tests/smoke.py long
python3 integrations/t3-magpie/tests/smoke.py history
```

## Troubleshooting Layer Guide

| Symptom | Layer | Fix Record |
| --- | --- | --- |
| Repeated 429 under default Pi prompt | `bin/pi-magpie` compact prompt | [004-pi-prompt-budget.md](./docs/fixes/004-pi-prompt-budget.md) |
| Terminal 429 refusal returned as normal text | `src/runtime/diagnostics.ts` | [002-terminal-429-detection.md](./docs/fixes/002-terminal-429-detection.md) |
| Unexpected compaction after multi-tool turns | `src/usage/tracker.ts`, `src/runtime/worker.ts` | [003-token-accounting.md](./docs/fixes/003-token-accounting.md) |
| Single oversized user turn triggers compaction loop | `src/sessions/coordinator.ts`, `src/sessions/prompt-render.ts` | [004-pi-prompt-budget.md](./docs/fixes/004-pi-prompt-budget.md) |
| MCP tool declaring `toolSummary` fails schema check | `src/types.ts`, `src/mcp/schema/sanitizer.ts`, `src/mcp/broker.ts` | [001-toolsummary-alias.md](./docs/fixes/001-toolsummary-alias.md) |
