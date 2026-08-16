from __future__ import annotations

import asyncio
import inspect
import json
import os
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from core.agent_sdk.exceptions import AdapterProcessError, AdapterStartError, AdapterTimeoutError
from core.agent_sdk.types import AgentEvent, SdkExecutionConfig, TokenUsage


class ClaudeAdapter:
    def __init__(self, cli_path: str = "claude") -> None:
        self._cli_path = os.getenv("CLAUDE_CLI_PATH", "claude") if cli_path == "claude" else cli_path
        self._proc: asyncio.subprocess.Process | None = None
        self._terminate_lock = asyncio.Lock()
        self._terminating_proc: asyncio.subprocess.Process | None = None
        self._session_id: str | None = None
        self._usage = TokenUsage()

    @property
    def session_id(self) -> str | None:
        return self._session_id

    @property
    def usage(self) -> TokenUsage:
        return self._usage

    async def execute(
        self,
        query: str,
        *,
        workspace: Path,
        config: SdkExecutionConfig,
        resume_session_id: str | None = None,
    ) -> AsyncIterator[AgentEvent]:
        args = self._build_args(query, config=config, resume_session_id=resume_session_id)
        env = os.environ.copy()
        env["ANTHROPIC_API_KEY"] = config.api_key
        if config.api_url:
            env["ANTHROPIC_BASE_URL"] = config.api_url

        try:
            self._proc = await asyncio.create_subprocess_exec(
                *args,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=workspace,
                env=env,
            )
        except FileNotFoundError as exc:
            raise AdapterStartError(f"Claude CLI not found: {self._cli_path}") from exc
        except OSError as exc:
            raise AdapterStartError(f"Claude CLI failed to start: {exc}") from exc

        async for raw_line in self._read_stdout_with_timeout(config.idle_timeout_seconds):
            event = self._normalize_line(raw_line)
            if event is not None:
                yield event

        try:
            return_code = await asyncio.wait_for(
                self._proc.wait(),
                timeout=config.process_exit_timeout_seconds,
            )
        except TimeoutError as exc:
            await self.terminate()
            raise AdapterTimeoutError(
                f"Claude CLI did not exit within {config.process_exit_timeout_seconds}s after closing stdout"
            ) from exc
        if return_code != 0:
            stderr = await self._read_stderr()
            message = stderr.strip() or f"Claude CLI exited with {return_code}"
            raise AdapterProcessError(message)

    async def terminate(self) -> None:
        proc = self._proc
        if proc is None:
            return

        async with self._terminate_lock:
            if self._terminating_proc is proc:
                return
            if isinstance(proc.returncode, int):
                return
            self._terminating_proc = proc

        await _terminate_process(proc)

    def _build_args(self, query: str, *, config: SdkExecutionConfig, resume_session_id: str | None) -> list[str]:
        args = [
            self._cli_path,
            "--print",
            "--output-format",
            "stream-json",
            "--verbose",
            "--model",
            config.model,
        ]
        if config.system_prompt:
            args.extend(["--system-prompt", config.system_prompt])
        if config.max_turns:
            args.extend(["--max-turns", str(config.max_turns)])
        if config.permission_mode:
            args.extend(["--permission-mode", config.permission_mode])
        if config.allowed_tools:
            args.extend(["--allowedTools", ",".join(config.allowed_tools)])
        if config.disallowed_tools:
            args.extend(["--disallowedTools", ",".join(config.disallowed_tools)])
        if resume_session_id:
            args.extend(["--resume", resume_session_id])
        args.append(query)
        return args

    async def _read_stdout_with_timeout(self, idle_timeout_seconds: int) -> AsyncIterator[bytes]:
        assert self._proc is not None
        assert self._proc.stdout is not None

        while True:
            try:
                line = await asyncio.wait_for(_read_stdout_line(self._proc.stdout), timeout=idle_timeout_seconds)
            except TimeoutError as exc:
                await self.terminate()
                raise AdapterTimeoutError(f"Claude CLI produced no output for {idle_timeout_seconds}s") from exc
            except StopAsyncIteration:
                return

            if not line:
                return
            yield line

    async def _read_stderr(self) -> str:
        assert self._proc is not None
        if self._proc.stderr is None:
            return ""
        stderr = await self._proc.stderr.read()
        return stderr.decode(errors="replace")

    def _normalize_line(self, raw_line: bytes) -> AgentEvent | None:
        payload = json.loads(raw_line.decode())
        event_type = payload.get("type")

        if event_type == "assistant":
            return AgentEvent(type="assistant_message", data={"content": _extract_text(payload)})
        if event_type == "tool_use":
            return AgentEvent(type="tool_use", data=_normalize_tool_use(payload))
        if event_type == "tool_result":
            return AgentEvent(type="tool_result", data=_normalize_tool_result(payload))
        if event_type == "thinking":
            return AgentEvent(type="thinking", data=_normalize_thinking(payload))
        if event_type == "error":
            return AgentEvent(type="error", data=_normalize_error(payload))
        if event_type == "result":
            return self._normalize_result(payload)
        return None

    def _normalize_result(self, payload: dict[str, Any]) -> AgentEvent:
        self._session_id = payload.get("session_id") or self._session_id
        usage_payload = payload.get("usage") or {}
        if isinstance(usage_payload, dict):
            self._usage = TokenUsage(
                input_tokens=_int_value(usage_payload.get("input_tokens") or usage_payload.get("prompt_tokens")),
                output_tokens=_int_value(usage_payload.get("output_tokens") or usage_payload.get("completion_tokens")),
                total_tokens=_int_value(usage_payload.get("total_tokens")),
            )
        return AgentEvent(type="session_end", data={"usage": self._usage.model_dump(), "session_id": self._session_id})


async def _terminate_process(proc: asyncio.subprocess.Process) -> None:
    await _maybe_await(proc.terminate())
    try:
        await asyncio.wait_for(proc.wait(), timeout=5)
    except TimeoutError:
        await _maybe_await(proc.kill())
        try:
            await proc.wait()
        except TimeoutError:
            return


async def _read_stdout_line(stdout: Any) -> bytes:
    readline = getattr(stdout, "readline", None)
    if readline is not None:
        line = readline()
        if inspect.isawaitable(line):
            line = await line
        return line
    return await stdout.__anext__()


async def _maybe_await(value: Any) -> None:
    if inspect.isawaitable(value):
        await value


def _extract_text(payload: dict[str, Any]) -> str:
    message = payload.get("message")
    if isinstance(message, dict):
        content = message.get("content")
        if isinstance(content, list):
            return "".join(str(block.get("text", "")) for block in content if _is_text_block(block))
    return str(payload.get("content", ""))


def _is_text_block(block: Any) -> bool:
    return isinstance(block, dict) and block.get("type") == "text"


def _normalize_tool_use(payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "name": payload.get("name", ""),
        "input": payload.get("input") or {},
        "position": payload.get("position") or 1,
    }


def _normalize_tool_result(payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "name": payload.get("name", ""),
        "output": payload.get("output", ""),
        "position": payload.get("position") or 1,
    }


def _normalize_thinking(payload: dict[str, Any]) -> dict[str, Any]:
    return {"content": payload.get("content", ""), "is_final": payload.get("is_final", False)}


def _normalize_error(payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "message": payload.get("message", "Agent execution failed"),
        "code": payload.get("code", "subprocess_error"),
        "status": payload.get("status", 500),
    }


def _int_value(value: Any) -> int:
    if value is None:
        return 0
    return int(value)
