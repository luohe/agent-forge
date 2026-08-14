import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, Mock

import pytest

from entrypoints.agent_worker import preflight_check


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
