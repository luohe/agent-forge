"""build_platform_config node-facing SSRF derivation (agent-node-logical-binding §1 ②).

The node-facing squid SSRF egress is dispatched by the console: explicit
``AGENT_NODE_SSRF_PROXY_URL`` wins, else the console's own non-loopback IP + :3128,
else None (fail-closed). plugin_daemon 三元组已从 platform_config 移除(node 的
插件工具调用走 console 中继,不直连 plugin_daemon)。
"""

from __future__ import annotations

from services.agent_node_self_config import _node_facing_squid_url, build_platform_config


def _patch(monkeypatch, *, configured: str | None, local_host: str | None) -> None:
    monkeypatch.setattr(
        "services.agent_node_self_config.dify_config.AGENT_NODE_SSRF_PROXY_URL",
        configured,
        raising=False,
    )
    monkeypatch.setattr("services.agent_node_self_config._resolve_local_host", lambda: local_host)


def test_squid_url_uses_explicit_config(monkeypatch) -> None:
    _patch(monkeypatch, configured="http://lb:3128", local_host="10.0.0.5")
    assert _node_facing_squid_url() == "http://lb:3128"


def test_squid_url_derives_local_ip_when_unset(monkeypatch) -> None:
    _patch(monkeypatch, configured=None, local_host="10.0.0.5")
    assert _node_facing_squid_url() == "http://10.0.0.5:3128"


def test_squid_url_none_when_no_config_and_no_ip(monkeypatch) -> None:
    _patch(monkeypatch, configured=None, local_host=None)
    assert _node_facing_squid_url() is None


def test_platform_config_carries_ssrf_and_drops_plugin_daemon(monkeypatch) -> None:
    _patch(monkeypatch, configured="http://lb:3128", local_host="10.0.0.5")
    cfg = build_platform_config()
    assert cfg["ssrf_proxy_http_url"] == "http://lb:3128"
    assert cfg["ssrf_proxy_https_url"] == "http://lb:3128"
    assert cfg["ssrf_proxy_all_url"] is None
    assert "plugin_daemon_url" not in cfg
    assert "plugin_daemon_key" not in cfg
    assert "plugin_daemon_timeout" not in cfg
    assert "workspace_git_ssh_known_hosts" not in cfg


def test_platform_config_carries_workspace_backup_and_normalized_oss(monkeypatch) -> None:
    from extensions.storage.storage_type import StorageType

    monkeypatch.setattr(
        "services.agent_node_self_config.dify_config.STORAGE_TYPE", StorageType.JDCLOUD_OSS, raising=False
    )
    cfg = build_platform_config()
    for k in (
        "storage_type",
        "oss_bucket_name",
        "oss_access_key",
        "oss_secret_key",
        "oss_region",
        "oss_endpoint",
        "oss_path",
    ):
        assert k in cfg, k
    for k in (
        "workspace_backup_enabled",
        "workspace_backup_interval_seconds",
        "workspace_backup_retain_count",
        "workspace_backup_retention_days",
        "workspace_backup_max_bytes",
    ):
        assert k in cfg, k
    assert cfg["storage_type"] == "jdcloud-oss"


def test_platform_config_carries_workspace_import_limits() -> None:
    from configs import dify_config

    cfg = build_platform_config()
    assert cfg["workspace_import_max_archive_bytes"] == dify_config.AGENT_WORKSPACE_IMPORT_MAX_ARCHIVE_BYTES
    assert cfg["workspace_import_max_extracted_bytes"] == dify_config.AGENT_WORKSPACE_IMPORT_MAX_EXTRACTED_BYTES
    assert cfg["workspace_import_max_files"] == dify_config.AGENT_WORKSPACE_IMPORT_MAX_FILES
    assert cfg["workspace_import_idle_seconds"] == dify_config.AGENT_WORKSPACE_IMPORT_IDLE_SECONDS
    assert cfg["disk_min_free_gb"] == dify_config.AGENT_NODE_DISK_MIN_FREE_GB


def test_normalize_oss_non_jdcloud_emits_none_values(monkeypatch) -> None:
    from extensions.storage.storage_type import StorageType
    from services.agent_node_self_config import _normalize_oss_config

    monkeypatch.setattr("services.agent_node_self_config.dify_config.STORAGE_TYPE", StorageType.LOCAL, raising=False)
    cfg = _normalize_oss_config()
    assert cfg["storage_type"] == "local"
    for k in ("oss_bucket_name", "oss_access_key", "oss_secret_key", "oss_region", "oss_endpoint", "oss_path"):
        assert cfg[k] is None, k
