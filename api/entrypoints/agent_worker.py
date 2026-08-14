from __future__ import annotations

import asyncio
import os
import signal
import sys
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker


async def main() -> None:
    from configs import dify_config
    import redis.asyncio as aioredis
    from core.agent_sdk.worker import AgentWorker

    engine = create_engine(dify_config.SQLALCHEMY_DATABASE_URI, pool_size=5, max_overflow=5)
    db_session_factory = sessionmaker(bind=engine)
    redis_client = aioredis.from_url(dify_config.REDIS_URL)
    broadcast_redis = aioredis.from_url(getattr(dify_config, "PUBSUB_REDIS_URL", None) or dify_config.REDIS_URL)

    await preflight_check(redis_client, engine, dify_config)

    worker = AgentWorker(
        redis=redis_client,
        db_session_factory=db_session_factory,
        broadcast_redis=broadcast_redis,
        concurrency=int(os.environ.get("AGENT_WORKER_CONCURRENCY", "10")),
        graceful_timeout=int(os.environ.get("AGENT_WORKER_GRACEFUL_TIMEOUT", "60")),
    )
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, lambda: asyncio.create_task(worker.shutdown()))
    await worker.run_forever()


async def preflight_check(redis: Any, engine: Engine, config: Any) -> None:
    cli_path = os.environ.get("CLAUDE_CLI_PATH", "claude")
    proc = await asyncio.create_subprocess_exec(
        cli_path,
        "--version",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    await proc.wait()
    if proc.returncode != 0:
        sys.exit(f"Claude CLI not found at {cli_path}")

    await redis.ping()
    with engine.connect() as conn:
        conn.execute(text("SELECT 1"))

    workspace_root = Path(getattr(config, "AGENT_WORKSPACE_ROOT", "/data/workspaces"))
    workspace_root.mkdir(parents=True, exist_ok=True)
    workspace_probe = workspace_root / f".agent_worker_preflight_{os.getpid()}"
    try:
        workspace_probe.write_text("ok", encoding="utf-8")
    except OSError as exc:
        sys.exit(f"Agent workspace is not writable at {workspace_root}: {exc}")
    finally:
        workspace_probe.unlink(missing_ok=True)


if __name__ == "__main__":
    asyncio.run(main())
