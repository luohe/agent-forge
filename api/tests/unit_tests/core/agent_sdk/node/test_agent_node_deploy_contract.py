"""Deploy-asset contract for the DB-decoupled App Node (agent-node-db-decouple §3.3).

The Node must start WITHOUT control-plane DB credentials or object-storage wiring:
registration, runtime bindings and tool calls all go over the CONTROL_TOKEN channel
(AGENT_NODE_CONTROL_PLANE_URL). These tests lock that contract on both deploy paths
(compose + systemd) so a later change cannot silently re-inject DB_*/STORAGE_* envs.
"""

from pathlib import Path

import yaml

REPOSITORY_ROOT = Path(__file__).resolve().parents[6]
DOCKER_ROOT = REPOSITORY_ROOT / "docker"

COMPOSE_FILES = ("docker-compose.yaml", "docker-compose-template.yaml")

CONTROL_PLANE_VARIABLES = ("AGENT_NODE_CONTROL_TOKEN", "AGENT_NODE_CONTROL_PLANE_URL")
PLUGIN_VARIABLES = ("PLUGIN_DAEMON_URL", "PLUGIN_DAEMON_KEY", "PLUGIN_DAEMON_TIMEOUT")
SSRF_PROXY_VARIABLES = ("SSRF_PROXY_ALL_URL", "SSRF_PROXY_HTTP_URL", "SSRF_PROXY_HTTPS_URL")
REDIS_VARIABLES = ("REDIS_HOST", "REDIS_PORT", "REDIS_PASSWORD", "REDIS_DB")
FORBIDDEN_PREFIXES = ("DB_", "STORAGE_", "S3_")
FORBIDDEN_VARIABLES = ("AGENT_NODE_MODEL_PROXY_DB_CONCURRENCY",)


def _agent_node_service(path: Path) -> dict:
    document = yaml.safe_load(path.read_text())
    return document["services"]["agent_node"]


def test_compose_agent_node_carries_no_db_or_storage_env() -> None:
    for name in COMPOSE_FILES:
        service = _agent_node_service(DOCKER_ROOT / name)
        # Not inheriting *shared-api-worker-config: no env_file list materializes.
        assert "env_file" not in service, name
        environment = service["environment"]
        assert all(variable in environment for variable in CONTROL_PLANE_VARIABLES), name
        assert all(variable in environment for variable in PLUGIN_VARIABLES), name
        assert all(variable in environment for variable in SSRF_PROXY_VARIABLES), name
        assert all(variable in environment for variable in REDIS_VARIABLES), name
        for key in environment:
            assert not str(key).startswith(FORBIDDEN_PREFIXES), f"{name}: {key}"
            assert key not in FORBIDDEN_VARIABLES, f"{name}: {key}"
        assert service.get("restart") == "always", name
        assert not any("/app/api/storage" in str(volume) for volume in service.get("volumes", [])), name


def test_compose_redis_defaults_match_console_redis_env() -> None:
    """agent_node 与 console 共享同一 Redis keyspace（心跳/成员/反向索引/login-forward），
    compose 中 agent_node 的 REDIS_* 默认值必须与 envs/databases/redis.env 一致，
    否则 Node 进程与 console 进程键前缀分裂（CR M-1）。"""
    redis_env = {}
    for line in (DOCKER_ROOT / "envs" / "databases" / "redis.env").read_text().splitlines():
        stripped = line.strip()
        if stripped and not stripped.startswith("#"):
            key, _, value = stripped.partition("=")
            redis_env[key] = value
    shared_keys = (
        "REDIS_HOST",
        "REDIS_PORT",
        "REDIS_USERNAME",
        "REDIS_PASSWORD",
        "REDIS_USE_SSL",
        "REDIS_DB",
        "REDIS_KEY_PREFIX",
    )
    for name in COMPOSE_FILES:
        environment = _agent_node_service(DOCKER_ROOT / name)["environment"]
        for key in shared_keys:
            assert str(environment[key]) == "${" + key + ":-" + redis_env[key] + "}", f"{name}: {key}"


def test_systemd_passes_no_db_or_storage_env_and_no_key_storage_mount() -> None:
    service = (DOCKER_ROOT / "agent-node" / "agent-node.service").read_text()
    assert all(f"-e {variable}" in service for variable in CONTROL_PLANE_VARIABLES)
    assert all(f"-e {variable}" in service for variable in PLUGIN_VARIABLES)
    assert all(f"-e {variable}" in service for variable in SSRF_PROXY_VARIABLES)
    assert all(f"-e {variable}" in service for variable in ("REDIS_HOST", "REDIS_PORT", "REDIS_PASSWORD", "REDIS_DB"))
    assert all(f"-e {variable}" not in service for variable in FORBIDDEN_VARIABLES)
    for line in service.splitlines():
        stripped = line.strip().rstrip("\\").strip()
        if stripped.startswith("-e "):
            variable = stripped[3:].split("=", 1)[0]
            assert not variable.startswith(FORBIDDEN_PREFIXES), variable
    # No read-only private-key / object-storage mount anymore (ADR-2).
    assert ":/app/api/storage" not in service
    # systemd must not rely on shell-style default expansion.
    assert ":-" not in service


def test_systemd_env_example_has_no_db_or_storage_variables() -> None:
    environment = (DOCKER_ROOT / "agent-node" / "agent-node.env.example").read_text()
    for line in environment.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        key = stripped.split("=", 1)[0]
        assert not key.startswith(FORBIDDEN_PREFIXES), key
        assert key not in FORBIDDEN_VARIABLES, key
    for marker in (
        "AGENT_NODE_CONTROL_TOKEN=",
        "AGENT_NODE_CONTROL_PLANE_URL=",
        "SSRF_PROXY_HTTP_URL=",
        "PLUGIN_DAEMON_URL=",
        "REDIS_HOST=",
    ):
        assert marker in environment
