import asyncio
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock

import pytest

from entrypoints.agent_worker import (
    build_broadcast_redis_url,
    build_redis_url,
    create_redis_clients,
    preflight_check,
)


def test_build_redis_url_uses_real_config_fields() -> None:
    config = SimpleNamespace(
        REDIS_HOST="redis.internal",
        REDIS_PORT=6380,
        REDIS_USERNAME="agent user",
        REDIS_PASSWORD="p@ ss/word",
        REDIS_DB=3,
        REDIS_USE_SSL=True,
    )

    assert build_redis_url(config) == "rediss://agent+user:p%40+ss%2Fword@redis.internal:6380/3"


def test_broadcast_redis_url_prefers_normalized_pubsub_url() -> None:
    config = SimpleNamespace(
        PUBSUB_REDIS_URL="redis://raw:6379/1",
        normalized_pubsub_redis_url="redis://bus:6379/2",
    )

    assert build_broadcast_redis_url(config, "redis://fallback:6379/0") == "redis://bus:6379/2"


def test_broadcast_redis_url_falls_back_to_default_url() -> None:
    config = SimpleNamespace(PUBSUB_REDIS_URL="", normalized_pubsub_redis_url="")

    assert build_broadcast_redis_url(config, "redis://fallback:6379/0") == "redis://fallback:6379/0"


def test_create_redis_clients_uses_default_and_broadcast_urls() -> None:
    aioredis = Mock()
    aioredis.from_url.side_effect = ["default-client", "broadcast-client"]
    config = SimpleNamespace(
        REDIS_HOST="redis",
        REDIS_PORT=6379,
        REDIS_USERNAME=None,
        REDIS_PASSWORD="secret",
        REDIS_DB=0,
        REDIS_USE_SSL=False,
        PUBSUB_REDIS_URL=None,
        normalized_pubsub_redis_url="redis://broadcast:6379/5",
    )

    redis_client, broadcast_redis = create_redis_clients(aioredis, config)

    assert redis_client == "default-client"
    assert broadcast_redis == "broadcast-client"
    assert [call.args[0] for call in aioredis.from_url.call_args_list] == [
        "redis://:secret@redis:6379/0",
        "redis://broadcast:6379/5",
    ]


def test_preflight_check_verifies_cli_redis_db_and_workspace(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    async def run() -> None:
        proc = AsyncMock()
        proc.wait = AsyncMock(return_value=0)
        proc.returncode = 0
        exec_mock = AsyncMock(return_value=proc)
        monkeypatch.setattr("asyncio.create_subprocess_exec", exec_mock)
        redis = AsyncMock()
        engine = Mock()
        engine.connect.return_value = MagicMock()
        connection = engine.connect.return_value.__enter__.return_value
        config = Mock()
        config.AGENT_WORKSPACE_ROOT = str(tmp_path)

        await preflight_check(redis, engine, config)

        exec_mock.assert_awaited_once()
        redis.ping.assert_awaited_once()
        connection.execute.assert_called_once()
        assert tmp_path.exists()

    asyncio.run(run())


def test_preflight_check_prefers_agent_workspace_root_env(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    async def run() -> None:
        proc = AsyncMock()
        proc.wait = AsyncMock(return_value=0)
        proc.returncode = 0
        monkeypatch.setattr("asyncio.create_subprocess_exec", AsyncMock(return_value=proc))
        monkeypatch.setenv("AGENT_WORKSPACE_ROOT", str(tmp_path))
        engine = Mock()
        engine.connect.return_value = MagicMock()
        config = Mock()
        config.AGENT_WORKSPACE_ROOT = "/data/workspaces"

        await preflight_check(AsyncMock(), engine, config)

        assert tmp_path.exists()

    asyncio.run(run())


def test_preflight_check_exits_with_clear_message_when_cli_missing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    async def raise_file_not_found(*args, **kwargs):
        raise FileNotFoundError

    async def run() -> None:
        monkeypatch.setenv("CLAUDE_CLI_PATH", "/missing/claude")
        monkeypatch.setattr("asyncio.create_subprocess_exec", raise_file_not_found)
        config = Mock()
        config.AGENT_WORKSPACE_ROOT = str(tmp_path)

        with pytest.raises(SystemExit) as exc_info:
            await preflight_check(AsyncMock(), Mock(), config)

        assert str(exc_info.value) == "Claude CLI not found at /missing/claude"

    asyncio.run(run())
