import json

from core.app.app_config.entities import WorkflowUIBasedAppConfig
from core.app.entities.app_invoke_entities import (
    AdvancedChatAppGenerateEntity,
    InvokeFrom,
    WorkflowAppGenerateEntity,
)
from core.ops.ops_trace_manager import TraceQueueManager
from models.model import AppMode


class TraceQueueManagerStub(TraceQueueManager):
    """Minimal TraceQueueManager stub that avoids Flask dependencies."""

    def __init__(self):
        # Skip parent initialization to avoid starting timers or accessing Flask globals.
        pass


def _build_workflow_app_config(app_mode: AppMode) -> WorkflowUIBasedAppConfig:
    return WorkflowUIBasedAppConfig(
        tenant_id="tenant-id",
        app_id="app-id",
        app_mode=app_mode,
        workflow_id=f"{app_mode.value}-workflow-id",
    )


def _create_workflow_generate_entity(trace_manager: TraceQueueManager | None = None) -> WorkflowAppGenerateEntity:
    return WorkflowAppGenerateEntity(
        task_id="workflow-task",
        app_config=_build_workflow_app_config(AppMode.WORKFLOW),
        inputs={"topic": "serialization"},
        files=[],
        user_id="user-workflow",
        stream=True,
        invoke_from=InvokeFrom.DEBUGGER,
        call_depth=1,
        trace_manager=trace_manager,
        workflow_execution_id="workflow-exec-id",
        extras={"external_trace_id": "trace-id"},
    )


def _create_advanced_chat_generate_entity(
    trace_manager: TraceQueueManager | None = None,
) -> AdvancedChatAppGenerateEntity:
    return AdvancedChatAppGenerateEntity(
        task_id="advanced-task",
        app_config=_build_workflow_app_config(AppMode.ADVANCED_CHAT),
        conversation_id="conversation-id",
        inputs={"topic": "roundtrip"},
        files=[],
        user_id="user-advanced",
        stream=False,
        invoke_from=InvokeFrom.DEBUGGER,
        query="Explain serialization",
        extras={"auto_generate_conversation_name": True},
        trace_manager=trace_manager,
        workflow_run_id="workflow-run-id",
    )


def test_workflow_app_generate_entity_roundtrip_excludes_trace_manager():
    entity = _create_workflow_generate_entity(trace_manager=TraceQueueManagerStub())

    serialized = entity.model_dump_json()
    payload = json.loads(serialized)

    assert "trace_manager" not in payload

    restored = WorkflowAppGenerateEntity.model_validate_json(serialized)

    assert restored.model_dump() == entity.model_dump()
    assert restored.trace_manager is None


def test_advanced_chat_generate_entity_roundtrip_excludes_trace_manager():
    entity = _create_advanced_chat_generate_entity(trace_manager=TraceQueueManagerStub())

    serialized = entity.model_dump_json()
    payload = json.loads(serialized)

    assert "trace_manager" not in payload

    restored = AdvancedChatAppGenerateEntity.model_validate_json(serialized)

    assert restored.model_dump() == entity.model_dump()
    assert restored.trace_manager is None
