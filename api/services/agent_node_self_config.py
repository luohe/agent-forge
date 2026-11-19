"""Node self-config build + push (A 方案下发, 取代周期 config-pull).

Console 是 self-config 的唯一权威。每次 service_state / 绑定变更后, 把完整快照
同步推给节点, 节点 ack 即清 ``nodes.config_dirty``; 节点重启时由 register 响应带
全量兜底。脏标记重试驱动只扫 ``config_dirty=1`` 的行, 平时零流量。
"""

from __future__ import annotations

import logging
from typing import Any

from configs import dify_config
from models.agent_app_instance import Node

logger = logging.getLogger(__name__)


def _url_or_none(value: Any) -> str | None:
    return str(value) if value else None


def build_platform_config() -> dict[str, Any]:
    """Platform-level config for bound nodes, read from console-side dify_config."""
    return {
        "model_proxy_logical_model": dify_config.AGENT_NODE_MODEL_PROXY_LOGICAL_MODEL,
        "model_proxy_body_limit_bytes": dify_config.AGENT_NODE_MODEL_PROXY_BODY_LIMIT_BYTES,
        "model_proxy_response_limit_bytes": dify_config.AGENT_NODE_MODEL_PROXY_RESPONSE_LIMIT_BYTES,
        "model_proxy_event_limit_bytes": dify_config.AGENT_NODE_MODEL_PROXY_EVENT_LIMIT_BYTES,
        "model_proxy_first_response_timeout_seconds": dify_config.AGENT_NODE_MODEL_PROXY_FIRST_RESPONSE_TIMEOUT_SECONDS,
        "model_proxy_stream_timeout_seconds": dify_config.AGENT_NODE_MODEL_PROXY_STREAM_TIMEOUT_SECONDS,
        "ssrf_proxy_all_url": dify_config.SSRF_PROXY_ALL_URL,
        "ssrf_proxy_http_url": dify_config.SSRF_PROXY_HTTP_URL,
        "ssrf_proxy_https_url": dify_config.SSRF_PROXY_HTTPS_URL,
        "plugin_daemon_url": _url_or_none(dify_config.PLUGIN_DAEMON_URL),
        "plugin_daemon_key": dify_config.PLUGIN_DAEMON_KEY,
        "plugin_daemon_timeout": dify_config.PLUGIN_DAEMON_TIMEOUT,
        "workspace_file_max_bytes": dify_config.AGENT_WORKSPACE_FILE_MAX_BYTES,
        "app_default_layer_size": dify_config.AGENT_APP_DEFAULT_LAYER_SIZE,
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
