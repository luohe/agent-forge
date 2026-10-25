from __future__ import annotations

import json
import threading
from typing import Any

import pytest
from redis.exceptions import ConnectionError

from core.agent_sdk.adapters.redis_attachment_upload_store import (
    CLAIM_UPLOADS_LUA,
    CONSUMED_TOMBSTONE_SECONDS,
    RedisAttachmentUploadStore,
)
from core.agent_sdk.application.attachments.contracts import AttachmentKind, AttachmentScope, ValidatedAttachment
from core.agent_sdk.application.attachments.errors import (
    AttachmentLimitExceeded,
    AttachmentStateUnavailable,
    AttachmentUploadNotFound,
    AttachmentUploadNotReady,
)
from core.agent_sdk.application.attachments.limits import AttachmentLimits
from core.agent_sdk.application.session_runtime.contracts import RuntimeRole
from extensions.redis_names import serialize_redis_name


class FakeRedis:
    """Small atomic Lua-contract fake; scripts are interpreted by their version marker."""

    def __init__(self) -> None:
        self.values: dict[str, str] = {}
        self.ttls: dict[str, int] = {}
        self.eval_calls: list[tuple[str, tuple[str, ...], tuple[Any, ...]]] = []
        self.fail = False
        self._lock = threading.Lock()

    def set(self, key: str, value: str, *, ex: int | None = None, nx: bool = False, xx: bool = False) -> bool:
        self._check()
        if nx and key in self.values:
            return False
        if xx and key not in self.values:
            return False
        self.values[key] = value
        if ex is not None:
            self.ttls[key] = ex
        return True

    def get(self, key: str) -> str | None:
        self._check()
        return self.values.get(key)

    def ttl(self, key: str) -> int:
        self._check()
        return self.ttls.get(key, -2)

    def eval(self, script: str, key_count: int, *values: Any) -> list[str]:
        self._check()
        keys = tuple(values[:key_count])
        args = tuple(values[key_count:])
        self.eval_calls.append((script, keys, args))
        with self._lock:
            if "attachment-claim-v1" in script:
                return self._claim(keys, args)
            if "attachment-rollback-v1" in script:
                return self._rollback(keys, str(args[0]))
            if "attachment-consume-v1" in script:
                return self._consume(keys, str(args[0]), int(args[1]))
        raise AssertionError("unknown Lua contract")

    def record(self, key: str) -> dict[str, Any]:
        return json.loads(self.values[key])

    def _claim(self, keys: tuple[str, ...], args: tuple[Any, ...]) -> list[str]:
        tenant, app, role, client_id, new_claim = map(str, args[:5])
        now, lease, max_count, max_encoded = map(int, args[5:9])
        upload_ids = tuple(map(str, args[9:]))
        if not keys or len(keys) > max_count:
            return ["ERR_LIMIT"]
        if len(set(upload_ids)) != len(upload_ids):
            return ["ERR_DUPLICATE"]
        records: list[dict[str, Any]] = []
        total = 0
        prior_claim: str | None = None
        for key, upload_id in zip(keys, upload_ids, strict=True):
            raw = self.values.get(key)
            if raw is None:
                return ["ERR_NOT_FOUND"]
            record = json.loads(raw)
            if (record.get("upload_id"), record.get("tenant_id"), record.get("app_id"), record.get("runtime_role")) != (
                upload_id,
                tenant,
                app,
                role,
            ):
                return ["ERR_NOT_FOUND"]
            if (
                record["status"] == "claimed"
                and record.get("client_message_id") == client_id
                and int(record.get("claim_until", 0)) > now
            ):
                prior_claim = prior_claim or record["claim_id"]
                if prior_claim != record["claim_id"]:
                    return ["ERR_NOT_READY"]
            elif record["status"] == "claimed" and int(record.get("claim_until", 0)) <= now:
                record.update(status="ready", claim_id=None, claim_until=None, client_message_id=None)
            elif record["status"] != "ready":
                return ["ERR_NOT_READY"]
            total += int(record.get("encoded_size", -1))
            if total > max_encoded:
                return ["ERR_LIMIT"]
            records.append(record)
        claim_id = prior_claim or new_claim
        for key, record in zip(keys, records, strict=True):
            record.update(status="claimed", claim_id=claim_id, claim_until=now + lease, client_message_id=client_id)
            self.values[key] = json.dumps(record)
        return ["OK", claim_id, *(json.dumps(record) for record in records)]

    def _rollback(self, keys: tuple[str, ...], claim_id: str) -> list[str]:
        records = self._matching_claim(keys, claim_id)
        if isinstance(records, str):
            return [records]
        for key, record in zip(keys, records, strict=True):
            record.update(status="ready", claim_id=None, claim_until=None, client_message_id=None)
            self.values[key] = json.dumps(record)
        return ["OK"]

    def _consume(self, keys: tuple[str, ...], claim_id: str, ttl: int) -> list[str]:
        records = self._matching_claim(keys, claim_id)
        if isinstance(records, str):
            return [records]
        for key, record in zip(keys, records, strict=True):
            tombstone = {field: record[field] for field in ("upload_id", "tenant_id", "app_id", "runtime_role")}
            tombstone.update(status="consumed", claim_id=claim_id, client_message_id=record["client_message_id"])
            self.values[key] = json.dumps(tombstone)
            self.ttls[key] = ttl
        return ["OK"]

    def _matching_claim(self, keys: tuple[str, ...], claim_id: str) -> list[dict[str, Any]] | str:
        records = []
        for key in keys:
            if key not in self.values:
                return "ERR_NOT_FOUND"
            record = json.loads(self.values[key])
            if record.get("status") != "claimed" or record.get("claim_id") != claim_id:
                return "ERR_NOT_READY"
            records.append(record)
        return records

    def _check(self) -> None:
        if self.fail:
            raise ConnectionError("redis unavailable")


