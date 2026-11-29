"""Deploy-asset contract for the logical-binding App Node (agent-node-logical-binding §1,
superseding the agent-node-db-decouple §3.3 contract).

Old contract: the node env had to carry PLUGIN_DAEMON_* / SSRF_PROXY_* and the model-proxy
limits itself, i.e. these tests asserted their presence on compose/systemd.
New contract (env 三层收敛): the node env carries ONLY bootstrap/physical items —
  - platform-level runtime config (model proxy logical model, byte/timeout limits, SSRF egress,
    plugin daemon, workspace file cap, writable layer size) is console-owned env delivered to a
    bound node via config-pull;
  - per-node business config (display name / tenant whitelist / app quota) lives in console
    logical-node CRUD;
  - AGENT_NODE_ID's business semantics are deleted in favour of AGENT_NODE_PHYSICAL_ID
    (bootstrap-only physical identity, hostname fallback OK).
The Node must still start WITHOUT control-plane DB credentials or object-storage wiring:
registration, config-pull and tool calls all go over the CONTROL_TOKEN channel
(AGENT_NODE_CONTROL_PLANE_URL). These tests lock that contract on both deploy paths
(compose + systemd) so a later change cannot silently re-inject DB_*/STORAGE_* envs or drag
platform/business env back onto the node deploy assets.
"""

from pathlib import Path

import pytest
import yaml

REPOSITORY_ROOT = Path(__file__).resolve().parents[6]
DOCKER_ROOT = REPOSITORY_ROOT / "docker"

COMPOSE_FILES = ("docker-compose.yaml", "docker-compose-template.yaml")

CONTROL_PLANE_VARIABLES = ("AGENT_NODE_CONTROL_TOKEN", "AGENT_NODE_CONTROL_PLANE_URL")
PHYSICAL_ID_VARIABLES = ("AGENT_NODE_PHYSICAL_ID",)
REDIS_VARIABLES = ("REDIS_HOST", "REDIS_PORT", "REDIS_PASSWORD", "REDIS_DB")
# Platform-level runtime config, console-owned + config-pull-delivered (§1 ②) — must be
# ABSENT from node deploy assets (old contract asserted their presence).
PLATFORM_MANAGED_VARIABLES = (
    "AGENT_NODE_MODEL_PROXY_LOGICAL_MODEL",
    "AGENT_NODE_MODEL_PROXY_BODY_LIMIT_BYTES",
    "AGENT_NODE_MODEL_PROXY_RESPONSE_LIMIT_BYTES",
    "AGENT_NODE_MODEL_PROXY_EVENT_LIMIT_BYTES",
    "AGENT_NODE_MODEL_PROXY_FIRST_RESPONSE_TIMEOUT_SECONDS",
    "AGENT_NODE_MODEL_PROXY_STREAM_TIMEOUT_SECONDS",
    "AGENT_WORKSPACE_FILE_MAX_BYTES",
    "AGENT_WORKSPACE_IMPORT_MAX_ARCHIVE_BYTES",
    "AGENT_WORKSPACE_IMPORT_MAX_EXTRACTED_BYTES",
    "AGENT_WORKSPACE_IMPORT_MAX_FILES",
    "AGENT_WORKSPACE_IMPORT_IDLE_SECONDS",
    "AGENT_NODE_DISK_MIN_FREE_GB",
    "AGENT_APP_DEFAULT_LAYER_SIZE",
    "SSRF_PROXY_ALL_URL",
    "SSRF_PROXY_HTTP_URL",
    "SSRF_PROXY_HTTPS_URL",
    "PLUGIN_DAEMON_URL",
    "PLUGIN_DAEMON_KEY",
    "PLUGIN_DAEMON_TIMEOUT",
)
# Per-node business config, console logical-node CRUD (§1 ①) — must be ABSENT from node env.
BUSINESS_CONFIG_VARIABLES = (
    "AGENT_NODE_DISPLAY_NAME",
    "AGENT_NODE_ALLOWED_TENANTS",
    "AGENT_NODE_MAX_APPS",
)
# AGENT_NODE_ID's business semantics deleted (§1); physical identity is PHYSICAL_ID only.
LEGACY_NODE_ID_VARIABLES = ("AGENT_NODE_ID",)
REMOVED_FROM_NODE_ENV = PLATFORM_MANAGED_VARIABLES + BUSINESS_CONFIG_VARIABLES + LEGACY_NODE_ID_VARIABLES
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
        assert all(variable in environment for variable in REDIS_VARIABLES), name
        # Bootstrap physical identity present, under its NEW name only.
        assert all(variable in environment for variable in PHYSICAL_ID_VARIABLES), name
        # ② platform-level, ① per-node business and the legacy AGENT_NODE_ID must NOT
        # appear: they are console-owned (env + config-pull / logical-node CRUD).
        assert all(variable not in environment for variable in REMOVED_FROM_NODE_ENV), name
        for key in environment:
            assert not str(key).startswith(FORBIDDEN_PREFIXES), f"{name}: {key}"
            assert key not in FORBIDDEN_VARIABLES, f"{name}: {key}"
        assert service.get("restart") == "always", name
        assert not any("/app/api/storage" in str(volume) for volume in service.get("volumes", [])), name


def test_compose_redis_defaults_match_console_redis_env() -> None:
    """agent_node 与 console 共享同一 Redis keyspace（心跳/成员/反向索引/login-forward），
    compose 中 agent_node 的 REDIS_* 默认值必须与 envs/databases/redis.env 一致，
    否则 Node 进程与 console 进程键前缀分裂（CR M-1）。"""
    redis_env_path = DOCKER_ROOT / "envs" / "databases" / "redis.env"
    if not redis_env_path.exists():
        pytest.skip("redis.env is gitignored and absent in this checkout")
    redis_env = {}
    for line in redis_env_path.read_text().splitlines():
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
    assert all(f"-e {variable}" in service for variable in PHYSICAL_ID_VARIABLES)
    assert all(f"-e {variable}" in service for variable in REDIS_VARIABLES)
    # Old contract asserted PLUGIN_*/SSRF_* presence; new contract forbids them (②),
    # along with ① business config and the legacy AGENT_NODE_ID.
    assert all(f"-e {variable}" not in service for variable in REMOVED_FROM_NODE_ENV)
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
        "AGENT_NODE_PHYSICAL_ID=",
        "AGENT_NODE_CONTROL_TOKEN=",
        "AGENT_NODE_CONTROL_PLANE_URL=",
        "REDIS_HOST=",
    ):
        assert marker in environment
    # Old contract required SSRF/PLUGIN markers; new contract forbids ①② and the
    # legacy business node id in the node env example.
    for marker in (
        "AGENT_NODE_ID=",
        "SSRF_PROXY_HTTP_URL=",
        "PLUGIN_DAEMON_URL=",
    ) + tuple(f"{variable}=" for variable in PLATFORM_MANAGED_VARIABLES):
        assert marker not in environment
