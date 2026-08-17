from __future__ import annotations

import json
import os
import uuid
from collections import defaultdict
from typing import Any

import pytest
from redis.asyncio import Redis
from redis.exceptions import ResponseError

from core.agent_sdk.adapters.redis_session_streams import RedisSessionStreams
from core.agent_sdk.application.contracts import RuntimeEvent, StopCommand, UserMessageCommand


class FakeRedis:
    def __init__(self) -> None:
        self.streams: dict[str, list[tuple[str, dict[str, str]]]] = defaultdict(list)
        self.calls: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []
        self.ttls: dict[str, int] = {}
        self.groups: set[tuple[str, str]] = set()
        self.fail_wakeup_write = False
        self._next_id = 1

    def _id(self) -> str:
        entry_id = f"{self._next_id}-0"
        self._next_id += 1
        return entry_id

    async def eval(self, script: str, number_of_keys: int, *args: Any) -> str:
        self.calls.append(("eval", (script, number_of_keys, *args), {}))
        input_key, wakeup_key = args[:2]
        values = args[2:]
        if self.fail_wakeup_write:
            raise RuntimeError("injected wakeup write failure")
        input_id = self._id()
        self.streams[input_key].append(
            (
                input_id,
                {
                    "contract_version": values[1],
                    "sequence": values[2],
                    "type": values[3],
                    "client_message_id": values[4],
                    "payload": values[5],
                },
            )
        )
        self.streams[wakeup_key].append(
            (
                self._id(),
                {"contract_version": "1", "session_id": values[6], "created_at": values[7]},
            )
        )
        return input_id

    async def xread(self, streams: dict[str, str], count: int | None = None, block: int | None = None) -> list[Any]:
        kwargs = {"block": block, "count": count}
        self.calls.append(("xread", (streams,), kwargs))
        key, cursor = next(iter(streams.items()))
        rows = [row for row in self.streams[key] if int(row[0].split("-", 1)[0]) > int(cursor.split("-", 1)[0])]
        return [(key, rows[:count])] if rows and count is not None else []

    async def xadd(
        self,
        key: str,
        fields: dict[str, str],
        *,
        maxlen: int | None = None,
        approximate: bool = True,
    ) -> str:
        self.calls.append(("xadd", (key, fields), {"maxlen": maxlen, "approximate": approximate}))
        entry_id = self._id()
        self.streams[key].append((entry_id, fields))
        return entry_id

    async def expire(self, key: str, seconds: int) -> bool:
        self.calls.append(("expire", (key, seconds), {}))
        self.ttls[key] = seconds
        return True

    async def xgroup_create(self, key: str, group: str, id: str = "$", mkstream: bool = False) -> bool:
        self.calls.append(("xgroup_create", (key, group), {"id": id, "mkstream": mkstream}))
        marker = (key, group)
        if marker in self.groups:
            raise RuntimeError("BUSYGROUP Consumer Group name already exists")
        self.groups.add(marker)
        return True

    async def xreadgroup(
        self,
        group: str,
        consumer: str,
        streams: dict[str, str],
        count: int | None = None,
        block: int | None = None,
    ) -> list[Any]:
        self.calls.append(("xreadgroup", (group, consumer, streams), {"block": block, "count": count}))
        key = next(iter(streams))
        return [(key, self.streams[key][:count])] if count is not None else []

    async def xack(self, key: str, group: str, entry_id: str) -> int:
        self.calls.append(("xack", (key, group, entry_id), {}))
        return 1

    async def xautoclaim(
        self,
        key: str,
        group: str,
        consumer: str,
        min_idle_time: int,
        start_id: str = "0-0",
        count: int | None = None,
    ) -> list[Any]:
        self.calls.append(("xautoclaim", (key, group, consumer, min_idle_time), {"start_id": start_id, "count": count}))
        return ["0-0", self.streams[key][:count], []] if count is not None else ["0-0", [], []]


@pytest.fixture
def redis() -> FakeRedis:
    return FakeRedis()


@pytest.fixture
def streams(redis: FakeRedis) -> RedisSessionStreams:
    return RedisSessionStreams(redis, input_stream_maxlen=123, event_stream_maxlen=5000, redis_key_prefix="test")


def user_command(sequence: int = 1) -> UserMessageCommand:
    return UserMessageCommand(
        contract_version="1",
        sequence=sequence,
        client_message_id=f"message-{sequence}",
        text="private body",
        files=(),
    )


def runtime_event(sequence: int = 7) -> RuntimeEvent:
    return RuntimeEvent(
        contract_version="1",
        event="message",
        session_id="session-1",
        sdk_session_id="sdk-1",
        run_id="run-1",
        owner_generation=2,
        sequence=sequence,
        sdk_uuid="uuid-1",
        payload={"text": "private event body"},
    )


@pytest.mark.anyio
async def test_enqueue_uses_atomic_lua_and_xread_cursor(streams: RedisSessionStreams, redis: FakeRedis) -> None:
    first_id = await streams.enqueue_input("session-1", user_command(sequence=1))
    await streams.enqueue_input("session-1", StopCommand(contract_version="1", sequence=2, client_message_id="stop-2"))

    assert len(redis.streams[streams.input_key("session-1")]) == 2
    assert len(redis.streams[streams.wakeup_key()]) == 2
    entries = await streams.read_inputs("session-1", first_id, block_ms=1)
    assert len(entries) == 1
    assert entries[0].command.sequence == 2
    assert entries[0].cursor != "0-0"
    assert streams.input_read_operation == "XREAD"
    assert redis.calls[-1] == ("xread", ({streams.input_key("session-1"): first_id},), {"block": 1, "count": 32})


