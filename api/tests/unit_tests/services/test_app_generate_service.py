"""
Unit tests for services.app_generate_service.AppGenerateService.

Current production surface after the workflow engine removal:
  - _build_streaming_task_on_subscribe  (live: streams / pubsub / exception / idempotency)
  - generate / _run_with_guardrails     (live: billing quota, rate limit enter/exit/refund)
  - _get_max_active_requests            (live alias of AppInvocationGuardrail.max_active_requests)
  - _dispatch_generate / generate_single_iteration / generate_single_loop /
    _get_workflow / get_response_generator
                                        (removed: each raises NotImplementedError)
"""

import threading
import time
from unittest.mock import MagicMock

import pytest
from pytest_mock import MockerFixture

import services.app_generate_service as ags_module
from core.app.entities.app_invoke_entities import InvokeFrom
from enums.quota_type import QuotaType
from models.model import AppMode
from services.app_generate_service import AppGenerateService
from services.errors.app import QuotaExceededError
from services.errors.llm import InvokeRateLimitError


# ---------------------------------------------------------------------------
# Helpers / Fakes
# ---------------------------------------------------------------------------
class _DummyRateLimit:
    """Minimal stand-in for RateLimit that never touches Redis."""

    def __new__(cls, client_id: str, max_active_requests: int):
        # avoid singleton caching across tests
        return object.__new__(cls)

    def __init__(self, client_id: str, max_active_requests: int) -> None:
        self.client_id = client_id
        self.max_active_requests = max_active_requests
        self._exited: list[str] = []

    @staticmethod
    def gen_request_key() -> str:
        return "dummy-request-id"

    def enter(self, request_id: str | None = None) -> str:
        return request_id or "dummy-request-id"

    def exit(self, request_id: str) -> None:
        self._exited.append(request_id)

    def generate(self, generator, request_id: str):
        return generator


def _make_app(mode: AppMode | str, *, max_active_requests: int = 0, is_agent: bool = False) -> MagicMock:
    app = MagicMock()
    app.mode = mode
    app.id = "app-id"
    app.tenant_id = "tenant-id"
    app.max_active_requests = max_active_requests
    app.is_agent = is_agent
    app.is_agent_with_session.return_value = is_agent
    return app


def _make_user() -> MagicMock:
    user = MagicMock()
    user.id = "user-id"
    return user


