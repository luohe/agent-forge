"""AppEventBus 阶段 A 出口测试（任务拆解 A-04）。

覆盖：
- bus 写满后 drop-oldest、drop 计数日志递增、emit 不阻塞；
- next_seq 单调；多订阅者各自完整收到事件、退订后队列清理；
- AppRuntimeEvent 校验（v != 1、role 非法、nullable 语义、无 state 字段）。
"""

from __future__ import annotations

import asyncio

import pytest
from pydantic import ValidationError

from core.agent_sdk.application.runner.app_event_bus import AppRuntimeEvent, InProcessAppEventBus

_BUS_LOGGER = "core.agent_sdk.application.runner.app_event_bus"


def _event(seq: int, **overrides: object) -> AppRuntimeEvent:
    kwargs: dict[str, object] = {
        "type": "session_run_state_changed",
        "app_id": "app-1",
        "role": "preview",
        "session_id": "sess-1",
        "seq": seq,
    }
    kwargs.update(overrides)
    return AppRuntimeEvent(**kwargs)


class TestAppRuntimeEvent:
    def test_defaults_and_nullable(self) -> None:
        event = _event(1)
        assert event.v == 1
        assert event.tenant_id is None
        assert event.session_id == "sess-1"
        # RFC 3339 UTC, `Z`-suffixed, non-empty.
        assert event.ts.endswith("Z")

    def test_v_must_be_one(self) -> None:
        with pytest.raises(ValidationError):
            _event(1, v=2)

    def test_role_must_be_valid(self) -> None:
        with pytest.raises(ValidationError):
            _event(1, role="admin")

    def test_tenant_id_nullable_and_settable(self) -> None:
        assert _event(1).tenant_id is None
        assert _event(1, tenant_id="tenant-1").tenant_id == "tenant-1"

    def test_session_id_nullable(self) -> None:
        assert _event(1, session_id=None).session_id is None

    def test_no_state_field(self) -> None:
        # D3: pure invalidation — carrying a `state` value must be rejected.
        with pytest.raises(ValidationError):
            _event(1, state="running")


class TestInProcessAppEventBus:
    def test_next_seq_monotonic(self) -> None:
        bus = InProcessAppEventBus()
        assert [bus.next_seq() for _ in range(5)] == [1, 2, 3, 4, 5]

    def test_fanout_and_unsubscribe(self) -> None:
        async def run() -> None:
            bus = InProcessAppEventBus(maxsize=4)
            first = bus.subscribe()
            second = bus.subscribe()
            bus.emit(_event(1))
            assert first.get_nowait().seq == 1
            assert second.get_nowait().seq == 1

            bus.unsubscribe(first)
            bus.emit(_event(2))
            assert first.empty()
            assert second.get_nowait().seq == 2
            assert bus.subscriber_count == 1

        asyncio.run(run())

    def test_drop_oldest_when_full(self, caplog: pytest.LogCaptureFixture) -> None:
        async def run() -> None:
            bus = InProcessAppEventBus(maxsize=2)
            queue = bus.subscribe()
            bus.emit(_event(1))
            bus.emit(_event(2))
            bus.emit(_event(3))  # full → drop seq 1, keep 2 and 3

            assert bus.dropped_count == 1
            assert [queue.get_nowait().seq, queue.get_nowait().seq] == [2, 3]
            assert queue.empty()

        with caplog.at_level("WARNING", logger=_BUS_LOGGER):
            asyncio.run(run())
        assert any("dropped" in record.message.lower() for record in caplog.records)

    def test_emit_never_blocks_when_full(self) -> None:
        async def run() -> None:
            bus = InProcessAppEventBus(maxsize=1)
            queue = bus.subscribe()
            for seq in range(1, 6):
                bus.emit(_event(seq))
            # 5 emits into a size-1 queue: 4 dropped, newest survives. The fact
            # that this completes at all proves emit never blocks a producer.
            assert bus.dropped_count == 4
            assert queue.get_nowait().seq == 5
            assert queue.empty()

        asyncio.run(run())
