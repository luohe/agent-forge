"""Unit tests for InteractionBroker — the SessionActor's pending-HITL registry."""

from __future__ import annotations

import asyncio

from core.agent_sdk.application.runner.interaction_broker import (
    InteractionAlreadyResolvedError,
    InteractionBroker,
    InteractionNotFoundError,
)
from core.agent_sdk.application.runner.sdk_runtime_port import InteractionDecision, InteractionRequest


def _request(tool_use_id: str = "tu-1", kind: str = "tool_permission", name: str = "Bash") -> InteractionRequest:
    return InteractionRequest(tool_use_id=tool_use_id, kind=kind, tool_name=name)  # type: ignore[arg-type]


def test_register_opens_a_pending_future_with_fresh_request_id() -> None:
    async def run() -> None:
        broker = InteractionBroker()
        reg = broker.register(_request(), run_id="r1")
        assert reg.request_id
        assert broker.pending_count == 1
        assert broker.has_pending()
        assert broker.has_pending("r1")
        assert not broker.has_pending("other")
        assert not reg.pending.future.done()

    asyncio.run(run())


def test_resolve_settles_the_future_and_pops_it() -> None:
    async def run() -> None:
        broker = InteractionBroker()
        reg = broker.register(_request(), run_id="r1")
        broker.resolve(reg.request_id, InteractionDecision(behavior="allow"))
        assert reg.pending.future.done()
        assert (await reg.pending.future).behavior == "allow"
        assert broker.pending_count == 0

    asyncio.run(run())


def test_resolve_unknown_request_raises_not_found() -> None:
    broker = InteractionBroker()
    try:
        broker.resolve("nope", InteractionDecision(behavior="allow"))
    except InteractionNotFoundError:
        return
    raise AssertionError("expected InteractionNotFoundError")


def test_resolve_rejects_mismatched_run() -> None:
    async def run() -> None:
        broker = InteractionBroker()
        reg = broker.register(_request(), run_id="r1")
        try:
            broker.resolve(reg.request_id, InteractionDecision(behavior="allow"), run_id="r2")
        except InteractionNotFoundError:
            assert not reg.pending.future.done()
            return
        raise AssertionError("expected InteractionNotFoundError")

    asyncio.run(run())


def test_double_resolve_raises_already_resolved() -> None:
    async def run() -> None:
        broker = InteractionBroker()
        reg = broker.register(_request(), run_id="r1")
        broker.resolve(reg.request_id, InteractionDecision(behavior="allow"))
        try:
            broker.resolve(reg.request_id, InteractionDecision(behavior="deny"))
        except InteractionAlreadyResolvedError:
            return
        raise AssertionError("expected InteractionAlreadyResolvedError")

    asyncio.run(run())


def test_cancel_settles_future_as_deny_interrupt() -> None:
    async def run() -> None:
        broker = InteractionBroker()
        reg = broker.register(_request(), run_id="r1")
        cancelled = broker.cancel(reg.request_id, reason="stopped")
        assert cancelled is not None
        decision = await reg.pending.future
        assert decision.behavior == "deny"
        assert decision.interrupt is True
        assert broker.pending_count == 0

    asyncio.run(run())


def test_cancel_run_only_cancels_matching_run() -> None:
    async def run() -> None:
        broker = InteractionBroker()
        a = broker.register(_request("tu-a"), run_id="r1")
        b = broker.register(_request("tu-b"), run_id="r2")
        cancelled = broker.cancel_run("r1")
        assert [c.request_id for c in cancelled] == [a.request_id]
        assert a.pending.future.done()
        assert not b.pending.future.done()
        assert broker.pending_count == 1

    asyncio.run(run())


def test_cancel_all_settles_every_pending() -> None:
    async def run() -> None:
        broker = InteractionBroker()
        a = broker.register(_request("tu-a"), run_id="r1")
        b = broker.register(_request("tu-b"), run_id="r2")
        cancelled = broker.cancel_all(reason="runtime_lost")
        assert len(cancelled) == 2
        assert a.pending.future.done()
        assert b.pending.future.done()
        assert broker.pending_count == 0

    asyncio.run(run())


def test_cancel_after_resolve_is_noop() -> None:
    async def run() -> None:
        broker = InteractionBroker()
        reg = broker.register(_request(), run_id="r1")
        broker.resolve(reg.request_id, InteractionDecision(behavior="allow"))
        assert broker.cancel(reg.request_id) is None

    asyncio.run(run())


def test_concurrent_requests_resolve_independently_by_request_id() -> None:
    async def run() -> None:
        broker = InteractionBroker()
        a = broker.register(_request("tu-a"), run_id="r1")
        b = broker.register(_request("tu-b"), run_id="r1")
        # Answer out of order: b first, then a. Each future gets its own decision.
        broker.resolve(b.request_id, InteractionDecision(behavior="deny"))
        broker.resolve(a.request_id, InteractionDecision(behavior="allow"))
        assert (await a.pending.future).behavior == "allow"
        assert (await b.pending.future).behavior == "deny"

    asyncio.run(run())
