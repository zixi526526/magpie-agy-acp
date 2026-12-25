#!/usr/bin/env python3
"""Live Pi RPC smoke harness through Magpie and magpie-agy-acp.

WARNING: Sends real requests to the local Magpie gateway and consumes model quota.
Run only in a trusted local environment.
"""
from __future__ import annotations

import json
import os
import random
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

MODES = ("short", "chain", "edit", "long", "oversize", "history")


def main() -> int:
    if len(sys.argv) != 2 or sys.argv[1] not in MODES:
        raise SystemExit(
            f"Usage: {sys.argv[0]} {' | '.join(MODES)}\n"
            "Sends live requests through pi-magpie -> Pi RPC -> Magpie -> magpie-agy-acp."
        )
    mode = sys.argv[1]
    home = Path.home()
    launcher = Path(
        os.environ.get("MAGPIE_T3_PI_LAUNCHER")
        or (home / ".local/share/magpie-t3/bin/pi-magpie")
    ).expanduser()
    extension = Path(
        os.environ.get("T3_PI_EXTENSION_PATH")
        or (home / ".t3/caches/pi-t3-mcp-extension.ts")
    ).expanduser()
    timeout_s = int(os.environ.get("MAGPIE_SMOKE_TIMEOUT_S", "95"))

    if not launcher.is_file():
        raise SystemExit(f"Pi launcher not found: {launcher}")

    def alarm(*_args: object) -> None:
        raise TimeoutError(f"Pi RPC step timed out after {timeout_s}s")

    signal.signal(signal.SIGALRM, alarm)

    with tempfile.TemporaryDirectory() as td:
        path = Path(td)
        cmd = [
            str(launcher),
            "--mode",
            "rpc",
            "--no-session",
            "--tools",
            "read,edit,write" if mode == "edit" else "read",
        ]
        if extension.is_file():
            cmd[4:4] = ["--extension", str(extension)]

        proc = subprocess.Popen(
            cmd,
            cwd=td,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
        )
        assert proc.stdin is not None and proc.stdout is not None

        def send(msg_type: str, **kwargs: object) -> object:
            started = time.monotonic()
            proc.stdin.write(json.dumps({"type": msg_type, **kwargs}) + "\n")
            proc.stdin.flush()
            signal.alarm(timeout_s)
            answer = ""
            tools = 0
            status = ""
            counts: list[object] = []
            compacted = False
            errs = 0
            for raw_line in proc.stdout:
                evt = json.loads(raw_line)
                typ = evt["type"]
                if typ == "response":
                    if not evt.get("success"):
                        raise RuntimeError(f"{msg_type} failed: {evt.get('error', '')}")
                    if msg_type != "prompt":
                        signal.alarm(0)
                        return evt.get("data", {})
                if "compaction" in typ:
                    compacted = True
                if typ == "tool_execution_end":
                    tools += 1
                    errs += int(evt.get("isError", False))
                if typ == "message_end" and evt["message"]["role"] == "assistant":
                    msg = evt["message"]
                    status = msg.get("stopReason", "")
                    answer = "".join(
                        block["text"]
                        for block in msg.get("content", [])
                        if block.get("type") == "text"
                    ).strip()
                    counts.append(msg.get("usage", {}).get("totalTokens"))
                if typ == "agent_settled":
                    signal.alarm(0)
                    print(
                        "time", round(time.monotonic() - started, 1),
                        "steps", counts,
                        "tools", tools,
                        "errors", errs,
                        "stop", status,
                        "compacted", compacted,
                        "429", "RESOURCE_EXHAUSTED" in answer,
                        flush=True,
                    )
                    return answer, tools, status, compacted, errs
            raise RuntimeError("Pi RPC stream closed unexpectedly")

        def check(msg: str, expected: str, min_tools: int = 0) -> None:
            ans, tool_cnt, status, compacted, errs = send("prompt", message=msg)  # type: ignore[misc]
            ok = (
                ans == expected
                and tool_cnt >= min_tools
                and status == "stop"
                and not compacted
                and not errs
            )
            print("exact", ans == expected, "pass", ok, flush=True)
            if not ok:
                raise RuntimeError("response mismatch")

        def set_model(model_name: str, effort: str = "high") -> None:
            send("set_model", provider="magpie", modelId="agy-acp/" + model_name)
            send("set_thinking_level", level=effort)
            state = send("get_state")
            assert isinstance(state, dict)
            assert state["model"]["id"] == "agy-acp/" + model_name
            assert state["thinkingLevel"] == effort
            print(model_name, effort, flush=True)

        try:
            state = send("get_state")
            models = send("get_available_models")
            assert isinstance(state, dict) and isinstance(models, dict)
            print(
                "default",
                state["model"]["id"],
                state["model"]["contextWindow"],
                state["thinkingLevel"],
                "models",
                len(models["models"]),
                flush=True,
            )

            if mode == "chain":
                files = ["start.txt"] + [f"leaf{i}.txt" for i in random.sample(range(10000), 5)]
                vals = random.sample(range(1000, 9999), len(files))
                for idx, fname in enumerate(files):
                    nxt = files[idx + 1] if idx + 1 < len(files) else "DONE"
                    (path / fname).write_text(f"code={vals[idx]} next={nxt}", encoding="utf-8")
                check(
                    "Read start.txt with read. Follow each next filename with a separate read until DONE. "
                    "Return only all code values in order separated by commas without spaces.",
                    ",".join(map(str, vals)),
                    6,
                )
                check(
                    "Without using tools, give only the first and last code values from that list, joined by a hyphen.",
                    f"{vals[0]}-{vals[-1]}",
                )
                set_model("gemini-4-hydrogen")
                check("Reply only with the first code from that list. Do not use tools.", str(vals[0]))
                set_model("claude-sonnet-5-5", "medium")
                check("Reply only with the last code from that list. No tools.", str(vals[-1]))
            elif mode == "oversize":
                _ans, _cnt, status, compacted, _errs = send("prompt", message="data " * 31000)  # type: ignore[misc]
                assert status == "error" and not compacted
                print("rejected without compaction", flush=True)
                send("new_session")
                check("Reply exactly RESET_OK. No tools.", "RESET_OK")
            elif mode == "edit":
                sample = path / "sample.txt"
                sample.write_text("first\nstatus=draft\nlast\n", encoding="utf-8")
                check(
                    "Read sample.txt, use edit to replace only status=draft with status=ready. "
                    "Read the file again and reply with only the edited line.",
                    "status=ready",
                    3,
                )
                assert sample.read_text(encoding="utf-8") == "first\nstatus=ready\nlast\n"
                print("File verified independently", flush=True)
            elif mode == "history":
                keys = random.sample(range(100000, 999999), 3)
                for idx, key in enumerate(keys):
                    print("table", idx + 1, flush=True)
                    data = "\n".join(
                        f"Row {n:05d} value {random.randrange(10000000):07d}"
                        if n != 2500
                        else f"MARKER {key}"
                        for n in range(5000)
                    )
                    check(
                        f"Batch {idx + 1}. Find the one MARKER in this synthetic table. "
                        f"Reply only with its six digits. No tools.\n{data}",
                        str(key),
                    )
                check(
                    "Give the marker codes from batches 1, 2 and 3 in order, "
                    "separated by commas without spaces. Do not use tools.",
                    ",".join(map(str, keys)),
                )
            elif mode == "long":
                codes = random.sample(range(100000, 999999), 3)
                positions = (0, 2500, 4999)
                text = "\n".join(
                    f"Row {i:05d} value {random.randrange(10000000):07d}"
                    if i not in positions
                    else f"MARKER {codes[positions.index(i)]}"
                    for i in range(5000)
                )
                check(
                    "In the synthetic table below, extract all three MARKER numbers in order. "
                    f"Reply only with those numbers separated by commas, without spaces. No tools.\n{text}",
                    ",".join(map(str, codes)),
                )
                check("Repeat only the middle marker. No tools.", str(codes[1]))
            elif mode == "short":
                for name, level in (
                    ("gemini-helium", "xhigh"),
                    ("gemini-4-neon", "high"),
                    ("gemini-4-carbon", "medium"),
                ):
                    set_model(name, level)
                    check("Answer only with the number that equals 17 times 23. No tools.", "391")
        finally:
            signal.alarm(0)
            proc.terminate()
            proc.wait(timeout=8)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
