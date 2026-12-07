import asyncio
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

import _support  # noqa: F401
from codex_flow.contracts import AttemptResult
from codex_flow.gemini_advisor import (
    ADVISORY_SCHEMA,
    DEFAULT_GEMINI_MODEL,
    MAX_OUTPUT_BYTES,
    MAX_PROMPT_BYTES,
    SESSION_SETTINGS,
    GeminiAdvisorError,
    advise,
)


def _ok_result() -> AttemptResult:
    return AttemptResult(attempt_id="att-1", exit_code=0, outcome="completed", error=None)


class GeminiAdvisorTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp_dir = self.enterContext(tempfile.TemporaryDirectory())
        self.cwd = Path(self.temp_dir)
        self.fake_exe = self.cwd / "agy.exe"
        self.fake_exe.write_bytes(b"")
        self.env = {"PATH": str(self.cwd), "SystemRoot": "C:\\Windows"}

    async def test_advise_success_with_structured_output_and_strict_flags(self):
        envelope = {
            "status": "SUCCESS",
            "structured_output": {
                "version": 1,
                "summary": "Keep planner scope focused on auth boundaries.",
                "suggestions": [
                    "Validate token expiry before fallback.",
                    "Cover empty config edge cases in unit tests.",
                ],
            },
        }
        mock_capture = AsyncMock(
            return_value=(_ok_result(), json.dumps(envelope).encode("utf-8"), b"")
        )
        cancel = asyncio.Event()

        with (
            patch("codex_flow.gemini_advisor.shutil.which", return_value=str(self.fake_exe)),
            patch("codex_flow.gemini_advisor.private_capture", mock_capture),
        ):
            result = await advise("Review plan context", cwd=self.cwd, cancel_event=cancel, env=self.env)

        self.assertEqual(
            result,
            {
                "version": 1,
                "summary": "Keep planner scope focused on auth boundaries.",
                "suggestions": [
                    "Validate token expiry before fallback.",
                    "Cover empty config edge cases in unit tests.",
                ],
            },
        )
        mock_capture.assert_awaited_once()
        argv = mock_capture.call_args.args[0]
        self.assertEqual(argv[0], str(self.fake_exe))
        self.assertIn("--print=Review plan context", argv)
        self.assertIn("--disable-slash-commands", argv)
        self.assertNotIn("--dangerously-skip-permissions", argv)
        self.assertEqual(argv[argv.index("--effort") + 1], "medium")
        self.assertEqual(argv[argv.index("--model") + 1], DEFAULT_GEMINI_MODEL)
        self.assertEqual(argv[argv.index("--output-format") + 1], "json")
        self.assertEqual(json.loads(argv[argv.index("--json-schema") + 1]), ADVISORY_SCHEMA)
        settings = json.loads(argv[argv.index("--settings") + 1])
        self.assertEqual(settings, SESSION_SETTINGS)
        self.assertEqual(
            settings["permissions"]["deny"],
            ["read_file(*)", "write_file(*)", "read_url(*)", "execute_url(*)", "download_url(*)",
             "command(*)", "read(*)", "edit(*)", "write(*)", "mcp(*)"],
        )

        self.assertEqual(mock_capture.call_args.args[1], self.cwd)
        self.assertEqual(mock_capture.call_args.args[2], 120.0)
        self.assertIsNone(mock_capture.call_args.kwargs["stdin_text"])
        self.assertIs(mock_capture.call_args.kwargs["cancel_event"], cancel)
        self.assertEqual(mock_capture.call_args.kwargs["env"], self.env)
        self.assertFalse(mock_capture.call_args.kwargs["observe"])

    async def test_advise_supports_result_and_response_wrappers_and_model_override(self):
        payload = {"version": 1, "summary": "Looks solid", "suggestions": ["Add regression test"]}
        for wrapper in (
            {"result": json.dumps(payload)},
            {"result": payload},
            {"response": json.dumps(payload)},
            payload,
        ):
            mock_capture = AsyncMock(
                return_value=(_ok_result(), json.dumps(wrapper).encode("utf-8"), b"")
            )
            with (
                patch("codex_flow.gemini_advisor.shutil.which", return_value=str(self.fake_exe)),
                patch("codex_flow.gemini_advisor.private_capture", mock_capture),
            ):
                out = await advise(
                    "Check diff",
                    cwd=str(self.cwd),
                    env=self.env,
                    model="gemini-4-hydrogen-high",
                    timeout=45,
                )
            self.assertEqual(out, payload)
            argv = mock_capture.call_args.args[0]
            self.assertEqual(argv[argv.index("--model") + 1], "gemini-4-hydrogen-high")
            self.assertEqual(mock_capture.call_args.args[2], 45.0)

    async def test_input_validation_rejects_bad_prompt_cwd_timeout_model_and_env(self):
        with self.assertRaises(ValueError):
            await advise("   ", cwd=self.cwd, env=self.env)

        oversized = "é" * (MAX_PROMPT_BYTES // 2 + 1)
        with self.assertRaises(ValueError):
            await advise(oversized, cwd=self.cwd, env=self.env)

        with self.assertRaises(ValueError):
            await advise("ok", cwd=Path("relative/path"), env=self.env)

        with self.assertRaises(ValueError):
            await advise("ok", cwd=self.cwd / "missing", env=self.env)

        for bad_timeout in (0, -5, float("inf"), True):
            with self.assertRaises(ValueError):
                await advise("ok", cwd=self.cwd, env=self.env, timeout=bad_timeout)

        for bad_model in ("", "bad model", "-flag"):
            with self.assertRaises(ValueError):
                await advise("ok", cwd=self.cwd, env=self.env, model=bad_model)

        with self.assertRaises(ValueError):
            await advise("ok", cwd=self.cwd, env={"PATH": "a", "path": "b"})

    async def test_missing_or_non_exe_agy_fails_without_spawning(self):
        mock_capture = AsyncMock()
        with (
            patch("codex_flow.gemini_advisor.shutil.which", return_value=None),
            patch("codex_flow.gemini_advisor.private_capture", mock_capture),
        ):
            with self.assertRaises(GeminiAdvisorError) as ctx:
                await advise("ok", cwd=self.cwd, env=self.env)
        self.assertEqual(ctx.exception.category, "unavailable")
        mock_capture.assert_not_awaited()

        shim = self.cwd / "agy.cmd"
        shim.write_text("@echo off\n", encoding="utf-8")
        with (
            patch("codex_flow.gemini_advisor.shutil.which", return_value=str(shim)),
            patch("codex_flow.gemini_advisor.private_capture", mock_capture),
        ):
            with self.assertRaises(GeminiAdvisorError) as ctx:
                await advise("ok", cwd=self.cwd, env=self.env)
        self.assertEqual(ctx.exception.category, "unavailable")
        mock_capture.assert_not_awaited()

    async def test_cancellation_before_and_during_execution(self):
        cancel = asyncio.Event()
        cancel.set()
        mock_capture = AsyncMock()
        with (
            patch("codex_flow.gemini_advisor.shutil.which", return_value=str(self.fake_exe)),
            patch("codex_flow.gemini_advisor.private_capture", mock_capture),
        ):
            with self.assertRaises(GeminiAdvisorError) as ctx:
                await advise("ok", cwd=self.cwd, cancel_event=cancel, env=self.env)
        self.assertEqual(ctx.exception.category, "cancelled")
        mock_capture.assert_not_awaited()

        active_cancel = asyncio.Event()
        cancelled_result = AttemptResult("att-2", None, "cancelled", "cancelled")
        mock_capture = AsyncMock(return_value=(cancelled_result, b"", b""))
        with (
            patch("codex_flow.gemini_advisor.shutil.which", return_value=str(self.fake_exe)),
            patch("codex_flow.gemini_advisor.private_capture", mock_capture),
        ):
            with self.assertRaises(GeminiAdvisorError) as ctx:
                await advise("ok", cwd=self.cwd, cancel_event=active_cancel, env=self.env)
        self.assertEqual(ctx.exception.category, "cancelled")

    async def test_process_error_redacts_stderr_and_raises_clearly(self):
        failed = AttemptResult("att-3", 1, "failed", "nonzero-exit")
        mock_capture = AsyncMock(
            return_value=(failed, b"", b"Bearer sk-secret1234567890 failed auth")
        )
        with (
            patch("codex_flow.gemini_advisor.shutil.which", return_value=str(self.fake_exe)),
            patch("codex_flow.gemini_advisor.private_capture", mock_capture),
        ):
            with self.assertRaises(GeminiAdvisorError) as ctx:
                await advise("ok", cwd=self.cwd, env=self.env)
        self.assertEqual(ctx.exception.category, "nonzero-exit")
        self.assertNotIn("sk-secret1234567890", str(ctx.exception))

    async def test_output_cap_and_strict_schema_validation(self):
        oversized_stdout = b"x" * (MAX_OUTPUT_BYTES + 1)
        mock_capture = AsyncMock(return_value=(_ok_result(), oversized_stdout, b""))
        with (
            patch("codex_flow.gemini_advisor.shutil.which", return_value=str(self.fake_exe)),
            patch("codex_flow.gemini_advisor.private_capture", mock_capture),
        ):
            with self.assertRaises(GeminiAdvisorError) as ctx:
                await advise("ok", cwd=self.cwd, env=self.env)
        self.assertEqual(ctx.exception.category, "output-limit")

        bad_payloads = [
            b"",
            b"not json",
            json.dumps(["not", "an", "object"]).encode("utf-8"),
            json.dumps({"status": "ERROR", "structured_output": {"version": 1, "summary": "a", "suggestions": []}}).encode("utf-8"),
            json.dumps({"structured_output": {"version": True, "summary": "ok", "suggestions": []}}).encode("utf-8"),
            json.dumps({"structured_output": {"version": 2, "summary": "ok", "suggestions": []}}).encode("utf-8"),
            json.dumps({"structured_output": {"version": 1, "summary": "   ", "suggestions": []}}).encode("utf-8"),
            json.dumps({"structured_output": {"version": 1, "summary": "ok", "suggestions": [123]}}).encode("utf-8"),
            json.dumps({"structured_output": {"version": 1, "summary": "ok", "suggestions": [""]}}).encode("utf-8"),
            json.dumps({"structured_output": {"version": 1, "summary": "ok", "suggestions": [], "extra": 1}}).encode("utf-8"),
        ]
        for raw in bad_payloads:
            mock_capture = AsyncMock(return_value=(_ok_result(), raw, b""))
            with (
                patch("codex_flow.gemini_advisor.shutil.which", return_value=str(self.fake_exe)),
                patch("codex_flow.gemini_advisor.private_capture", mock_capture),
            ):
                with self.assertRaises(GeminiAdvisorError):
                    await advise("ok", cwd=self.cwd, env=self.env)
