from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Protocol, cast

from core.agent_sdk.application.contracts import (
    FileReference,
    InputCommand,
    RuntimeEvent,
    StopCommand,
    UserMessageCommand,
)
from extensions.redis_names import serialize_redis_name

ENQUEUE_INPUT_LUA = """
local input_type = redis.call('TYPE', KEYS[1]).ok
local wakeup_type = redis.call('TYPE', KEYS[2]).ok
if input_type ~= 'none' and input_type ~= 'stream' then
  return redis.error_reply('input key has incompatible type')
end
if wakeup_type ~= 'none' and wakeup_type ~= 'stream' then
  return redis.error_reply('wakeup key has incompatible type')
end
local input_id = redis.call('XADD', KEYS[1], 'MAXLEN', '~', ARGV[1], '*',
  'contract_version', ARGV[2], 'sequence', ARGV[3], 'type', ARGV[4],
  'client_message_id', ARGV[5], 'payload', ARGV[6])
redis.call('XADD', KEYS[2], '*', 'contract_version', '1',
  'session_id', ARGV[7], 'created_at', ARGV[8])
return input_id
"""

_INPUT_STREAM_MAXLEN_DEFAULT = 1000
_EVENT_STREAM_MAXLEN = 5000
_EVENT_STREAM_TTL_SECONDS = 600
_STREAM_READ_COUNT = 32
_WAKEUP_GROUP = "agent-session-workers-v1"


class AsyncRedisStreamsClient(Protocol):
    async def eval(self, script: str, numkeys: int, *keys_and_args: str) -> object: ...

    async def xread(self, streams: Mapping[str, str], count: int | None = None, block: int | None = None) -> object: ...

    async def xadd(
        self,
        name: str,
        fields: Mapping[str, str],
        *,
        maxlen: int | None = None,
        approximate: bool = True,
    ) -> object: ...

    async def expire(self, name: str, time: int) -> object: ...

    async def xgroup_create(self, name: str, groupname: str, id: str = "$", mkstream: bool = False) -> object: ...

    async def xreadgroup(
        self,
        groupname: str,
        consumername: str,
        streams: Mapping[str, str],
        count: int | None = None,
        block: int | None = None,
    ) -> object: ...

    async def xack(self, name: str, groupname: str, *ids: str) -> object: ...

    async def xautoclaim(
        self,
        name: str,
        groupname: str,
        consumername: str,
        min_idle_time: int,
        start_id: str = "0-0",
        count: int | None = None,
    ) -> object: ...


@dataclass(frozen=True)
class StreamEntry:
    cursor: str
    command: InputCommand


@dataclass(frozen=True)
class WakeupEntry:
    cursor: str
    session_id: str
    created_at: str


