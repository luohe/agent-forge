import asyncio
import importlib.metadata
import os
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from claude_agent_sdk import ClaudeAgentOptions, ClaudeSDKClient, ResultMessage, SystemMessage

from .fixtures.recording_session_store import RecordingSessionStore

pytestmark = pytest.mark.anyio

_EXPECTED_TOOLS = {"Read", "Write", "Edit", "Grep", "Glob"}
_STREAM_END = object()


@dataclass(frozen=True)
class ContractProbeResult:
    sdk_version: str
    runtime_version: str
    sdk_session_id: str
    project_keys: list[str]
    visible_tools: set[str]
    resumed: bool
    stopped_cleanly: bool
    runtime_reaped: bool
    inherited_environment: frozenset[str]


class ContractProbe:
    def __init__(self, workspace: Path) -> None:
        self._workspace = workspace

    async def run(self) -> ContractProbeResult:
        os.environ["CLAUDE_CONFIG_DIR"] = "/tmp"
        os.environ.pop("ANTHROPIC_API_KEY", None)
        store = RecordingSessionStore()
        inherited_environment = frozenset(os.environ)
        options = self._options(store)
        first_stream = _MessageStream("Inspect the available tools, then reply with one short word.")
        client = ClaudeSDKClient(options=options)

        await client.connect(first_stream)
        transport = client._transport
        process = transport._process
        observations = _Observations()
        reader = asyncio.create_task(_read_messages(client, observations))
        try:
            await asyncio.wait_for(observations.initialized.wait(), timeout=30)
            await first_stream.send("Write a long numbered list without using tools.")
            await asyncio.sleep(0.2)
            await client.interrupt()
            await asyncio.wait_for(observations.interrupted_result_received.wait(), timeout=60)
        finally:
            await first_stream.close()
            await client.disconnect()
            await asyncio.wait_for(reader, timeout=10)

        if observations.session_id is None:
            raise AssertionError("SDK did not emit a session_id")

        resumed = await self._resume(store, observations.session_id)
        return ContractProbeResult(
            sdk_version=importlib.metadata.version("claude-agent-sdk"),
            runtime_version=observations.runtime_version,
            sdk_session_id=observations.session_id,
            project_keys=list(store.project_keys),
            visible_tools=observations.visible_tools,
            resumed=resumed,
            stopped_cleanly=observations.interrupted_result_received.is_set(),
            runtime_reaped=process.returncode is not None,
            inherited_environment=inherited_environment,
        )

    def _options(self, store: RecordingSessionStore, *, resume: str | None = None) -> ClaudeAgentOptions:
        return ClaudeAgentOptions(
            cwd=self._workspace,
            env={"CLAUDE_CONFIG_DIR": "/tmp"},
            tools=sorted(_EXPECTED_TOOLS),
            allowed_tools=sorted(_EXPECTED_TOOLS),
            permission_mode="dontAsk",
            setting_sources=[],
            session_store=store,
            session_store_flush="eager",
            resume=resume,
        )

    async def _resume(self, store: RecordingSessionStore, session_id: str) -> bool:
        stream = _MessageStream("Reply with the single word resumed.")
        await stream.close()
        client = ClaudeSDKClient(options=self._options(store, resume=session_id))
        observations = _Observations()
        await client.connect(stream)
        try:
            await asyncio.wait_for(_read_messages(client, observations), timeout=60)
        finally:
            await client.disconnect()
        loaded_session_ids = {identity[1] for identity in store.loaded_keys}
        return session_id in loaded_session_ids and observations.session_id == session_id


class _MessageStream:
    def __init__(self, initial_prompt: str) -> None:
        self._queue: asyncio.Queue[dict[str, Any] | object] = asyncio.Queue()
        self._queue.put_nowait(_user_message(initial_prompt))

    def __aiter__(self) -> AsyncIterator[dict[str, Any]]:
        return self._iterate()

    async def _iterate(self) -> AsyncIterator[dict[str, Any]]:
        while (message := await self._queue.get()) is not _STREAM_END:
            yield message  # type: ignore[misc]

    async def send(self, prompt: str) -> None:
        await self._queue.put(_user_message(prompt))

    async def close(self) -> None:
        await self._queue.put(_STREAM_END)


class _Observations:
    def __init__(self) -> None:
        self.initialized = asyncio.Event()
        self.result_received = asyncio.Event()
        self.interrupted_result_received = asyncio.Event()
        self.runtime_version = ""
        self.session_id: str | None = None
        self.visible_tools: set[str] = set()


async def _read_messages(client: ClaudeSDKClient, observations: _Observations) -> None:
    async for message in client.receive_messages():
        if isinstance(message, SystemMessage) and message.subtype == "init":
            observations.runtime_version = message.data.get("claude_code_version", "")
            observations.session_id = message.data.get("session_id")
            observations.visible_tools = set(message.data.get("tools", ()))
            observations.initialized.set()
        elif isinstance(message, ResultMessage):
            observations.session_id = message.session_id
            observations.result_received.set()
            if message.terminal_reason in {"aborted_streaming", "aborted_tools"}:
                observations.interrupted_result_received.set()


def _user_message(prompt: str) -> dict[str, Any]:
    return {"type": "user", "message": {"role": "user", "content": prompt}}


@pytest.fixture
def contract_probe(tmp_path: Path) -> ContractProbe:
    return ContractProbe(tmp_path)


@pytest.mark.agent_sdk_contract
async def test_sdk_runtime_contract(contract_probe):
    result = await contract_probe.run()
    assert importlib.metadata.version("claude-agent-sdk") == "0.2.139"
    assert result.runtime_version == "2.1.233"
    assert result.sdk_session_id
    assert result.project_keys and all(result.project_keys)  # noqa: PT018
    assert result.visible_tools == {"Read", "Write", "Edit", "Grep", "Glob"}
    assert result.resumed is True
    assert result.stopped_cleanly is True
    assert result.runtime_reaped is True
    assert os.environ["CLAUDE_CONFIG_DIR"] == "/tmp"
    assert "ANTHROPIC_API_KEY" not in result.inherited_environment
