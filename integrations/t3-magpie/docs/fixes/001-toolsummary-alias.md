# 001: MCP `toolSummary` Alias and `required` Deduplication

## Symptoms

When a client registers an MCP tool whose input schema already declares a top-level `toolSummary` property (especially in `required`), `agy` fails JSON Schema 2020-12 validation (`uniqueItems` violation on `required`) or strips the caller's `toolSummary` argument before forwarding `tools/call`.

## Scope

General plugin fix in `src/` and `test/`. Upstreamable to `sidkang/agy-acp`.

## Root Cause

`agy` unconditionally injects a top-level `toolSummary` property into every MCP tool's `properties` and `required` list, and removes `toolSummary` from incoming `tools/call` arguments before passing them to the MCP server. Duplicate entries in `required` also fail strict JSON Schema 2020-12 validation.

## Reproduction

Register a tool with `properties.toolSummary` and `required: ["CommandLine", "toolSummary"]` through the MCP broker and inspect sanitized schema + `tools/call` argument round-trip.

## Modified Files

- `src/types.ts`
- `src/mcp/schema/sanitizer.ts`
- `src/mcp/broker.ts`
- `test/mcp-broker.test.ts`

## Fix Design

1. Deduplicate `required` arrays during schema sanitization.
2. Detect caller-declared top-level `toolSummary` (in `properties` or `required`) and rewrite it to a collision-free alias (`_magpie_toolSummary`, `_magpie_toolSummary_1`, ...), recording `toolSummaryAlias` and `requiresToolSummary` on `NormalizedToolDef`.
3. In `broker.ts`, restore the aliased argument back to `toolSummary` on `tools/call` (with `originalName` fallback if required and missing).

## Regression Tests

- `test/mcp-broker.test.ts`: `"deduplicates required arrays and aliases agy-reserved top-level toolSummary round-trip"`.

## Before / After Data

- Before: `agy` rejected tool registration with duplicate `required: [..., "toolSummary", "toolSummary"]` or dropped caller `toolSummary`.
- After: Sanitized schema exposes `_magpie_toolSummary` without collision; broker restores exact `toolSummary` value on `tools/call`.

## Known Limitations

Only aliases top-level `toolSummary`. Nested properties named `toolSummary` are not stripped by `agy` and remain untouched.

## Upstream Status

Not yet merged upstream as of `sidkang/agy-acp@v0.1.12`.

## Removal Criteria

Remove locally once upstream `sidkang/agy-acp` deduplicates `required` arrays and preserves caller-declared top-level `toolSummary` across `tools/list` and `tools/call` with regression tests.
