"""Node self-config build + push (A 方案下发, 取代周期 config-pull).

Console 是 self-config 的唯一权威。每次 service_state / 绑定变更后, 把完整快照
同步推给节点, 节点 ack 即清 ``nodes.config_dirty``; 节点重启时由 register 响应带
全量兜底。脏标记重试驱动只扫 ``config_dirty=1`` 的行, 平时零流量。
"""

from __future__ import annotations

import logging
import socket
from typing import Any

from configs import dify_config
from models.agent_app_instance import Node

logger = logging.getLogger(__name__)


def _normalize_oss_config() -> dict[str, Any]:
    """Map the console's storage-specific config to the S3-compatible contract the node consumes.

    当前仅映射 JD Cloud OSS(唯一在用后端); 其他后端字段结构不同, 接入时按 backend
    加分支。``storage_type`` 总是下发(信息性 + 节点兜底判可用); 后端缺凭据时对应
    ``oss_*`` 为 None。
    """
    from extensions.storage.storage_type import StorageType

    if dify_config.STORAGE_TYPE == StorageType.JDCLOUD_OSS:
        return {
            "storage_type": "jdcloud-oss",
            "oss_bucket_name": dify_config.JDCLOUD_OSS_BUCKET_NAME,
            "oss_access_key": dify_config.JDCLOUD_OSS_ACCESS_KEY,
            "oss_secret_key": dify_config.JDCLOUD_OSS_SECRET_KEY,
            "oss_region": dify_config.JDCLOUD_OSS_REGION,
            "oss_endpoint": dify_config.JDCLOUD_OSS_ENDPOINT,
            "oss_path": dify_config.JDCLOUD_OSS_PATH,
        }
    # 非 S3 兼容后端: 键在全但值为 None —— 保证 platform_config 形状稳定(事件/测试/节点侧判断一致),
    # 节点 _resolve_oss_config 判关键字段缺失即不可用, 语义不变。
    return {
        "storage_type": str(dify_config.STORAGE_TYPE),
        "oss_bucket_name": None,
        "oss_access_key": None,
        "oss_secret_key": None,
        "oss_region": None,
        "oss_endpoint": None,
        "oss_path": None,
    }


def _resolve_local_host() -> str | None:
    """The console's own non-loopback host IP (best-effort, 与 runbook ``hostname -i`` 同口径)."""
    hostname = socket.gethostname()
    if not hostname:
        return None
    try:
        ip = socket.gethostbyname(hostname)
    except OSError:
        return None
    if not ip or ip.startswith("127.") or ip == "::1":
        return None
    return ip


def _node_facing_squid_url() -> str | None:
    """Node-facing squid SSRF egress: 显式配置优先, 否则本机 IP + :3128 兜底。

    squid 内嵌控制面(SSRF_HTTP_PORT 暴露 3128)。node 是独立机器, 控制面自己的
    loopback(SSRF_PROXY_*)对 node 无效; 这里给出 node 可达的地址。
    """
    configured = dify_config.AGENT_NODE_SSRF_PROXY_URL
    if configured:
        return str(configured)
    host = _resolve_local_host()
    if host:
        return f"http://{host}:3128"
    return None


def build_platform_config() -> dict[str, Any]:
    """Platform-level config for bound nodes, read from console-side dify_config.

    plugin_daemon 三元组已移除: node 的插件工具调用走 console 中继, 不直连
    plugin_daemon。SSRF 出站地址独立下发(不耦合 CONTROL_PLANE_URL, 便于控制面
    服务后续拆分)。
    """
    squid_url = _node_facing_squid_url()
    return {
        "model_proxy_logical_model": dify_config.AGENT_NODE_MODEL_PROXY_LOGICAL_MODEL,
        "model_proxy_body_limit_bytes": dify_config.AGENT_NODE_MODEL_PROXY_BODY_LIMIT_BYTES,
        "model_proxy_response_limit_bytes": dify_config.AGENT_NODE_MODEL_PROXY_RESPONSE_LIMIT_BYTES,
        "model_proxy_event_limit_bytes": dify_config.AGENT_NODE_MODEL_PROXY_EVENT_LIMIT_BYTES,
        "model_proxy_first_response_timeout_seconds": dify_config.AGENT_NODE_MODEL_PROXY_FIRST_RESPONSE_TIMEOUT_SECONDS,
        "model_proxy_stream_timeout_seconds": dify_config.AGENT_NODE_MODEL_PROXY_STREAM_TIMEOUT_SECONDS,
        "ssrf_proxy_all_url": None,
        "ssrf_proxy_http_url": squid_url,
        "ssrf_proxy_https_url": squid_url,
        "workspace_file_max_bytes": dify_config.AGENT_WORKSPACE_FILE_MAX_BYTES,
        "workspace_import_max_archive_bytes": dify_config.AGENT_WORKSPACE_IMPORT_MAX_ARCHIVE_BYTES,
        "workspace_import_max_extracted_bytes": dify_config.AGENT_WORKSPACE_IMPORT_MAX_EXTRACTED_BYTES,
        "workspace_import_max_files": dify_config.AGENT_WORKSPACE_IMPORT_MAX_FILES,
        "workspace_import_idle_seconds": dify_config.AGENT_WORKSPACE_IMPORT_IDLE_SECONDS,
        "disk_min_free_gb": dify_config.AGENT_NODE_DISK_MIN_FREE_GB,
        "app_default_layer_size": dify_config.AGENT_APP_DEFAULT_LAYER_SIZE,
        "workspace_backup_enabled": dify_config.AGENT_NODE_WORKSPACE_BACKUP_ENABLED,
        "workspace_backup_interval_seconds": dify_config.AGENT_NODE_WORKSPACE_BACKUP_INTERVAL_SECONDS,
        "workspace_backup_retain_count": dify_config.AGENT_NODE_WORKSPACE_BACKUP_RETAIN_COUNT,
        "workspace_backup_retention_days": dify_config.AGENT_NODE_WORKSPACE_BACKUP_RETENTION_DAYS,
        "workspace_backup_max_bytes": dify_config.AGENT_NODE_WORKSPACE_BACKUP_MAX_BYTES,
        **_normalize_oss_config(),
    }


def build_self_config(node: Node | None) -> dict[str, Any]:
    """Full self-config snapshot for a logical node (``bound=False`` when unbound)."""
    if node is None:
        return {"bound": False, "logical_node_id": None, "service_state": None, "platform_config": None}
    return {
        "bound": True,
        "logical_node_id": node.node_id,
        "service_state": node.service_state.value,
        "platform_config": build_platform_config(),
    }


def push_self_config_payload(internal_url: str, payload: dict[str, Any]) -> bool:
    """POST a self-config payload to a node; returns True on ack. Never raises."""
    from core.agent_sdk.adapters.node_agent_client import NodeAgentClient
    from core.agent_sdk.adapters.node_http_transport import NodeHttpTransport

    if not internal_url:
        return False
    try:
        NodeAgentClient(transport=NodeHttpTransport(), node_url=internal_url).set_self_config(payload)
        return True
    except Exception:
        logger.warning("push self-config to %s failed", internal_url, exc_info=True)
        return False


def push_self_config(node: Node) -> bool:
    """Push a node's current self-config snapshot; returns True on ack."""
    return push_self_config_payload(node.internal_url or "", build_self_config(node))
