"""agent_node.py self-config wiring (agent-node-logical-binding infra TRD §2/§4/§5/§6).

One ``NodeSelfConfig`` holder is created at the composition root and shared by
both aiohttp apps; every ② platform-level read point (model-proxy limits, SSRF,
workspace / layer sizes, logical model) resolves through it at request/use time,
and the model proxy fails closed until the node is bound and serving.
"""

from __future__ import annotations

import asyncio

import pytest
from aiohttp.test_utils import TestClient, TestServer

from core.agent_sdk.node.self_config import NodeSelfConfig
from entrypoints import agent_node


class _FakeDockerContainers:
    def get(self, _name):
        raise KeyError("no such container")


class _FakeDockerClient:
    containers = _FakeDockerContainers()


def _holder(**_kwargs) -> NodeSelfConfig:
    return NodeSelfConfig(physical_node_id="phys-1", internal_url="http://phys:8100")


# --- model proxy composition -------------------------------------------------


def _model_proxy_client(app):
    return TestClient(TestServer(app))


def test_build_model_proxy_app_fails_closed_until_bound(monkeypatch) -> None:
    monkeypatch.setattr("configs.dify_config.AGENT_NODE_CONTROL_PLANE_URL", "http://console:5001", raising=False)
    monkeypatch.setattr("configs.dify_config.AGENT_NODE_CONTROL_TOKEN", "ctrl", raising=False)

    async def run() -> None:
        holder = _holder()
        app = agent_node.build_model_proxy_app(docker_client=_FakeDockerClient(), self_config=holder)
        async with _model_proxy_client(app) as client:
            response = await client.post("/v1/messages", json={"messages": [], "max_tokens": 1})
            assert response.status == 409
            assert (await response.json())["error"]["type"] == "model_runtime_unavailable"

    asyncio.run(run())


def test_build_model_proxy_app_serves_and_reads_platform_limits_after_binding(monkeypatch) -> None:
    monkeypatch.setattr("configs.dify_config.AGENT_NODE_CONTROL_PLANE_URL", "http://console:5001", raising=False)
    monkeypatch.setattr("configs.dify_config.AGENT_NODE_CONTROL_TOKEN", "ctrl", raising=False)

    async def run() -> None:
        holder = _holder()
        holder.apply_pull(
            bound=True,
            logical_node_id="logical-a",
            service_state="serving",
            platform_config={"model_proxy_body_limit_bytes": 16},
        )
        app = agent_node.build_model_proxy_app(docker_client=_FakeDockerClient(), self_config=holder)
        async with _model_proxy_client(app) as client:
            too_large = await client.post("/v1/messages", json={"messages": [], "max_tokens": 1})
            assert too_large.status == 413  # holder 限额生效（env 默认 10MB 被覆盖）

            holder.apply_pull(
                bound=True,
                logical_node_id="logical-a",
                service_state="offline",
                platform_config={"model_proxy_body_limit_bytes": 4096},
            )
            offline = await client.post("/v1/messages", json={"messages": [], "max_tokens": 1})
            assert offline.status == 409  # 下线 fail-closed 立即生效

    asyncio.run(run())


# --- node app composition ----------------------------------------------------


def _recorded_build(monkeypatch):
    recorded: dict[str, object] = {}

    class _Runtime:
        def __init__(self, **kwargs):
            recorded["runtime"] = kwargs

    def _create_node_app(**kwargs):
        recorded["node_app"] = kwargs
        from aiohttp import web

        return web.Application()

    monkeypatch.setattr(agent_node, "DockerAppRuntime", _Runtime)
    monkeypatch.setattr(agent_node, "create_node_app", _create_node_app)
    monkeypatch.setattr(agent_node, "_attach_heartbeat", lambda *a, **_k: None)
    return recorded