class RedisSessionStreams:
    input_read_operation = "XREAD"
    wakeup_group = _WAKEUP_GROUP

    def __init__(
        self,
        redis_client: AsyncRedisStreamsClient,
        *,
        input_stream_maxlen: int = _INPUT_STREAM_MAXLEN_DEFAULT,
        event_stream_maxlen: int = _EVENT_STREAM_MAXLEN,
        redis_key_prefix: str | None = None,
    ) -> None:
        if input_stream_maxlen < 1:
            raise ValueError("input_stream_maxlen must be positive")
        if event_stream_maxlen != _EVENT_STREAM_MAXLEN:
            raise ValueError("event_stream_maxlen must be 5000")
        self._redis = redis_client
        self._input_stream_maxlen = input_stream_maxlen
        self._event_stream_maxlen = event_stream_maxlen
        self._redis_key_prefix = redis_key_prefix
        self._wakeup_group_ready = False

    def input_key(self, session_id: str) -> str:
        return self._key(f"agent:session:input:{session_id}")

    def wakeup_key(self) -> str:
        return self._key("agent:session:wakeup:v1")

    def event_key(self, session_id: str) -> str:
        return self._key(f"stream:agent:session:{session_id}")

    async def enqueue_input(self, session_id: str, command: InputCommand) -> str:
        payload = self._encode_input_payload(command)
        result = await self._redis.eval(
            ENQUEUE_INPUT_LUA,
            2,
            self.input_key(session_id),
            self.wakeup_key(),
            str(self._input_stream_maxlen),
            command.contract_version,
            str(command.sequence),
            command.type,
            command.client_message_id,
            payload,
            session_id,
            datetime.now(UTC).isoformat(),
        )
        return _text(result)

    async def read_inputs(self, session_id: str, after_cursor: str, block_ms: int) -> list[StreamEntry]:
        rows = await self._redis.xread(
            {self.input_key(session_id): after_cursor}, block=block_ms, count=_STREAM_READ_COUNT
        )
        return self._decode_input_rows(rows)

    async def publish_event(self, event: RuntimeEvent) -> str:
        key = self.event_key(event.session_id)
        entry_id = await self._redis.xadd(
            key,
            {
                "contract_version": event.contract_version,
                "event": event.event,
                "session_id": event.session_id,
                "sdk_session_id": event.sdk_session_id or "",
                "run_id": event.run_id,
                "owner_generation": str(event.owner_generation),
                "sequence": str(event.sequence),
                "sdk_uuid": event.sdk_uuid or "",
                "payload": json.dumps(event.payload, ensure_ascii=False, separators=(",", ":")),
            },
            maxlen=self._event_stream_maxlen,
            approximate=True,
        )
        await self._redis.expire(key, _EVENT_STREAM_TTL_SECONDS)
        return _text(entry_id)

    async def read_wakeups(self, consumer: str, block_ms: int) -> list[WakeupEntry]:
        await self._ensure_wakeup_group()
        rows = await self._redis.xreadgroup(
            self.wakeup_group,
            consumer,
            {self.wakeup_key(): ">"},
            block=block_ms,
            count=_STREAM_READ_COUNT,
        )
        return self._decode_wakeup_rows(rows)

    async def ack_wakeup(self, cursor: str) -> int:
        result = await self._redis.xack(self.wakeup_key(), self.wakeup_group, cursor)
        if not isinstance(result, int):
            raise TypeError("Invalid wakeup acknowledgement response")
        return result

    async def reclaim_wakeups(self, consumer: str, min_idle_ms: int) -> list[WakeupEntry]:
        await self._ensure_wakeup_group()
        result = await self._redis.xautoclaim(
            self.wakeup_key(),
            self.wakeup_group,
            consumer,
            min_idle_ms,
            start_id="0-0",
            count=_STREAM_READ_COUNT,
        )
        claimed = _sequence(result, "Invalid wakeup reclaim response")
        entries = claimed[1] if len(claimed) > 1 else []
        return self._decode_wakeup_rows([(self.wakeup_key(), entries)])

    async def _ensure_wakeup_group(self) -> None:
        if self._wakeup_group_ready:
            return
        try:
            await self._redis.xgroup_create(self.wakeup_key(), self.wakeup_group, id="0-0", mkstream=True)
        except Exception as exc:
            if "BUSYGROUP" not in str(exc):
                raise
        self._wakeup_group_ready = True

    def _key(self, logical_name: str) -> str:
        return serialize_redis_name(logical_name, self._redis_key_prefix)

    @staticmethod
    def _encode_input_payload(command: InputCommand) -> str:
        if isinstance(command, StopCommand):
            payload: dict[str, object] = {}
        else:
            payload = {"text": command.text, "files": [asdict(file) for file in command.files]}
        return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))

    @classmethod
    def _decode_input_rows(cls, rows: object) -> list[StreamEntry]:
        decoded: list[StreamEntry] = []
        try:
            for _, entries in _stream_rows(rows):
                for cursor, raw_fields in _entry_rows(entries):
                    fields = _fields(raw_fields)
                    command = cls._decode_command(fields)
                    decoded.append(StreamEntry(cursor=_text(cursor), command=command))
        except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
            raise ValueError("Invalid input stream entry") from exc
        return decoded

    @staticmethod
    def _decode_command(fields: Mapping[str, str]) -> InputCommand:
        if fields["contract_version"] != "1":
            raise ValueError("unsupported contract version")
        sequence = _positive_int(fields["sequence"])
        client_message_id = _nonempty(fields["client_message_id"])
        payload = json.loads(fields["payload"])
        if not isinstance(payload, dict):
            raise TypeError("payload must be an object")
        command_type = fields["type"]
        if command_type == "stop":
            if payload:
                raise ValueError("stop payload must be empty")
            return StopCommand(contract_version="1", sequence=sequence, client_message_id=client_message_id)
        if command_type != "user_message":
            raise ValueError("unsupported command type")
        if set(payload) != {"text", "files"}:
            raise ValueError("unexpected user message payload fields")
        text = payload.get("text")
        raw_files = payload.get("files")
        if not isinstance(text, str) or not isinstance(raw_files, list):
            raise TypeError("invalid user message payload")
        files = tuple(_decode_file_reference(item) for item in raw_files)
        return UserMessageCommand(
            contract_version="1",
            sequence=sequence,
            client_message_id=client_message_id,
            text=text,
            files=files,
        )

    @staticmethod
    def _decode_wakeup_rows(rows: object) -> list[WakeupEntry]:
        decoded: list[WakeupEntry] = []
        try:
            for _, entries in _stream_rows(rows):
                for cursor, raw_fields in _entry_rows(entries):
                    fields = _fields(raw_fields)
                    if fields["contract_version"] != "1":
                        raise ValueError("unsupported contract version")
                    decoded.append(
                        WakeupEntry(
                            cursor=_text(cursor),
                            session_id=_nonempty(fields["session_id"]),
                            created_at=_nonempty(fields["created_at"]),
                        )
                    )
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("Invalid wakeup stream entry") from exc
        return decoded