# ---------------------------------------------------------------------------
# _build_streaming_task_on_subscribe
# ---------------------------------------------------------------------------
class TestBuildStreamingTaskOnSubscribe:
    """Tests for AppGenerateService._build_streaming_task_on_subscribe."""

    def test_streams_mode_starts_immediately(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setattr(ags_module.dify_config, "PUBSUB_REDIS_CHANNEL_TYPE", "streams")
        called = []
        cb = AppGenerateService._build_streaming_task_on_subscribe(lambda: called.append(1))
        # task started immediately during build
        assert called == [1]
        # calling the returned callback is idempotent
        cb()
        assert called == [1]  # not called again

    def test_pubsub_mode_starts_on_subscribe(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setattr(ags_module.dify_config, "PUBSUB_REDIS_CHANNEL_TYPE", "pubsub")
        monkeypatch.setattr(ags_module, "SSE_TASK_START_FALLBACK_MS", 60_000)  # large to prevent timer
        called = []
        cb = AppGenerateService._build_streaming_task_on_subscribe(lambda: called.append(1))
        assert called == []
        cb()
        assert called == [1]
        # second call is idempotent
        cb()
        assert called == [1]

    def test_sharded_mode_starts_on_subscribe(self, monkeypatch: pytest.MonkeyPatch):
        """sharded is treated like pubsub (i.e. not 'streams')."""
        monkeypatch.setattr(ags_module.dify_config, "PUBSUB_REDIS_CHANNEL_TYPE", "sharded")
        monkeypatch.setattr(ags_module, "SSE_TASK_START_FALLBACK_MS", 60_000)
        called = []
        cb = AppGenerateService._build_streaming_task_on_subscribe(lambda: called.append(1))
        assert called == []
        cb()
        assert called == [1]

    def test_pubsub_fallback_timer_fires(self, monkeypatch: pytest.MonkeyPatch):
        """When nobody subscribes fast enough the fallback timer fires."""
        monkeypatch.setattr(ags_module.dify_config, "PUBSUB_REDIS_CHANNEL_TYPE", "pubsub")
        monkeypatch.setattr(ags_module, "SSE_TASK_START_FALLBACK_MS", 50)  # 50 ms
        called = []
        _cb = AppGenerateService._build_streaming_task_on_subscribe(lambda: called.append(1))
        time.sleep(0.2)  # give the timer time to fire
        assert called == [1]

    def test_exception_in_start_task_returns_false(self, monkeypatch: pytest.MonkeyPatch):
        """When start_task raises, _try_start returns False and next call retries."""
        monkeypatch.setattr(ags_module.dify_config, "PUBSUB_REDIS_CHANNEL_TYPE", "streams")
        call_count = 0

        def _bad():
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                raise RuntimeError("boom")

        cb = AppGenerateService._build_streaming_task_on_subscribe(_bad)
        # first call inside build raised, but is caught; second call via cb succeeds
        assert call_count == 1
        cb()
        assert call_count == 2

    def test_concurrent_subscribe_only_starts_once(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setattr(ags_module.dify_config, "PUBSUB_REDIS_CHANNEL_TYPE", "pubsub")
        monkeypatch.setattr(ags_module, "SSE_TASK_START_FALLBACK_MS", 60_000)
        call_count = 0

        def _inc():
            nonlocal call_count
            call_count += 1

        cb = AppGenerateService._build_streaming_task_on_subscribe(_inc)
        threads = [threading.Thread(target=cb) for _ in range(10)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert call_count == 1


# ---------------------------------------------------------------------------
# _get_max_active_requests (alias of AppInvocationGuardrail.max_active_requests)
# ---------------------------------------------------------------------------
class TestGetMaxActiveRequests:
    def test_both_zero_returns_zero(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setattr(ags_module.dify_config, "APP_MAX_ACTIVE_REQUESTS", 0)
        monkeypatch.setattr(ags_module.dify_config, "APP_DEFAULT_ACTIVE_REQUESTS", 0)
        app = _make_app(AppMode.CHAT, max_active_requests=0)
        assert AppGenerateService._get_max_active_requests(app) == 0

    def test_app_limit_only(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setattr(ags_module.dify_config, "APP_MAX_ACTIVE_REQUESTS", 0)
        monkeypatch.setattr(ags_module.dify_config, "APP_DEFAULT_ACTIVE_REQUESTS", 0)
        app = _make_app(AppMode.CHAT, max_active_requests=5)
        assert AppGenerateService._get_max_active_requests(app) == 5

    def test_config_limit_only(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setattr(ags_module.dify_config, "APP_MAX_ACTIVE_REQUESTS", 10)
        monkeypatch.setattr(ags_module.dify_config, "APP_DEFAULT_ACTIVE_REQUESTS", 0)
        app = _make_app(AppMode.CHAT, max_active_requests=0)
        assert AppGenerateService._get_max_active_requests(app) == 10

    def test_both_non_zero_returns_min(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setattr(ags_module.dify_config, "APP_MAX_ACTIVE_REQUESTS", 20)
        monkeypatch.setattr(ags_module.dify_config, "APP_DEFAULT_ACTIVE_REQUESTS", 0)
        app = _make_app(AppMode.CHAT, max_active_requests=5)
        assert AppGenerateService._get_max_active_requests(app) == 5

    def test_default_active_requests_used_when_app_has_none(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setattr(ags_module.dify_config, "APP_MAX_ACTIVE_REQUESTS", 0)
        monkeypatch.setattr(ags_module.dify_config, "APP_DEFAULT_ACTIVE_REQUESTS", 15)
        app = _make_app(AppMode.CHAT, max_active_requests=0)
        assert AppGenerateService._get_max_active_requests(app) == 15


# ---------------------------------------------------------------------------
# _run_with_guardrails (via generate and directly)
# ---------------------------------------------------------------------------
class TestRunWithGuardrails:
    @pytest.fixture(autouse=True)
    def _rate_limit(self, mocker: MockerFixture):
        mocker.patch("services.app_generate_service.RateLimit", _DummyRateLimit)

    def test_generate_propagates_not_implemented(self, monkeypatch: pytest.MonkeyPatch):
        """generate() still runs guardrails, then hits the removed dispatch."""
        monkeypatch.setattr(ags_module.dify_config, "BILLING_ENABLED", False)
        app = _make_app(AppMode.COMPLETION)

        with pytest.raises(NotImplementedError, match="Workflow engine removed"):
            AppGenerateService.generate(
                app_model=app,
                user=_make_user(),
                args={"inputs": {}},
                invoke_from=InvokeFrom.SERVICE_API,
                streaming=False,
                session=MagicMock(),
            )

    def test_billing_enabled_reserves_and_commits_quota(self, mocker: MockerFixture, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setattr(ags_module.dify_config, "BILLING_ENABLED", True)
        quota_charge = MagicMock()
        reserve_mock = mocker.patch(
            "services.app_generate_service.QuotaService.reserve",
            return_value=quota_charge,
        )

        result = AppGenerateService._run_with_guardrails(
            app_model=_make_app(AppMode.COMPLETION),
            streaming=False,
            action=lambda rate_limit, request_id: "ok",
        )

        assert result == "ok"
        reserve_mock.assert_called_once_with(QuotaType.WORKFLOW, "tenant-id")
        quota_charge.commit.assert_called_once()

    def test_quota_exceeded_raises_rate_limit_error(self, mocker: MockerFixture, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setattr(ags_module.dify_config, "BILLING_ENABLED", True)
        mocker.patch(
            "services.app_generate_service.QuotaService.reserve",
            side_effect=QuotaExceededError(feature="workflow", tenant_id="t", required=1),
        )

        with pytest.raises(InvokeRateLimitError):
            AppGenerateService._run_with_guardrails(
                app_model=_make_app(AppMode.COMPLETION),
                streaming=False,
                action=lambda rate_limit, request_id: "unreachable",
            )

    def test_action_failure_refunds_quota(self, mocker: MockerFixture, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setattr(ags_module.dify_config, "BILLING_ENABLED", True)
        quota_charge = MagicMock()
        mocker.patch(
            "services.app_generate_service.QuotaService.reserve",
            return_value=quota_charge,
        )

        with pytest.raises(RuntimeError, match="boom"):
            AppGenerateService._run_with_guardrails(
                app_model=_make_app(AppMode.COMPLETION),
                streaming=True,
                action=MagicMock(side_effect=RuntimeError("boom")),
            )

        quota_charge.refund.assert_called_once()

    def test_blocking_success_exits_rate_limit_in_finally(self, mocker: MockerFixture, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setattr(ags_module.dify_config, "BILLING_ENABLED", False)
        exit_calls: list[str] = []

        class _TrackingRateLimit(_DummyRateLimit):
            def exit(self, request_id: str) -> None:
                exit_calls.append(request_id)

        mocker.patch("services.app_generate_service.RateLimit", _TrackingRateLimit)

        AppGenerateService._run_with_guardrails(
            app_model=_make_app(AppMode.COMPLETION),
            streaming=False,
            action=lambda rate_limit, request_id: "ok",
        )

        assert exit_calls == ["dummy-request-id"]

    def test_blocking_failure_exits_rate_limit_once(self, mocker: MockerFixture, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setattr(ags_module.dify_config, "BILLING_ENABLED", False)
        exit_calls: list[str] = []

        class _TrackingRateLimit(_DummyRateLimit):
            def exit(self, request_id: str) -> None:
                exit_calls.append(request_id)

        mocker.patch("services.app_generate_service.RateLimit", _TrackingRateLimit)

        with pytest.raises(RuntimeError, match="boom"):
            AppGenerateService._run_with_guardrails(
                app_model=_make_app(AppMode.COMPLETION),
                streaming=False,
                action=MagicMock(side_effect=RuntimeError("boom")),
            )

        assert exit_calls == ["dummy-request-id"]

    def test_streaming_failure_exits_rate_limit_once(self, mocker: MockerFixture, monkeypatch: pytest.MonkeyPatch):
        """Streaming exits in except; the finally branch must not double-exit."""
        monkeypatch.setattr(ags_module.dify_config, "BILLING_ENABLED", False)
        exit_calls: list[str] = []

        class _TrackingRateLimit(_DummyRateLimit):
            def exit(self, request_id: str) -> None:
                exit_calls.append(request_id)

        mocker.patch("services.app_generate_service.RateLimit", _TrackingRateLimit)

        with pytest.raises(RuntimeError, match="boom"):
            AppGenerateService._run_with_guardrails(
                app_model=_make_app(AppMode.COMPLETION),
                streaming=True,
                action=MagicMock(side_effect=RuntimeError("boom")),
            )

        assert exit_calls == ["dummy-request-id"]


# ---------------------------------------------------------------------------
# Removed workflow-engine entrypoints – sentinel tests
# ---------------------------------------------------------------------------
class TestRemovedWorkflowEngineMethods:
    """The old workflow-engine entrypoints must keep raising until callers stop referencing them."""

    def test_dispatch_generate_raises(self):
        with pytest.raises(NotImplementedError, match="Workflow engine removed"):
            AppGenerateService._dispatch_generate(
                app_model=_make_app(AppMode.WORKFLOW),
                user=_make_user(),
                args={},
                invoke_from=InvokeFrom.SERVICE_API,
                streaming=False,
                root_node_id=None,
                session=MagicMock(),
                rate_limit=MagicMock(),
                request_id="req-id",
            )

    def test_generate_single_iteration_raises(self):
        with pytest.raises(NotImplementedError, match="Workflow engine removed"):
            AppGenerateService.generate_single_iteration(
                app_model=_make_app(AppMode.WORKFLOW),
                user=_make_user(),
                node_id="n1",
                args={},
                session=MagicMock(),
            )

    def test_generate_single_loop_raises(self):
        with pytest.raises(NotImplementedError, match="Workflow engine removed"):
            AppGenerateService.generate_single_loop(
                app_model=_make_app(AppMode.WORKFLOW),
                user=_make_user(),
                node_id="n1",
                args={},
                session=MagicMock(),
            )

    def test_get_workflow_raises(self):
        with pytest.raises(NotImplementedError, match="Workflow engine removed"):
            AppGenerateService._get_workflow(
                _make_app(AppMode.WORKFLOW),
                InvokeFrom.SERVICE_API,
                session=MagicMock(),
            )

    def test_get_response_generator_raises(self):
        with pytest.raises(NotImplementedError, match="Workflow engine removed"):
            AppGenerateService.get_response_generator(
                app_model=_make_app(AppMode.WORKFLOW),
                workflow_run=MagicMock(),
            )
