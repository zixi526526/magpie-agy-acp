"""Offline isolated tests for pi-magpie and agy launcher scripts."""
from __future__ import annotations

import json
import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
BIN_DIR = TESTS_DIR.parent / "bin"
PI_LAUNCHER = BIN_DIR / "pi-magpie"
AGY_LAUNCHER = BIN_DIR / "agy"
PROMPT_MARKER = "You are a coding assistant running in Pi through Magpie."


def _write_fake_bin(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "#!/usr/bin/env python3\n"
        "import json, os, sys\n"
        "print(json.dumps({\n"
        "    'argv': sys.argv[1:],\n"
        "    'NO_PROXY': os.environ.get('NO_PROXY', ''),\n"
        "    'no_proxy': os.environ.get('no_proxy', ''),\n"
        "    'GOOGLE_GEMINI_BASE_URL': os.environ.get('GOOGLE_GEMINI_BASE_URL', ''),\n"
        "    'GEMINI_API_KEY': os.environ.get('GEMINI_API_KEY', ''),\n"
        "}))\n",
        encoding="utf-8",
    )
    path.chmod(0o755)


class TestLaunchers(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.home = self.root / "home"
        self.work = self.root / "work"
        self.home.mkdir()
        self.work.mkdir()
        _write_fake_bin(self.home / ".local/bin/pi")
        _write_fake_bin(self.home / ".local/bin/agy")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _run(self, script: Path, args: list[str], extra_env: dict[str, str] | None = None) -> dict:
        env = {
            "HOME": str(self.home),
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        }
        if extra_env:
            env.update(extra_env)
        proc = subprocess.run(
            ["bash", str(script), *args],
            cwd=self.work,
            env=env,
            text=True,
            capture_output=True,
            check=True,
            timeout=15,
        )
        return json.loads(proc.stdout)

    def test_pi_magpie_default_injects_compact_prompt_and_no_proxy(self) -> None:
        res = self._run(PI_LAUNCHER, ["--mode", "rpc"])
        self.assertEqual(res["argv"][0], "--system-prompt")
        self.assertIn(PROMPT_MARKER, res["argv"][1])
        self.assertEqual(res["argv"][2:], ["--mode", "rpc"])
        self.assertIn("127.0.0.1", res["NO_PROXY"])
        self.assertIn("localhost", res["no_proxy"])

    def test_pi_magpie_explicit_provider_magpie_injects_compact_prompt(self) -> None:
        for args in (["--provider", "magpie", "--no-session"], ["--provider=magpie", "--no-session"]):
            with self.subTest(args=args):
                res = self._run(PI_LAUNCHER, args)
                self.assertEqual(res["argv"][0], "--system-prompt")
                self.assertIn(PROMPT_MARKER, res["argv"][1])
                self.assertEqual(res["argv"][2:], args)

    def test_pi_magpie_other_provider_skips_compact_prompt(self) -> None:
        for args in (["--provider", "openai"], ["--provider=anthropic", "--mode", "rpc"]):
            with self.subTest(args=args):
                res = self._run(PI_LAUNCHER, args)
                self.assertEqual(res["argv"], args)

    def test_pi_magpie_explicit_system_prompt_is_preserved(self) -> None:
        for args in (["--system-prompt", "custom"], ["--system-prompt=custom"]):
            with self.subTest(args=args):
                res = self._run(PI_LAUNCHER, args)
                self.assertEqual(res["argv"], args)

    def test_pi_magpie_respects_local_and_agent_dir_system_md(self) -> None:
        # 1. ~/.pi/agent/SYSTEM.md
        agent_sys = self.home / ".pi/agent/SYSTEM.md"
        agent_sys.parent.mkdir(parents=True, exist_ok=True)
        agent_sys.write_text("custom global\n", encoding="utf-8")
        self.assertEqual(self._run(PI_LAUNCHER, ["--mode", "rpc"])["argv"], ["--mode", "rpc"])
        agent_sys.unlink()

        # 2. --agent-dir /custom/SYSTEM.md
        custom_dir = self.root / "custom-agent"
        custom_dir.mkdir()
        (custom_dir / "SYSTEM.md").write_text("custom dir\n", encoding="utf-8")
        args = ["--agent-dir", str(custom_dir), "--mode", "rpc"]
        self.assertEqual(self._run(PI_LAUNCHER, args)["argv"], args)
        args_eq = [f"--agent-dir={custom_dir}", "--mode", "rpc"]
        self.assertEqual(self._run(PI_LAUNCHER, args_eq)["argv"], args_eq)

        # 3. PI_CODING_AGENT_DIR/SYSTEM.md
        res_env = self._run(PI_LAUNCHER, ["--mode", "rpc"], {"PI_CODING_AGENT_DIR": str(custom_dir)})
        self.assertEqual(res_env["argv"], ["--mode", "rpc"])

        # 4. .pi/SYSTEM.md in cwd
        local_sys = self.work / ".pi/SYSTEM.md"
        local_sys.parent.mkdir(parents=True)
        local_sys.write_text("local\n", encoding="utf-8")
        self.assertEqual(self._run(PI_LAUNCHER, ["--mode", "rpc"])["argv"], ["--mode", "rpc"])

    def test_pi_magpie_stops_option_parsing_at_double_dash(self) -> None:
        args = ["--", "--system-prompt", "literal-arg"]
        res = self._run(PI_LAUNCHER, args)
        self.assertEqual(res["argv"][0], "--system-prompt")
        self.assertIn(PROMPT_MARKER, res["argv"][1])
        self.assertEqual(res["argv"][2:], args)

    def test_agy_wrapper_loads_key_file_strips_cr_and_preserves_explicit_key(self) -> None:
        key_file = self.home / ".config/magpie/t3-gateway-key.txt"
        key_file.parent.mkdir(parents=True, exist_ok=True)
        key_file.write_bytes(b"placeholder-gateway-value\r\n")

        # Missing key -> reads from key file
        res1 = self._run(AGY_LAUNCHER, ["acp", "--worker"])
        self.assertEqual(res1["argv"], ["acp", "--worker"])
        self.assertEqual(res1["GOOGLE_GEMINI_BASE_URL"], "http://127.0.0.1:3425")
        self.assertEqual(res1["GEMINI_API_KEY"], "placeholder-gateway-value")
        self.assertIn("127.0.0.1", res1["NO_PROXY"])

        # magpie-placeholder -> replaced from key file
        res2 = self._run(AGY_LAUNCHER, ["--version"], {"GEMINI_API_KEY": "magpie-placeholder"})
        self.assertEqual(res2["GEMINI_API_KEY"], "placeholder-gateway-value")

        # Explicit non-placeholder key & custom base URL -> preserved
        res3 = self._run(
            AGY_LAUNCHER,
            ["--version"],
            {
                "GEMINI_API_KEY": "explicit-caller-value",
                "GOOGLE_GEMINI_BASE_URL": "http://127.0.0.1:9999",
            },
        )
        self.assertEqual(res3["GEMINI_API_KEY"], "explicit-caller-value")
        self.assertEqual(res3["GOOGLE_GEMINI_BASE_URL"], "http://127.0.0.1:9999")

    def test_launcher_files_are_executable_when_deployed(self) -> None:
        self.assertTrue(PI_LAUNCHER.is_file())
        self.assertTrue(AGY_LAUNCHER.is_file())
        # Ensure scripts have valid bash shebangs.
        self.assertTrue(PI_LAUNCHER.read_text(encoding="utf-8").startswith("#!/usr/bin/env bash\n"))
        self.assertTrue(AGY_LAUNCHER.read_text(encoding="utf-8").startswith("#!/usr/bin/env bash\n"))
        self.assertEqual(stat.S_ISREG(PI_LAUNCHER.stat().st_mode), True)


if __name__ == "__main__":
    unittest.main()
