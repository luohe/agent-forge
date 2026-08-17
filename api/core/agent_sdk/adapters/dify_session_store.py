from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from typing import Any, Protocol, cast
from urllib.parse import quote, unquote

from core.agent_sdk.application.contracts import TrustedSessionContext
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
    """A stored SDK session chunk does not contain an opaque entry list."""


class DifySessionStore:
    """Tenant-scoped SDK store using immutable append chunks.

    Every append writes a unique object. Correctness therefore does not depend
    on a renewable lock lease or a read-modify-write cycle. Chunk names sort by
    local creation time and UUID; this preserves one runner's append order and
    gives every reader a stable merge order across workers.
    """

    def __init__(
        self,
        storage: StorageFacade | None = None,
        scope: TrustedSessionContext | None = None,
        *,
        scope_validator: Callable[[TrustedSessionContext], None],
        operation_timeout: float = 10,
    ) -> None:
        if scope is None:
            raise TypeError("scope is required")
        self._storage = storage or cast(StorageFacade, default_storage)
        self._scope = scope
        self._scope_validator = scope_validator
        self._operation_timeout = operation_timeout
        self._last_chunk_timestamp = 0

    async def append(self, key: Mapping[str, Any], entries: Sequence[Mapping[str, Any]]) -> None:
        additions = _json_entries(entries)
        chunk_key = f"{self.object_key(key)}/chunks/{self._next_chunk_id()}"
        await self._offload_write(lambda: self._validate_and_save(chunk_key, _encode_entries(additions)))
        logger.debug("Appended opaque Agent SDK session chunk")

    async def load(self, key: Mapping[str, Any]) -> list[dict[str, Any]] | None:
        prefix = f"{self.object_key(key)}/chunks/"

        def load_sync() -> list[dict[str, Any]] | None:
            self._validate_scope()
            chunk_keys = self._scan_or_empty(prefix)
            if not chunk_keys:
                return None
            entries: list[dict[str, Any]] = []
            for chunk_key in sorted(candidate for candidate in chunk_keys if candidate.startswith(prefix)):
                self._validate_scope()
                entries.extend(_decode_entries(self._storage.load(chunk_key, stream=False)))
            return entries

        result = await self._offload(load_sync)
        logger.debug("Loaded Agent SDK session chunks", extra={"session_store_hit": result is not None})
        return result

    async def list_subkeys(self, key: Mapping[str, Any]) -> list[str]:
        prefix = f"{self._base_key(key)}/subkeys/"

        def scan_sync() -> list[str]:
            self._validate_scope()
            candidates = self._scan_or_empty(prefix)
            encoded_subkeys = {
                candidate.removeprefix(prefix).split("/chunks/", maxsplit=1)[0]
                for candidate in candidates
                if candidate.startswith(prefix) and "/chunks/" in candidate.removeprefix(prefix)
            }
            return sorted(unquote(value) for value in encoded_subkeys if value)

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
        return (
            f"{_server_storage_prefix(scope)}/agent-sessions/v2/"
            f"tenant-{_segment(scope.tenant_id)}/"
            f"owner-{scope.owner_type}-{_segment(scope.owner_id)}/"
            f"agent-{_segment(scope.agent_id)}/"
            f"sdk-project-{project_hash}/session-{_segment(session_id)}"
        )

    def _next_chunk_id(self) -> str:
        timestamp = max(time.time_ns(), self._last_chunk_timestamp + 1)
        self._last_chunk_timestamp = timestamp
        return f"{timestamp:020d}-{uuid.uuid4().hex}"

    def _scan_or_empty(self, prefix: str) -> list[str]:
        try:
            return self._storage.scan(prefix, files=True, directories=False)
        except FileNotFoundError:
            return []

    def _validate_and_save(self, chunk_key: str, payload: bytes) -> None:
        self._validate_scope()
        self._storage.save(chunk_key, payload)

    def _validate_scope(self) -> None:
        self._scope_validator(self._scope)

    async def _offload_write(self, operation: Callable[[], Any]) -> Any:
        task = asyncio.create_task(asyncio.to_thread(operation))
        try:
            return await asyncio.wait_for(asyncio.shield(task), timeout=self._operation_timeout)
        except asyncio.CancelledError:
            await asyncio.shield(task)
            raise
        except TimeoutError as exc:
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
