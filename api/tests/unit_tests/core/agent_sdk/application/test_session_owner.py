from datetime import datetime
from unittest.mock import AsyncMock

import pytest

from core.agent_sdk.application.contracts import SessionLease
from core.agent_sdk.application.session_owner import SessionOwner

pytestmark = pytest.mark.anyio


async def test_session_owner_claims_and_releases_same_generation():
    repository = AsyncMock()
    repository.claim_session.return_value = SessionLease("session-1", "worker-1", 4, "0-0")
    repository.release_owner.return_value = True
    owner = SessionOwner(repository, "worker-1")

    lease = await owner.claim("session-1")
    released = await owner.release(lease)

    assert released is True
    repository.claim_session.assert_awaited_once_with("session-1", "worker-1")
    repository.release_owner.assert_awaited_once_with("session-1", 4)


async def test_session_owner_renews_same_generation():
    now = datetime(2026, 8, 17, 12, 0, 0)
    repository = AsyncMock()
    repository.renew_owner.return_value = True
    owner = SessionOwner(repository, "worker-1")
    lease = SessionLease("session-1", "worker-1", 4, "0-0")

    renewed = await owner.renew(lease, now)

    assert renewed is True
    repository.renew_owner.assert_awaited_once_with("session-1", 4, now)
