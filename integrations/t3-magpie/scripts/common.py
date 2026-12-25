"""Shared stdlib helpers for T3/Pi/Magpie integration scripts."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

INTEGRATION_ROOT = Path(__file__).resolve().parent.parent
REPO_ROOT = INTEGRATION_ROOT.parent.parent
LAUNCHERS = ("pi-magpie", "agy")
PAGY_PROMPT_MARKER = "You are a coding assistant running in Pi through Magpie."
PACKAGE_NAME = "magpie-agy-acp"


@dataclass(frozen=True)
class FixEntry:
    id: str
    title: str
    scope: str
    files: tuple[str, ...]
    doc: str


FIX_INVENTORY: tuple[FixEntry, ...] = (
    FixEntry(
        id="001-toolsummary-alias",
        title="Alias agy-reserved top-level toolSummary and deduplicate required",
        scope="general",
        files=(
            "src/types.ts",
            "src/mcp/schema/sanitizer.ts",
            "src/mcp/broker.ts",
            "test/mcp-broker.test.ts",
        ),
        doc="integrations/t3-magpie/docs/fixes/001-toolsummary-alias.md",
    ),
    FixEntry(
        id="002-terminal-429-detection",
        title="Guard agy 1.6 terminal 429 refusal notice with turn log evidence",
        scope="general",
        files=(
            "src/runtime/diagnostics.ts",
            "test/runtime-diagnostics.test.ts",
        ),
        doc="integrations/t3-magpie/docs/fixes/002-terminal-429-detection.md",
    ),
    FixEntry(
        id="003-token-accounting",
        title="Reconcile multi-step ACP usage and raise WAL retry budget",
        scope="general",
        files=(
            "src/runtime/worker.ts",
            "src/usage/tracker.ts",
            "test/phase3.test.ts",
        ),
        doc="integrations/t3-magpie/docs/fixes/003-token-accounting.md",
    ),
    FixEntry(
        id="004-pi-prompt-budget",
        title="Enforce 144 KiB UTF-8 single-turn budget for Pi via Magpie",
        scope="local-compat",
        files=(
            "src/sessions/coordinator.ts",
            "src/sessions/prompt-render.ts",
            "test/phase3.test.ts",
        ),
        doc="integrations/t3-magpie/docs/fixes/004-pi-prompt-budget.md",
    ),
)


@dataclass(frozen=True)
class RuntimePaths:
    home: Path
    magpie_config_dir: Path
    plugin_dir: Path
    bin_dir: Path
    state_dir: Path
    legacy_patches_dir: Path
    t3_settings_path: Path


def resolve_paths(
    *,
    home: Path | None = None,
    plugin_dir: Path | None = None,
    bin_dir: Path | None = None,
    state_dir: Path | None = None,
    magpie_config_dir: Path | None = None,
    t3_settings_path: Path | None = None,
) -> RuntimePaths:
    base_home = (home or Path.home()).expanduser().resolve()
    cfg_dir = Path(
        magpie_config_dir
        or os.environ.get("MAGPIE_CONFIG_DIR")
        or (base_home / ".config/magpie")
    ).expanduser()
    plug_dir = Path(
        plugin_dir
        or os.environ.get("MAGPIE_PLUGIN_DIR")
        or (cfg_dir / "plugins/node_modules" / PACKAGE_NAME)
    ).expanduser()
    b_dir = Path(
        bin_dir
        or os.environ.get("MAGPIE_T3_BIN_DIR")
        or (base_home / ".local/share/magpie-t3/bin")
    ).expanduser()
    s_dir = Path(
        state_dir
        or os.environ.get("MAGPIE_T3_STATE_DIR")
        or (base_home / ".local/state/magpie-t3")
    ).expanduser()
    legacy_dir = Path(
        os.environ.get("MAGPIE_T3_PATCHES_DIR")
        or (base_home / ".local/share/magpie-t3/patches")
    ).expanduser()
    t3_cfg = Path(
        t3_settings_path
        or os.environ.get("T3_SETTINGS_PATH")
        or (base_home / ".t3/userdata/settings.json")
    ).expanduser()
    return RuntimePaths(
        home=base_home,
        magpie_config_dir=cfg_dir,
        plugin_dir=plug_dir,
        bin_dir=b_dir,
        state_dir=s_dir,
        legacy_patches_dir=legacy_dir,
        t3_settings_path=t3_cfg,
    )


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


def ensure_no_symlink_components(target: Path, boundary: Path) -> None:
    """Refuse symlinks on the target or any intermediate component below boundary."""
    resolved_boundary = boundary.resolve()
    rel = target.relative_to(boundary)
    cur = boundary
    if cur.is_symlink():
        raise ValueError(f"Refusing symlink boundary: {cur}")
    for part in rel.parts:
        cur = cur / part
        if cur.is_symlink():
            raise ValueError(f"Refusing symlink path: {cur}")
    if cur.exists() and not cur.resolve().is_relative_to(resolved_boundary):
        raise ValueError(f"Path escapes boundary: {target}")


def atomic_write_bytes(target: Path, data: bytes, mode: int) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as tmp:
        tmp_path = Path(tmp.name)
        try:
            tmp.write(data)
            tmp.flush()
            os.fsync(tmp.fileno())
            os.fchmod(tmp.fileno(), mode & 0o777)
            os.replace(tmp_path, target)
        finally:
            tmp_path.unlink(missing_ok=True)


def atomic_write_json(target: Path, payload: Any, mode: int = 0o644) -> None:
    encoded = (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode("utf-8")
    atomic_write_bytes(target, encoded, mode)


def load_package_json(repo_root: Path = REPO_ROOT) -> dict[str, Any]:
    return json.loads((repo_root / "package.json").read_text(encoding="utf-8"))


def collect_plugin_payload_files(
    repo_root: Path = REPO_ROOT,
    *,
    include_tests: bool = True,
) -> list[str]:
    """Return sorted repo-relative paths shipped as the plugin payload."""
    pkg = load_package_json(repo_root)
    entries = list(pkg.get("files", []))
    entries.append("package.json")
    if include_tests:
        entries.append("test")

    rels: set[str] = set()
    for raw in entries:
        clean = raw.removeprefix("./").rstrip("/")
        if not clean:
            continue
        candidate = repo_root / clean
        if candidate.is_file():
            rels.add(clean)
        elif candidate.is_dir():
            for child in sorted(candidate.rglob("*")):
                if child.is_file() and not child.is_symlink():
                    rel = child.relative_to(repo_root).as_posix()
                    if "__pycache__" in child.parts or child.suffix in (".pyc", ".pyo"):
                        continue
                    rels.add(rel)
    return sorted(rels)


def verify_pagy_prompt_alignment(repo_root: Path = REPO_ROOT) -> tuple[bool, str]:
    launcher = repo_root / "integrations/t3-magpie/bin/pi-magpie"
    renderer = repo_root / "src/sessions/prompt-render.ts"
    if not launcher.is_file() or not renderer.is_file():
        return False, "Missing pi-magpie launcher or src/sessions/prompt-render.ts"
    l_text = launcher.read_text(encoding="utf-8")
    r_text = renderer.read_text(encoding="utf-8")
    if PAGY_PROMPT_MARKER not in l_text:
        return False, "pi-magpie launcher is missing pagyPrompt marker"
    if PAGY_PROMPT_MARKER not in r_text:
        return False, "src/sessions/prompt-render.ts is missing pagyPrompt marker"
    return True, "pagyPrompt marker aligned between launcher and prompt-render.ts"


def find_bun_binary(home: Path | None = None) -> Path | None:
    on_path = shutil.which("bun")
    if on_path:
        return Path(on_path)
    base = (home or Path.home()).expanduser() / ".config/magpie/runtimes/bun"
    if not base.is_dir():
        return None
    candidates: list[tuple[tuple[int, ...], Path]] = []
    for child in base.iterdir():
        if not child.is_dir():
            continue
        for name in ("magpie-bun", "bun"):
            exe = child / name
            if exe.is_file() and os.access(exe, os.X_OK):
                parts = tuple(int(p) for p in re.findall(r"\d+", child.name)) or (0,)
                candidates.append((parts, exe))
    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0], reverse=True)
    return candidates[0][1]


def run_git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        text=True,
        capture_output=True,
        check=check,
    )


def current_git_metadata(repo: Path = REPO_ROOT) -> dict[str, Any]:
    if not (repo / ".git").exists():
        return {"git": False}
    head = run_git(repo, "rev-parse", "HEAD", check=False)
    branch = run_git(repo, "symbolic-ref", "--quiet", "--short", "HEAD", check=False)
    dirty = run_git(repo, "status", "--porcelain=v1", check=False)
    return {
        "git": True,
        "head": head.stdout.strip() if head.returncode == 0 else None,
        "branch": branch.stdout.strip() if branch.returncode == 0 else "detached",
        "dirty": bool(dirty.stdout.strip()) if dirty.returncode == 0 else None,
    }


def load_manifest_summary(repo_root: Path = REPO_ROOT) -> dict[str, str]:
    """Minimal stdlib key extractor for flat/nested scalar entries in manifest.yaml."""
    path = repo_root / "integrations/t3-magpie/manifest.yaml"
    result: dict[str, str] = {}
    section = ""
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.rstrip()
        if not line or line.lstrip().startswith("#"):
            continue
        if not line.startswith(" "):
            key, _, val = line.partition(":")
            val = val.strip().strip('"').strip("'")
            if val:
                result[key.strip()] = val
                section = ""
            else:
                section = key.strip()
        elif section and line.startswith("  ") and not line.startswith("    "):
            key, _, val = line.strip().partition(":")
            val = val.strip().strip('"').strip("'")
            if val:
                result[f"{section}.{key.strip()}"] = val
    return result
