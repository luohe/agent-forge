"""Contract tests for the Runner→Node App-event reporter (T2 uplink, 阶段 D).

Locks the retry policy (contract §4.6 / PRD F-6): a 4xx — including the stale
``409`` — is a definitive rejection (no retry, ``False``); only 5xx / timeout /
connection errors retry, up to ``attempts``, with backoff ``0.1·2^n``.
"""

from __future__ import annotations

import asyncio

import pytest

from core.agent_sdk.adapters.node_event_reporter import NodeEventReporter
from core.agent_sdk.application.runner.app_event_bus import AppRuntimeEvent


def _event() -> AppRuntimeEvent:
    return AppRuntimeEvent(
        type="session_run_state_changed",
        app_id="app-1",
        tenant_id="tenant-1",
        role="preview",
        session_id="s1",
        seq=1,
    )


class _FakeResponse:
    def __init__(self, status: int) -> None:
        self.status = status

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class _FakeSession:
    """Stand-in for aiohttp.ClientSession recording one POST per report attempt."""

    def __init__(self, statuses: list[int], *, error: Exception | None = None) -> None:
        self._statuses = list(statuses)
        self._error = error
        self.calls: list[dict] = []

    def __call__(self, *args, **kwargs):  # aiohttp.ClientSession(timeout=...)
        return self

    def post(self, url, *, json, headers):
        self.calls.append({"url": url, "json": json, "headers": headers})
        if self._error is not None:
            raise self._error
        status = self._statuses.pop(0) if self._statuses else self._statuses[-1]
        return _FakeResponse(status)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


def _reporter(monkeypatch, fake: _FakeSession, *, attempts: int = 3) -> tuple[NodeEventReporter, _FakeSession]:
    monkeypatch.setattr("core.agent_sdk.adapters.node_event_reporter.aiohttp.ClientSession", fake)
    reporter = NodeEventReporter(
        node_url="http://node:8100/",
        app_id="app-1",
        runtime_role="preview",
        instance_id="instance-1",
        generation=3,
        token="runner-token",
        attempts=attempts,
    )
    return reporter, fake


def test_reports_envelope_plus_runner_identity_and_returns_true_on_2xx(monkeypatch) -> None:
    fake = _FakeSession([200])
    reporter, fake = _reporter(monkeypatch, fake)

    result = asyncio.run(reporter.report(_event()))

    assert result is True
    assert len(fake.calls) == 1
    call = fake.calls[0]
    assert call["url"] == "http://node:8100/nodes/apps/app-1/roles/preview/internal/event-report"
    assert call["headers"] == {"Authorization": "Bearer runner-token"}
    assert call["json"]["instance_id"] == "instance-1"
    assert call["json"]["generation"] == 3
    assert call["json"]["v"] == 1
    assert call["json"]["type"] == "session_run_state_changed"
    assert call["json"]["session_id"] == "s1"


@pytest.mark.parametrize("status", [400, 401, 404, 409, 422])
def test_4xx_is_definitive_false_without_retry(monkeypatch, status: int) -> None:
    fake = _FakeSession([status])
    reporter, fake = _reporter(monkeypatch, fake, attempts=3)

    result = asyncio.run(reporter.report(_event()))

    assert result is False
    assert len(fake.calls) == 1


def test_5xx_retries_up_to_attempts_then_returns_false(monkeypatch) -> None:
    fake = _FakeSession([500, 500, 500])
    reporter, fake = _reporter(monkeypatch, fake, attempts=3)

    result = asyncio.run(reporter.report(_event()))

    assert result is False
    assert len(fake.calls) == 3


def test_timeout_retries_and_eventually_returns_false(monkeypatch) -> None:
    fake = _FakeSession([200], error=TimeoutError("timed out"))
    reporter, fake = _reporter(monkeypatch, fake, attempts=3)

    result = asyncio.run(reporter.report(_event()))

    assert result is False
    assert len(fake.calls) == 3


def test_backoff_follows_0_1_times_2_pow_n(monkeypatch) -> None:
    sleeps: list[float] = []

    async def fake_sleep(delay: float) -> None:
        sleeps.append(delay)

    monkeypatch.setattr("core.agent_sdk.adapters.node_event_reporter.asyncio.sleep", fake_sleep)
    fake = _FakeSession([500, 500, 500])
    reporter, _ = _reporter(monkeypatch, fake, attempts=3)

    asyncio.run(reporter.report(_event()))

    # attempts=3 → two inter-attempt sleeps: 0.1·2^0, 0.1·2^1.
    assert sleeps == [0.1, 0.2]


def test_single_attempt_override_does_not_retry(monkeypatch) -> None:
    # The emitter's first-shot uses attempts=1 for the T2-before-T1 ordering.
    fake = _FakeSession([500])
    reporter, fake = _reporter(monkeypatch, fake, attempts=3)

    result = asyncio.run(reporter.report(_event(), attempts=1))

    assert result is False
    assert len(fake.calls) == 1
