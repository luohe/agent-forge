"""The ``AppRuntime`` port — the replaceable runtime-backend boundary.

An App binds to one node and runs on one runtime instance (a Docker container in
the first phase, per architecture §5). This Protocol is the seam that keeps that
backend swappable: control-plane and node code depend only on the structural
methods here, never on a concrete client. The Docker implementation lands in
``core.agent_sdk.adapters.docker_app_runtime`` (Task 7) and is the only place
allowed to ``import docker``.

Hard boundary (Global Constraint G): this module MUST NOT import
``claude_agent_sdk`` or ``docker``. ``AppRuntime`` is a ``typing.Protocol``
(structural typing), not an ABC — implementations satisfy it by shape, not by
inheritance.

Methods are ``async`` because the Node Agent and Agent Runner run on asyncio and
drive container lifecycle with awaitable I/O; the brief's signature shorthand
omits ``async`` but the port is awaitable so an async Docker adapter conforms.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from core.agent_sdk.application.contracts import RuntimeRef, RuntimeStatus
from core.agent_sdk.application.session_runtime.contracts import RuntimeInstanceKey


@runtime_checkable
class AppRuntime(Protocol):
    """Lifecycle control for one App's runtime instance, backend-agnostic.

    A single node runs a single runtime instance per App. ``ensure_instance`` is
    idempotent (cold-start rebuild); the remaining verbs act on an existing
    instance addressed by ``runtime_id``.
    """

    async def ensure_instance(
        self,
        key: RuntimeInstanceKey,
        instance_id: str,
        node_id: str,
        data_path: str,
        generation: int,
        runtime_env: dict[str, str] | None = None,
    ) -> RuntimeRef:
        """Ensure a runtime instance exists for ``app_id`` and return its reference.

        Idempotent: a running instance is reused; a missing one is (re)created
        with the App's persistent ``data_path`` mounted. ``node_id`` names the
        bound node the instance must run on.
        """
        ...

    async def start(self, runtime_id: str) -> None:
        """Start a previously created but stopped instance."""
        ...

    async def stop(self, runtime_id: str) -> None:
        """Stop the instance, retaining its persistent data for a later rebuild."""
        ...

    async def inspect(self, runtime_id: str) -> RuntimeStatus:
        """Return current liveness and backend-neutral metadata for the instance."""
        ...

    async def destroy(self, runtime_id: str) -> None:
        """Remove the instance. Persistent local directories are handled by the caller."""
        ...
