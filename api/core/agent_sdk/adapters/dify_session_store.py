from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from collections.abc import Callable, Mapping, Sequence
from typing import Any, Protocol, cast
from urllib.parse import quote, unquote

from core.agent_sdk.application.contracts import TrustedSessionContext
from core.agent_sdk.application.ports import SessionAppendLockProvider
from extensions.ext_storage import storage as default_storage

logger = logging.getLogger(__name__)


class StorageFacade(Protocol):
    def save(self, filename: str, data: bytes) -> None: ...

    def load(self, filename: str, /, *, stream: bool = False) -> bytes: ...

    def scan(self, path: str, files: bool = True, directories: bool = False) -> list[str]: ...


class SessionStoreError(RuntimeError):
    """Base error for persistent SDK session entries."""


class SessionStoreTimeout(SessionStoreError):  # noqa: N818 - contract name
    """A synchronous storage operation exceeded its async adapter deadline."""


class SessionStoreCorrupt(SessionStoreError):  # noqa: N818 - contract name
    """A stored SDK session object does not contain an opaque entry list."""


class SessionAppendLeaseLost(SessionStoreError):  # noqa: N818 - contract name
    """The append lock could not prove continued owner-safe lease ownership."""


class DifySessionStore:
    """Tenant-scoped SessionStore backed by Dify's synchronous storage facade."""

    def __init__(
        self,
        storage: StorageFacade | None = None,
        scope: TrustedSessionContext | None = None,
        *,
        scope_validator: Callable[[TrustedSessionContext], None],
        append_lock_provider: SessionAppendLockProvider,
        append_lock_ttl: float = 30,
        append_lock_blocking_timeout: float = 10,
        operation_timeout: float = 10,
    ) -> None:
        if scope is None:
            raise TypeError("scope is required")
        self._storage = storage or cast(StorageFacade, default_storage)
        self._scope = scope
        self._scope_validator = scope_validator
        self._append_lock_provider = append_lock_provider
        self._append_lock_ttl = append_lock_ttl
        self._append_lock_blocking_timeout = append_lock_blocking_timeout
        self._operation_timeout = operation_timeout

    async def append(self, key: Mapping[str, Any], entries: Sequence[Mapping[str, Any]]) -> None:
        self._validate_scope()
        additions = _json_entries(entries)

        object_key = self.object_key(key)
        lock = self._append_lock_provider.lock(
            _lock_key_hash(object_key),
            ttl_seconds=self._append_lock_ttl,
            blocking_timeout_seconds=self._append_lock_blocking_timeout,
        )
        async with lock:
            heartbeat = asyncio.create_task(self._renew_lease(lock))
            try:
                current = await self._load_for_append(object_key)
                if not await lock.renew(ttl_seconds=self._append_lock_ttl):
                    raise SessionAppendLeaseLost("Agent SDK session append lease was lost")
                payload = [*(current or []), *additions]
                await self._offload_write(lambda: self._validate_and_save(object_key, _encode_entries(payload)))
                if heartbeat.done():
                    heartbeat.result()
            finally:
                heartbeat.cancel()
                await _await_cancelled(heartbeat)
        logger.debug("Appended opaque Agent SDK session entries")

    async def load(self, key: Mapping[str, Any]) -> list[dict[str, Any]] | None:
        def load_sync() -> list[dict[str, Any]] | None:
            self._validate_scope()
            try:
                return self._load_sync(self.object_key(key))
            except FileNotFoundError:
                return None

        result = await self._offload(load_sync)
        logger.debug("Loaded Agent SDK session entries", extra={"session_store_hit": result is not None})
        return result

    async def list_subkeys(self, key: Mapping[str, Any]) -> list[str]:
        prefix = f"{self._base_key(key)}/subkeys/"

        def scan_sync() -> list[str]:
            self._validate_scope()
            try:
                candidates = self._storage.scan(prefix, files=True, directories=False)
            except FileNotFoundError:
                return []
            return sorted(
                unquote(candidate.removeprefix(prefix))
                for candidate in candidates
                if candidate.startswith(prefix) and candidate != prefix
            )

        return await self._offload(scan_sync)

    def object_key(self, key: Mapping[str, Any]) -> str:
        subpath = key.get("subpath")
        base = self._base_key(key)
        if subpath is None:
            return f"{base}/main"
        if not isinstance(subpath, str) or not subpath:
            raise ValueError("SessionKey subpath must be a non-empty string when present")
        return f"{base}/subkeys/{quote(subpath, safe='')}"

    def _base_key(self, key: Mapping[str, Any]) -> str:
        project_key = key.get("project_key")
        session_id = key.get("session_id")
        if not isinstance(project_key, str) or not project_key:
            raise ValueError("SessionKey project_key is required")
        if not isinstance(session_id, str) or not session_id:
            raise ValueError("SessionKey session_id is required")
        project_hash = hashlib.sha256(project_key.encode()).hexdigest()
        scope = self._scope
        storage_prefix = _server_storage_prefix(scope)
        return (
            f"{storage_prefix}/agent-sessions/v1/"
            f"tenant-{_segment(scope.tenant_id)}/"
            f"owner-{scope.owner_type}-{_segment(scope.owner_id)}/"
            f"agent-{_segment(scope.agent_id)}/"
            f"sdk-project-{project_hash}/session-{_segment(session_id)}"
        )

    async def _renew_lease(self, lock: Any) -> None:
        interval = self._append_lock_ttl / 3
        while True:
            await asyncio.sleep(interval)
            if not await lock.renew(ttl_seconds=self._append_lock_ttl):
                raise SessionAppendLeaseLost("Agent SDK session append lease was lost")

    async def _load_for_append(self, object_key: str) -> list[dict[str, Any]] | None:
        def load_sync() -> list[dict[str, Any]] | None:
            self._validate_scope()
            try:
                return self._load_sync(object_key)
            except FileNotFoundError:
                return None

        return await self._offload(load_sync)

    def _validate_and_save(self, object_key: str, payload: bytes) -> None:
        self._validate_scope()
        self._storage.save(object_key, payload)

    def _load_sync(self, object_key: str) -> list[dict[str, Any]]:
        return _decode_entries(self._storage.load(object_key, stream=False))

    def _validate_scope(self) -> None:
        self._scope_validator(self._scope)

    async def _offload_write(self, operation: Callable[[], Any]) -> Any:
        task = asyncio.create_task(asyncio.to_thread(operation))
        try:
            return await asyncio.wait_for(asyncio.shield(task), timeout=self._operation_timeout)
        except asyncio.CancelledError:
            # Cancellation must not release the lease while the thread can still write.
            await asyncio.shield(task)
            raise
        except TimeoutError as exc:
            # A running thread cannot be cancelled safely. Keep the distributed
            # lock until the write finishes so no later append can be overwritten.
            try:
                await asyncio.shield(task)
            except Exception as write_error:
                raise write_error from exc
            raise SessionStoreTimeout("Agent SDK session storage operation timed out") from exc

    async def _offload(self, operation: Callable[[], Any]) -> Any:
        try:
            return await asyncio.wait_for(asyncio.to_thread(operation), timeout=self._operation_timeout)
        except TimeoutError as exc:
            raise SessionStoreTimeout("Agent SDK session storage operation timed out") from exc