def _decode_file_reference(value: object) -> FileReference:
    if not isinstance(value, dict):
        raise TypeError("file reference must be an object")
    expected = {"upload_file_id", "name", "workspace_path", "type", "transfer_method"}
    if set(value) != expected or value.get("type") != "document" or value.get("transfer_method") != "local_file":
        raise ValueError("invalid file reference")
    upload_file_id = value.get("upload_file_id")
    name = value.get("name")
    workspace_path = value.get("workspace_path")
    if not all(isinstance(item, str) and item for item in (upload_file_id, name, workspace_path)):
        raise TypeError("invalid file reference strings")
    return FileReference(
        upload_file_id=cast(str, upload_file_id),
        name=cast(str, name),
        workspace_path=cast(str, workspace_path),
    )


def _stream_rows(value: object) -> list[tuple[object, object]]:
    if value is None:
        return []
    return _pairs(value, "stream response must contain pairs")


def _entry_rows(value: object) -> list[tuple[object, object]]:
    return _pairs(value, "stream entries must contain pairs")


def _pairs(value: object, message: str) -> list[tuple[object, object]]:
    rows = _sequence(value, message)
    pairs: list[tuple[object, object]] = []
    for row in rows:
        if not isinstance(row, (list, tuple)) or len(row) != 2:
            raise TypeError(message)
        pairs.append((row[0], row[1]))
    return pairs


def _sequence(value: object, message: str) -> Sequence[Any]:
    if not isinstance(value, (list, tuple)):
        raise TypeError(message)
    return value


def _fields(value: object) -> dict[str, str]:
    if not isinstance(value, Mapping):
        raise TypeError("stream fields must be a mapping")
    return {_text(key): _text(field_value) for key, field_value in value.items()}


def _text(value: object) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="strict")
    if isinstance(value, str):
        return value
    raise TypeError("stream value must be text")


def _positive_int(value: str) -> int:
    parsed = int(value)
    if parsed < 1:
        raise ValueError("sequence must be positive")
    return parsed


def _nonempty(value: str) -> str:
    if not value:
        raise ValueError("stream value must not be empty")
    return value


if TYPE_CHECKING:
    from redis.asyncio import Redis

    _redis_client: Redis = Redis()
    _protocol_client: AsyncRedisStreamsClient = _redis_client
    _composition_check = RedisSessionStreams(_protocol_client)
