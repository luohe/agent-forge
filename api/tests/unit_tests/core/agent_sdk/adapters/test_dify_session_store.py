import asyncio
import logging
from copy import deepcopy

import pytest

from core.agent_sdk.adapters.dify_session_store import (
    DifySessionStore,
    SessionAppendLeaseLost,
    SessionStoreCorrupt,
    SessionStoreTimeout,
)
from core.agent_sdk.application.contracts import TrustedSessionContext


class FakeLock:
    def __init__(self, lock: asyncio.Lock, provider: "FakeLockProvider") -> None:
        self._lock = lock
        self._provider = provider

    async def __aenter__(self):
        if self._provider.fail_acquire:
            raise TimeoutError("lock unavailable")
        await self._lock.acquire()
        self._provider.active += 1
        self._provider.max_active = max(self._provider.max_active, self._provider.active)
        return self

    async def renew(self, *, ttl_seconds: float) -> bool:
        self._provider.renewals += 1
        return not self._provider.fail_renew

    async def __aexit__(self, exc_type, exc_value, traceback) -> None:
        self._provider.active -= 1
        self._provider.releases += 1
        self._lock.release()


class FakeLockProvider:
    def __init__(self) -> None:
        self._locks: dict[str, asyncio.Lock] = {}
        self.calls: list[tuple[str, float, float]] = []
        self.active = 0
        self.max_active = 0
        self.releases = 0
        self.renewals = 0
        self.fail_acquire = False
        self.fail_renew = False

    def lock(self, lock_key_hash: str, *, ttl_seconds: float, blocking_timeout_seconds: float) -> FakeLock:
        self.calls.append((lock_key_hash, ttl_seconds, blocking_timeout_seconds))
        return FakeLock(self._locks.setdefault(lock_key_hash, asyncio.Lock()), self)


class MemoryStorage:
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}

    def save(self, key: str, data: bytes) -> None:
        self.objects[key] = data

    def load(self, key: str, *, stream: bool = False) -> bytes:
        if key not in self.objects:
            raise FileNotFoundError(key)
        return self.objects[key]

    def scan(self, prefix: str, files: bool = True, directories: bool = False) -> list[str]:
        return [key for key in self.objects if key.startswith(prefix)]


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


@pytest.fixture
def session_key() -> dict[str, str]:
    return {"project_key": "/original/sdk/project", "session_id": "sdk-session"}


@pytest.mark.anyio
async def test_store_round_trips_opaque_entries_across_instances(session_key) -> None:
    storage = MemoryStorage()
    writer = DifySessionStore(
        storage, trusted_scope(), scope_validator=lambda _: None, append_lock_provider=FakeLockProvider()
    )
    reader = DifySessionStore(
        storage, trusted_scope(), scope_validator=lambda _: None, append_lock_provider=FakeLockProvider()
    )
    entries = [{"type": "user", "message": {"content": "opaque-secret"}}]

    await writer.append(session_key, deepcopy(entries))

    assert await reader.load(session_key) == entries
    assert session_key["project_key"] == "/original/sdk/project"
    assert next(iter(storage.objects)).startswith("server-owned/agent-sessions/v1/")


@pytest.mark.anyio
async def test_store_lists_string_subkeys(session_key) -> None:
    storage = MemoryStorage()
    store = DifySessionStore(
        storage, trusted_scope(), scope_validator=lambda _: None, append_lock_provider=FakeLockProvider()
    )
    await store.append({**session_key, "subpath": "tasks/one"}, [{"opaque": 1}])
    await store.append({**session_key, "subpath": "tasks two"}, [{"opaque": 2}])

    assert sorted(await store.list_subkeys(session_key)) == ["tasks two", "tasks/one"]


@pytest.mark.anyio
async def test_same_sdk_key_is_isolated_by_tenant(session_key) -> None:
    storage = MemoryStorage()
    first = DifySessionStore(
        storage, trusted_scope("tenant-a"), scope_validator=lambda _: None, append_lock_provider=FakeLockProvider()
    )
    second = DifySessionStore(
        storage, trusted_scope("tenant-b"), scope_validator=lambda _: None, append_lock_provider=FakeLockProvider()
    )
    await first.append(session_key, [{"tenant": "a"}])

    assert await second.load(session_key) is None
    assert len(storage.objects) == 1


@pytest.mark.anyio
async def test_same_sdk_key_is_isolated_by_owner_and_agent(session_key) -> None:
    storage = MemoryStorage()
    first = DifySessionStore(
        storage, trusted_scope(), scope_validator=lambda _: None, append_lock_provider=FakeLockProvider()
    )
    other_owner = DifySessionStore(
        storage,
        trusted_scope(owner_id="owner-b"),
        scope_validator=lambda _: None,
        append_lock_provider=FakeLockProvider(),
    )
    other_agent = DifySessionStore(
        storage,
        trusted_scope(agent_id="agent-b"),
        scope_validator=lambda _: None,
        append_lock_provider=FakeLockProvider(),
    )
    await first.append(session_key, [{"owner": "a"}])

    assert await other_owner.load(session_key) is None
    assert await other_agent.load(session_key) is None


