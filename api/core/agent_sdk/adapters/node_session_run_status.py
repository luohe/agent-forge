"""Node-backed :class:`RunStatusPort` adapter (best-effort, read-only).

Projects ``run_status`` from the Node's live actors. Every failure path returns
``{}`` so the management facade overlays its default ``IDLE`` rather than
propagating a transient runtime fault into the session list/detail read path.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from core.agent_sdk.application.session_management.contracts import RunStatus, SessionScope
from core.agent_sdk.application.session_management.ports import RunStatusPort
from core.agent_sdk.application.session_runtime.contracts import RuntimeInstanceKey


class NodeSessionRunStatusPort:
    """Adapter: ``SessionScope`` → live Node → ``{session_id: RunStatus}``."""

    def __init__(
        self,
        *,
        gateway_factory: Callable[[str], Any],
        resolve_node: Callable[[SessionScope], str | None],
    ) -> None:
        self._gateway_factory = gateway_factory
        self._resolve_node = resolve_node

    def run_statuses(self, scope: SessionScope, session_ids: list[str]) -> dict[str, RunStatus]:
        node_id = self._resolve_node(scope)
        if not node_id:
            return {}
        try:
            key = RuntimeInstanceKey(app_id=scope.app_id, role=scope.runtime_role)
            return self._gateway_factory(node_id).run_statuses(key, session_ids)
        except Exception:
            return {}
