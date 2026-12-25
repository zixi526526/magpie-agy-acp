# magpie-agy-acp Fork Guide

This repository is a public MIT-licensed fork of [`sidkang/agy-acp`](https://github.com/sidkang/agy-acp). Upstream copyright notices and licensing are preserved verbatim in [`LICENSE`](./LICENSE) and [`NOTICE.md`](./NOTICE.md).

## Purpose and Boundaries

- Keep upstream directory layout, package exports, and release checks (`scripts/check-release.mjs`) intact.
- Place general, upstreamable plugin fixes and regression tests in `src/` and `test/`.
- Keep local T3 Code / Pi / Magpie launchers, deployment, rollback, upgrade-check scripts, non-sensitive config templates, integration tests, and fix records under [`integrations/t3-magpie/`](./integrations/t3-magpie/README.md).
- Keep this repository safe for public hosting: never commit credentials, API keys, tokens, account identifiers, real emails, hostnames, usernames, session databases, or live logs.

## Upstream Rules Preserved

- **English-only repository hygiene**: Upstream `scripts/check-release.mjs` verifies that tracked and untracked files outside `README.zh-CN.md` and explicit localization fields contain no CJK or fullwidth characters. Keep all fork files in English.
- **`AGENTS.md` stays untracked**: Upstream `scripts/check-release.mjs` requires `.gitignore` to list `AGENTS.md` and fails if root `AGENTS.md` is tracked in Git. Use this file (`FORK.md`) and `integrations/t3-magpie/README.md` as the tracked maintainer entry points.
- **Package tarball boundary**: `package.json` `files` ships only the upstream plugin payload. `FORK.md`, `project.yaml`, and `integrations/` are excluded from `npm pack`.
- **Release workflow isolation**: `.github/workflows/release.yml` disables automatic `v*` tag triggers and gates every job on `github.repository == 'sidkang/agy-acp'` so fork tags or dispatches never publish to npm.

## Branch and Remote Policy

- `origin`: this fork (`zixi526526/magpie-agy-acp`).
- `upstream`: `sidkang/agy-acp` (fetch only; push URL disabled via `git remote set-url --push upstream no_push`).
- Never commit directly on the main checkout. Develop in an isolated worktree branch, run all checks, and open a PR targeting `zixi526526/magpie-agy-acp:main`.
- Never run `git push --tags` to `origin`.

## Local Fixes Carried on Top of Upstream

| ID | Area | Files | Record |
| --- | --- | --- | --- |
| 001 | Alias `agy`-reserved top-level `toolSummary` and deduplicate `required` | `src/types.ts`, `src/mcp/schema/sanitizer.ts`, `src/mcp/broker.ts`, `test/mcp-broker.test.ts` | [001-toolsummary-alias.md](./integrations/t3-magpie/docs/fixes/001-toolsummary-alias.md) |
| 002 | Guard `agy` 1.6 terminal 429 refusal notice with turn log evidence | `src/runtime/diagnostics.ts`, `test/runtime-diagnostics.test.ts` | [002-terminal-429-detection.md](./integrations/t3-magpie/docs/fixes/002-terminal-429-detection.md) |
| 003 | Reconcile multi-step ACP usage and raise WAL retry budget (3 -> 6) | `src/runtime/worker.ts`, `src/usage/tracker.ts`, `test/phase3.test.ts` | [003-token-accounting.md](./integrations/t3-magpie/docs/fixes/003-token-accounting.md) |
| 004 | Enforce 144 KiB UTF-8 single-turn budget for Pi via Magpie launcher | `src/sessions/coordinator.ts`, `src/sessions/prompt-render.ts`, `test/phase3.test.ts` | [004-pi-prompt-budget.md](./integrations/t3-magpie/docs/fixes/004-pi-prompt-budget.md) |

## Quick Commands

```bash
# Run offline unit tests, typecheck, and integration tests
integrations/t3-magpie/scripts/test-all.sh

# Read-only health check against current user paths
python3 integrations/t3-magpie/scripts/doctor.py

# Preview deployment without writing files
python3 integrations/t3-magpie/scripts/deploy.py --dry-run

# Deploy launchers and plugin files (atomic, with SHA-256 backup)
python3 integrations/t3-magpie/scripts/deploy.py

# Roll back the latest deployment
python3 integrations/t3-magpie/scripts/rollback.py

# Check upstream commits and overlap with local fix files
python3 integrations/t3-magpie/scripts/upgrade.py --check
```
