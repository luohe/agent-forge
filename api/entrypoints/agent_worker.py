from __future__ import annotations

import asyncio
import os
import signal
import sys
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus, urlunparse

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker


async def main() -> None:
    import redis.asyncio as aioredis

    from configs import dify_config
    from core.agent_sdk.worker import AgentWorker
    from core.db.session_factory import configure_session_factory
    from extensions.ext_redis import redis_client

    engine = create_engine(dify_config.SQLALCHEMY_DATABASE_URI, pool_size=5, max_overflow=5)
    configure_session_factory(engine)
    db_session_factory = sessionmaker(bind=engine)
    task_redis, broadcast_redis = create_redis_clients(aioredis, dify_config)
    sync_redis, _ = create_sync_redis_clients(dify_config)
    redis_client.initialize(sync_redis)

    await preflight_check(task_redis, engine, dify_config)

    worker = AgentWorker(
        redis=task_redis,
        db_session_factory=db_session_factory,
        broadcast_redis=broadcast_redis,
        concurrency=int(os.environ.get("AGENT_WORKER_CONCURRENCY", "10")),
        graceful_timeout=int(os.environ.get("AGENT_WORKER_GRACEFUL_TIMEOUT", "60")),
    )
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, lambda: asyncio.create_task(worker.shutdown()))
    await worker.run_forever()


def create_redis_clients(aioredis: Any, config: Any) -> tuple[Any, Any]:
    redis_url = build_redis_url(config)
    broadcast_url = build_broadcast_redis_url(config, redis_url)
    return aioredis.from_url(redis_url), aioredis.from_url(broadcast_url)


def create_sync_redis_clients(config: Any) -> tuple[Any, Any]:
    import redis

    redis_url = build_redis_url(config)
    broadcast_url = build_broadcast_redis_url(config, redis_url)
    return redis.Redis.from_url(redis_url), redis.Redis.from_url(broadcast_url)


def build_broadcast_redis_url(config: Any, fallback_url: str) -> str:
    normalized_pubsub_url = getattr(config, "normalized_pubsub_redis_url", None)
    if isinstance(normalized_pubsub_url, str) and normalized_pubsub_url.strip():
        return normalized_pubsub_url.strip()

    pubsub_url = getattr(config, "PUBSUB_REDIS_URL", None)
    if isinstance(pubsub_url, str) and pubsub_url.strip():
        return pubsub_url.strip()

    return fallback_url


def build_redis_url(config: Any) -> str:
    scheme = "rediss" if getattr(config, "REDIS_USE_SSL", False) else "redis"
    username = getattr(config, "REDIS_USERNAME", None) or None
    password = getattr(config, "REDIS_PASSWORD", None) or None

    userinfo = ""
    if username:
        userinfo = quote_plus(str(username))
    if password:
        password_part = quote_plus(str(password))
        userinfo = f"{userinfo}:{password_part}" if userinfo else f":{password_part}"
    if userinfo:
        userinfo = f"{userinfo}@"

    host = config.REDIS_HOST
    port = config.REDIS_PORT
    db = getattr(config, "REDIS_DB", 0)
    return urlunparse((scheme, f"{userinfo}{host}:{port}", f"/{db}", "", "", ""))


async def preflight_check(redis: Any, engine: Engine, config: Any) -> None:
    cli_path = os.environ.get("CLAUDE_CLI_PATH", "claude")
    try:
        proc = await asyncio.create_subprocess_exec(
            cli_path,
            "--version",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except FileNotFoundError:
        sys.exit(f"Claude CLI not found at {cli_path}")
    await proc.wait()
    if proc.returncode != 0:
        sys.exit(f"Claude CLI not found at {cli_path}")

    await redis.ping()
    with engine.connect() as conn:
        conn.execute(text("SELECT 1"))

    configured_workspace_root = os.environ.get("AGENT_WORKSPACE_ROOT") or getattr(
        config, "AGENT_WORKSPACE_ROOT", "/data/workspaces"
    )
    workspace_root = Path(configured_workspace_root)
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
