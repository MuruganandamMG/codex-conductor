"""Synthetic child; reads only the fixture environment and writes inside the test directory."""
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
import tomllib


SESSION = "11111111-2222-4333-8444-555555555555"


def codex(args):
    case = Path("case").read_text(encoding="utf-8") if Path("case").exists() else "success"
    def emit(obj):
        print(json.dumps(obj), flush=True)
    if args == ["--version"]:
        print("codex-cli 0.172.0")
        return
    if "login" in args:
        print("Logged in using an API key - partial-test-key" if case == "key-status" else "Logged in using ChatGPT",
              file=sys.stderr)
        return
    if "app-server" in args:
        cfg = {"features": {}}
        for index, arg in enumerate(args):
            if arg == "--disable":
                cfg["features"][args[index + 1]] = False
            elif arg == "--enable":
                cfg["features"][args[index + 1]] = True
            elif arg == "-c":
                for k, v in tomllib.loads(args[index + 1]).items():
                    if isinstance(v, dict):
                        cfg.setdefault(k, {}).update(v)
                    else:
                        cfg[k] = v
        if case == "managed-route":
            cfg["openai_base_url"] = "https://fixture.invalid"
        if case in ("standard-chatgpt-base", "custom-chatgpt-base"):
            cfg["chatgpt_base_url"] = ("https://chatgpt.com/backend-api/" if
                case == "standard-chatgpt-base" else "https://fixture.invalid/")
        if case == "managed-server":
            cfg.setdefault("mcp_servers", {}).setdefault("managed.extra", {"enabled": True})
        if case == "managed-enforced":
            cfg["features"]["multi_agent_v2"] = True
        if case == "credential-store":
            cfg["cli_auth_credentials_store"] = "keyring"
        if case == "bad-metadata":
            return 19
        if case.startswith("shell-"):
            cfg["features"]["shell_tool"] = case == "shell-enabled"
        for line in sys.stdin.buffer:
            msg = json.loads(line)
            method = msg["method"]
            if method == "initialized":
                continue
            if method == "initialize":
                result = {"userAgent": "synthetic"}
            elif method == "config/read":
                result = {"config": cfg}
            elif method == "configRequirements/read":
                if "params" in msg:
                    return 30
                raw_fixture = Path("requirements-wire.json")
                if raw_fixture.exists():
                    print(raw_fixture.read_text(encoding="utf-8"), flush=True)
                    continue
                result = {"supportsIndependentSpeedModes": True, "requirements": None}
                fixture = Path("requirements-response.json")
                if fixture.exists():
                    result = json.loads(fixture.read_bytes())
            elif method == "model/list":
                result = {"data": [{"model": "fixture-model", "supportedReasoningEfforts": [
                    {"reasoningEffort": "medium"}]}], "nextCursor": None}
            else:
                return 28
            emit({"id": msg["id"], "result": result})
        return
    if "exec" not in args or args[-1] != "-":
        return 29
    prompt = sys.stdin.buffer.read().decode("utf-8")
    if case == "stage-sleep":
        Path("exec-ready").touch()
        time.sleep(90)
    if case == "nonzero":
        return 17
    emit({"type": "thread.started", "thread_id": SESSION})
    if case == "duplicate-session":
        emit({"type": "thread.started", "thread_id": SESSION})
    emit({"type": "turn.started"})
    if case == "rerouted":
        emit({"type": "item.completed", "item": {"id": "item_0", "type": "error",
              "message": "model rerouted: fixture-model -> other (ModelUnavailable)"}})
        Path("partial-edit").write_text("retained", encoding="ascii")
    emit({"type": "progress.notice", "message": "new informational event"})
    if case == "partial":
        sys.stdout.write('{"type":')
        return
    if case == "unknown-terminal":
        emit({"type": "run.aborted"})
    if case == "malformed-turn-failure":
        emit({"type": "turn.failed", "error": {}})
        return
    errors = {"failed": "fixture", "quota": "usage_limit_reached",
              "unsupported-model": "model_not_found", "rate-limited": "rate_limit_exceeded"}
    if case in errors:
        emit({"type": "turn.failed", "error": {"message": errors[case]}})
        return 1
    if case != "no-final":
        output = {"version": 1, "status": "reported", "summary": prompt, "referenced_files": []}
        if case == "bad-schema":
            output["version"] = True
        if case == "blocked":
            output["status"] = "blocked"
        if case in {"plan", "review"}:
            output = json.loads(prompt)
        item = {"id": "item_1", "type": "agent_message", "text": json.dumps(output)}
        if case == "missing-id":
            del item["id"]
        emit({"type": "item.completed", "item": item})
    if case != "no-terminal":
        usage = {"input_tokens": 10, "cached_input_tokens": 3, "cache_write_input_tokens": 0,
                 "output_tokens": 5, "reasoning_output_tokens": 1}
        terminal = {"type": "turn.completed", "usage": usage}
        if case == "missing-usage":
            del terminal["usage"]
        if case == "malformed-usage":
            usage["input_tokens"] = True
        if case == "missing-token-count":
            del usage["cached_input_tokens"]
        if case == "optional-cache-counter-absent":
            del usage["cache_write_input_tokens"]
        emit(terminal)


def main():
    mode, *args = sys.argv[1:]
    if mode == "codex":
        return codex(args)
    if mode == "echo":
        print(json.dumps([args, sys.stdin.buffer.read().decode("utf-8"), os.getcwd()]))
    elif mode == "environment":
        print(json.dumps(dict(os.environ)))
    elif mode == "noise":
        payload = b"x" * (1024 * 1024)
        writer = threading.Thread(target=sys.stderr.buffer.write, args=(payload,))
        writer.start()
        sys.stdout.buffer.write(payload)
        writer.join()
    elif mode == "nonzero":
        return 17
    elif mode == "sleep":
        time.sleep(90)
    elif mode == "blocked-stdin":
        sys.stdout.buffer.write(b"out" * 32768)
        sys.stderr.buffer.write(b"err" * 32768)
        sys.stderr.buffer.flush()
        Path("ready").touch()
        time.sleep(90)
    elif mode == "tree":
        if args[0] in {"parent", "exiting-parent"}:
            subprocess.Popen([sys.executable, __file__, "tree", "child"])
        elif args == ["child"]:
            subprocess.Popen([sys.executable, __file__, "tree", "grandchild"])
        Path(args[0]).write_text(str(os.getpid()), encoding="ascii")
        if args == ["exiting-parent"]:
            while not Path("exit").exists():
                time.sleep(0.01)
            return 0
        time.sleep(90)


if __name__ == "__main__":
    sys.exit(main())
