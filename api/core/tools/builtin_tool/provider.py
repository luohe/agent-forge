"""Stub: BuiltinToolProviderController.

The real implementation was removed during AgentForge architecture simplification.
This stub satisfies import and inheritance requirements from:
  - core.tools.tool_manager
  - core.tools.tool_label_manager
  - core.tools.plugin_tool.provider (inherits this class)
  - core.workflow.generator.tool_catalogue
  - services.tools.tools_transform_service
  - services.tools.builtin_tools_manage_service
"""

from __future__ import annotations

from typing import Any

from core.entities.provider_entities import ProviderConfig
from core.plugin.entities.plugin_daemon import CredentialType
from core.tools.__base.tool import Tool
from core.tools.__base.tool_provider import ToolProviderController
from core.tools.entities.tool_entities import ToolLabelEnum, ToolProviderEntity, ToolProviderType
from core.tools.entities.values import default_tool_label_dict


class BuiltinToolProviderController(ToolProviderController["ToolProviderEntity", "Tool | None"]):
    """Stub provider controller for built-in tools.

    PluginToolProviderController inherits from this class, so its interface
    must be present even though the original file-system-based tool loading
    logic has been removed.
    """

    need_credentials: bool = False

    def __init__(self, entity: ToolProviderEntity | None = None, **kwargs: Any):
        if entity is not None:
            super().__init__(entity)
        # When subclass (PluginToolProviderController) calls with its own init
        # and sets self.entity directly, we skip super().__init__.

    def get_tool(self, tool_name: str) -> Tool | None:
        """Return a tool by name. Stub always returns None."""
        raise NotImplementedError("BuiltinToolProviderController.get_tool has been removed")

    def get_tools(self) -> list[Tool]:
        """Return all tools provided by this provider. Stub returns empty list."""
        raise NotImplementedError("BuiltinToolProviderController.get_tools has been removed")

    @property
    def provider_type(self) -> ToolProviderType:
        return ToolProviderType.BUILT_IN

    @property
    def tool_labels(self) -> list[str]:
        """Return the provider's tool labels as names.

        Restored from the pre-migration implementation; this is the data
        source for ``tool_labels_manager`` and ``tools_transform_service``,
        both of which read ``controller.tool_labels``.
        """
        tag_enums = self._get_tool_labels()
        return [default_tool_label_dict[tag].name for tag in tag_enums]

    def _get_tool_labels(self) -> list[ToolLabelEnum]:
        """Return the provider's declared tags, tolerant of unknown labels."""
        return list(self.entity.identity.tags or [])

    def get_supported_credential_types(self) -> list[CredentialType]:
        """Return the credential types this provider accepts.

        Restored from the pre-migration implementation; this is the data source
        for ``BuiltinToolManageService.get_builtin_tool_provider_credential_info``
        (``tool-provider/.../credential/info`` endpoint), which binds the UI to
        a provider asking for credentials.
        """
        types: list[CredentialType] = []
        if self.entity.credentials_schema is not None and len(self.entity.credentials_schema) > 0:
            types.append(CredentialType.API_KEY)
        if self.entity.oauth_schema is not None and len(self.entity.oauth_schema.credentials_schema) > 0:
            types.append(CredentialType.OAUTH2)
        return types

    def get_credentials_schema_by_type(self, credential_type: CredentialType | str) -> list[ProviderConfig]:
        """Return the provider's credential schema for the given type.

        Reads ``entity.credentials_schema`` / ``entity.oauth_schema``. Restored
        from the pre-migration implementation because plugin providers share
        this class and ``tools_transform_service`` reads it during provider
        listing.
        """
        if isinstance(credential_type, str):
            credential_type = CredentialType.of(credential_type)
        if credential_type == CredentialType.OAUTH2:
            return self.entity.oauth_schema.credentials_schema.copy() if self.entity.oauth_schema else []
        if credential_type == CredentialType.API_KEY:
            return self.entity.credentials_schema.copy() if self.entity.credentials_schema else []
        # UNAUTHORIZED and any future/unknown values expose no credential schema.
        return []

    def _validate_credentials(self, user_id: str, credentials: dict[str, Any]) -> None:
        """Validate provider credentials. Stub raises."""
        raise NotImplementedError("BuiltinToolProviderController._validate_credentials has been removed")
