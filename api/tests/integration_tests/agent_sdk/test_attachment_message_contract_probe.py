import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import claude_agent_sdk
import pytest
from claude_agent_sdk import ClaudeAgentOptions, ClaudeSDKClient, ResultMessage, UserMessage, get_session_messages

pytestmark = pytest.mark.anyio

_IMAGE_DATA = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
_PDF_DATA = "JVBERi0xLjQKMSAwIG9iago8PC9UeXBlL0NhdGFsb2c+PgplbmRvYmoKdHJhaWxlcgo8PC9Sb290IDEgMCBSPj4KJSVFT0YK"


class _OneMessage:
    def __init__(self, message: dict[str, Any]) -> None:
        self._message = message

    def __aiter__(self) -> AsyncIterator[dict[str, Any]]:
        return self._iterate()

    async def _iterate(self) -> AsyncIterator[dict[str, Any]]:
        yield self._message


def _options(workspace: Path, config_dir: Path, **overrides: Any) -> ClaudeAgentOptions:
    bundled_cli = Path(claude_agent_sdk.__file__).parent / "_bundled/claude"
    return ClaudeAgentOptions(
        cwd=workspace,
        cli_path=bundled_cli,
        env={"CLAUDE_CONFIG_DIR": str(config_dir)},
        tools=[],
        allowed_tools=[],
        permission_mode="dontAsk",
        setting_sources=[],
        **overrides,
    )


async def _run_turn(client: ClaudeSDKClient, prompt: str | _OneMessage) -> tuple[list[str | None], str]:
    await client.query(prompt)
    live_user_uuids: list[str | None] = []
    result_session_id: str | None = None
    async for message in client.receive_response():
        if isinstance(message, UserMessage):
            live_user_uuids.append(message.uuid)
        elif isinstance(message, ResultMessage):
            result_session_id = message.session_id
    if result_session_id is None:
        raise AssertionError("SDK did not emit a ResultMessage with session_id")
    return live_user_uuids, result_session_id


@pytest.mark.agent_sdk_contract
async def test_caller_uuid_is_not_stable_across_resume(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    config_dir = tmp_path / "claude"
    config_dir.mkdir()
    session_id = str(uuid.uuid4())
    requested_uuid = str(uuid.uuid4())
    content = [
        {
            "type": "image",
            "source": {"type": "base64", "media_type": "image/png", "data": _IMAGE_DATA},
        },
        {
            "type": "document",
            "source": {"type": "base64", "media_type": "application/pdf", "data": _PDF_DATA},
            "title": "probe.pdf",
        },
        {
            "type": "document",
            "source": {"type": "text", "media_type": "text/plain", "data": "probe"},
            "title": "probe.txt",
        },
        {"type": "text", "text": "Reply with the single word received."},
    ]
    envelope = {
        "type": "user",
        "uuid": requested_uuid,
        "message": {"role": "user", "content": content},
    }

    with monkeypatch.context() as environment:
        environment.setenv("CLAUDE_CONFIG_DIR", str(config_dir))
        client = ClaudeSDKClient(options=_options(tmp_path, config_dir, session_id=session_id))
        await client.connect()
        try:
            live_user_uuids, result_session_id = await _run_turn(client, _OneMessage(envelope))
        finally:
            await client.disconnect()

        history = get_session_messages(session_id, directory=str(tmp_path))
        original = next(message for message in history if message.type == "user")

        resumed = ClaudeSDKClient(options=_options(tmp_path, config_dir, resume=session_id))
        await resumed.connect()
        try:
            await _run_turn(resumed, "Reply with the single word resumed.")
        finally:
            await resumed.disconnect()
        resumed_history = get_session_messages(session_id, directory=str(tmp_path))

    assert result_session_id == session_id
    assert live_user_uuids == []
    assert original.uuid == requested_uuid
    assert original.message["content"] == content
    assert all(message.uuid != requested_uuid for message in resumed_history)


@pytest.mark.agent_sdk_contract
async def test_sdk_generated_uuid_survives_resume(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    config_dir = tmp_path / "claude"
    config_dir.mkdir()
    session_id = str(uuid.uuid4())
    envelope = {
        "type": "user",
        "message": {"role": "user", "content": [{"type": "text", "text": "Reply with the word first."}]},
    }

    with monkeypatch.context() as environment:
        environment.setenv("CLAUDE_CONFIG_DIR", str(config_dir))
        client = ClaudeSDKClient(options=_options(tmp_path, config_dir, session_id=session_id))
        await client.connect()
        try:
            await _run_turn(client, _OneMessage(envelope))
        finally:
            await client.disconnect()
        first_history = get_session_messages(session_id, directory=str(tmp_path))
        generated_uuid = next(message.uuid for message in first_history if message.type == "user")

        resumed = ClaudeSDKClient(options=_options(tmp_path, config_dir, resume=session_id))
        await resumed.connect()
        try:
            await _run_turn(resumed, "Reply with the word second.")
        finally:
            await resumed.disconnect()
        resumed_history = get_session_messages(session_id, directory=str(tmp_path))

    assert generated_uuid
    assert any(message.type == "user" and message.uuid == generated_uuid for message in resumed_history)