@pytest.mark.anyio
async def test_missing_subkey_prefix_returns_empty_for_opendal_semantics(session_key) -> None:
    class MissingPrefixStorage(MemoryStorage):
        def scan(self, prefix: str, files: bool = True, directories: bool = False) -> list[str]:
            raise FileNotFoundError("Path not found")

    store = DifySessionStore(
        MissingPrefixStorage(), trusted_scope(), scope_validator=lambda _: None, append_lock_provider=FakeLockProvider()
    )

    assert await store.list_subkeys(session_key) == []


@pytest.mark.anyio
async def test_scope_is_revalidated_before_each_storage_operation(session_key) -> None:
    validations: list[str] = []
    storage = MemoryStorage()
    store = DifySessionStore(
        storage,
        trusted_scope(),
        scope_validator=lambda context: validations.append(context.session_id),
        append_lock_provider=FakeLockProvider(),
    )

    await store.append(session_key, [{"opaque": True}])
    await store.load(session_key)
    await store.list_subkeys(session_key)

    assert validations == ["internal-session"] * 5


@pytest.mark.anyio
async def test_cross_instance_appends_are_serialized_by_distributed_lock(session_key) -> None:
    storage = MemoryStorage()
    locks = FakeLockProvider()
    first = DifySessionStore(storage, trusted_scope(), scope_validator=lambda _: None, append_lock_provider=locks)
    second = DifySessionStore(storage, trusted_scope(), scope_validator=lambda _: None, append_lock_provider=locks)

    await asyncio.gather(
        first.append(session_key, [{"entry": "first"}]),
        second.append(session_key, [{"entry": "second"}]),
    )

    loaded = await first.load(session_key)
    assert loaded is not None
    assert {entry["entry"] for entry in loaded} == {"first", "second"}
    assert locks.releases == 2
    assert all(len(lock_hash) == 64 for lock_hash, _, _ in locks.calls)
    assert all("server-owned" not in lock_hash for lock_hash, _, _ in locks.calls)


@pytest.mark.anyio
async def test_same_key_serializes_while_different_keys_can_run_in_parallel(session_key) -> None:
    locks = FakeLockProvider()
    first_lock = locks.lock("same", ttl_seconds=30, blocking_timeout_seconds=10)
    second_lock = locks.lock("same", ttl_seconds=30, blocking_timeout_seconds=10)
    other_lock = locks.lock("other", ttl_seconds=30, blocking_timeout_seconds=10)
    first_entered = asyncio.Event()
    release = asyncio.Event()

    async def hold(lock, entered):
        async with lock:
            entered.set()
            await release.wait()

    first = asyncio.create_task(hold(first_lock, first_entered))
    await first_entered.wait()
    second_entered = asyncio.Event()
    second = asyncio.create_task(hold(second_lock, second_entered))
    other_entered = asyncio.Event()
    other = asyncio.create_task(hold(other_lock, other_entered))
    await asyncio.wait_for(other_entered.wait(), timeout=0.2)
    assert not second_entered.is_set()
    release.set()
    await asyncio.gather(first, second, other)


@pytest.mark.anyio
async def test_lock_acquire_failure_does_not_touch_storage(session_key) -> None:
    class TrackingStorage(MemoryStorage):
        def __init__(self) -> None:
            super().__init__()
            self.loads = 0
            self.saves = 0

        def load(self, key: str, *, stream: bool = False) -> bytes:
            self.loads += 1
            return super().load(key, stream=stream)

        def save(self, key: str, data: bytes) -> None:
            self.saves += 1
            super().save(key, data)

    storage = TrackingStorage()
    locks = FakeLockProvider()
    locks.fail_acquire = True
    store = DifySessionStore(storage, trusted_scope(), scope_validator=lambda _: None, append_lock_provider=locks)

    with pytest.raises(TimeoutError):
        await store.append(session_key, [{"opaque": True}])
    assert storage.loads == 0
    assert storage.saves == 0


@pytest.mark.anyio
async def test_renew_failure_fails_closed_before_save(session_key) -> None:
    storage = MemoryStorage()
    locks = FakeLockProvider()
    locks.fail_renew = True
    store = DifySessionStore(storage, trusted_scope(), scope_validator=lambda _: None, append_lock_provider=locks)

    with pytest.raises(SessionAppendLeaseLost):
        await store.append(session_key, [{"opaque": True}])
    assert not storage.objects
    assert locks.releases == 1


@pytest.mark.anyio
async def test_append_exception_releases_lock(session_key) -> None:
    class FailingStorage(MemoryStorage):
        def save(self, key: str, data: bytes) -> None:
            raise OSError("save failed")

    locks = FakeLockProvider()
    store = DifySessionStore(
        FailingStorage(), trusted_scope(), scope_validator=lambda _: None, append_lock_provider=locks
    )

    with pytest.raises(OSError, match="save failed"):
        await store.append(session_key, [{"opaque": True}])
    assert locks.releases == 1
    assert locks.active == 0


