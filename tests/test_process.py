import asyncio
from concurrent.futures import ThreadPoolExecutor
import errno
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import _support
from codex_flow.process import run_process, run_check_process


FIXTURE = Path(__file__).with_name("fixtures") / "fake_codex.py"


class ProcessTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())) / "space & ` λ"
        self.root.mkdir()
        self.env = {key: os.environ[key] for key in ("SystemRoot", "PATH") if key in os.environ}

    async def run_fixture(self, mode, *args, stdin=None, timeout=8, cancel=None):
        return await run_process([sys.executable, str(FIXTURE), mode, *args], self.root,
                                 stdin, timeout, self.root, env=self.env, cancel_event=cancel)

    async def test_literal_argv_and_utf8_stdin(self):
        args = ["a b", 'a"b', "a&b", "$(noop)", "`hello`", "Ω", "", "end\\"]
        result = await self.run_fixture("echo", *args, stdin="こんにちは\n")
        self.assertEqual(result.outcome, "completed", result)
        self.assertEqual(json.loads(result.stdout_path.read_bytes()), [args, "こんにちは\n", str(self.root)])

    async def test_spawn_callback_runs_before_prompt_input(self):
        seen = []
        def record(identity):
            seen.append(identity)
            self.assertFalse((self.root / "stdout.log").stat().st_size)
        result = await run_process([sys.executable, str(FIXTURE), "echo"], self.root,
                                   "prompt text", 8, self.root, env=self.env, on_spawn=record)
        self.assertEqual(result.outcome, "completed")
        self.assertEqual(seen, [result.identity])
        self.assertEqual(json.loads(result.stdout_path.read_bytes())[1], "prompt text")

    async def test_spawn_record_failure_sends_no_prompt_and_stops_job(self):
        seen = []
        def fail(identity):
            seen.append(identity)
            raise OSError("simulated durable identity write failure")
        result = await run_process([sys.executable, str(FIXTURE), "echo"], self.root,
                                   "never send this", 8, self.root, env=self.env, on_spawn=fail)
        self.assertEqual(result.error, "spawn-record-failed")
        self.assertEqual(seen, [result.identity])
        self.assertNotIn(b"never send this", result.stdout_path.read_bytes())

    async def test_both_streams_drain_concurrently(self):
        result = await self.run_fixture("noise")
        self.assertEqual(result.exit_code, 0)
        for path in (result.stdout_path, result.stderr_path):
            self.assertEqual(path.stat().st_size, 1024 * 1024)

    async def test_timeout_and_nonzero_exit_are_distinct(self):
        result = await self.run_fixture("sleep", timeout=1)
        self.assertEqual(result.error, "timeout")

    async def test_blocked_stdin_and_busy_output_respect_timeout(self):
        asyncio.get_running_loop().set_default_executor(ThreadPoolExecutor(max_workers=1))
        result = await asyncio.wait_for(self.run_fixture("blocked-stdin", stdin="x" * 2000000, timeout=1), 5)
        self.assertEqual(result.error, "timeout")
        self.assertGreater(result.stdout_path.stat().st_size, 65536)
        self.assertGreater(result.stderr_path.stat().st_size, 65536)

    async def wait_ready(self, names):
        async with asyncio.timeout(6):
            while not all((self.root / n).exists() and (self.root / n).stat().st_size for n in names):
                await asyncio.sleep(0.01)

    async def check_tree(self, parent):
        import ctypes as C
        from ctypes import wintypes as W
        from codex_flow import windows_job as win
        open_process = win._function("OpenProcess", W.HANDLE, W.DWORD, W.BOOL, W.DWORD)
        cancel = asyncio.Event()
        worker = asyncio.create_task(self.run_fixture("tree", parent, cancel=cancel, timeout=10))
        handles = []
        try:
            await self.wait_ready([parent, "child", "grandchild"])
            for name in (parent, "child", "grandchild"):
                pid = int((self.root / name).read_text())
                handle = open_process(0x100000 | 0x1000, False, pid)
                self.assertTrue(handle)
                handles.append(handle)
                self.assertEqual(win._wait(handle, 0), 258)
            times = [C.c_uint64() for _ in range(4)]
            self.assertTrue(win._times(handles[0], *(C.byref(t) for t in times)))
            if parent == "exiting-parent":
                (self.root / "exit").touch()
            else:
                cancel.set()
            result = await asyncio.wait_for(worker, 5)
            self.assertEqual(result.identity.creation_filetime, times[0].value)
            self.assertEqual(result.outcome, "completed" if parent == "exiting-parent" else "cancelled")
            self.assertEqual([win._wait(h, 0) for h in handles], [0, 0, 0])
        finally:
            cancel.set()
            await worker
            for handle in handles:
                win._close(handle)

    @unittest.skipUnless(os.name == "nt", "requires Windows job objects")
    async def test_immediate_spawning_child_and_grandchild_die_on_cancel(self):
        await self.check_tree("parent")

    @unittest.skipUnless(os.name == "nt", "requires Windows job objects")
    async def test_normal_parent_exit_terminates_descendants_holding_streams(self):
        await self.check_tree("exiting-parent")

    @unittest.skipUnless(os.name == "nt", "requires Windows job objects")
    async def test_job_assignment_failure_prevents_execution(self):
        from codex_flow import windows_job as win
        real_set = win._set_attr
        def fail_job(*args):
            return 0 if args[2] == 0x2000D else real_set(*args)
        with patch.object(win, "_set_attr", side_effect=fail_job), patch.object(win, "_create") as creation:
            result = await self.run_fixture("tree", "parent")
        self.assertEqual(result.error, "spawn-failed")
        creation.assert_not_called()
        self.assertFalse((self.root / "parent").exists())

    async def test_native_launch_never_uses_a_shell(self):
        with patch("subprocess.Popen", side_effect=AssertionError("must use native shell-free creation")):
            result = await self.run_fixture("echo", "| cat", "> output.txt")
        self.assertEqual(result.outcome, "completed")
        self.assertFalse((self.root / "output.txt").exists())

    async def test_exit_status_preserved(self):
        result = await self.run_fixture("nonzero")
        self.assertEqual((result.exit_code, result.error), (17, "nonzero-exit"))

    async def test_never_overwrite_old_artifacts(self):
        first = await self.run_fixture("nonzero")
        second = await self.run_fixture("echo")
        self.assertEqual(second.error, "artifact-io")
        self.assertEqual(first.stdout_path.read_bytes(), b"")

    async def test_log_limit(self):
        with patch("codex_flow.process.MAX_STREAM_BYTES", 8192):
            result = await self.run_fixture("noise")
        self.assertEqual(result.error, "log-limit")
        self.assertLessEqual(result.stdout_path.stat().st_size, 8192)

    async def test_disk_failure_terminates_the_live_job(self):
        from codex_flow import process
        write_all = process._write_all
        def full(stream, data):
            if getattr(stream, "name", None) == str(self.root / "stdout.log"):
                raise OSError(errno.ENOSPC, "fixture disk full")
            return write_all(stream, data)
        with patch.object(process, "_write_all", side_effect=full):
            result = await self.run_fixture("blocked-stdin")
        self.assertEqual(result.error, "artifact-io")
        self.assertIsNotNone(result.identity.creation_filetime)

    async def test_check_environment_is_explicit_and_cancellation_is_forwarded(self):
        cancel = asyncio.Event()
        with patch("codex_flow.process.run_process") as runner:
            await run_check_process([sys.executable], self.root, 4, self.root, env={
                "SystemRoot": "windows", "My_Setting": "fixture", "Gh_ToKeN": "harmless",
                "openai_api_key": "harmless", "UNREQUESTED": "unused", "mYsQl_PwD": "harmless",
            }, allowed_environment=("MY_SETTING", "GH_TOKEN", "OPENAI_API_KEY", "MYSQL_PWD"), cancel_event=cancel)
        self.assertEqual(runner.call_args.kwargs, {
            "env": {"SystemRoot": "windows", "My_Setting": "fixture"}, "cancel_event": cancel,
        })

    async def test_rereview_check_child_receives_no_url_credentials(self):
        secrets = {
            "DaTaBaSe_Url": "postgresql://fixture:password-sentinel@localhost/db",
            "CUSTOM_ENDPOINT": "custom+driver://fixture:encoded%40sentinel@localhost/db",
            "REDIS_URL": "redis://:redis-sentinel@localhost/0",
        }
        safe = {"PUBLIC_DATABASE": "postgresql://localhost/db", "SETTING": "fixture-setting"}
        result = await run_check_process([sys.executable, str(FIXTURE), "environment"], self.root, 4,
                                         self.root, env={**self.env, **secrets, **safe},
                                         allowed_environment=(*secrets, *safe))
        self.assertEqual(result.outcome, "completed", result)
        received = json.loads(result.stdout_path.read_bytes())
        self.assertTrue({k.upper() for k in secrets}.isdisjoint(k.upper() for k in received))
        self.assertEqual({k: received[k] for k in safe}, safe)
        self.assertNotIn("sentinel", result.stdout_path.read_text())

    async def test_rereview_check_child_receives_no_url_query_credentials(self):
        secrets = {
            "DaTaBaSe_Url": "postgresql://localhost/db?user=fixture&password=query-sentinel",
            "ENCODED_ENDPOINT": "postgresql://localhost/db?%70aSsWoRd=encoded-sentinel",
            "CUSTOM_ENDPOINT": "custom+driver://localhost/db?Api%5fKeY=alias-sentinel",
            "EMPTY_CREDENTIAL": "postgresql://localhost/db?password",
        }
        safe = {"PUBLIC_DATABASE": "postgresql://localhost/db?user=fixture&sslmode=require"}
        result = await run_check_process([sys.executable, str(FIXTURE), "environment"], self.root, 4,
                                         self.root, env={**self.env, **secrets, **safe},
                                         allowed_environment=(*secrets, *safe))
        self.assertEqual(result.outcome, "completed", result)
        received = json.loads(result.stdout_path.read_bytes())
        self.assertTrue({k.upper() for k in secrets}.isdisjoint(k.upper() for k in received))
        self.assertEqual({k: received[k] for k in safe}, safe)
        self.assertNotIn("sentinel", result.stdout_path.read_text())

    @unittest.skipUnless(os.name == "nt", "requires native Windows job objects")
    async def test_review_post_creation_identity_failure_confirms_cleanup_or_quarantines(self):
        from codex_flow import windows_job as win
        from ctypes import wintypes as W
        open_process = win._function("OpenProcess", W.HANDLE, W.DWORD, W.BOOL, W.DWORD)
        pid_of = win._function("GetProcessId", W.DWORD, W.HANDLE)
        for confirmed in (True, False):
            with self.subTest(confirmed=confirmed):
                destination = self.root / str(confirmed)
                destination.mkdir()
                observed = []
                def fail_times(handle, *_):
                    pid = pid_of(handle)
                    observed.append((pid, open_process(0x100000, False, pid)))
                    return 0
                query = win._query_job if confirmed else lambda *_: 0
                try:
                    with patch.object(win, "_times", side_effect=fail_times), patch.object(win, "_query_job", wraps=query) as queried:
                        result = await run_process([sys.executable, str(FIXTURE), "sleep"], self.root, None, 4,
                                                   destination, env=self.env)
                    self.assertEqual(len(observed), 1)
                    self.assertEqual(result.error, "process-identity-unavailable" if confirmed else "ownership-unconfirmed")
                    self.assertEqual((result.identity.pid, result.identity.creation_filetime), (observed[0][0], None))
                    self.assertTrue(queried.called)
                    self.assertEqual(win._wait(observed[0][1], 0 if confirmed else 5000), 0)
                finally:
                    for _, handle in observed:
                        win._close(handle)

    @unittest.skipUnless(os.name == "nt", "requires native Windows job objects")
    async def test_review_native_exit_status_failure_keeps_known_identity(self):
        from codex_flow import windows_job as win
        with patch.object(win, "_exit_code", return_value=0), patch.object(win, "_query_job", wraps=win._query_job) as queried:
            result = await self.run_fixture("nonzero")
        self.assertEqual(result.error, "process-status-unavailable")
        self.assertIsNotNone(result.identity.creation_filetime)
        self.assertIsNone(result.exit_code)
        self.assertTrue(queried.called)
