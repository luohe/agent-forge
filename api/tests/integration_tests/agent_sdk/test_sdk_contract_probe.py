import asyncio
import importlib.metadata
import os
import shlex
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import claude_agent_sdk
import pytest
from claude_agent_sdk import (
    ClaudeAgentOptions,
    ClaudeSDKClient,
    ResultError,
    ResultMessage,
    SessionMessage,
    SystemMessage,
)
from claude_agent_sdk._internal.sessions import project_key_for_directory

from .fixtures.recording_session_store import RecordingSessionStore, SessionIdentity

pytestmark = pytest.mark.anyio

_EXPECTED_TOOLS = {"Read", "Write", "Edit", "Grep", "Glob"}
_EXPECTED_PROJECT_KEY = "-private-tmp-dify-agent-sdk-contract-probe"
_FORBIDDEN_ENVIRONMENT_KEY = "ANTHROPIC_API_KEY"
_PROBE_WORKSPACE = Path("/tmp/dify-agent-sdk-contract-probe")
_STREAM_END = object()


def test_sdk_02152_public_contract() -> None:
    assert hasattr(ClaudeAgentOptions, "__dataclass_fields__")
    assert "forward_subagent_text" in ClaudeAgentOptions.__dataclass_fields__
    assert "parent_agent_id" in SessionMessage.__dataclass_fields__

    error = ResultError(
        "request failed",
        data={
            "subtype": "error_during_execution",
            "errors": ["upstream unavailable"],
            "result": "request failed",
            "api_error_status": 503,
            "terminal_reason": "error",
            "session_id": "sdk-session",
        },
        exit_code=1,
    )
    assert error.subtype == "error_during_execution"
    assert error.errors == ["upstream unavailable"]
    assert error.api_error_status == 503
    assert error.session_id == "sdk-session"


@dataclass(frozen=True)
class ContractProbeResult:
    sdk_version: str
    runtime_version: str
    sdk_session_id: str
    project_keys: list[str]
    initial_identity: SessionIdentity
    visible_tools: set[str]
    resumed: bool
    stopped_cleanly: bool
    runtime_reaped: bool
    subprocess_environment: frozenset[str]


class ContractProbe:
    def __init__(self, workspace: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self._workspace = workspace
        self._monkeypatch = monkeypatch
        self._environment_capture = workspace / "subprocess-environment.txt"
        self._cli_wrapper = workspace / "claude-environment-probe"

    async def run(self) -> ContractProbeResult:
        self._workspace.mkdir(parents=True, exist_ok=True)
        self._write_cli_wrapper()
        store = RecordingSessionStore()
        with self._monkeypatch.context() as environment:
            environment.setenv("CLAUDE_CONFIG_DIR", "/tmp")
            environment.delenv(_FORBIDDEN_ENVIRONMENT_KEY, raising=False)
            result = await self._run_clients(store)
        return result

    async def _run_clients(self, store: RecordingSessionStore) -> ContractProbeResult:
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

        initial_identity = (_EXPECTED_PROJECT_KEY, observations.session_id, None)
        initial_entries = tuple(store.entries.get(initial_identity, ()))
        if not initial_entries:
            raise AssertionError(f"first client did not append entries for {initial_identity!r}")

        resumed = await self._resume(store, initial_identity, initial_entries)
        return ContractProbeResult(
            sdk_version=importlib.metadata.version("claude-agent-sdk"),
            runtime_version=observations.runtime_version,
            sdk_session_id=observations.session_id,
            project_keys=list(store.project_keys),
            initial_identity=initial_identity,
            visible_tools=observations.visible_tools,
            resumed=resumed,
            stopped_cleanly=observations.interrupted_result_received.is_set(),
            runtime_reaped=process.returncode is not None,
            subprocess_environment=frozenset(self._environment_capture.read_text().splitlines()),
        )

    def _options(self, store: RecordingSessionStore, *, resume: str | None = None) -> ClaudeAgentOptions:
        return ClaudeAgentOptions(
            cwd=self._workspace,
            cli_path=self._cli_wrapper,
            env={"CLAUDE_CONFIG_DIR": "/tmp"},
            tools=sorted(_EXPECTED_TOOLS),
            allowed_tools=sorted(_EXPECTED_TOOLS),
            permission_mode="dontAsk",
            setting_sources=[],
            session_store=store,
            session_store_flush="eager",
            resume=resume,
        )

    async def _resume(
        self,
        store: RecordingSessionStore,
        initial_identity: SessionIdentity,
        initial_entries: tuple[dict[str, Any], ...],
    ) -> bool:
        stream = _MessageStream("Reply with the single word resumed.")
        await stream.close()
        client = ClaudeSDKClient(options=self._options(store, resume=initial_identity[1]))
        observations = _Observations()
        load_count_before_resume = len(store.loads)
        await client.connect(stream)
        try:
            await asyncio.wait_for(_read_messages(client, observations), timeout=60)
        finally:
            await client.disconnect()
        resume_loads = store.loads[load_count_before_resume:]
        main_loads = [load for load in resume_loads if load.identity == initial_identity]
        return (
            len(main_loads) == 1
            and main_loads[0].hit
            and main_loads[0].entries == initial_entries
            and observations.session_id == initial_identity[1]
        )

    def _write_cli_wrapper(self) -> None:
        bundled_cli = Path(claude_agent_sdk.__file__).parent / "_bundled/claude"
        wrapper = "\n".join(
            (
                "#!/bin/sh",
                f"env | cut -d= -f1 | sort > {shlex.quote(str(self._environment_capture))}",
                f'exec {shlex.quote(str(bundled_cli))} "$@"',
                "",
            )
        )
        self._cli_wrapper.write_text(wrapper)
        self._cli_wrapper.chmod(0o700)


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
def contract_probe(monkeypatch: pytest.MonkeyPatch) -> ContractProbe:
    assert project_key_for_directory(_PROBE_WORKSPACE) == _EXPECTED_PROJECT_KEY
    return ContractProbe(_PROBE_WORKSPACE, monkeypatch)


@pytest.mark.agent_sdk_contract
async def test_sdk_runtime_contract(contract_probe, monkeypatch: pytest.MonkeyPatch):
    original_config_dir = os.environ.get("CLAUDE_CONFIG_DIR")
    original_api_key = os.environ.get(_FORBIDDEN_ENVIRONMENT_KEY)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", "/original-config")
    monkeypatch.setenv(_FORBIDDEN_ENVIRONMENT_KEY, "must-not-reach-subprocess")

    result = await contract_probe.run()

    assert importlib.metadata.version("claude-agent-sdk") == "0.2.152"
    assert result.runtime_version == "2.1.259"
    assert result.sdk_session_id
    assert result.project_keys
    assert set(result.project_keys) == {_EXPECTED_PROJECT_KEY}
    assert result.initial_identity == (_EXPECTED_PROJECT_KEY, result.sdk_session_id, None)
    assert result.visible_tools == {"Read", "Write", "Edit", "Grep", "Glob"}
    assert result.resumed is True
    assert result.stopped_cleanly is True
    assert result.runtime_reaped is True
    assert _FORBIDDEN_ENVIRONMENT_KEY not in result.subprocess_environment
    assert os.environ["CLAUDE_CONFIG_DIR"] == "/original-config"
    assert os.environ[_FORBIDDEN_ENVIRONMENT_KEY] == "must-not-reach-subprocess"

    monkeypatch.undo()
    assert os.environ.get("CLAUDE_CONFIG_DIR") == original_config_dir
    assert os.environ.get(_FORBIDDEN_ENVIRONMENT_KEY) == original_api_key
