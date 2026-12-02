import asyncio
from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

import _support
from _support import IsolatedRepositoryTest
from codex_flow import chat, process, telemetry
from codex_flow.capabilities import Unavailable
from codex_flow.codex import preview_telemetry, run_stage
from codex_flow.config import load_config
from codex_flow.contracts import AttemptSpec, ContextBundle, Launcher, ModelCandidate, ModelSelection


FIXTURE = Path(__file__).with_name("fixtures") / "fake_codex.py"
SESSION = "11111111-2222-4333-8444-555555555555"

_CHAT_CODEX_SCRIPT = """
import json, sys, tomllib
from pathlib import Path

args = sys.argv[1:]
case = Path("chat_case").read_text(encoding="utf-8") if Path("chat_case").exists() else "answer"
def emit(obj):
    print(json.dumps(obj), flush=True)

if args == ["--version"]:
    print("codex-cli 0.172.0")
elif "login" in args:
    msg = "Logged in using an API key - partial" if case == "key-status" else "Logged in using ChatGPT"
    print(msg, file=sys.stderr)
elif "app-server" in args:
    cfg = {"features": {}}
    for i, a in enumerate(args):
        if a == "--disable":
            cfg["features"][args[i + 1]] = False
        elif a == "--enable":
            cfg["features"][args[i + 1]] = True
        elif a == "-c":
            for k, v in tomllib.loads(args[i + 1]).items():
                if isinstance(v, dict):
                    cfg.setdefault(k, {}).update(v)
                else:
                    cfg[k] = v
    if case == "managed-route":
        cfg["openai_base_url"] = "https://fixture.invalid"
    if case == "credential-store":
        cfg["cli_auth_credentials_store"] = "keyring"
    for line in sys.stdin.buffer:
        msg = json.loads(line)
        m = msg["method"]
        if m == "initialized":
            continue
        if m == "initialize":
            res = {"userAgent": "synthetic"}
        elif m == "config/read":
            res = {"config": cfg}
        elif m == "configRequirements/read":
            res = {"supportsIndependentSpeedModes": True, "requirements": None}
        else:
            sys.exit(28)
        emit({"id": msg["id"], "result": res})
elif "exec" in args and args[-1] == "-":
    prompt = sys.stdin.buffer.read().decode("utf-8")
    Path("seen_prompt.txt").write_text(prompt, encoding="utf-8")
    if case == "sleep":
        Path("exec-ready").touch()
        import time
        time.sleep(30)
    emit({"type": "thread.started", "thread_id": "11111111-2222-4333-8444-555555555555"})
    emit({"type": "turn.started"})
    emit({"type": "item.completed", "item": {"id": "cmd_1", "type": "command_execution", "command": "git status"}})
    emit({"type": "item.completed", "item": {"id": "file_1", "type": "file_change", "changes": [{"path": "README.md", "kind": "read"}]}})
    if case == "partial":
        sys.stdout.write('{"type":')
        sys.exit(0)
    if case == "bad-schema":
        payload = {"version": 1, "intent": "unknown", "message": "oops", "request": ""}
    elif case == "change":
        payload = {"version": 1, "intent": "change", "message": "Will plan adding tests.", "request": "Add unit tests"}
    elif case == "clarify":
        payload = {"version": 1, "intent": "clarify", "message": "Which module should be inspected?", "request": ""}
    else:
        payload = {"version": 1, "intent": "answer", "message": "Read-only answer λ", "request": ""}
    emit({"type": "item.completed", "item": {"id": "item_1", "type": "agent_message", "text": json.dumps(payload)}})
    emit({"type": "turn.completed", "usage": {"input_tokens": 5, "cached_input_tokens": 1, "output_tokens": 3, "reasoning_output_tokens": 0}})
else:
    sys.exit(29)
"""


class LiveProcessTelemetryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.env = {key: os.environ[key] for key in ("SystemRoot", "PATH") if key in os.environ}

    async def test_incremental_utf8_decoding_and_bounded_chunks(self):
        # Write a multi-byte UTF-8 sequence split across two writes and a large payload > _OUTPUT_CHUNK
        script = (
            "import sys, time; "
            "sys.stdout.buffer.write(b'\\xe2\\x82'); sys.stdout.buffer.flush(); time.sleep(0.05); "
            "sys.stdout.buffer.write(b'\\xac ' + b'a' * 10000); sys.stdout.buffer.flush(); "
            "sys.stderr.buffer.write(b'err-\\xce\\xbb\\n'); sys.stderr.buffer.flush()"
        )
        events = []
        with telemetry.bind_sink(events.append), telemetry.scope(stage="planning", task_id="t1"):
            result = await process.run_process(
                [sys.executable, "-c", script], self.root, None, 8, self.root, env=self.env
            )
        self.assertEqual(result.outcome, "completed", result)
        stdout_chunks = [e for e in events if e.get("type") == "output" and e.get("stream") == "stdout"]
        stderr_chunks = [e for e in events if e.get("type") == "output" and e.get("stream") == "stderr"]
        self.assertTrue(stdout_chunks)
        self.assertTrue(all(len(e["text"]) <= process._OUTPUT_CHUNK for e in stdout_chunks))
        joined = "".join(e["text"] for e in stdout_chunks)
        self.assertNotIn("\ufffd", joined)
        self.assertEqual(joined, "€ " + "a" * 10000)
        self.assertEqual("".join(e["text"] for e in stderr_chunks), "err-λ\n")
        self.assertEqual(stdout_chunks[0]["stage"], "planning")
        self.assertEqual(stdout_chunks[0]["task_id"], "t1")

    async def test_observer_failure_never_breaks_process_or_logs(self):
        def failing_sink(_event):
            raise RuntimeError("observer boom")

        with telemetry.bind_sink(failing_sink):
            result = await process.run_process(
                [sys.executable, str(FIXTURE), "echo", "hello"], self.root, "input λ\n", 8, self.root, env=self.env
            )
        self.assertEqual(result.outcome, "completed", result)
        self.assertEqual(json.loads(result.stdout_path.read_bytes())[1], "input λ\n")

    async def test_private_capture_observe_flag_and_stdin(self):
        silent_events = []
        with telemetry.bind_sink(silent_events.append):
            res1, out1, _ = await process.private_capture(
                [sys.executable, str(FIXTURE), "echo"], self.root, 8, env=self.env, stdin_text="secret"
            )
        self.assertEqual(res1.outcome, "completed")
        self.assertEqual(json.loads(out1)[1], "secret")
        self.assertEqual(silent_events, [])

        live_events = []
        with telemetry.bind_sink(live_events.append), telemetry.scope(stage="conversation"):
            res2, out2, _ = await process.private_capture(
                [sys.executable, str(FIXTURE), "echo"], self.root, 8, env=self.env, stdin_text="hello", observe=True
            )
        self.assertEqual(res2.outcome, "completed")
        self.assertIn("hello", "".join(e["text"] for e in live_events if e.get("type") == "output"))
        self.assertEqual(live_events[0]["stage"], "conversation")


class CodexPreviewTests(IsolatedRepositoryTest):
    def setUp(self):
        super().setUp()
        self.artifacts = self.home / "private"
        self.artifacts.mkdir()
        self.fake = self.write(self.home / "fake.exe", "fixture-binary")
        self.launcher = Launcher(self.fake, hashlib.sha256(self.fake.read_bytes()).hexdigest(), "0.172.0")
        roles = {
            role: {"normal": [{"model": "fixture-model", "effort": "medium"}]}
            for role in ("planning", "implementation", "review", "repair", "exploration")
        }
        self.config = load_config(self.repo, {"roles": roles})
        candidate = ModelCandidate("fixture-model", "medium", "available", "prior-synthetic-probe")
        self.selection = ModelSelection(
            "implementation", "normal", candidate, "primary", "0.172.0", "openai", "chatgpt", self.config.revision_hash
        )
        self.spec = AttemptSpec(str(uuid4()), self.selection, self.launcher, self.repo, self.artifacts, 8)
        self.env = {"CODEX_HOME": str(self.home / ".codex")}
        self.context = ContextBundle("prompt λ\n", self.config, self.env)

    def test_codex_emits_activity_preview_and_keeps_final_validation_authoritative(self):
        native_spawn = process._spawn

        def synthetic_spawn(argv, cwd, env):
            return native_spawn([sys.executable, str(FIXTURE), "codex", *argv[1:]], cwd, env)

        events = []
        self.write(self.repo / "case", "partial")
        with patch.object(process, "_spawn", side_effect=synthetic_spawn), telemetry.bind_sink(events.append), telemetry.scope(
            stage="implementation", task_id="task-1"
        ):
            result = asyncio.run(run_stage(self.spec, self.context))
        self.assertEqual(result.error, "invalid-jsonl")
        activities = [e for e in events if e.get("type") == "activity"]
        self.assertTrue(any("Codex session started" in e.get("message", "") for e in activities))
        self.assertTrue(any("new informational event" in e.get("message", "") for e in activities))

    def test_preview_telemetry_extracts_command_file_and_message(self):
        events = []
        with telemetry.bind_sink(events.append), preview_telemetry():
            telemetry.emit({"type": "output", "stream": "stdout", "text": '{"type":"item.completed","item":{"type":"command_execution","command":"rg foo"}}\n'})
            telemetry.emit({"type": "output", "stream": "stdout", "text": '{"type":"item.completed","item":{"type":"file_change","changes":[{"path":"src/app.py","kind":"update"}]}}\n'})
            telemetry.emit({"type": "output", "stream": "stdout", "text": 'not-json\n'})
        activities = [e for e in events if e.get("type") == "activity"]
        self.assertEqual(activities[0]["command"], "rg foo")
        self.assertEqual(activities[1]["file"], "src/app.py")


