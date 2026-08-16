from datetime import datetime

from core.agent_sdk.application.contracts import SessionLease
from core.agent_sdk.application.ports import AgentSessionRepository


class SessionOwner:
    def __init__(self, repository: AgentSessionRepository, worker_id: str) -> None:
        self._repository = repository
        self._worker_id = worker_id

    async def claim(self, session_id: str) -> SessionLease | None:
        return await self._repository.claim_session(session_id, self._worker_id)

    async def renew(self, lease: SessionLease, now: datetime) -> bool:
        return await self._repository.renew_owner(lease.session_id, lease.owner_generation, now)

    async def release(self, lease: SessionLease) -> bool:
        return await self._repository.release_owner(lease.session_id, lease.owner_generation)
