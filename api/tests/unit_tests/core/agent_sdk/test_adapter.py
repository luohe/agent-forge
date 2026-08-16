import asyncio
import json
from collections.abc import AsyncIterator
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from core.agent_sdk.adapter import ClaudeAdapter
from core.agent_sdk.exceptions import AdapterProcessError, AdapterTimeoutError
from core.agent_sdk.types import AgentEvent, SdkExecutionConfig


class FakeStdout:
    def __init__(self, lines: list[dict]) -> None:
        self._lines = [json.dumps(line).encode() + b"\n" for line in lines]

    def __aiter__(self):
        return self

    async def __anext__(self) -> bytes:
        if not self._lines:
            raise StopAsyncIteration
        await asyncio.sleep(0)
        return self._lines.pop(0)


def config() -> SdkExecutionConfig:
    return SdkExecutionConfig(model="claude-sonnet-5", api_key="sk-test")


async def collect_events(events: AsyncIterator[AgentEvent]) -> list[AgentEvent]:
    return [event async for event in events]


def test_execute_injects_anthropic_environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    proc = AsyncMock()
    proc.stdout = FakeStdout([{"type": "result", "session_id": "sess-123"}])
    proc.stderr.read = AsyncMock(return_value=b"")
    proc.wait = AsyncMock(return_value=0)
    proc.returncode = 0
    exec_mock = AsyncMock(return_value=proc)
    monkeypatch.setattr("asyncio.create_subprocess_exec", exec_mock)

    adapter = ClaudeAdapter(cli_path="claude")
    sdk_config = SdkExecutionConfig(
        model="claude-sonnet-5",
        api_key="sk-test",
        api_url="https://api.example.com",
    )
    _ = asyncio.run(collect_events(adapter.execute("hi", workspace=tmp_path, config=sdk_config)))

    env = exec_mock.await_args.kwargs["env"]
    assert env["ANTHROPIC_API_KEY"] == "sk-test"
    assert env["ANTHROPIC_BASE_URL"] == "https://api.example.com"


