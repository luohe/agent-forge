"""NodeSelfConfig — the node process's shared holder of its effective identity.

agent-node-logical-binding (infra TRD §2): the node process boots with only a
bootstrap physical identity (``AGENT_NODE_PHYSICAL_ID`` + internal URL); the
control plane owns the business binding. Register / config-pull responses are
folded into this holder, and the heartbeat, container runtime and model proxy
all read their identity and platform config from it — one process, one
instance, shared like the existing ``identity_forget`` seam.

Concurrency model: the mutable binding state lives in one frozen snapshot
object (``_PullSnapshot``) that ``apply_pull`` replaces atomically. The
config-pull loop is the single writer; readers grab the snapshot reference for
a consistent, allocation-cheap read. A ``threading.Lock`` guards the
read-modify-replace so the contract stays safe even if a writer ever lands on
another thread; no cross-process protocol is involved (single node, single
process).
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Any

# ``serving`` = 接收新业务; ``offline`` = 停服务但继续 config-pull（TRD §6）; None = 未绑定。
SERVICE_STATE_SERVING = "serving"
SERVICE_STATE_OFFLINE = "offline"


@dataclass(frozen=True)
class _PullSnapshot:
    """One self-config snapshot as last reported by the control plane."""

    bound: bool = False
    logical_node_id: str | None = None
    service_state: str | None = None
    platform_config: dict[str, Any] | None = None


class NodeSelfConfig:
    """Process-shared snapshot of the node's binding state + platform config.

    ``physical_node_id`` / ``internal_url`` are bootstrap-fixed; everything in
    the pull snapshot is written only via :meth:`apply_pull`.
    """

    def __init__(self, *, physical_node_id: str, internal_url: str) -> None:
        if not physical_node_id:
            raise ValueError("physical_node_id is required for NodeSelfConfig")
        self.physical_node_id = physical_node_id
        self.internal_url = internal_url
        self._snapshot = _PullSnapshot()
        self._lock = threading.Lock()

    # --- read side: consistent snapshot views (no mutation from readers) ---

    @property
    def bound(self) -> bool:
        return self._snapshot.bound

    @property
    def logical_node_id(self) -> str | None:
        return self._snapshot.logical_node_id

    @property
    def service_state(self) -> str | None:
        return self._snapshot.service_state

    @property
    def platform_config(self) -> dict[str, Any] | None:
        return self._snapshot.platform_config

    @property
    def effective_node_id(self) -> str:
        """The identity all node-facing writes (heartbeat keys, container labels,
        model-proxy identity resolution) must use: logical id once bound,
        physical id while unbound. A malformed bound-without-logical-id response
        defensively falls back to the physical id instead of inventing ``None``.
        """
        snapshot = self._snapshot
        if snapshot.bound and snapshot.logical_node_id:
            return snapshot.logical_node_id
        return self.physical_node_id

    # --- write side: single writer (config-pull loop / register fast path) ---

    def apply_pull(
        self,
        bound: bool,
        logical_node_id: str | None,
        service_state: str | None,
        platform_config: dict[str, Any] | None,
    ) -> bool:
        """Atomically replace the binding snapshot with a fresh pull.

        Returns ``True`` iff the effective identity changed, so the heartbeat
        can converge immediately (delete stale keys, write the new identity)
        instead of waiting for the 30s heartbeat TTL.
        """
        with self._lock:
            before = self.effective_node_id
            self._snapshot = _PullSnapshot(
                bound=bound,
                logical_node_id=logical_node_id,
                service_state=service_state,
                platform_config=platform_config,
            )
            return self.effective_node_id != before

    def set_service_state(self, service_state: str) -> None:
        """Synchronously override only ``service_state`` (拦先于停 push, A 方案).

        Keeps the rest of the binding snapshot intact — unlike ``apply_pull`` which
        replaces the whole snapshot from a control-plane pull response.
        """
        with self._lock:
            snapshot = self._snapshot
            self._snapshot = _PullSnapshot(
                bound=snapshot.bound,
                logical_node_id=snapshot.logical_node_id,
                service_state=service_state,
                platform_config=snapshot.platform_config,
            )
