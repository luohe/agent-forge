from typing import Any

from sqlalchemy.orm import Session

from models.model import AppMode, AppModelConfigDict


class AppModelConfigService:
    @classmethod
    def validate_configuration(
        cls, tenant_id: str, config: dict[str, Any], app_mode: AppMode, session: Session
    ) -> AppModelConfigDict:
        # Legacy EasyUI-based app config managers (Chat, AgentChat, Completion) have
        # been removed. Workflow and AdvancedChat modes use WorkflowService directly.
        raise ValueError(f"Legacy EasyUI config validation is no longer supported for mode: {app_mode}")
