"""Fail-closed Redis state machine for temporary Agent chat attachments.

The claim transition is intentionally implemented by one Lua invocation: every
requested upload is validated before any record is changed. Redis is the
security authority for the owner scope and lifecycle, so connectivity or
malformed-state failures never degrade to an unscoped or text-only path.
"""

from __future__ import annotations

import json
import logging
import secrets
import time
from collections.abc import Sequence
from typing import Any

from redis.exceptions import RedisError

from core.agent_sdk.application.attachments.contracts import (
    AttachmentKind,
    AttachmentScope,
    AttachmentUploadStatus,
    ClaimedAttachmentBatch,
    ValidatedAttachment,
)
from core.agent_sdk.application.attachments.errors import (
    AttachmentConflict,
    AttachmentLimitExceeded,
    AttachmentStateUnavailable,
    AttachmentUploadNotFound,
    AttachmentUploadNotReady,
)
from core.agent_sdk.application.attachments.limits import AttachmentLimits, encoded_size
from core.agent_sdk.application.session_runtime.contracts import RuntimeRole
from extensions.redis_names import serialize_redis_name

logger = logging.getLogger(__name__)

CLAIM_LEASE_SECONDS = 5 * 60
CONSUMED_TOMBSTONE_SECONDS = 10 * 60

# KEYS are upload keys in caller order. ARGV: owner fields, client id, new claim
# id, now, lease, count ceiling, encoded-size ceiling. The script has two
# distinct passes: validate/decode everything, then mutate everything.
CLAIM_UPLOADS_LUA = """-- attachment-claim-v1
local tenant, app, role = ARGV[1], ARGV[2], ARGV[3]
local client_id, claim_id = ARGV[4], ARGV[5]
local now, lease = tonumber(ARGV[6]), tonumber(ARGV[7])
local max_count, max_encoded = tonumber(ARGV[8]), tonumber(ARGV[9])
if #KEYS == 0 or #KEYS > max_count then return {'ERR_LIMIT'} end
local seen, records, total, prior_claim = {}, {}, 0, nil
for i, key in ipairs(KEYS) do
  local upload_id = ARGV[9 + i]
  if seen[upload_id] then return {'ERR_DUPLICATE'} end
  seen[upload_id] = true
  local raw = redis.call('GET', key)
  if not raw then return {'ERR_NOT_FOUND'} end
  local ok, record = pcall(cjson.decode, raw)
  if not ok then return {'ERR_INVALID'} end
  if record.upload_id ~= upload_id or record.tenant_id ~= tenant or
     record.app_id ~= app or record.runtime_role ~= role then
    return {'ERR_NOT_FOUND'}
  end
  if record.status == 'claimed' and record.client_message_id == client_id and
     tonumber(record.claim_until or 0) > now then
    prior_claim = prior_claim or record.claim_id
    if prior_claim ~= record.claim_id then return {'ERR_NOT_READY'} end
  elseif record.status == 'claimed' and tonumber(record.claim_until or 0) <= now then
    record.status, record.claim_id, record.claim_until, record.client_message_id = 'ready', nil, nil, nil
  elseif record.status ~= 'ready' then
    return {'ERR_NOT_READY'}
  end
  total = total + tonumber(record.encoded_size or -1)
  if total > max_encoded then return {'ERR_LIMIT'} end
  records[i] = record
end
claim_id = prior_claim or claim_id
for i, record in ipairs(records) do
  record.status, record.claim_id = 'claimed', claim_id
  record.claim_until, record.client_message_id, record.completed_claim_id = now + lease, client_id, nil
  redis.call('SET', KEYS[i], cjson.encode(record), 'KEEPTTL')
end
local result = {'OK', claim_id}
for i, record in ipairs(records) do result[#result + 1] = cjson.encode(record) end
return result
"""

ROLLBACK_UPLOADS_LUA = """-- attachment-rollback-v1
local duplicate = true
for _, key in ipairs(KEYS) do
  local raw = redis.call('GET', key)
  if not raw then return {'ERR_NOT_FOUND'} end
  local ok, record = pcall(cjson.decode, raw)
  if not ok then return {'ERR_NOT_READY'} end
  if record.status == 'claimed' and record.claim_id == ARGV[1] then duplicate = false
  elseif record.status ~= 'ready' or record.completed_claim_id ~= ARGV[1] then return {'ERR_NOT_READY'} end
end
if duplicate then return {'OK'} end
for _, key in ipairs(KEYS) do
  local record = cjson.decode(redis.call('GET', key))
  record.status, record.completed_claim_id = 'ready', record.claim_id
  record.claim_id, record.claim_until, record.client_message_id = nil, nil, nil
  redis.call('SET', key, cjson.encode(record), 'KEEPTTL')
end
return {'OK'}
"""

