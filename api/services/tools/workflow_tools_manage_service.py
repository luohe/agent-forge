from __future__ import annotations

from typing import Any, NoReturn


class WorkflowToolManageService:
    @staticmethod
    def _removed() -> NoReturn:
        raise NotImplementedError("Workflow tool management has been removed")

    @staticmethod
    def create_workflow_tool(*args: Any, **kwargs: Any) -> NoReturn:
        WorkflowToolManageService._removed()

    @staticmethod
    def update_workflow_tool(*args: Any, **kwargs: Any) -> NoReturn:
        WorkflowToolManageService._removed()

    @staticmethod
    def delete_workflow_tool(*args: Any, **kwargs: Any) -> NoReturn:
        WorkflowToolManageService._removed()

    @staticmethod
    def get_workflow_tool_by_tool_id(*args: Any, **kwargs: Any) -> NoReturn:
        WorkflowToolManageService._removed()

    @staticmethod
    def get_workflow_tool_by_app_id(*args: Any, **kwargs: Any) -> NoReturn:
        WorkflowToolManageService._removed()

    @staticmethod
    def list_single_workflow_tools(*args: Any, **kwargs: Any) -> NoReturn:
        WorkflowToolManageService._removed()

    @staticmethod
    def list_tenant_workflow_tools(*args: Any, **kwargs: Any) -> NoReturn:
        WorkflowToolManageService._removed()
