#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../../.." && pwd -P)"

echo "=== [1/4] Shell syntax check ==="
bash -n "$REPO_ROOT/integrations/t3-magpie/bin/pi-magpie"
bash -n "$REPO_ROOT/integrations/t3-magpie/bin/agy"
bash -n "$REPO_ROOT/integrations/t3-magpie/scripts/test-all.sh"

echo "=== [2/4] Python integration & hygiene tests ==="
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover \
  -s "$REPO_ROOT/integrations/t3-magpie/tests" \
  -p 'test_*.py' -v

BUN_BIN=""
if command -v bun >/dev/null 2>&1; then
  BUN_BIN="$(command -v bun)"
else
  BUN_BIN="$(python3 -c '
import sys
sys.path.insert(0, sys.argv[1])
from common import find_bun_binary
p = find_bun_binary()
print(str(p) if p else "")
' "$SCRIPT_DIR")"
fi

if [[ -z "$BUN_BIN" ]]; then
  echo "ERROR: Bun binary not found on PATH or under ~/.config/magpie/runtimes/bun" >&2
  exit 1
fi

echo "=== [3/4] Plugin Bun tests & TypeScript typecheck (isolated HOME/TMPDIR) ==="
echo "Using Bun: $BUN_BIN ($("$BUN_BIN" --version))"
TMP_ROOT="$(mktemp -d)"
trap 'rm -rf "$TMP_ROOT"' EXIT
ISO_HOME="$TMP_ROOT/home"
ISO_TMP="$TMP_ROOT/tmp"
BUN_SHIM_DIR="$TMP_ROOT/bun-bin"
mkdir -p "$ISO_HOME" "$ISO_TMP" "$BUN_SHIM_DIR"
ln -s "$BUN_BIN" "$BUN_SHIM_DIR/bun"

# Note: npm 12 outputs an object rather than an array for `npm pack --dry-run --json`,
# which upstream scripts/check-release.mjs (targeted at Node 24 / npm 11) does not parse.
# When local npm >= 12 is detected, build a clean PATH with bun and standard tools minus
# system npm 12, then validate `npm pack --dry-run --json` explicitly below.
NPM_MAJOR=""
if command -v npm >/dev/null 2>&1; then
  NPM_MAJOR="$(npm --version 2>/dev/null | cut -d. -f1 || true)"
fi

TEST_PATH="$BUN_SHIM_DIR:$PATH"
if [[ -n "$NPM_MAJOR" && "$NPM_MAJOR" -ge 12 ]]; then
  echo "INFO: Detected npm $NPM_MAJOR; omitting npm from check-release PATH and validating npm pack separately."
  for tool in bash sh env git node python3 ps kill rm mv cp mkdir mktemp cat sed awk grep tr cut head tail wc sleep touch chmod uname id dirname basename readlink realpath true false find sort stat ls tar gzip xargs printf diff cmp; do
    if found="$(command -v "$tool" 2>/dev/null)"; then
      ln -sf "$found" "$BUN_SHIM_DIR/$tool"
    fi
  done
  TEST_PATH="$BUN_SHIM_DIR"
fi

(
  cd "$REPO_ROOT"
  PATH="$TEST_PATH" HOME="$ISO_HOME" TMPDIR="$ISO_TMP" bun test
)

if [[ -x "$REPO_ROOT/node_modules/.bin/tsc" ]]; then
  (
    cd "$REPO_ROOT"
    PATH="$TEST_PATH" HOME="$ISO_HOME" TMPDIR="$ISO_TMP" bun x tsc --noEmit
  )
else
  echo "INFO: local node_modules/.bin/tsc not present; skipping offline tsc (CI runs bun install --frozen-lockfile && bun x tsc --noEmit)."
fi

echo "=== [4/4] Upstream release gate (scripts/check-release.mjs) ==="
(
  cd "$REPO_ROOT"
  PATH="$TEST_PATH" HOME="$ISO_HOME" TMPDIR="$ISO_TMP" bun scripts/check-release.mjs
)

if [[ -n "$NPM_MAJOR" && "$NPM_MAJOR" -ge 12 ]]; then
  python3 -c '
import json, subprocess, sys
out = subprocess.check_output(
    ["npm", "pack", "--dry-run", "--json", "--ignore-scripts"],
    cwd=sys.argv[1], text=True
)
data = json.loads(out)
entry = data[0] if isinstance(data, list) else next(iter(data.values()))
packed = [f["path"] for f in entry["files"]]
need = [
    "package.json", "opencode.mjs", "opencode2.mjs", "src/index.ts",
    "assets/icon.svg", "docs/claude-bridge-parity.md",
    "README.md", "README.zh-CN.md", "LICENSE", "NOTICE.md",
]
for f in need:
    assert f in packed, f"missing required tarball file: {f}"
forbidden = [
    f for f in packed
    if f in ("AGENTS.md", "FORK.md", "project.yaml", ".env")
    or f.startswith(("test/", ".github/", "scripts/", "integrations/"))
    or (f.startswith("docs/") and f != "docs/claude-bridge-parity.md")
    or f.endswith(".lock")
]
assert not forbidden, f"forbidden tarball files: {forbidden}"
print(f"OK: npm pack (v12 JSON validated): {len(packed)} files, zero fork/integration leaks")
' "$REPO_ROOT"
fi

echo "ALL OFFLINE CHECKS PASSED."
