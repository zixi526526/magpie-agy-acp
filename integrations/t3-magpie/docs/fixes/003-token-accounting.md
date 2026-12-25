# 003: Multi-Step ACP Token Accounting and WAL Retry Window

## Symptoms

After turns with many sequential tool calls, Pi observed inflated context occupancy (sometimes near or above the declared context window) and triggered unexpected conversation compaction even when the actual last-step context was small.

## Scope

General plugin fix in `src/` and `test/`. Upstreamable to `sidkang/agy-acp`.

## Root Cause

1. The ACP prompt result usage sums across every tool step in the turn rather than reporting the final step's window occupancy.
2. When SQLite WAL rows for intermediate tool batches landed late (or were missing during the original 3 x 25 ms retry window), `StepUsageTracker.settlePromptTurnFromAcp` subtracted incomplete `turnReported` totals from the cumulative ACP total, leaking multi-step sums as a single step's context size.

## Reproduction

Run a 13-step tool turn under `complete`, `missing`, `late`, and `mixed` WAL visibility modes in `StepUsageTracker` and assert both the settled final-step usage and that step 13 (next turn) is not skipped or double-counted.

## Modified Files

- `src/runtime/worker.ts`
- `src/usage/tracker.ts`
- `test/phase3.test.ts`

## Fix Design

1. Raise tool-batch WAL wait retries from `3` to `6` (25 ms each -> 150 ms) in `src/runtime/worker.ts`.
2. Track `rowsInPrompt` and `batchesWithUsage` in `StepUsageTracker`:
   - Reconcile unseen rows against `stepCountInPrompt` and record `absorbedPending` so late rows are never charged to the next turn.
   - If intermediate tool batches were missing usage or row counts diverged, return only the final step from a complete WAL ledger, or return `emptyUsage()` (unknown) so Pi estimates conservatively instead of compacting on a multi-step sum.

## Regression Tests

- `test/phase3.test.ts`: `"Pi gets only the final step of a 13-step prompt: complete | missing | late | mixed"`.

## Before / After Data

- 13-step historical replay: whole-turn cumulative input was `975,667` tokens; actual final-step input was `90,961` tokens.
- After fix: `complete`, `late`, and `mixed` report final step (`4000` input + `70012` cacheRead + `20` output in fixture); `missing` returns zero/unknown without skipping subsequent turn step 13.

## Known Limitations

When WAL rows are missing completely, gateway billing statistics may undercount omitted steps and should not be treated as exact billing totals.

## Upstream Status

Not yet merged upstream as of `sidkang/agy-acp@v0.1.12`.

## Removal Criteria

Remove locally once upstream `sidkang/agy-acp` prevents cumulative multi-step ACP totals from being reported as final-step context occupancy across complete, late, mixed, and missing WAL states.