@pytest.fixture
def scope() -> AttachmentScope:
    return AttachmentScope("tenant-a", "app-a", RuntimeRole.PUBLISHED)


def attachment(scope: AttachmentScope, upload_id: str, *, size: int = 3) -> ValidatedAttachment:
    return ValidatedAttachment(
        upload_id=upload_id,
        scope=scope,
        relative_path=f"attachments/tmp/{upload_id}/payload",
        original_name=f"{upload_id}.txt",
        kind=AttachmentKind.TEXT,
        media_type="text/plain",
        size=size,
        sha256="0" * 64,
    )


def ready(store: RedisAttachmentUploadStore, item: ValidatedAttachment) -> None:
    store.create_upload(item.scope, item.upload_id, now=100)
    store.mark_ready(item)


def test_owner_scoped_key_uses_global_serializer(scope: AttachmentScope) -> None:
    store = RedisAttachmentUploadStore(FakeRedis())
    upload_id = "a" * 32
    assert store.key(scope, upload_id) == serialize_redis_name(
        f"agent:attachment_upload:tenant-a:app-a:published:{upload_id}"
    )


def test_uploading_ready_claimed_consumed_with_tombstone(scope: AttachmentScope) -> None:
    redis = FakeRedis()
    store = RedisAttachmentUploadStore(redis)
    item = attachment(scope, "a" * 32)
    store.create_upload(scope, item.upload_id, now=100)
    assert redis.record(store.key(scope, item.upload_id))["status"] == "uploading"
    store.mark_ready(item)
    assert redis.record(store.key(scope, item.upload_id))["status"] == "ready"

    batch = store.claim(scope, [item.upload_id], "message-a", now=200)
    assert batch.attachments == (item,)
    assert redis.record(store.key(scope, item.upload_id))["status"] == "claimed"

    store.consume(scope, [item.upload_id], batch.claim_id)
    tombstone = redis.record(store.key(scope, item.upload_id))
    assert tombstone["status"] == "consumed"
    assert "relative_path" not in tombstone
    assert redis.ttls[store.key(scope, item.upload_id)] == CONSUMED_TOMBSTONE_SECONDS
    assert not store.has_active_record(scope, item.upload_id)


def test_claim_is_one_lua_call_and_preserves_input_order(scope: AttachmentScope) -> None:
    redis = FakeRedis()
    store = RedisAttachmentUploadStore(redis)
    items = [attachment(scope, char * 32) for char in ("a", "b")]
    for item in items:
        ready(store, item)

    batch = store.claim(scope, [item.upload_id for item in items], "message-a", now=200)

    assert [item.upload_id for item in batch.attachments] == [item.upload_id for item in items]
    assert len(redis.eval_calls) == 1
    assert redis.eval_calls[0][0] == CLAIM_UPLOADS_LUA
    assert "for i, key in ipairs(KEYS)" in CLAIM_UPLOADS_LUA
    assert CLAIM_UPLOADS_LUA.index("records[i] = record") < CLAIM_UPLOADS_LUA.index("redis.call('SET'")