def test_execute_yields_normalized_events_and_session_id(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    proc = AsyncMock()
    proc.stdout = FakeStdout(
        [
            {"type": "assistant", "message": {"content": [{"type": "text", "text": "hello"}]}},
            {"type": "result", "session_id": "sess-123", "usage": {"input_tokens": 2, "output_tokens": 3}},
        ]
    )
    proc.stderr.read = AsyncMock(return_value=b"")
    proc.wait = AsyncMock(return_value=0)
    proc.returncode = 0

    exec_mock = AsyncMock(return_value=proc)
    monkeypatch.setattr("asyncio.create_subprocess_exec", exec_mock)

    adapter = ClaudeAdapter(cli_path="/usr/local/bin/claude")
    events = asyncio.run(collect_events(adapter.execute("hi", workspace=tmp_path, config=config())))

    assert [event.type for event in events] == ["assistant_message", "session_end"]
    assert events[0].data == {"content": "hello"}
    assert adapter.session_id == "sess-123"
    assert adapter.usage.total_tokens == 5
    exec_mock.assert_awaited_once()
    args = exec_mock.await_args.args
    assert args[:5] == ("/usr/local/bin/claude", "--print", "--output-format", "stream-json", "--verbose")


def test_execute_passes_resume_argument(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    proc = AsyncMock()
    proc.stdout = FakeStdout([{"type": "result", "session_id": "sess-456"}])
    proc.stderr.read = AsyncMock(return_value=b"")
    proc.wait = AsyncMock(return_value=0)
    proc.returncode = 0
    exec_mock = AsyncMock(return_value=proc)
    monkeypatch.setattr("asyncio.create_subprocess_exec", exec_mock)

    adapter = ClaudeAdapter(cli_path="claude")
    _ = asyncio.run(
        collect_events(adapter.execute("again", workspace=tmp_path, config=config(), resume_session_id="sess-123"))
    )

    assert "--resume" in exec_mock.await_args.args
    assert "sess-123" in exec_mock.await_args.args


def test_execute_times_out_when_process_does_not_exit_after_stream_ends(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    proc = AsyncMock()
    proc.stdout = FakeStdout([{"type": "result", "session_id": "sess-123"}])
    proc.stderr.read = AsyncMock(return_value=b"")
    proc.wait = AsyncMock(side_effect=TimeoutError)
    proc.returncode = None
    proc.terminate = AsyncMock()
    proc.kill = AsyncMock()
    monkeypatch.setattr("asyncio.create_subprocess_exec", AsyncMock(return_value=proc))

    adapter = ClaudeAdapter(cli_path="claude")
    sdk_config = config().model_copy(update={"process_exit_timeout_seconds": 0.01})

    with pytest.raises(AdapterTimeoutError, match="did not exit"):
        asyncio.run(collect_events(adapter.execute("hi", workspace=tmp_path, config=sdk_config)))

    proc.terminate.assert_called_once()


def test_execute_raises_process_error_on_nonzero_exit(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    proc = AsyncMock()
    proc.stdout = FakeStdout([])
    proc.stderr.read = AsyncMock(return_value=b"auth failed")
    proc.wait = AsyncMock(return_value=1)
    proc.returncode = 1
    monkeypatch.setattr("asyncio.create_subprocess_exec", AsyncMock(return_value=proc))

    adapter = ClaudeAdapter(cli_path="claude")

    with pytest.raises(AdapterProcessError, match="auth failed"):
        _ = asyncio.run(collect_events(adapter.execute("hi", workspace=tmp_path, config=config())))


def test_terminate_sends_term_then_kill_when_process_does_not_exit(monkeypatch: pytest.MonkeyPatch) -> None:
    proc = AsyncMock()
    proc.terminate = AsyncMock()
    proc.kill = AsyncMock()
    proc.wait = AsyncMock(side_effect=TimeoutError)

    async def wait_for_timeout(awaitable, timeout):
        awaitable.close()
        raise TimeoutError

    adapter = ClaudeAdapter(cli_path="claude")
    adapter._proc = proc
    monkeypatch.setattr("asyncio.wait_for", wait_for_timeout)

    asyncio.run(adapter.terminate())

    proc.terminate.assert_called_once()
    proc.kill.assert_called_once()


def test_concurrent_terminate_runs_signal_sequence_once(monkeypatch: pytest.MonkeyPatch) -> None:
    proc = AsyncMock()
    proc.terminate = AsyncMock()
    proc.kill = AsyncMock()
    proc.returncode = None

    async def run_concurrent_terminates() -> None:
        release_wait = asyncio.Event()

        async def wait() -> int:
            await release_wait.wait()
            return 0

        async def wait_for_process(awaitable, timeout):
            release_wait.set()
            return await awaitable

        proc.wait.side_effect = wait
        adapter = ClaudeAdapter(cli_path="claude")
        adapter._proc = proc
        monkeypatch.setattr("asyncio.wait_for", wait_for_process)

        await asyncio.gather(adapter.terminate(), adapter.terminate())

    asyncio.run(run_concurrent_terminates())

    proc.terminate.assert_called_once()
    proc.kill.assert_not_called()


def test_execute_raises_timeout_error_and_terminates_process(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    proc = AsyncMock()
    proc.stdout.readline = AsyncMock(return_value=b"never reached")
    proc.stderr.read = AsyncMock(return_value=b"")
    proc.wait = AsyncMock(side_effect=TimeoutError)
    proc.returncode = None
    proc.terminate = AsyncMock()
    proc.kill = AsyncMock()
    monkeypatch.setattr("asyncio.create_subprocess_exec", AsyncMock(return_value=proc))

    wait_for_calls = 0

    async def wait_for_timeout(awaitable, timeout):
        nonlocal wait_for_calls
        wait_for_calls += 1
        if wait_for_calls == 1:
            if hasattr(awaitable, "close"):
                awaitable.close()
            raise TimeoutError
        return await awaitable

    monkeypatch.setattr("asyncio.wait_for", wait_for_timeout)
    adapter = ClaudeAdapter(cli_path="claude")

    with pytest.raises(AdapterTimeoutError, match="produced no output"):
        asyncio.run(collect_events(adapter.execute("hi", workspace=tmp_path, config=config())))

    proc.terminate.assert_called_once()
    proc.kill.assert_called_once()


def test_normalize_tool_use_accepts_object_or_json_string_input() -> None:
    adapter = ClaudeAdapter()

    object_event = adapter._normalize_line(
        b'{"type":"tool_use","name":"Write","input":{"path":"a.py"},"position":1}\n'
    )
    string_event = adapter._normalize_line(
        b'{"type":"tool_use","name":"Write","input":"{\\"path\\":\\"a.py\\"}","position":1}\n'
    )

    assert object_event is not None
    assert string_event is not None
    assert object_event.data["input"] == {"path": "a.py"}
    assert string_event.data["input"] == '{"path":"a.py"}'
