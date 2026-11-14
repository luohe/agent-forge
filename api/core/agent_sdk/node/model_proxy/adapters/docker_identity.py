"""Docker adapter that binds a socket peer to immutable runtime labels."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from core.agent_sdk.application.session_runtime.contracts import RuntimeRole
from core.agent_sdk.node.model_proxy.contracts import RuntimePhysicalIdentity
from core.agent_sdk.node.model_proxy.errors import IdentityResolutionError

_APP = "agentforge-app"
_ROLE = "agentforge-runtime-role"
_INSTANCE = "agentforge-instance-id"
_GENERATION = "agentforge-runtime-generation"
# Docker Desktop macOS uses host.docker.internal, so the Node sees loopback instead of
# the container's bridge IP. Fall back to the unique running member of the proxy network.
_LOOPBACK_PEERS = frozenset({"127.0.0.1", "::1"})


@dataclass(frozen=True, slots=True)
class _Binding:
    network: str
    container_id: str
    endpoint_id: str
    source_ip: str
    identity: RuntimePhysicalIdentity


class DockerContainerIdentityResolver:
    """Resolve only the real TCP peer on one dedicated Docker network.

    ``node_id`` may be a callable returning the node's *effective* identity
    (agent-node-logical-binding infra TRD §4): it is invoked on every resolve,
    so a bind switch stamps new resolutions with the logical id and the IP cache
    entry built under the old identity fails its revalidation and is evicted.
    """

    def __init__(self, *, client: Any, network: str, node_id: str | Callable[[], str | None]) -> None:
        if not network:
            raise ValueError("dedicated Docker network is required")
        if not callable(node_id) and not node_id:
            raise ValueError("node_id is required")
        self._client = client
        self._network = network
        self._node_id = node_id
        self._by_ip: dict[str, _Binding] = {}

    def _current_node_id(self) -> str:
        node_id = self._node_id
        current = node_id() if callable(node_id) else node_id
        if not current:
            # Fail closed: an identity without an established node id must never
            # authorize a model call (binding switch transient).
            raise IdentityResolutionError("node identity is not established")
        return current

    async def resolve(self, source_ip: str) -> RuntimePhysicalIdentity:
        cached = self._by_ip.get(source_ip)
        if cached is not None:
            current = await asyncio.to_thread(self._resolve_container_binding, cached.container_id, source_ip)
            if current == cached:
                return cached.identity
            self._by_ip.pop(source_ip, None)
        binding = await asyncio.to_thread(self._resolve_blocking, source_ip)
        self._by_ip[source_ip] = binding
        return binding.identity

    def forget(self, identity: RuntimePhysicalIdentity) -> None:
        for source_ip, binding in tuple(self._by_ip.items()):
            if binding.identity == identity:
                self._by_ip.pop(source_ip, None)

    def _resolve_blocking(self, source_ip: str) -> _Binding:
        loopback = source_ip in _LOOPBACK_PEERS
        matches: list[_Binding] = []
        for container in self._client.containers.list(all=False, filters={"network": self._network}):
            container.reload()
            attrs = getattr(container, "attrs", {}) or {}
            if (attrs.get("State") or {}).get("Status") != "running":
                continue
            endpoint = ((attrs.get("NetworkSettings") or {}).get("Networks") or {}).get(self._network) or {}
            if not loopback and endpoint.get("IPAddress") != source_ip:
                continue
            if loopback and not endpoint.get("IPAddress"):
                continue
            labels = getattr(container, "labels", {}) or {}
            try:
                identity = RuntimePhysicalIdentity(
                    node_id=self._current_node_id(),
                    app_id=_required(labels, _APP),
                    runtime_role=RuntimeRole(_required(labels, _ROLE)),
                    instance_id=_required(labels, _INSTANCE),
                    generation=int(_required(labels, _GENERATION)),
                )
                endpoint_id = _required(endpoint, "EndpointID")
            except (KeyError, TypeError, ValueError) as error:
                raise IdentityResolutionError("container has incomplete runtime identity") from error
            matches.append(_Binding(self._network, container.id, endpoint_id, source_ip, identity))
        if len(matches) != 1:
            raise IdentityResolutionError("socket peer does not identify exactly one running container")
        return matches[0]

    def _resolve_container_binding(self, container_id: str, source_ip: str) -> _Binding | None:
        try:
            container = self._client.containers.get(container_id)
            container.reload()
        except Exception:
            return None
        attrs = getattr(container, "attrs", {}) or {}
        endpoint = ((attrs.get("NetworkSettings") or {}).get("Networks") or {}).get(self._network) or {}
        loopback = source_ip in _LOOPBACK_PEERS
        if (attrs.get("State") or {}).get("Status") != "running":
            return None
        if loopback:
            if not endpoint.get("IPAddress"):
                return None
        elif endpoint.get("IPAddress") != source_ip:
            return None
        labels = getattr(container, "labels", {}) or {}
        try:
            identity = RuntimePhysicalIdentity(
                node_id=self._current_node_id(),
                app_id=_required(labels, _APP),
                runtime_role=RuntimeRole(_required(labels, _ROLE)),
                instance_id=_required(labels, _INSTANCE),
                generation=int(_required(labels, _GENERATION)),
            )
            endpoint_id = _required(endpoint, "EndpointID")
        except (KeyError, TypeError, ValueError):
            return None
        return _Binding(self._network, container.id, endpoint_id, source_ip, identity)


def _required(values: dict[str, Any], key: str) -> str:
    value = values.get(key)
    if not isinstance(value, str) or not value:
        raise KeyError(key)
    return value
