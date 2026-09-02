from types import SimpleNamespace

from core.agent_sdk.node.redis_url import build_redis_url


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
