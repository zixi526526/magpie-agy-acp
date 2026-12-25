# 004: Pi via Magpie 144 KiB Single-Turn UTF-8 Budget

## Symptoms

Sending a single very large user message through Pi via Magpie either silently truncated its tail inside `agy` or returned an overflow error that caused Pi to attempt repeated session compaction (which cannot shrink a single oversized user message).

## Scope

Local compatibility policy coupled to `integrations/t3-magpie/bin/pi-magpie` and observed `agy` 1.6.4 behavior. Keep opt-in via launcher prompt marker and always honor explicit `AGY_BRIDGE_MAX_PROMPT_BYTES`.

## Root Cause

Empirically on `agy 1.6.4`, a 160,000-byte single-turn probe preserved start/middle/end markers while a 300,000-byte probe silently dropped its tail. Standard overflow handling in Pi triggers conversation compaction, which fails to resolve a single oversized turn.

## Reproduction

Render a single user message of exactly `144 * 1024` UTF-8 bytes (including a 4-byte emoji) and one of `144 * 1024 + 1` bytes with `{ pagy: true }`, plus an oversized live Pi RPC turn via `smoke.py oversize`.

## Modified Files

- `src/sessions/coordinator.ts`
- `src/sessions/prompt-render.ts`
- `test/phase3.test.ts`
- `integrations/t3-magpie/bin/pi-magpie` (marker alignment)

## Fix Design

1. `pagyPrompt(system)` returns `true` only when `AGY_BRIDGE_MAX_PROMPT_BYTES` is unset and `system` contains the compact Pi-via-Magpie launcher sentence.
2. When `opts.pagy` is enabled and the trimmed UTF-8 byte length of `turnText + prefillText` exceeds `144 * 1024` bytes (`147,456` B), throw `BridgeHttpError(400, "invalid_request_error", ...)` instructing the user to split the message or read files in parts — avoiding futile compaction loops.
3. Custom prompts or explicit `AGY_BRIDGE_MAX_PROMPT_BYTES` retain upstream behavior untouched.

## Regression Tests

- `test/phase3.test.ts`: `"pagy preserves a large UTF-8 turn and rejects excess bytes without forcing compaction"`.
- `integrations/t3-magpie/tests/test_repo_hygiene.py`: verifies prompt marker alignment between `bin/pi-magpie` and `src/sessions/prompt-render.ts`.
- `integrations/t3-magpie/tests/smoke.py oversize`: verifies live rejection without compaction followed by clean `new_session`.

## Before / After Data

- Verified baseline (Magpie 0.1.7576, `agy` 1.6.4, Pi 1.11.0): 3 batches of 5,000 synthetic lines reached `258,702` tokens with all markers recovered; an oversized turn is rejected cleanly without compaction.

## Known Limitations

Threshold is tuned to `agy 1.6.4` and the local `pi-magpie` launcher string. Re-measure before raising or dropping when upgrading `agy` or Pi.

## Upstream Status

Intentional local fork policy; not proposed for upstream default behavior.

## Removal Criteria

Re-evaluate whenever `agy` removes silent tail truncation on large single turns or Pi handles non-compactable single-turn limits natively.
