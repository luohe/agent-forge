import asyncio
import logging
import threading
from copy import deepcopy

import pytest

from core.agent_sdk.adapters.dify_session_store import (
    DifySessionStore,
    SessionStoreCorrupt,
    SessionStoreTimeout,
)
from core.agent_sdk.application.contracts import TrustedSessionContext


class MemoryStorage:
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.guard = threading.Lock()

    def save(self, key: str, data: bytes) -> None:
        with self.guard:
            self.objects[key] = data

    def load(self, key: str, *, stream: bool = False) -> bytes:
        with self.guard:
            if key not in self.objects:
                raise FileNotFoundError(key)
            return self.objects[key]

    def scan(self, prefix: str, files: bool = True, directories: bool = False) -> list[str]:
        with self.guard:
            keys = list(self.objects)
        if not any(key.startswith(prefix) for key in keys):
            raise FileNotFoundError(prefix)
        return [key for key in keys if key.startswith(prefix)]


def trusted_scope(
    tenant_id: str = "tenant-a", *, owner_id: str = "owner-a", agent_id: str = "agent-a"
) -> TrustedSessionContext:
    return TrustedSessionContext(
        session_id="internal-session",
        sdk_session_id="sdk-session",
        tenant_id=tenant_id,
        owner_type="account",
        owner_id=owner_id,
        agent_id=agent_id,
        app_id="app-a",
        storage_prefix="server-owned",
    )


def store(storage, scope=None, **kwargs):
    return DifySessionStore(
        storage,
        scope or trusted_scope(),
        scope_validator=kwargs.pop("scope_validator", lambda _: None),
        **kwargs,
    )


@pytest.fixture
def session_key() -> dict[str, str]:
    return {"project_key": "/original/sdk/project", "session_id": "sdk-session"}


@pytest.mark.anyio
async def test_round_trips_opaque_entries_across_instances(session_key) -> None:
    storage = MemoryStorage()
    writer = store(storage)
    reader = store(storage)
    entries = [{"type": "user", "message": {"content": "opaque-secret"}}]

    await writer.append(session_key, deepcopy(entries))

    assert await reader.load(session_key) == entries
    assert session_key["project_key"] == "/original/sdk/project"
    assert next(iter(storage.objects)).startswith("server-owned/agent-sessions/v2/")


@pytest.mark.anyio
async def test_concurrent_cross_instance_appends_never_overwrite(session_key) -> None:
    storage = MemoryStorage()
    first = store(storage)
    second = store(storage)

    await asyncio.gather(
        first.append(session_key, [{"entry": "first"}]),
        second.append(session_key, [{"entry": "second"}]),
    )

    loaded = await first.load(session_key)
    assert loaded is not None
    assert {entry["entry"] for entry in loaded} == {"first", "second"}
    assert len(storage.objects) == 2


@pytest.mark.anyio
async def test_one_runner_chunk_order_is_stable(session_key) -> None:
    storage = MemoryStorage()
    session_store = store(storage)
    await session_store.append(session_key, [{"sequence": 1}])
    await session_store.append(session_key, [{"sequence": 2}])

    assert await session_store.load(session_key) == [{"sequence": 1}, {"sequence": 2}]


@pytest.mark.anyio
async def test_slow_append_past_former_ttl_and_new_append_both_survive(session_key) -> None:
    started = asyncio.Event()
    release = asyncio.Event()

    class SlowFirstStorage(MemoryStorage):
        def __init__(self) -> None:
            super().__init__()
            self.count = 0

        def save(self, key: str, data: bytes) -> None:
            self.count += 1
            if self.count == 1:
                loop.call_soon_threadsafe(started.set)
                while not release.is_set():
                    pass
            super().save(key, data)

    loop = asyncio.get_running_loop()
    storage = SlowFirstStorage()
    slow = asyncio.create_task(store(storage).append(session_key, [{"entry": "slow"}]))
    await started.wait()
    await store(storage).append(session_key, [{"entry": "new-owner"}])
    release.set()
    await slow

    loaded = await store(storage).load(session_key)
    assert loaded is not None
    assert {entry["entry"] for entry in loaded} == {"slow", "new-owner"}


@pytest.mark.anyio
async def test_cancelled_append_and_new_append_both_survive(session_key) -> None:
    started = asyncio.Event()
    release = asyncio.Event()

    class BlockingStorage(MemoryStorage):
        def save(self, key: str, data: bytes) -> None:
            loop.call_soon_threadsafe(started.set)
            while not release.is_set():
                pass
            super().save(key, data)

    loop = asyncio.get_running_loop()
    storage = BlockingStorage()
    cancelled = asyncio.create_task(store(storage).append(session_key, [{"entry": "cancelled"}]))
    await started.wait()
    cancelled.cancel()
    newer = asyncio.create_task(store(storage).append(session_key, [{"entry": "new-owner"}]))
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await cancelled
    await newer

    loaded = await store(storage).load(session_key)
    assert loaded is not None
    assert {entry["entry"] for entry in loaded} == {"cancelled", "new-owner"}


@pytest.mark.anyio
async def test_lists_subkeys_and_missing_prefix_is_empty(session_key) -> None:
    storage = MemoryStorage()
    session_store = store(storage)
    assert await session_store.list_subkeys(session_key) == []
    await session_store.append({**session_key, "subpath": "tasks/one"}, [{"opaque": 1}])
    await session_store.append({**session_key, "subpath": "tasks two"}, [{"opaque": 2}])

    assert await session_store.list_subkeys(session_key) == ["tasks two", "tasks/one"]


@pytest.mark.anyio
async def test_same_sdk_key_is_isolated_by_tenant_owner_and_agent(session_key) -> None:
    storage = MemoryStorage()
    await store(storage).append(session_key, [{"owner": "a"}])

    assert await store(storage, trusted_scope("tenant-b")).load(session_key) is None
    assert await store(storage, trusted_scope(owner_id="owner-b")).load(session_key) is None
    assert await store(storage, trusted_scope(agent_id="agent-b")).load(session_key) is None


@pytest.mark.anyio
async def test_scope_is_revalidated_next_to_storage_operations(session_key) -> None:
    validations: list[str] = []
    storage = MemoryStorage()
    session_store = store(
        storage,
        scope_validator=lambda context: validations.append(context.session_id),
    )
    await session_store.append(session_key, [{"opaque": True}])
    await session_store.load(session_key)
    await session_store.list_subkeys(session_key)

    assert len(validations) >= 4


@pytest.mark.anyio
async def test_corrupt_chunk_is_classified(session_key) -> None:
    storage = MemoryStorage()
    session_store = store(storage)
    await session_store.append(session_key, [{"valid": True}])
    storage.objects[next(iter(storage.objects))] = b"not-json"

    with pytest.raises(SessionStoreCorrupt):
        await session_store.load(session_key)


@pytest.mark.anyio
async def test_storage_timeout_is_classified(session_key) -> None:
    class SlowStorage(MemoryStorage):
        def scan(self, prefix: str, files: bool = True, directories: bool = False) -> list[str]:
            import time

            time.sleep(0.05)
            return []

    with pytest.raises(SessionStoreTimeout):
        await store(SlowStorage(), operation_timeout=0.001).load(session_key)


@pytest.mark.anyio
async def test_logs_do_not_expose_entries_or_object_keys(caplog, session_key) -> None:
    caplog.set_level(logging.DEBUG)
    await store(MemoryStorage()).append(session_key, [{"content": "opaque-secret"}])

    assert "opaque-secret" not in caplog.text
    assert "/original/sdk/project" not in caplog.text
    assert "agent-sessions/" not in caplog.text