def test_build_node_app_injects_effective_identity_and_platform_config_providers(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr("configs.dify_config.AGENT_NODE_CONTROL_PLANE_URL", "http://console:5001", raising=False)
    monkeypatch.setattr("configs.dify_config.AGENT_APP_DEFAULT_LAYER_SIZE", "2G", raising=False)
    monkeypatch.setattr("configs.dify_config.AGENT_WORKSPACE_FILE_MAX_BYTES", 1024, raising=False)
    recorded = _recorded_build(monkeypatch)

    holder = _holder()
    agent_node.build_node_app(
        runner_token="tok",
        control_token="control-secret",
        docker_client=_FakeDockerClient(),
        model_proxy_gateway="http://gw:8110",
        self_config=holder,
    )

    runtime_kwargs = recorded["runtime"]
    node_id_provider = runtime_kwargs["node_id"]
    assert node_id_provider() == "phys-1"  # unbound: 物理身份

    holder.apply_pull(
        bound=True,
        logical_node_id="logical-a",
        service_state="serving",
        platform_config={"workspace_file_max_bytes": 16 * 1024 * 1024},
    )
    assert node_id_provider() == "logical-a"  # 绑定后容器侧身份 = 逻辑 id
    assert runtime_kwargs["platform_config_provider"]() == holder.platform_config


def test_build_node_app_reads_workspace_limit_from_platform_config(monkeypatch) -> None:
    monkeypatch.setattr("configs.dify_config.AGENT_NODE_CONTROL_PLANE_URL", "http://console:5001", raising=False)
    monkeypatch.setattr("configs.dify_config.AGENT_WORKSPACE_FILE_MAX_BYTES", 1024, raising=False)
    recorded = _recorded_build(monkeypatch)

    holder = _holder()
    holder.apply_pull(
        bound=True,
        logical_node_id="logical-a",
        service_state="serving",
        platform_config={"workspace_file_max_bytes": 7 * 1024 * 1024},
    )
    agent_node.build_node_app(
        runner_token="tok",
        control_token="control-secret",
        docker_client=_FakeDockerClient(),
        model_proxy_gateway="http://gw:8110",
        self_config=holder,
    )
    workspace_limit = recorded["node_app"]["workspace_file_max_bytes"]
    assert workspace_limit() == 7 * 1024 * 1024

    # AC-3：不重建 app，config-pull 的新值经 provider 立即生效。
    holder.apply_pull(
        bound=True,
        logical_node_id="logical-a",
        service_state="serving",
        platform_config={"workspace_file_max_bytes": 4 * 1024 * 1024},
    )
    assert workspace_limit() == 4 * 1024 * 1024

    # platform_config 缺失该键时回落 env。
    holder.apply_pull(
        bound=True,
        logical_node_id="logical-a",
        service_state="serving",
        platform_config={},
    )
    assert workspace_limit() == 1024


def test_build_node_app_falls_back_to_env_workspace_limit_when_unbound(monkeypatch) -> None:
    monkeypatch.setattr("configs.dify_config.AGENT_NODE_CONTROL_PLANE_URL", "http://console:5001", raising=False)
    monkeypatch.setattr("configs.dify_config.AGENT_WORKSPACE_FILE_MAX_BYTES", 2048, raising=False)
    recorded = _recorded_build(monkeypatch)

    agent_node.build_node_app(
        runner_token="tok",
        control_token="control-secret",
        docker_client=_FakeDockerClient(),
        model_proxy_gateway="http://gw:8110",
        self_config=_holder(),
    )
    assert recorded["node_app"]["workspace_file_max_bytes"]() == 2048


def test_build_model_proxy_app_injects_timeout_provider_reading_platform_config(monkeypatch) -> None:
    monkeypatch.setattr("configs.dify_config.AGENT_NODE_CONTROL_PLANE_URL", "http://console:5001", raising=False)
    monkeypatch.setattr("configs.dify_config.AGENT_NODE_CONTROL_TOKEN", "ctrl", raising=False)
    monkeypatch.setattr(
        "configs.dify_config.AGENT_NODE_MODEL_PROXY_FIRST_RESPONSE_TIMEOUT_SECONDS", 30.0, raising=False
    )
    from core.agent_sdk.node.model_proxy.adapters import litellm_messages

    original_adapter = litellm_messages.LiteLLMMessagesAdapter
    captured: dict[str, object] = {}

    def _adapter(**kwargs):
        captured.update(kwargs)
        return original_adapter(**kwargs)

    monkeypatch.setattr(litellm_messages, "LiteLLMMessagesAdapter", _adapter)

    holder = _holder()
    agent_node.build_model_proxy_app(docker_client=_FakeDockerClient(), self_config=holder)

    timeout = captured["first_response_timeout_seconds"]
    assert timeout() == 30.0  # unbound：env 兜底

    holder.apply_pull(
        bound=True,
        logical_node_id="logical-a",
        service_state="serving",
        platform_config={"model_proxy_first_response_timeout_seconds": 5.5},
    )
    assert timeout() == 5.5

    # AC-3：不重建 adapter，平台配置更新经 provider 立即生效。
    holder.apply_pull(
        bound=True,
        logical_node_id="logical-a",
        service_state="serving",
        platform_config={"model_proxy_first_response_timeout_seconds": 9.25},
    )
    assert timeout() == 9.25


# --- bootstrap ---------------------------------------------------------------


def test_bootstrap_requires_physical_node_id(monkeypatch) -> None:
    monkeypatch.delenv("AGENT_NODE_PHYSICAL_ID", raising=False)
    monkeypatch.setattr("configs.dify_config.AGENT_NODE_PHYSICAL_ID", None, raising=False)
    with pytest.raises(SystemExit, match="AGENT_NODE_PHYSICAL_ID"):
        agent_node.build_node_app(runner_token="tok", control_token="control-secret")


def test_bootstrap_holder_carrys_physical_id_and_internal_url(monkeypatch) -> None:
    monkeypatch.setenv("AGENT_NODE_PHYSICAL_ID", "phys-boot")
    monkeypatch.setenv("AGENT_NODE_INTERNAL_URL", "http://boot:8100")
    holder = agent_node._create_self_config()
    assert holder.physical_node_id == "phys-boot"
    assert holder.internal_url == "http://boot:8100"
    assert holder.effective_node_id == "phys-boot"
    assert holder.bound is False


def test_attach_heartbeat_plumbs_injected_control_token(monkeypatch, tmp_path) -> None:
    """CR F6: registrar/config-puller must use the same token create_node_app was
    called with — not an independently-read env value — so an injected token can
    never leave the node authenticating with A while registering with B."""
    monkeypatch.setattr("configs.dify_config.AGENT_NODE_CONTROL_PLANE_URL", "http://console:5001", raising=False)
    monkeypatch.setattr("configs.dify_config.AGENT_NODE_CONTROL_TOKEN", "env-token", raising=False)
    captured: dict[str, dict] = {}

    class _Registrar:
        def __init__(self, **kwargs):
            captured["registrar"] = kwargs

    class _Puller:
        def __init__(self, **kwargs):
            captured["puller"] = kwargs

    class _Heartbeat:
        def __init__(self, **kwargs):
            captured["heartbeat"] = kwargs

        async def start(self):
            pass

        async def stop(self):
            pass

    monkeypatch.setattr("core.agent_sdk.adapters.http_node_registrar.HttpNodeRegistrar", _Registrar)
    monkeypatch.setattr("core.agent_sdk.adapters.http_node_config_pull.NodeConfigPuller", _Puller)
    monkeypatch.setattr("core.agent_sdk.node.heartbeat.Heartbeat", _Heartbeat)
    from unittest.mock import AsyncMock

    monkeypatch.setattr("redis.asyncio.from_url", lambda *args, **kwargs: AsyncMock(delete=None))

    from aiohttp import web

    app = web.Application()
    agent_node._attach_heartbeat(app, self_config=_holder(), apps_root=str(tmp_path), control_token="injected-token")

    assert captured["registrar"]["control_token"] == "injected-token"
    assert captured["puller"]["control_token"] == "injected-token"
