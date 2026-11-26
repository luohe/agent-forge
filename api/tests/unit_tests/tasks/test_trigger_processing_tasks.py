from unittest.mock import MagicMock, patch

import pytest

import tasks.trigger_processing_tasks as trigger_processing_tasks_module
from services.errors.app import QuotaExceededError
from services.system_triggered_session_service import TRIGGER_RESUME_CONTINUATION
from tasks.trigger_processing_tasks import dispatch_triggered_workflow


class TestDispatchTriggeredWorkflow:
    """Unit tests covering branch behaviours of ``dispatch_triggered_workflow``.

    The covered branches are:
    - no bound AppTrigger rows → early ``return``
    - ``QuotaService.reserve`` raising ``QuotaExceededError`` → mark rate-limited + early return
    - app missing → refund + ``continue``
    - ``invoke_response.cancelled`` → refund + ``continue``
    - happy path → template render + run one session + ``dispatched`` increments
    """

    @pytest.fixture
    def subscription(self):
        sub = MagicMock()
        sub.id = "subscription-123"
        sub.tenant_id = "tenant-123"
        sub.provider_id = "langgenius/test_plugin/test_plugin"
        sub.endpoint_id = "endpoint-123"
        sub.credentials = {}
        sub.credential_type = "api_key"
        sub.to_entity.return_value = MagicMock()
        return sub

    @pytest.fixture
    def app_trigger(self):
        trigger = MagicMock()
        trigger.id = "plugin-trigger-123"
        trigger.app_id = "app-123"
        trigger.prompt = "Hello {{event.name}}"
        return trigger

    @pytest.fixture
    def provider_controller(self):
        controller = MagicMock()
        controller.plugin_unique_identifier = "langgenius/test_plugin:0.0.1"
        controller.entity.identity.name = "Test Plugin"
        controller.entity.identity.icon = "icon.svg"
        controller.entity.identity.icon_dark = "icon_dark.svg"
        return controller

    @pytest.fixture
    def dispatch_mocks(self, subscription, app_trigger, provider_controller):
        """Patch every external dependency reached by ``dispatch_triggered_workflow``.

        Defaults drive the happy path to a single run; tests override the handles
        they target.
        """
        session_cm = MagicMock()
        session_cm.__enter__.return_value = MagicMock()
        session_cm.__exit__.return_value = False

        invoke_response = MagicMock()
        invoke_response.cancelled = False
        invoke_response.variables = {"name": "world"}

        quota_charge = MagicMock()

        app_model = MagicMock()
        app_model.tenant_id = "tenant-123"

        run_result = MagicMock()
        run_result.session_id = "session-123"
        run_result.status = "succeeded"

        with (
            patch.object(
                trigger_processing_tasks_module.TriggerHttpRequestCachingService,
                "get_request",
                return_value=MagicMock(),
            ),
            patch.object(
                trigger_processing_tasks_module.TriggerHttpRequestCachingService,
                "get_payload",
                return_value=MagicMock(),
            ),
            patch.object(
                trigger_processing_tasks_module.TriggerSubscriptionOperatorService,
                "get_subscriber_triggers",
                return_value=[app_trigger],
            ),
            patch.object(
                trigger_processing_tasks_module.TriggerManager,
                "get_trigger_provider",
                return_value=provider_controller,
            ),
            patch.object(
                trigger_processing_tasks_module.TriggerManager,
                "invoke_trigger_event",
                return_value=invoke_response,
            ) as invoke_trigger_event,
            patch.object(
                trigger_processing_tasks_module.QuotaService,
                "reserve",
                return_value=quota_charge,
            ) as reserve,
            patch.object(
                trigger_processing_tasks_module.AppTriggerService,
                "mark_tenant_triggers_rate_limited",
            ) as mark_rate_limited,
            patch.object(
                trigger_processing_tasks_module,
                "_resolve_tenant_owner",
                return_value=MagicMock(),
            ),
            patch.object(
                trigger_processing_tasks_module.session_factory,
                "create_session",
                return_value=session_cm,
            ) as session_factory,
            patch.object(
                trigger_processing_tasks_module,
                "build_system_triggered_session_service",
            ) as build_svc,
        ):
            session_obj = session_cm.__enter__.return_value
            session_obj.get.return_value = app_model
            build_svc.return_value.run.return_value = run_result
            yield {
                "reserve": reserve,
                "quota_charge": quota_charge,
                "mark_rate_limited": mark_rate_limited,
                "invoke_trigger_event": invoke_trigger_event,
                "invoke_response": invoke_response,
                "build_svc": build_svc,
                "run_result": run_result,
                "session_factory": session_factory,
                "app_trigger": app_trigger,
            }

    def test_dispatch_early_return_when_no_subscribers(self, subscription, dispatch_mocks):
        """No bound agents → early return without quota or invoke."""
        with patch.object(
            trigger_processing_tasks_module.TriggerSubscriptionOperatorService,
            "get_subscriber_triggers",
            return_value=[],
        ):
            dispatched = dispatch_triggered_workflow(
                user_id="user-123",
                subscription=subscription,
                event_name="test_event",
                request_id="request-123",
            )

        assert dispatched == 0
        dispatch_mocks["reserve"].assert_not_called()
        dispatch_mocks["invoke_trigger_event"].assert_not_called()

    def test_dispatch_marks_rate_limited_when_quota_exceeded(self, subscription, app_trigger, dispatch_mocks):
        """QuotaExceededError → mark rate-limited + early return."""
        dispatch_mocks["reserve"].side_effect = QuotaExceededError(
            feature="trigger", tenant_id=subscription.tenant_id, required=1
        )

        dispatched = dispatch_triggered_workflow(
            user_id="user-123",
            subscription=subscription,
            event_name="test_event",
            request_id="request-123",
        )

        assert dispatched == 0
        dispatch_mocks["reserve"].assert_called_once()
        dispatch_mocks["mark_rate_limited"].assert_called_once_with(subscription.tenant_id)
        dispatch_mocks["invoke_trigger_event"].assert_not_called()

    def test_dispatch_skips_when_cancelled(self, subscription, dispatch_mocks):
        """cancelled invoke → refund + continue, no session run."""
        dispatch_mocks["invoke_response"].cancelled = True

        dispatched = dispatch_triggered_workflow(
            user_id="user-123",
            subscription=subscription,
            event_name="test_event",
            request_id="request-123",
        )

        assert dispatched == 0
        dispatch_mocks["invoke_trigger_event"].assert_called_once()
        dispatch_mocks["quota_charge"].refund.assert_called_once()
        dispatch_mocks["build_svc"].return_value.run.assert_not_called()

    def test_dispatch_renders_template_and_runs_session(self, subscription, app_trigger, dispatch_mocks):
        """Happy path: template filled from variables, one session run, count +1."""
        dispatched = dispatch_triggered_workflow(
            user_id="user-123",
            subscription=subscription,
            event_name="test_event",
            request_id="request-123",
        )

        assert dispatched == 1
        run = dispatch_mocks["build_svc"].return_value.run
        run.assert_called_once()
        context = run.call_args.args[2]
        assert context.trigger_type == "plugin"
        assert context.text == "Hello world"
        # 模板里的事件值在续接时单独发送，不再重复整段提示词。
        assert context.resume_text == '{"name": "world"}'
        dispatch_mocks["quota_charge"].refund.assert_not_called()

    def test_dispatch_appends_plugin_event_text_after_prompt(self, subscription, app_trigger, dispatch_mocks):
        """Plugin-set reserved key ``__event_text__`` is concatenated after the rendered
        prompt (so the user's template stays a pure instruction), and popped from
        ``event_variables`` metadata."""
        dispatch_mocks["invoke_response"].variables = {"name": "world", "__event_text__": "[京ME 群:g1] 用户a:你好"}

        dispatched = dispatch_triggered_workflow(
            user_id="user-123",
            subscription=subscription,
            event_name="test_event",
            request_id="request-123",
        )

        assert dispatched == 1
        context = dispatch_mocks["build_svc"].return_value.run.call_args.args[2]
        assert context.text == "Hello world\n\n[京ME 群:g1] 用户a:你好"
        # 续接不再重复提示词，但模板引用的字段必须用本次的值，不能停在首条消息里。
        assert context.resume_text == '[京ME 群:g1] 用户a:你好\n\n{"name": "world"}'
        assert "__event_text__" not in context.metadata["event_variables"]

    def test_dispatch_event_text_alone_when_prompt_blank(self, subscription, app_trigger, dispatch_mocks):
        """Blank template + plugin event text → text is just the event text, no JSON fallback."""
        app_trigger.prompt = "   "
        dispatch_mocks["invoke_response"].variables = {"__event_text__": "事件正文"}

        dispatched = dispatch_triggered_workflow(
            user_id="user-123",
            subscription=subscription,
            event_name="test_event",
            request_id="request-123",
        )

        assert dispatched == 1
        context = dispatch_mocks["build_svc"].return_value.run.call_args.args[2]
        assert context.text == "事件正文"
        assert context.resume_text is None

    def test_dispatch_static_prompt_resumes_without_repeating_it(self, subscription, app_trigger, dispatch_mocks):
        """A prompt with no event placeholders is the instruction. Resume sends a short cue."""
        app_trigger.prompt = "每小时巡检告警，按既定格式汇总。"
        dispatch_mocks["invoke_response"].variables = {}

        dispatch_triggered_workflow(
            user_id="user-123",
            subscription=subscription,
            event_name="test_event",
            request_id="request-123",
        )

        context = dispatch_mocks["build_svc"].return_value.run.call_args.args[2]
        assert context.text == "每小时巡检告警，按既定格式汇总。"
        assert context.resume_text == TRIGGER_RESUME_CONTINUATION

    def test_dispatch_static_prompt_with_body_does_not_dump_unreferenced_fields(
        self, subscription, app_trigger, dispatch_mocks
    ):
        """Fields the template never references stay out of the resume message."""
        app_trigger.prompt = "每小时巡检告警，按既定格式汇总。"
        dispatch_mocks["invoke_response"].variables = {"__event_text__": "cpu 99%", "level": "P1"}

        dispatch_triggered_workflow(
            user_id="user-123",
            subscription=subscription,
            event_name="test_event",
            request_id="request-123",
        )

        context = dispatch_mocks["build_svc"].return_value.run.call_args.args[2]
        assert context.text == "每小时巡检告警，按既定格式汇总。\n\ncpu 99%"
        assert context.resume_text == "cpu 99%"

    def test_dispatch_passes_event_name_to_subscriber_lookup(self, subscription, dispatch_mocks):
        """The incoming event name is forwarded to the reverse-subscriber lookup so it
        can filter bindings scoped to that single event."""
        with patch.object(
            trigger_processing_tasks_module.TriggerSubscriptionOperatorService,
            "get_subscriber_triggers",
            return_value=[dispatch_mocks["app_trigger"]],
        ) as get_subscriber_triggers:
            dispatch_triggered_workflow(
                user_id="user-123",
                subscription=subscription,
                event_name="issue.opened",
                request_id="request-123",
            )

        get_subscriber_triggers.assert_called_once_with(
            tenant_id=subscription.tenant_id,
            subscription_id=subscription.id,
            event_name="issue.opened",
        )

    def test_dispatch_forwards_provider_namespaced_conversation_key(self, subscription, app_trigger, dispatch_mocks):
        """Plugin 自治: invoke_response.conversation.key 携带时,
        resolver 产出 ``<provider>::<tid>::<key>`` 并交给 bridge。"""
        app_trigger.id = "plugin-trigger-9"
        app_trigger.conversation_key_mode = None  # plugin 自治优先
        app_trigger.continuity_window_seconds = 900

        plugin_conv = dispatch_mocks["invoke_response"].conversation = MagicMock(
            key="issue-42",
            continue_hint=True,
        )

        dispatch_triggered_workflow(
            user_id="user-123",
            subscription=subscription,
            event_name="test_event",
            request_id="request-123",
        )

        context = dispatch_mocks["build_svc"].return_value.run.call_args.args[2]
        assert context.conversation_key == "Test Plugin::plugin-trigger-9::issue-42"
        assert context.continuity_window_seconds == 900
        assert context.metadata["trigger_id"] == "plugin-trigger-9"
        assert context.session_id is None  # session_id 由 bridge 决定
        assert plugin_conv.continue_hint is True

    def test_dispatch_plugin_continue_hint_false_yields_none(self, subscription, app_trigger, dispatch_mocks):
        """Plugin 显式 continue_hint=False → 兜底 None (每次新建 session)。"""
        app_trigger.id = "plugin-trigger-9"
        app_trigger.conversation_key_mode = None
        app_trigger.continuity_window_seconds = None  # 兜底 1800

        dispatch_mocks["invoke_response"].conversation = MagicMock(
            key="issue-42",
            continue_hint=False,
        )

        dispatch_triggered_workflow(
            user_id="user-123",
            subscription=subscription,
            event_name="test_event",
            request_id="request-123",
        )

        context = dispatch_mocks["build_svc"].return_value.run.call_args.args[2]
        assert context.conversation_key is None
        assert context.continuity_window_seconds == 1800

    def test_dispatch_no_plugin_conversation_falls_back_to_mode(self, subscription, app_trigger, dispatch_mocks):
        """Plugin 未返回 conversation,而 binding 选了 trigger 主线模式 → trigger:<tid>。"""
        app_trigger.id = "plugin-trigger-9"
        app_trigger.conversation_key_mode = "trigger"
        app_trigger.continuity_window_seconds = None

        dispatch_mocks["invoke_response"].conversation = None

        dispatch_triggered_workflow(
            user_id="user-123",
            subscription=subscription,
            event_name="test_event",
            request_id="request-123",
        )

        context = dispatch_mocks["build_svc"].return_value.run.call_args.args[2]
        assert context.conversation_key == "trigger:plugin-trigger-9"