class ChatAskTests(IsolatedRepositoryTest):
    def setUp(self):
        super().setUp()
        self.fake = self.write(self.home / "fake.exe", "fixture-binary")
        self.launcher = Launcher(self.fake, hashlib.sha256(self.fake.read_bytes()).hexdigest(), "0.172.0")
        self.driver = self.write(self.home / "chat_driver.py", _CHAT_CODEX_SCRIPT)
        self.commands = []
        native_spawn = process._spawn

        def synthetic_spawn(argv, cwd, env):
            self.assertEqual(argv[0], str(self.fake))
            self.commands.append((argv, env.copy()))
            return native_spawn([sys.executable, str(self.driver), *argv[1:]], cwd, env)

        self.enterContext(patch.object(process, "_spawn", side_effect=synthetic_spawn))
        self.enterContext(patch("codex_flow.chat.discover_launcher", return_value=self.launcher))
        self.enterContext(patch.dict(os.environ, {"CODEX_HOME": str(self.home / ".codex")}, clear=False))

    def test_ask_intents_gates_and_telemetry(self):
        for case, expected_intent in (("answer", "answer"), ("change", "change"), ("clarify", "clarify")):
            with self.subTest(case=case):
                self.commands.clear()
                self.write(self.repo / "chat_case", case)
                events = []
                with telemetry.bind_sink(events.append), telemetry.scope(stage="conversation", task_id="request"):
                    reply = asyncio.run(chat.ask(self.repo, f"Prompt for {case}"))
                self.assertEqual(reply["intent"], expected_intent)
                self.assertIsInstance(reply["message"], str)
                self.assertIsInstance(reply["request"], str)
                exec_argv = self.commands[-1][0]
                self.assertIn("exec", exec_argv)
                self.assertIn("read-only", exec_argv)
                self.assertIn("--ephemeral", exec_argv)
                self.assertIn("--skip-git-repo-check", exec_argv)
                self.assertIn("--output-schema", exec_argv)
                self.assertEqual(exec_argv[-1], "-")
                self.assertIn('approval_policy="never"', exec_argv)
                self.assertTrue(any(e.get("type") == "activity" and e.get("command") == "git status" for e in events))
                self.assertTrue(any(e.get("type") == "activity" and e.get("file") == "README.md" for e in events))

    def test_ask_fails_closed_on_gates_and_bad_protocol(self):
        for case, expected in (
            ("key-status", "subscription-auth-required"),
            ("managed-route", "unapproved-auth-route"),
            ("partial", "invalid-jsonl"),
            ("bad-schema", "invalid-output"),
        ):
            with self.subTest(case=case):
                self.write(self.repo / "chat_case", case)
                with self.assertRaises(Unavailable) as ctx:
                    asyncio.run(chat.ask(self.repo, "Check this"))
                self.assertEqual(str(ctx.exception), expected)

    def test_ask_bounds_history_and_guards_workers_and_cancellation(self):
        history = [{"role": "user" if i % 2 == 0 else "assistant", "content": f"turn-{i} " + ("x" * 5000)} for i in range(20)]
        reply = asyncio.run(chat.ask(self.repo, "Latest question", history=history))
        self.assertEqual(reply["intent"], "answer")
        seen = (self.repo / "seen_prompt.txt").read_text(encoding="utf-8")
        self.assertNotIn("turn-0 ", seen)
        self.assertIn("turn-19 ", seen)

        with patch.dict(os.environ, {"CODEX_FLOW_WORKER": "1"}):
            with self.assertRaisesRegex(ValueError, "Workers cannot"):
                asyncio.run(chat.ask(self.repo, "Nope"))
            with self.assertRaisesRegex(ValueError, "Workers cannot"):
                chat.open_chat(self.repo)

        async def cancel_scenario():
            self.write(self.repo / "chat_case", "sleep")
            cancel = asyncio.Event()
            task = asyncio.create_task(chat.ask(self.repo, "Wait", cancel_event=cancel))
            async with asyncio.timeout(5):
                while not (self.repo / "exec-ready").exists():
                    await asyncio.sleep(0.01)
            cancel.set()
            with self.assertRaises(Unavailable) as ctx:
                await asyncio.wait_for(task, 5)
            self.assertEqual(str(ctx.exception), "cancelled")

        asyncio.run(cancel_scenario())

    def test_open_chat_delegates_lazily_to_run_shell(self):
        with patch("codex_flow.shell.run_shell", return_value=0) as run_shell, patch("subprocess.run") as sub_run:
            self.assertEqual(chat.open_chat(self.repo, resume=SESSION), 0)
        run_shell.assert_called_once_with(self.repo, resume=SESSION)
        sub_run.assert_not_called()
