from pathlib import Path

import yaml

REPOSITORY_ROOT = Path(__file__).resolve().parents[6]
DOCKER_ROOT = REPOSITORY_ROOT / "docker"


def _agent_node_service(path: Path) -> dict:
    document = yaml.safe_load(path.read_text())
    return document["services"]["agent_node"]


CONCURRENCY_VARIABLES = (
    "AGENT_NODE_MODEL_PROXY_GLOBAL_CONCURRENCY",
    "AGENT_NODE_MODEL_PROXY_IDENTITY_CONCURRENCY",
    "AGENT_NODE_MODEL_PROXY_DB_CONCURRENCY",
)
PLUGIN_VARIABLES = ("PLUGIN_DAEMON_URL", "PLUGIN_DAEMON_KEY", "PLUGIN_DAEMON_TIMEOUT")
SSRF_PROXY_VARIABLES = ("SSRF_PROXY_ALL_URL", "SSRF_PROXY_HTTP_URL", "SSRF_PROXY_HTTPS_URL")


def test_compose_and_template_pass_storage_config_and_mount_key_storage_read_only() -> None:
    for name in ("docker-compose.yaml", "docker-compose-template.yaml"):
        service = _agent_node_service(DOCKER_ROOT / name)
        environment = service["environment"]
        assert "STORAGE_TYPE" in environment
        assert "STORAGE_LOCAL_PATH" in environment
        assert "S3_ENDPOINT" in environment
        assert "S3_BUCKET_NAME" in environment
        assert all(variable in environment for variable in CONCURRENCY_VARIABLES)
        assert all(variable in environment for variable in PLUGIN_VARIABLES)
        assert any(str(volume).endswith(":/app/api/storage:ro") for volume in service["volumes"])


def test_systemd_passes_storage_config_and_mounts_key_storage_read_only() -> None:
    service = (DOCKER_ROOT / "agent-node" / "agent-node.service").read_text()
    environment = (DOCKER_ROOT / "agent-node" / "agent-node.env.example").read_text()
    for variable in (
        "STORAGE_TYPE",
        "STORAGE_LOCAL_PATH",
        "S3_ENDPOINT",
        "S3_BUCKET_NAME",
        "S3_ACCESS_KEY",
        "S3_SECRET_KEY",
        "S3_REGION",
        "S3_ADDRESS_STYLE",
    ):
        assert f"-e {variable}" in service
    assert all(f"-e {variable}" in service for variable in CONCURRENCY_VARIABLES)
    assert all(f"-e {variable}" in service for variable in PLUGIN_VARIABLES)
    assert all(f"-e {variable}" in service for variable in SSRF_PROXY_VARIABLES)
    assert "SSRF_PROXY_ALL_URL=" in environment
    assert "SSRF_PROXY_HTTP_URL=http://10.0.0.10:3128" in environment
    assert "SSRF_PROXY_HTTPS_URL=http://10.0.0.10:3128" in environment
    assert "custom" in environment
    assert "Azure" in environment
    assert "PLUGIN_DAEMON_URL=" in environment
    assert "PLUGIN_DAEMON_KEY=" in environment
    assert "PLUGIN_DAEMON_TIMEOUT=600.0" in environment
    assert "AGENT_NODE_STORAGE_PATH=/data/dify-storage" in environment
    assert "${AGENT_NODE_STORAGE_PATH}:/app/api/storage:ro" in service
    assert ":-" not in service