@pytest.mark.anyio
async def test_enqueue_lua_failure_has_no_partial_writes(streams: RedisSessionStreams, redis: FakeRedis) -> None:
    redis.fail_wakeup_write = True

    with pytest.raises(RuntimeError, match="injected"):
        await streams.enqueue_input("session-1", user_command())

    assert not redis.streams[streams.input_key("session-1")]
    assert not redis.streams[streams.wakeup_key()]


@pytest.mark.anyio
@pytest.mark.skipif(
    not os.getenv("AGENT_SDK_TEST_REDIS_URL"),
    reason="set AGENT_SDK_TEST_REDIS_URL to run the real Redis Lua atomicity test",
)
async def test_real_redis_enqueue_rejects_incompatible_wakeup_without_input_write() -> None:
    redis_url = os.environ["AGENT_SDK_TEST_REDIS_URL"]
    client = Redis.from_url(redis_url, decode_responses=True)
    prefix = f"task4-integration:{uuid.uuid4()}"
    streams = RedisSessionStreams(client, redis_key_prefix=prefix)
    input_key = streams.input_key("session-1")
    wakeup_key = streams.wakeup_key()
    await client.set(wakeup_key, "incompatible")

    try:
        with pytest.raises(ResponseError, match="wakeup key has incompatible type"):
            await streams.enqueue_input("session-1", user_command())

        assert await client.exists(input_key) == 0
        assert await client.get(wakeup_key) == "incompatible"
    finally:
        await client.delete(input_key, wakeup_key)
        await client.aclose()


@pytest.mark.anyio
async def test_enqueue_lua_contains_input_maxlen_and_minimal_wakeup(
    streams: RedisSessionStreams, redis: FakeRedis
) -> None:
    await streams.enqueue_input("session-1", user_command())

    _, args, _ = redis.calls[0]
    script = args[0]
    assert "TYPE', KEYS[1]" in script
    assert "TYPE', KEYS[2]" in script
    assert "XADD', KEYS[1], 'MAXLEN', '~', ARGV[1]" in script
    assert args[4] == "123"
    assert "'session_id', ARGV[7], 'created_at', ARGV[8]" in script
    wakeup_fields = redis.streams[streams.wakeup_key()][0][1]
    assert set(wakeup_fields) == {"contract_version", "session_id", "created_at"}
    assert "private body" not in json.dumps(wakeup_fields)


def test_keys_apply_prefix_after_building_fixed_logical_names(streams: RedisSessionStreams) -> None:
    assert streams.input_key("session-1") == "test:agent:session:input:session-1"
    assert streams.wakeup_key() == "test:agent:session:wakeup:v1"
    assert streams.event_key("session-1") == "test:stream:agent:session:session-1"
    assert streams.wakeup_group == "agent-session-workers-v1"


@pytest.mark.anyio
async def test_publish_event_uses_business_sequence_maxlen_and_ttl(
    streams: RedisSessionStreams, redis: FakeRedis
) -> None:
    entry_id = await streams.publish_event(runtime_event(sequence=41))

    xadd_call, expire_call = redis.calls
    assert xadd_call[0] == "xadd"
    assert xadd_call[2] == {"maxlen": 5000, "approximate": True}
    assert xadd_call[1][1]["sequence"] == "41"
    assert entry_id != "41"
    assert expire_call == ("expire", (streams.event_key("session-1"), 600), {})


@pytest.mark.anyio
async def test_payload_decode_fails_closed(streams: RedisSessionStreams, redis: FakeRedis) -> None:
    redis.streams[streams.input_key("session-1")].append(
        (
            "1-0",
            {
                "contract_version": "1",
                "sequence": "1",
                "type": "user_message",
                "client_message_id": "message-1",
                "payload": '{"text": 42, "files": []}',
            },
        )
    )

    with pytest.raises(ValueError, match="Invalid input stream entry"):
        await streams.read_inputs("session-1", "0-0", block_ms=1)


@pytest.mark.anyio
@pytest.mark.parametrize("unknown_field", ["tenant_id", "model", "credential"])
async def test_user_message_payload_rejects_unknown_fields(
    streams: RedisSessionStreams, redis: FakeRedis, unknown_field: str
) -> None:
    payload = {"text": "private body", "files": [], unknown_field: "must-not-pass"}
    redis.streams[streams.input_key("session-1")].append(
        (
            "1-0",
            {
                "contract_version": "1",
                "sequence": "1",
                "type": "user_message",
                "client_message_id": "message-1",
                "payload": json.dumps(payload),
            },
        )
    )

    with pytest.raises(ValueError, match="Invalid input stream entry"):
        await streams.read_inputs("session-1", "0-0", block_ms=1)


@pytest.mark.anyio
async def test_wakeup_group_read_ack_and_reclaim(streams: RedisSessionStreams, redis: FakeRedis) -> None:
    await streams.enqueue_input("session-1", user_command())

    wakeups = await streams.read_wakeups("runner-1", block_ms=20)
    assert wakeups[0].session_id == "session-1"
    assert await streams.ack_wakeup(wakeups[0].cursor) == 1
    reclaimed = await streams.reclaim_wakeups("runner-2", min_idle_ms=30_000)
    assert reclaimed[0].session_id == "session-1"

    operations = [call[0] for call in redis.calls]
    assert "xgroup_create" in operations
    assert "xreadgroup" in operations
    assert "xack" in operations
    assert "xautoclaim" in operations
    read_group_call = next(call for call in redis.calls if call[0] == "xreadgroup")
    assert read_group_call[1][2] == {streams.wakeup_key(): ">"}


@pytest.mark.anyio
async def test_existing_wakeup_group_is_idempotent(streams: RedisSessionStreams, redis: FakeRedis) -> None:
    redis.groups.add((streams.wakeup_key(), streams.wakeup_group))

    assert await streams.read_wakeups("runner-1", block_ms=1) == []