@pytest.mark.parametrize("failure", ["duplicate", "count", "encoded", "owner", "status", "missing"])
def test_claim_rejects_whole_batch_without_partial_mutation(scope: AttachmentScope, failure: str) -> None:
    redis = FakeRedis()
    limits = AttachmentLimits(max_attachments_per_message=2, max_encoded_attachments_bytes=6)
    store = RedisAttachmentUploadStore(redis, limits=limits)
    first, second = attachment(scope, "a" * 32, size=3), attachment(scope, "b" * 32, size=3)
    ready(store, first)
    ready(store, second)
    ids = [first.upload_id, second.upload_id]
    expected_error: type[Exception] = AttachmentLimitExceeded
    if failure == "duplicate":
        ids = [first.upload_id, first.upload_id]
    elif failure == "count":
        third = attachment(scope, "c" * 32, size=0)
        ready(store, third)
        ids.append(third.upload_id)
    elif failure == "encoded":
        record = redis.record(store.key(scope, second.upload_id))
        record["encoded_size"] = 4
        redis.values[store.key(scope, second.upload_id)] = json.dumps(record)
    elif failure == "owner":
        record = redis.record(store.key(scope, second.upload_id))
        record["tenant_id"] = "tenant-other"
        redis.values[store.key(scope, second.upload_id)] = json.dumps(record)
        expected_error = AttachmentUploadNotFound
    elif failure == "status":
        record = redis.record(store.key(scope, second.upload_id))
        record["status"] = "uploading"
        redis.values[store.key(scope, second.upload_id)] = json.dumps(record)
        expected_error = AttachmentUploadNotReady
    elif failure == "missing":
        del redis.values[store.key(scope, second.upload_id)]
        expected_error = AttachmentUploadNotFound

    with pytest.raises(expected_error):
        store.claim(scope, ids, "message-a", now=200)

    assert redis.record(store.key(scope, first.upload_id))["status"] == "ready"


def test_same_client_message_is_idempotent_but_different_message_is_rejected(scope: AttachmentScope) -> None:
    redis = FakeRedis()
    store = RedisAttachmentUploadStore(redis)
    item = attachment(scope, "a" * 32)
    ready(store, item)

    first = store.claim(scope, [item.upload_id], "message-a", now=200)
    retry = store.claim(scope, [item.upload_id], "message-a", now=201)
    assert retry.claim_id == first.claim_id

    with pytest.raises(AttachmentUploadNotReady):
        store.claim(scope, [item.upload_id], "message-b", now=201)


def test_concurrent_different_messages_only_claim_once(scope: AttachmentScope) -> None:
    redis = FakeRedis()
    store = RedisAttachmentUploadStore(redis)
    item = attachment(scope, "a" * 32)
    ready(store, item)
    outcomes: list[str] = []

    def attempt(message_id: str) -> None:
        try:
            store.claim(scope, [item.upload_id], message_id, now=200)
            outcomes.append("claimed")
        except AttachmentUploadNotReady:
            outcomes.append("rejected")

    threads = [threading.Thread(target=attempt, args=(message_id,)) for message_id in ("message-a", "message-b")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert sorted(outcomes) == ["claimed", "rejected"]


def test_expired_claim_lease_can_be_reclaimed(scope: AttachmentScope) -> None:
    redis = FakeRedis()
    store = RedisAttachmentUploadStore(redis)
    item = attachment(scope, "a" * 32)
    ready(store, item)
    first = store.claim(scope, [item.upload_id], "message-a", now=200)

    second = store.claim(scope, [item.upload_id], "message-b", now=501)
    assert second.claim_id != first.claim_id


def test_rollback_is_all_or_nothing(scope: AttachmentScope) -> None:
    redis = FakeRedis()
    store = RedisAttachmentUploadStore(redis)
    items = [attachment(scope, char * 32) for char in ("a", "b")]
    for item in items:
        ready(store, item)
    batch = store.claim(scope, [item.upload_id for item in items], "message-a", now=200)
    second_key = store.key(scope, items[1].upload_id)
    second = redis.record(second_key)
    second["claim_id"] = "other"
    redis.values[second_key] = json.dumps(second)

    with pytest.raises(AttachmentUploadNotReady):
        store.rollback(scope, [item.upload_id for item in items], batch.claim_id)
    assert redis.record(store.key(scope, items[0].upload_id))["status"] == "claimed"

    second["claim_id"] = batch.claim_id
    redis.values[second_key] = json.dumps(second)
    store.rollback(scope, [item.upload_id for item in items], batch.claim_id)
    assert all(redis.record(store.key(scope, item.upload_id))["status"] == "ready" for item in items)


def test_redis_failures_are_closed_for_all_security_decisions(scope: AttachmentScope) -> None:
    redis = FakeRedis()
    store = RedisAttachmentUploadStore(redis)
    redis.fail = True

    with pytest.raises(AttachmentStateUnavailable):
        store.create_upload(scope, "a" * 32)
    with pytest.raises(AttachmentStateUnavailable):
        store.claim(scope, ["a" * 32], "message-a")
    assert not store.has_active_record(scope, "a" * 32)
