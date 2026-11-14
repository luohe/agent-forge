"""Node-backed :class:`NodeDeletePort` adapter.

Resolves which Node hosts the session's app+runtime-role from the management
``SessionScope``, then delegates to a per-node :class:`NodeSessionGateway`. The
gateway already maps the Node's ``deleted``/``busy``/``failed`` verdicts; a Node
that cannot be resolved (or is unreachable) raises
:class:`RuntimeUnavailable` so the controller maps it to a retryable 503 — the
Catalog row is never dropped on that path.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Literal

from core.agent_sdk.application.session_management.contracts import DeleteManyResult, SessionScope
from core.agent_sdk.application.session_management.errors import RuntimeUnavailable
from core.agent_sdk.application.session_management.ports import NodeDeletePort
from core.agent_sdk.application.session_runtime.contracts import RuntimeInstanceKey


class NodeSessionDeletePort:
    """Adapter: ``SessionScope`` → live Node → transcript deletion verdicts."""

    def __init__(
        self,
        *,
        gateway_factory: Callable[[str], Any],
        resolve_node: Callable[[SessionScope], str | None],
    ) -> None:
        self._gateway_factory = gateway_factory
        self._resolve_node = resolve_node

    def _gateway(self, scope: SessionScope):
        node_id = self._resolve_node(scope)
        if not node_id:
            raise RuntimeUnavailable("runtime node is unavailable")
        return self._gateway_factory(node_id)

    @staticmethod
    def _key(scope: SessionScope) -> RuntimeInstanceKey:
        return RuntimeInstanceKey(app_id=scope.app_id, role=scope.runtime_role)

    def delete(self, scope: SessionScope, session_id: str) -> Literal["deleted", "busy", "failed"]:
        return self._gateway(scope).delete(self._key(scope), session_id)

    def delete_many(self, scope: SessionScope, session_ids: list[str]) -> DeleteManyResult:
        result = self._gateway(scope).delete_many(self._key(scope), session_ids)
        return DeleteManyResult(deleted=result["deleted"], busy=result["busy"])