CONSUME_UPLOADS_LUA = """-- attachment-consume-v1
local duplicate = true
for _, key in ipairs(KEYS) do
  local raw = redis.call('GET', key)
  if not raw then return {'ERR_NOT_FOUND'} end
  local ok, record = pcall(cjson.decode, raw)
  if not ok or record.claim_id ~= ARGV[1] then return {'ERR_NOT_READY'} end
  if record.status == 'claimed' then duplicate = false
  elseif record.status ~= 'consumed' then return {'ERR_NOT_READY'} end
end
if duplicate then return {'OK'} end
for _, key in ipairs(KEYS) do
  local record = cjson.decode(redis.call('GET', key))
  local tombstone = {upload_id=record.upload_id, tenant_id=record.tenant_id,
    app_id=record.app_id, runtime_role=record.runtime_role, status='consumed',
    claim_id=record.claim_id, client_message_id=record.client_message_id}
  redis.call('SET', key, cjson.encode(tombstone), 'EX', tonumber(ARGV[2]))
end
return {'OK'}
"""


def _text(value: Any) -> str:
    return value.decode("utf-8") if isinstance(value, bytes) else str(value)


class RedisAttachmentUploadStore:
    """Synchronous Redis adapter owning temporary-upload lifecycle state."""

    def __init__(self, redis: Any, *, limits: AttachmentLimits | None = None) -> None:
        self._redis = redis
        self._limits = limits or AttachmentLimits()

    def key(self, scope: AttachmentScope, upload_id: str) -> str:
        raw = f"agent:attachment_upload:{scope.tenant_id}:{scope.app_id}:{scope.runtime_role.value}:{upload_id}"
        return serialize_redis_name(raw)

    def create_upload(self, scope: AttachmentScope, upload_id: str, *, now: float | None = None) -> None:
        record = self._base_record(scope, upload_id, now=now)
        try:
            created = self._redis.set(
                self.key(scope, upload_id),
                json.dumps(record, separators=(",", ":")),
                ex=self._limits.upload_ttl_seconds,
                nx=True,
            )
        except RedisError as exc:
            raise AttachmentStateUnavailable("temporary upload state is unavailable") from exc
        if not created:
            raise AttachmentConflict("upload identifier already exists")

    def mark_ready(self, attachment: ValidatedAttachment) -> None:
        key = self.key(attachment.scope, attachment.upload_id)
        try:
            raw = self._redis.get(key)
            record = self._decode(raw)
            if record is None:
                raise AttachmentUploadNotFound("upload is unavailable")
            if not self._owns(record, attachment.scope, attachment.upload_id):
                raise AttachmentUploadNotFound("upload is unavailable")
            if record.get("status") != AttachmentUploadStatus.UPLOADING.value:
                raise AttachmentUploadNotReady("upload is not uploading")
            record.update(self._attachment_fields(attachment))
            record["status"] = AttachmentUploadStatus.READY.value
            ttl = self._redis.ttl(key)
            if ttl <= 0:
                raise AttachmentUploadNotFound("upload is unavailable")
            self._redis.set(key, json.dumps(record, separators=(",", ":")), ex=ttl, xx=True)
        except RedisError as exc:
            raise AttachmentStateUnavailable("temporary upload state is unavailable") from exc

    def claim(
        self,
        scope: AttachmentScope,
        upload_ids: Sequence[str],
        client_message_id: str,
        *,
        now: float | None = None,
    ) -> ClaimedAttachmentBatch:
        timestamp = int(time.time() if now is None else now)
        claim_id = secrets.token_urlsafe(24)
        keys = [self.key(scope, upload_id) for upload_id in upload_ids]
        args: list[Any] = [
            scope.tenant_id,
            scope.app_id,
            scope.runtime_role.value,
            client_message_id,
            claim_id,
            timestamp,
            CLAIM_LEASE_SECONDS,
            self._limits.max_attachments_per_message,
            self._limits.max_encoded_attachments_bytes,
            *upload_ids,
        ]
        result = self._eval(CLAIM_UPLOADS_LUA, keys, args)
        code = _text(result[0]) if result else "ERR_INVALID"
        if code != "OK":
            self._raise_claim_error(code)
        try:
            attachments = tuple(self._to_attachment(json.loads(_text(item))) for item in result[2:])
        except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
            raise AttachmentStateUnavailable("temporary upload state is invalid") from exc
        return ClaimedAttachmentBatch(
            claim_id=_text(result[1]), client_message_id=client_message_id, attachments=attachments
        )

    def rollback(self, scope: AttachmentScope, upload_ids: Sequence[str], claim_id: str) -> None:
        self._complete(ROLLBACK_UPLOADS_LUA, scope, upload_ids, [claim_id])

    def consume(self, scope: AttachmentScope, upload_ids: Sequence[str], claim_id: str) -> None:
        self._complete(CONSUME_UPLOADS_LUA, scope, upload_ids, [claim_id, CONSUMED_TOMBSTONE_SECONDS])

    def has_active_record(self, scope: AttachmentScope, upload_id: str) -> bool:
        try:
            record = self._decode(self._redis.get(self.key(scope, upload_id)))
        except (RedisError, AttachmentStateUnavailable):
            logger.warning("attachment state read failed closed", exc_info=True)
            return False
        return record is not None and self._owns(record, scope, upload_id) and record.get("status") != "consumed"

    def _complete(self, script: str, scope: AttachmentScope, upload_ids: Sequence[str], args: list[Any]) -> None:
        result = self._eval(script, [self.key(scope, upload_id) for upload_id in upload_ids], args)
        code = _text(result[0]) if result else "ERR_INVALID"
        if code == "OK":
            return
        if code == "ERR_NOT_FOUND":
            raise AttachmentUploadNotFound("upload is unavailable")
        raise AttachmentUploadNotReady("upload claim does not match")

    def _eval(self, script: str, keys: Sequence[str], args: Sequence[Any]) -> Any:
        try:
            return self._redis.eval(script, len(keys), *keys, *args)
        except RedisError as exc:
            raise AttachmentStateUnavailable("temporary upload state is unavailable") from exc

    @staticmethod
    def _raise_claim_error(code: str) -> None:
        if code == "ERR_NOT_FOUND":
            raise AttachmentUploadNotFound("one or more uploads are unavailable")
        if code == "ERR_NOT_READY":
            raise AttachmentUploadNotReady("one or more uploads are not ready")
        if code in {"ERR_LIMIT", "ERR_DUPLICATE"}:
            raise AttachmentLimitExceeded("attachment count, uniqueness, or encoded-size limit exceeded")
        raise AttachmentStateUnavailable("temporary upload state is invalid")

    @staticmethod
    def _base_record(scope: AttachmentScope, upload_id: str, *, now: float | None) -> dict[str, Any]:
        created_at = int(time.time() if now is None else now)
        return {
            "upload_id": upload_id,
            "tenant_id": scope.tenant_id,
            "app_id": scope.app_id,
            "runtime_role": scope.runtime_role.value,
            "status": "uploading",
            "created_at": created_at,
        }

    @staticmethod
    def _attachment_fields(attachment: ValidatedAttachment) -> dict[str, Any]:
        return {
            "relative_path": attachment.relative_path,
            "original_name": attachment.original_name,
            "kind": attachment.kind.value,
            "media_type": attachment.media_type,
            "size": attachment.size,
            "encoded_size": encoded_size(attachment.kind, attachment.size),
            "sha256": attachment.sha256,
            "width": attachment.width,
            "height": attachment.height,
        }

    @staticmethod
    def _decode(raw: Any) -> dict[str, Any] | None:
        if raw is None:
            return None
        try:
            value = json.loads(_text(raw))
        except (UnicodeDecodeError, json.JSONDecodeError, TypeError) as exc:
            raise AttachmentStateUnavailable("temporary upload state is invalid") from exc
        if not isinstance(value, dict):
            raise AttachmentStateUnavailable("temporary upload state is invalid")
        return value

    @staticmethod
    def _owns(record: dict[str, Any], scope: AttachmentScope, upload_id: str) -> bool:
        return (record.get("upload_id"), record.get("tenant_id"), record.get("app_id"), record.get("runtime_role")) == (
            upload_id,
            scope.tenant_id,
            scope.app_id,
            scope.runtime_role.value,
        )

    @staticmethod
    def _to_attachment(record: dict[str, Any]) -> ValidatedAttachment:
        scope = AttachmentScope(record["tenant_id"], record["app_id"], RuntimeRole(record["runtime_role"]))
        return ValidatedAttachment(
            upload_id=record["upload_id"],
            scope=scope,
            relative_path=record["relative_path"],
            original_name=record["original_name"],
            kind=AttachmentKind(record["kind"]),
            media_type=record["media_type"],
            size=int(record["size"]),
            sha256=record["sha256"],
            width=record.get("width"),
            height=record.get("height"),
        )