async def _await_cancelled(task: asyncio.Task[Any]) -> None:
    try:
        await task
    except asyncio.CancelledError:
        pass


def _lock_key_hash(object_key: str) -> str:
    return hashlib.sha256(object_key.encode()).hexdigest()


def _segment(value: str) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError("Trusted session scope contains an empty identifier")
    return quote(value, safe="")


def _server_storage_prefix(scope: TrustedSessionContext) -> str:
    prefix = scope.storage_prefix.strip("/")
    if not prefix or ".." in prefix.split("/") or "\\" in prefix:
        raise ValueError("Trusted session scope contains an invalid storage prefix")
    return prefix


def _json_entries(entries: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    try:
        encoded = json.dumps(list(entries), separators=(",", ":"), ensure_ascii=False)
        decoded = json.loads(encoded)
    except (TypeError, ValueError) as exc:
        raise SessionStoreCorrupt("SDK session entries are not JSON-safe") from exc
    if not isinstance(decoded, list) or not all(isinstance(entry, dict) for entry in decoded):
        raise SessionStoreCorrupt("SDK session entries must be an opaque object list")
    return decoded


def _encode_entries(entries: list[dict[str, Any]]) -> bytes:
    return json.dumps(entries, separators=(",", ":"), ensure_ascii=False).encode()


def _decode_entries(payload: bytes) -> list[dict[str, Any]]:
    try:
        decoded = json.loads(payload)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SessionStoreCorrupt("Stored SDK session entries are corrupt") from exc
    if not isinstance(decoded, list) or not all(isinstance(entry, dict) for entry in decoded):
        raise SessionStoreCorrupt("Stored SDK session entries are corrupt")
    return decoded
