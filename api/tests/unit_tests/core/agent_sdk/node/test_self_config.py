"""Tests for core.agent_sdk.node.self_config — the NodeSelfConfig holder.

Covers the C1<->C2 seam contract: effective identity derivation
(bound -> logical id, unbound -> physical id) and ``apply_pull`` atomic
snapshot replacement reporting whether the effective identity switched.
"""

from __future__ import annotations

from core.agent_sdk.node.self_config import NodeSelfConfig

PHYSICAL = "phys-node-01"
URL = "http://10.0.0.1:8100"


def _holder() -> NodeSelfConfig:
    return NodeSelfConfig(physical_node_id=PHYSICAL, internal_url=URL)


def test_bootstrap_state_is_unbound_and_reports_physical_identity() -> None:
    holder = _holder()

    assert holder.physical_node_id == PHYSICAL
    assert holder.internal_url == URL
    assert holder.bound is False
    assert holder.logical_node_id is None
    assert holder.service_state is None
    assert holder.platform_config is None
    assert holder.effective_node_id == PHYSICAL


def test_effective_node_id_is_logical_when_bound() -> None:
    holder = _holder()
    holder.apply_pull(
        bound=True,
        logical_node_id="prod-a",
        service_state="serving",
        platform_config={"workspace_file_max_bytes": 1024},
    )

    assert holder.bound is True
    assert holder.effective_node_id == "prod-a"
    assert holder.service_state == "serving"
    assert holder.platform_config == {"workspace_file_max_bytes": 1024}


def test_unbound_pull_keeps_physical_identity_and_clears_binding_fields() -> None:
    holder = _holder()
    holder.apply_pull(bound=True, logical_node_id="prod-a", service_state="serving", platform_config={"k": 1})
    holder.apply_pull(bound=False, logical_node_id=None, service_state=None, platform_config=None)

    assert holder.bound is False
    assert holder.effective_node_id == PHYSICAL
    assert holder.service_state is None
    assert holder.platform_config is None


def test_apply_pull_returns_true_only_when_effective_identity_changes() -> None:
    holder = _holder()

    # 未绑定 -> 绑定：身份切换。
    assert (
        holder.apply_pull(bound=True, logical_node_id="prod-a", service_state="serving", platform_config=None)
        is True
    )
    # 同一份配置再拉一次：身份不变。
    assert (
        holder.apply_pull(bound=True, logical_node_id="prod-a", service_state="serving", platform_config=None)
        is False
    )
    # 平台配置变更但身份不变：仍返回 False，且快照已更新。
    assert (
        holder.apply_pull(
            bound=True,
            logical_node_id="prod-a",
            service_state="serving",
            platform_config={"max": 1},
        )
        is False
    )
    assert holder.platform_config == {"max": 1}
    # 换绑到另一个逻辑节点：身份切换。
    assert (
        holder.apply_pull(bound=True, logical_node_id="prod-b", service_state="serving", platform_config=None)
        is True
    )
    assert holder.effective_node_id == "prod-b"
    # 解绑：身份回退物理 id。
    assert holder.apply_pull(bound=False, logical_node_id=None, service_state=None, platform_config=None) is True
    assert holder.effective_node_id == PHYSICAL
    # 静止 pull 重复（保持解绑）：身份不变。
    assert holder.apply_pull(bound=False, logical_node_id=None, service_state=None, platform_config=None) is False


def test_service_state_flip_does_not_change_effective_identity() -> None:
    holder = _holder()
    holder.apply_pull(bound=True, logical_node_id="prod-a", service_state="serving", platform_config=None)

    # serving -> offline 只动服务开关，effective id 不变。
    assert (
        holder.apply_pull(bound=True, logical_node_id="prod-a", service_state="offline", platform_config=None)
        is False
    )
    assert holder.effective_node_id == "prod-a"
    assert holder.service_state == "offline"


def test_bound_without_logical_id_falls_back_to_physical_identity() -> None:
    """防御：响应畸形（bound=true 但缺 logical_node_id）时不应凭空切走身份。"""
    holder = _holder()

    holder.apply_pull(bound=True, logical_node_id=None, service_state="serving", platform_config=None)

    assert holder.effective_node_id == PHYSICAL


def test_requires_physical_node_id() -> None:
    import pytest

    with pytest.raises(ValueError):
        NodeSelfConfig(physical_node_id="", internal_url=URL)