@pytest.mark.anyio
async def test_missing_and_corrupt_objects_are_classified(session_key) -> None:
    storage = MemoryStorage()
    store = DifySessionStore(
        storage, trusted_scope(), scope_validator=lambda _: None, append_lock_provider=FakeLockProvider()
    )
    assert await store.load(session_key) is None
    storage.objects[store.object_key(session_key)] = b"not-json"

    with pytest.raises(SessionStoreCorrupt):
        await store.load(session_key)


@pytest.mark.anyio
async def test_storage_timeout_is_classified(session_key) -> None:
    class SlowStorage(MemoryStorage):
        def load(self, key: str, *, stream: bool = False) -> bytes:
            import time

            time.sleep(0.05)
            return b"[]"

    store = DifySessionStore(
        SlowStorage(),
        trusted_scope(),
        scope_validator=lambda _: None,
        append_lock_provider=FakeLockProvider(),
        operation_timeout=0.001,
    )
    with pytest.raises(SessionStoreTimeout):
        await store.load(session_key)


@pytest.mark.anyio
async def test_timed_out_write_keeps_lock_until_background_save_finishes(session_key) -> None:
    started = asyncio.Event()
    release_save = asyncio.Event()

    class DelayedFirstSaveStorage(MemoryStorage):
        def __init__(self) -> None:
            super().__init__()
            self.save_count = 0

        def save(self, key: str, data: bytes) -> None:
            self.save_count += 1
            if self.save_count == 1:
                loop.call_soon_threadsafe(started.set)
                while not release_save.is_set():
                    pass
            super().save(key, data)

    loop = asyncio.get_running_loop()
    storage = DelayedFirstSaveStorage()
    locks = FakeLockProvider()
    slow = DifySessionStore(
        storage,
        trusted_scope(),
        scope_validator=lambda _: None,
        append_lock_provider=locks,
        operation_timeout=0.001,
    )
    fast = DifySessionStore(
        storage,
        trusted_scope(),
        scope_validator=lambda _: None,
        append_lock_provider=locks,
    )
    timed_out = asyncio.create_task(slow.append(session_key, [{"entry": "slow"}]))
    await started.wait()
    later = asyncio.create_task(fast.append(session_key, [{"entry": "fast"}]))
    await asyncio.sleep(0)
    assert not later.done()
    release_save.set()
    with pytest.raises(SessionStoreTimeout):
        await timed_out
    await later

    assert await fast.load(session_key) == [{"entry": "slow"}, {"entry": "fast"}]


@pytest.mark.anyio
async def test_cancelled_append_keeps_lock_until_save_finishes(session_key) -> None:
    started = asyncio.Event()
    release_save = asyncio.Event()

    class BlockingStorage(MemoryStorage):
        def save(self, key: str, data: bytes) -> None:
            loop.call_soon_threadsafe(started.set)
            while not release_save.is_set():
                pass
            super().save(key, data)

    loop = asyncio.get_running_loop()
    locks = FakeLockProvider()
    store = DifySessionStore(
        BlockingStorage(),
        trusted_scope(),
        scope_validator=lambda _: None,
        append_lock_provider=locks,
    )
    task = asyncio.create_task(store.append(session_key, [{"opaque": True}]))
    await started.wait()
    task.cancel()
    await asyncio.sleep(0)
    assert locks.active == 1
    assert locks.releases == 0
    release_save.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert locks.active == 0
    assert locks.releases == 1


@pytest.mark.anyio
async def test_storage_work_is_offloaded_from_event_loop(session_key) -> None:
    started = asyncio.Event()
    release = asyncio.Event()

    class BlockingStorage(MemoryStorage):
        def save(self, key: str, data: bytes) -> None:
            started_loop.call_soon_threadsafe(started.set)
            while not release.is_set():
                pass
            super().save(key, data)

    started_loop = asyncio.get_running_loop()
    store = DifySessionStore(
        BlockingStorage(),
        trusted_scope(),
        scope_validator=lambda _: None,
        append_lock_provider=FakeLockProvider(),
        operation_timeout=1,
    )
    task = asyncio.create_task(store.append(session_key, [{"opaque": True}]))
    await asyncio.wait_for(started.wait(), timeout=0.2)
    release.set()
    await task


@pytest.mark.anyio
async def test_logs_do_not_expose_entries_or_object_keys(caplog, session_key) -> None:
    storage = MemoryStorage()
    store = DifySessionStore(
        storage, trusted_scope(), scope_validator=lambda _: None, append_lock_provider=FakeLockProvider()
    )
    caplog.set_level(logging.DEBUG)

    await store.append(session_key, [{"content": "opaque-secret"}])

    text = caplog.text
    assert "opaque-secret" not in text
    assert "/original/sdk/project" not in text
    assert "agent-sessions/" not in text
