from datetime import datetime
from types import TracebackType
from typing import Protocol, Self

from core.agent_sdk.application.contracts import SessionLease, TrustedSessionContext


class SessionAppendLock(Protocol):
    """One acquired cross-worker lock; failure to acquire must raise and fail closed."""

    async def __aenter__(self) -> Self: ...

    async def renew(self, *, ttl_seconds: float) -> bool:
        """Extend this owner's lease; return false if ownership is lost."""
        ...

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None: ...


class SessionAppendLockProvider(Protocol):
    """Create locks from a one-way object-key hash with bounded acquisition.

    ``lock_key_hash`` must never contain the storage object key. ``ttl_seconds``
    bounds orphaned ownership and ``blocking_timeout_seconds`` bounds waiting.
    Task 9 must wire this port to an owner-token-safe production Redis lock,
    preserve fail-closed acquisition and renewal, heartbeat leases before TTL,
    and guarantee context-manager release only after in-flight writes finish.
    """

    def lock(
        self,
        lock_key_hash: str,
        *,
        ttl_seconds: float,
        blocking_timeout_seconds: float,
    ) -> SessionAppendLock: ...


class AgentSessionRepository(Protocol):
    async def claim_session(self, session_id: str, worker_id: str) -> SessionLease | None: ...

    async def renew_owner(self, session_id: str, generation: int, now: datetime) -> bool: ...

    async def release_owner(self, session_id: str, generation: int) -> bool: ...

    async def advance_input_cursor(self, session_id: str, generation: int, cursor: str, sequence: int) -> bool: ...

    async def reserve_output_sequence(self, session_id: str, generation: int) -> int | None: ...

    async def load_session_context(self, session_id: str, generation: int) -> TrustedSessionContext: ...
