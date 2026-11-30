"""Disposable controller used only by the hard-kill resource fixture."""
import asyncio
import json
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from codex_flow.process import run_process
from codex_flow.resources import acquire_model_slot, close_subscription_gate, quarantine_model_slot


async def main():
    root = Path(sys.argv[1])
    if len(sys.argv) > 2 and sys.argv[2] == "close-gate":
        close_subscription_gate("quota", root=root)
        return
    fixture = Path(sys.argv[2])
    logs = root / "logs"
    logs.mkdir()
    env = {key: os.environ[key] for key in ("SystemRoot", "PATH") if key in os.environ}
    async with acquire_model_slot("fixture-controller", root=root, capacity=1) as slot:
        def on_spawn(identity):
            quarantine_model_slot(slot, identity.pid, identity.creation_filetime, root=root)
            (root / "spawned.json").write_text(json.dumps({"slot": slot, "pid": identity.pid,
                "creation_filetime": identity.creation_filetime}), encoding="utf-8")
        await run_process([sys.executable, str(fixture), "tree", "parent"], root,
                          None, 90, logs, env=env, on_spawn=on_spawn)


if __name__ == "__main__":
    asyncio.run(main())
