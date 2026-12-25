# 002: Terminal 429 Refusal Detection Guarded by Turn Log Evidence

## Symptoms

Under `agy >= 1.6.3`, a quota exhaustion refusal (`RESOURCE_EXHAUSTED (code 429)`) emitted as a final agent message was returned to clients as a normal assistant reply (`stopReason: stop`) instead of an HTTP 429 error.

## Scope

General plugin fix in `src/` and `test/`. Upstreamable to `sidkang/agy-acp`.

## Root Cause

`AGENT_TERMINAL_MARKERS` in `src/runtime/diagnostics.ts` did not include the `agy` 1.6.3+ terminal `RESOURCE_EXHAUSTED (code 429)` notice string.

## Reproduction

Emit a split `agent_message_chunk` containing `\n⚠ RESOURCE_EXHAUSTED (code 429): Resource has been exhausted (e.g. check quota).\n` both with and without matching turn retry log evidence in `AgySessionWorker`.

## Modified Files

- `src/runtime/diagnostics.ts`
- `test/runtime-diagnostics.test.ts`

## Fix Design

Add the exact `agy` 1.6.3+ `RESOURCE_EXHAUSTED (code 429)` marker to `AGENT_TERMINAL_MARKERS`. Because `AgySessionWorker` already gates terminal markers on current-turn upstream log evidence, real 429 refusals become structured 429 errors while literal text quoting the same string without log evidence is preserved verbatim.

## Regression Tests

- `test/runtime-diagnostics.test.ts`: `"agy 1.6 split terminal 429 needs current log evidence: false/true"`.

## Before / After Data

- Before: Real 429 terminal refusal returned as plain assistant text with HTTP 200.
- After: Real 429 with turn log evidence emits error status `429` with empty text; quoted text without log evidence stays intact.

## Known Limitations

Does not prevent genuine upstream rate limits; only classifies them accurately instead of masking them as normal replies.

## Upstream Status

Not yet merged upstream as of `sidkang/agy-acp@v0.1.12`.

## Removal Criteria

Remove locally once upstream `sidkang/agy-acp` includes this terminal 429 marker and keeps log-evidence gating for quoted text.
